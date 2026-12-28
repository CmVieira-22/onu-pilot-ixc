"""Supervisor / Watchdog desacoplado que gerencia o ciclo de vida e upgrade do Worker."""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence, Set

from updater.deployer import DeployerError, ReleaseDeployer
from updater.security import (
    UpgradeSecurityError,
    ensure_no_downgrade,
    safe_extract_zip,
    validate_trigger_file,
    verify_artifact_sha256,
)
from updater.validator import (
    UpgradeValidationError,
    create_isolated_venv,
    run_clean_smoke_test,
    validate_python_syntax_static,
)

logger = logging.getLogger("updater.supervisor")


@dataclass
class UpgradeResult:
    success: bool
    version: str | None
    message: str
    rolled_back: bool = False


class UpgradeSupervisor:
    """
    Processo independente responsável por:
    - Monitorar fila de triggers (data/triggers/upgrade_trigger.json)
    - Validar segurança e sintaxe em staging isolado
    - Parar Worker com graceful shutdown + process.wait() (evita 409 Conflict no Telegram)
    - Fazer backup consistente do SQLite pós-parada
    - Ativar nova release por ponteiro atômico e executar migrações
    - Verificar Health Check local e executar rollback automático em caso de falha
    """

    def __init__(
        self,
        base_dir: Path,
        hmac_secret: str,
        allowed_artifact_roots: Sequence[Path],
        smoke_test_modules: Sequence[str] = (),
        health_url: str = "http://127.0.0.1:8765/health",
        graceful_stop_timeout: float = 15.0,
        health_check_timeout: float = 15.0,
        install_venv_deps: bool = True,
        restart_on_zero_exit: bool = False,
        on_notify: Callable[[str], None] | None = None,
    ):
        self.base_dir = base_dir.resolve()
        self.hmac_secret = hmac_secret
        self.allowed_artifact_roots = [p.resolve() for p in allowed_artifact_roots]
        self.smoke_test_modules = tuple(smoke_test_modules)
        self.health_url = health_url
        self.graceful_stop_timeout = graceful_stop_timeout
        self.health_check_timeout = health_check_timeout
        self.install_venv_deps = install_venv_deps
        self.restart_on_zero_exit = restart_on_zero_exit
        self.on_notify = on_notify

        self.deployer = ReleaseDeployer(self.base_dir)
        self.triggers_dir = self.deployer.data_dir / "triggers"
        self.processing_dir = self.deployer.data_dir / "processing"
        self.triggers_dir.mkdir(parents=True, exist_ok=True)
        self.processing_dir.mkdir(parents=True, exist_ok=True)

        self._used_nonces: Set[str] = set()
        self._worker_proc: subprocess.Popen | None = None
        self._first_boot: bool = True

    def _notify(self, text: str) -> None:
        logger.info(text)
        if self.on_notify:
            try:
                self.on_notify(text)
            except Exception:
                logger.exception("Falha ao enviar notificação do Supervisor.")

    def start_worker(self) -> subprocess.Popen | None:
        """Inicia o Worker apontado por active_release.json com ambiente supervisionado."""
        active = self.deployer.get_active_release()
        if not active:
            logger.warning("Nenhuma release ativa configurada em active_release.json.")
            return None

        release_path = Path(active["release_path"])
        python_bin = Path(active["python_bin"])
        if not python_bin.is_file():
            logger.warning("python_bin '%s' não encontrado; usando interpretador atual '%s'.", python_bin, sys.executable)
            python_bin = Path(sys.executable)

        entrypoint = release_path / "bot.py"
        if not entrypoint.is_file():
            entrypoint = release_path / "app" / "main.py"
        if not entrypoint.is_file():
            raise DeployerError(f"Entrypoint do Worker não encontrado: nem bot.py nem app/main.py em {release_path}")

        env = os.environ.copy()
        env["COP_SUPERVISED"] = "1"
        if not self._first_boot:
            env["OPEN_BROWSER"] = "0"
        self._first_boot = False

        self._worker_proc = subprocess.Popen(
            [str(python_bin), str(entrypoint)],
            cwd=str(release_path),
            env=env,
            shell=False,
        )
        logger.info("Worker iniciado pelo Supervisor (PID=%s).", self._worker_proc.pid)
        return self._worker_proc

    def stop_worker_gracefully(self) -> None:
        """Envia parada graciosa, aguarda process.wait() e força kill apenas em timeout."""
        if not self._worker_proc or self._worker_proc.poll() is not None:
            return

        try:
            if os.name == "nt":
                self._worker_proc.terminate()
            else:
                self._worker_proc.send_signal(signal.SIGTERM)
            self._worker_proc.wait(timeout=self.graceful_stop_timeout)
        except subprocess.TimeoutExpired:
            logger.warning("Worker não encerrou no prazo gracioso; forçando encerramento.")
            self._worker_proc.kill()
            self._worker_proc.wait(timeout=5)
        finally:
            self._worker_proc = None

    def wait_local_health_check(self) -> bool:
        """
        Verifica probe local (127.0.0.1) confirmando boot e saúde interna,
        sem depender da estabilidade momentânea de APIs externas (IXC/Telegram).
        """
        deadline = time.monotonic() + self.health_check_timeout
        while time.monotonic() < deadline:
            if self._worker_proc and self._worker_proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(self.health_url, timeout=2) as resp:
                    if resp.status == 200:
                        return True
            except Exception:
                time.sleep(0.5)
        return False

    def process_trigger(
        self,
        trigger_file: Path,
        migration_runner: Callable[[Path], None] | None = None,
        manage_worker_process: bool = True,
    ) -> UpgradeResult:
        """Executa o pipeline completo de upgrade com lock exclusivo, validação e rollback."""
        try:
            with self.deployer.acquire_upgrade_lock():
                return self._execute_locked_upgrade(
                    trigger_file=trigger_file,
                    migration_runner=migration_runner,
                    manage_worker_process=manage_worker_process,
                )
        except DeployerError as exc:
            msg = f"Upgrade rejeitado: {exc}"
            self._notify(msg)
            return UpgradeResult(success=False, version=None, message=msg)

    def _execute_locked_upgrade(
        self,
        trigger_file: Path,
        migration_runner: Callable[[Path], None] | None,
        manage_worker_process: bool,
    ) -> UpgradeResult:
        # 1. Move o trigger imediatamente para processing/ evitando loop em caso de restart
        consumed_file = self.processing_dir / f"{int(time.time())}_{trigger_file.name}"
        os.replace(trigger_file, consumed_file)

        # 2. Valida autenticidade (HMAC, TTL, nonce, semver, origem allowlist)
        try:
            trigger = validate_trigger_file(
                trigger_file=consumed_file,
                secret_key=self.hmac_secret,
                used_nonces=self._used_nonces,
                allowed_artifact_roots=self.allowed_artifact_roots,
            )
            previous_active = self.deployer.get_active_release()
            previous_version = previous_active["version"] if previous_active else None
            ensure_no_downgrade(previous_version, trigger.version, trigger.force_downgrade)
        except UpgradeSecurityError as exc:
            msg = f"Trigger bloqueado por segurança: {exc}"
            self._notify(msg)
            return UpgradeResult(success=False, version=None, message=msg)

        # 3. Extração e validação estática/isolada em staging (Worker ainda está no ar)
        staging_run = self.deployer.staging_dir / f"{trigger.version}_{int(time.time())}"
        try:
            artifact = Path(trigger.artifact_path)
            verify_artifact_sha256(artifact, trigger.expected_sha256)
            safe_extract_zip(artifact, staging_run)
            validate_python_syntax_static(staging_run)

            release_dir = self.deployer.promote_staging_to_release(staging_run, trigger.version)
            req_file = release_dir / "requirements.txt"
            if self.install_venv_deps:
                python_bin = create_isolated_venv(
                    release_dir=release_dir,
                    requirements_file=req_file if req_file.is_file() else None,
                    install_deps=True,
                )
            else:
                python_bin = Path(sys.executable)

            run_clean_smoke_test(
                staging_dir=release_dir,
                python_executable=python_bin,
                modules_to_check=self.smoke_test_modules,
            )
        except (UpgradeSecurityError, UpgradeValidationError, Exception) as exc:
            msg = f"Validação pré-upgrade falhou para {trigger.version}: {exc}"
            self._notify(msg)
            return UpgradeResult(success=False, version=trigger.version, message=msg)
        finally:
            shutil.rmtree(staging_run, ignore_errors=True)

        # 4. Graceful Shutdown ANTES do backup do SQLite (evita corrupção e perda de dados)
        if manage_worker_process:
            self.stop_worker_gracefully()

        # 5. Backup consistente do SQLite pós-parada
        backup_db = self.deployer.backup_sqlite_consistent(label=previous_version or "initial")

        # 6. Ativação por ponteiro atômico + Migrações + Health Check (com Rollback garantido)
        try:
            self.deployer.set_active_release_atomic(trigger.version, release_dir, python_bin)
            if migration_runner:
                migration_runner(release_dir)

            if manage_worker_process:
                self.start_worker()
                if not self.wait_local_health_check():
                    raise DeployerError("Health Check local falhou após inicialização da nova release.")

            msg = f"Upgrade concluído com sucesso para {trigger.version}."
            self._notify(msg)
            return UpgradeResult(success=True, version=trigger.version, message=msg)

        except Exception as exc:
            # 7. Rollback atômico: mata processo defeituoso + restaura SQLite + reverte ponteiro
            logger.error("Falha durante ativação/startup (%s). Iniciando rollback.", exc)
            if manage_worker_process:
                self.stop_worker_gracefully()

            self.deployer.restore_sqlite_backup(backup_db)

            if previous_active:
                self.deployer.set_active_release_atomic(
                    version=previous_active["version"],
                    release_path=Path(previous_active["release_path"]),
                    python_bin=Path(previous_active["python_bin"]),
                )
                if manage_worker_process:
                    self.start_worker()

            msg = (
                f"Falha no upgrade para {trigger.version} ({exc}). "
                f"Rollback executado para {previous_version or 'estado anterior'}."
            )
            self._notify(msg)
            return UpgradeResult(
                success=False,
                version=previous_version,
                message=msg,
                rolled_back=True,
            )

    def handle_worker_exit(self, exit_code: int) -> str:
        """
        Trata códigos de saída do Worker de forma desacoplada (sem derrubar o Supervisor/CMD):
          - 42: Reinício rápido solicitado pelo painel web -> sobe novo Worker imediatamente.
          - 43: Upgrade solicitado pelo painel (local ou pós git-receber) -> roda scripts/upgrade.py
                com o Worker parado (banco destravado) e sobe a nova versão validando health check.
          - 0 ou 2: Parada limpa intencional / falta de token inicial -> encerra o Supervisor.
          - Outros: Queda inesperada -> aguarda backoff curto e religa o Worker automaticamente.
        """
        self._worker_proc = None

        if exit_code == 42:
            self._notify("[SUPERVISOR] Reinício rápido solicitado pelo painel (exit=42). Reiniciando Worker...")
            time.sleep(0.6)
            self.start_worker()
            if self.wait_local_health_check():
                logger.info("[SUPERVISOR] Worker reiniciado e saudável (/api/health OK).")
            return "restarted"

        if exit_code == 43:
            self._notify("[SUPERVISOR] Upgrade solicitado pelo painel (exit=43). Executando upgrade à parte do sistema...")
            active = self.deployer.get_active_release() or {}
            release_path = Path(active.get("release_path") or self.base_dir)
            python_bin = Path(active.get("python_bin") or sys.executable)
            if not python_bin.is_file():
                python_bin = Path(sys.executable)
            upgrade_script = release_path / "scripts" / "upgrade.py"

            if upgrade_script.is_file():
                res = subprocess.run(
                    [str(python_bin), str(upgrade_script)],
                    cwd=str(release_path),
                    shell=False,
                )
                if res.returncode != 0:
                    self._notify(f"[SUPERVISOR] Aviso na rotina de upgrade (rc={res.returncode}). Religando Worker...")
                else:
                    self._notify("[SUPERVISOR] Rotina de upgrade concluída com sucesso. Subindo Worker...")
            else:
                logger.warning("[SUPERVISOR] scripts/upgrade.py não encontrado em %s; religando Worker.", release_path)

            time.sleep(0.6)
            self.start_worker()
            if self.wait_local_health_check():
                logger.info("[SUPERVISOR] Nova versão ativa e respondendo em /api/health.")
            return "upgraded"

        if exit_code == 2:
            logger.error("[SUPERVISOR] Worker reportou erro fatal de configuração/credencial (exit=2). Encerrando Supervisor.")
            return "stop"

        if exit_code == 0 and not self.restart_on_zero_exit:
            logger.info("[SUPERVISOR] Worker finalizou com código 0. Encerrando Supervisor.")
            return "stop"

        self._notify(f"[SUPERVISOR] Worker encerrou sem solicitação de parada (exit={exit_code}). Religando automaticamente em 3s...")
        time.sleep(3.0)
        self.start_worker()
        return "recovered"

    def run_forever(self, poll_interval: float = 0.8) -> None:
        """Loop contínuo do daemon Supervisor (mantém janela aberta e vigia Worker + triggers)."""
        if self.deployer.get_active_release():
            self.start_worker()

        trigger_path = self.triggers_dir / "upgrade_trigger.json"
        try:
            while True:
                if trigger_path.is_file():
                    self.process_trigger(trigger_path)

                if self._worker_proc is not None:
                    rc = self._worker_proc.poll()
                    if rc is not None:
                        acao = self.handle_worker_exit(rc)
                        if acao == "stop":
                            break

                time.sleep(poll_interval)
        except KeyboardInterrupt:
            logger.info("[SUPERVISOR] Interrupção recebida (Ctrl+C). Parando Worker graciosamente...")
            self.stop_worker_gracefully()
