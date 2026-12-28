"""Entrypoint para execução do Supervisor / Watchdog desacoplado."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

from updater.deployer import ReleaseDeployer
from updater.supervisor import UpgradeSupervisor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("run_supervisor")


def main() -> None:
    project_root = Path(__file__).resolve().parent
    load_dotenv(project_root / ".env")

    from config import resolve_hmac_secret

    hmac_secret = resolve_hmac_secret()
    if len(hmac_secret) < 16:
        raise RuntimeError(
            "HMAC_SECRET inválido no .env (mínimo de 16 caracteres para segurança de upgrade)."
        )

    # Porta do painel dashboard (padrão 8080) onde responde /api/health ou /health
    dash_port = int(os.environ.get("DASHBOARD_PORT", "8080"))
    health_url = os.environ.get("HEALTH_CHECK_URL", f"http://127.0.0.1:{dash_port}/api/health")

    db_env = os.environ.get("DATABASE_PATH", "").strip()
    db_path = (project_root / db_env).resolve() if db_env else (project_root / "data" / "bot_database.db")
    deployer = ReleaseDeployer(project_root, db_path=db_path)

    # Registra ou corrige a release ativa caso o caminho/python salvo não exista mais nesta máquina
    active = deployer.get_active_release()
    precisa_registrar = (
        not active
        or not Path(active.get("release_path", "")).is_dir()
        or not Path(active.get("python_bin", "")).is_file()
    )
    if precisa_registrar:
        versao = (active or {}).get("version") or "v1.0.0"
        deployer.set_active_release_atomic(
            version=versao,
            release_path=project_root,
            python_bin=Path(sys.executable),
        )
        logger.info("Release ativa (%s) sincronizada em data/active_release.json.", versao)

    artifacts_dir = project_root / "data" / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    supervisor = UpgradeSupervisor(
        base_dir=project_root,
        hmac_secret=hmac_secret,
        allowed_artifact_roots=[artifacts_dir],
        smoke_test_modules=("config", "services.ixc_api"),
        health_url=health_url,
        restart_on_zero_exit=True,
    )
    logger.info(
        "Supervisor desacoplado ativo (PID=%s). Reinícios (42) e upgrades (43) ocorrem sem fechar esta janela.",
        os.getpid(),
    )
    supervisor.run_forever()


if __name__ == "__main__":
    main()
