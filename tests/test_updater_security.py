"""Testes de segurança e confiabilidade do módulo Supervisor / Updater."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

from updater.deployer import ReleaseDeployer
from updater.security import (
    UpgradeSecurityError,
    compute_sha256,
    ensure_no_downgrade,
    parse_semver,
    safe_extract_zip,
    validate_trigger_file,
    write_signed_trigger_atomic,
)
from updater.supervisor import UpgradeSupervisor
from updater.validator import (
    UpgradeValidationError,
    run_clean_smoke_test,
    validate_python_syntax_static,
)

HMAC_SECRET = "chave_secreta_de_teste_com_mais_de_16_chars"


def _make_zip(zip_path: Path, files: dict[str, str]) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return zip_path


class TestUpdaterSecurity(unittest.TestCase):
    def test_semver_blocks_injection(self):
        self.assertEqual(parse_semver("v1.2.3"), (1, 2, 3))
        for bad in ("v1.2.3; rm -rf /", "--upload-pack=evil", "../v1.0.0", "1.2.3", "v1.2"):
            with self.assertRaises(UpgradeSecurityError):
                parse_semver(bad)

    def test_downgrade_blocked_unless_forced(self):
        with self.assertRaises(UpgradeSecurityError):
            ensure_no_downgrade("v1.2.0", "v1.1.0", force_downgrade=False)
        ensure_no_downgrade("v1.2.0", "v1.1.0", force_downgrade=True)

    def test_hmac_trigger_and_anti_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifacts = root / "artifacts"
            pkg = _make_zip(artifacts / "v1.1.0.zip", {"app/main.py": "print('ok')\n"})
            sha = compute_sha256(pkg)
            trigger_file = root / "upgrade_trigger.json"

            write_signed_trigger_atomic(
                trigger_file=trigger_file,
                version="v1.1.0",
                artifact_path=str(pkg),
                expected_sha256=sha,
                requested_by="admin",
                secret_key=HMAC_SECRET,
            )

            used_nonces: set[str] = set()
            parsed = validate_trigger_file(trigger_file, HMAC_SECRET, used_nonces, [artifacts])
            self.assertEqual(parsed.version, "v1.1.0")

            # Replay com mesmo nonce deve falhar
            with self.assertRaises(UpgradeSecurityError):
                validate_trigger_file(trigger_file, HMAC_SECRET, used_nonces, [artifacts])

            # Chave errada deve falhar
            with self.assertRaises(UpgradeSecurityError):
                validate_trigger_file(trigger_file, "outra_chave_totalmente_errada", set(), [artifacts])

    def test_zip_slip_and_zip_bomb_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slip_zip = _make_zip(root / "slip.zip", {"../../evil.py": "print('hacked')"})
            with self.assertRaises(UpgradeSecurityError):
                safe_extract_zip(slip_zip, root / "staging")

            bomb_zip = _make_zip(root / "bomb.zip", {"big.txt": "A" * 50000})
            with self.assertRaises(UpgradeSecurityError):
                safe_extract_zip(bomb_zip, root / "staging_bomb", max_uncompressed_bytes=1024)

    def test_static_syntax_rejects_broken_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            (staging / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
            with self.assertRaises(UpgradeValidationError):
                validate_python_syntax_static(staging)

    def test_clean_smoke_test_does_not_leak_production_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            (staging / "check_env.py").write_text(
                "import os\nassert 'IXC_SUPER_SECRET' not in os.environ, 'LEAKED!'\n",
                encoding="utf-8",
            )
            os.environ["IXC_SUPER_SECRET"] = "token_sensivel_producao"
            try:
                import sys

                run_clean_smoke_test(staging, Path(sys.executable), ["check_env"])
            finally:
                os.environ.pop("IXC_SUPER_SECRET", None)

    def test_supervisor_rollback_restores_sqlite_and_pointer_on_migration_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            artifacts = base / "data" / "artifacts"
            deployer = ReleaseDeployer(base)

            # Cria banco SQLite inicial com dado válido
            conn = sqlite3.connect(str(deployer.db_path))
            conn.execute("CREATE TABLE tecnicos (id INTEGER PRIMARY KEY, nome TEXT)")
            conn.execute("INSERT INTO tecnicos (nome) VALUES ('Carlos')")
            conn.commit()
            conn.close()

            # Registra release v1.0.0 ativa
            v1_dir = deployer.releases_dir / "v1.0.0"
            (v1_dir / "app").mkdir(parents=True)
            (v1_dir / "app" / "main.py").write_text("print('v1')\n", encoding="utf-8")
            import sys

            deployer.set_active_release_atomic("v1.0.0", v1_dir, Path(sys.executable))

            # Prepara pacote v1.1.0 válido
            pkg = _make_zip(artifacts / "v1.1.0.zip", {"app/main.py": "print('v1.1')\n"})
            sha = compute_sha256(pkg)
            trigger_file = deployer.data_dir / "triggers" / "upgrade_trigger.json"
            write_signed_trigger_atomic(
                trigger_file=trigger_file,
                version="v1.1.0",
                artifact_path=str(pkg),
                expected_sha256=sha,
                requested_by="admin",
                secret_key=HMAC_SECRET,
            )

            # Migração que altera o banco e depois falha no meio
            def failing_migration(_release_dir: Path) -> None:
                c = sqlite3.connect(str(deployer.db_path))
                c.execute("DELETE FROM tecnicos")
                c.commit()
                c.close()
                raise RuntimeError("Falha simulada na migração de schema")

            supervisor = UpgradeSupervisor(
                base_dir=base,
                hmac_secret=HMAC_SECRET,
                allowed_artifact_roots=[artifacts],
                install_venv_deps=False,
            )
            result = supervisor.process_trigger(
                trigger_file=trigger_file,
                migration_runner=failing_migration,
                manage_worker_process=False,
            )

            self.assertFalse(result.success)
            self.assertTrue(result.rolled_back)
            # Ponteiro voltou para v1.0.0
            self.assertEqual(deployer.get_active_release()["version"], "v1.0.0")
            # Dados do SQLite foram restaurados pelo rollback
            conn = sqlite3.connect(str(deployer.db_path))
            rows = conn.execute("SELECT nome FROM tecnicos").fetchall()
            conn.close()
            self.assertEqual(rows, [("Carlos",)])

    def test_supervisor_handles_worker_restart_42_and_upgrade_43_without_exiting(self):
        """Garante que códigos 42 (Reiniciar) e 43 (Upgrade) reiniciam o Worker sem fechar o Supervisor."""
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            artifacts = base / "data" / "artifacts"
            deployer = ReleaseDeployer(base)

            state_file = base / "worker_runs.txt"
            upgrade_ran_file = base / "upgrade_ran.txt"

            # Cria scripts/upgrade.py simulado
            (base / "scripts").mkdir(parents=True, exist_ok=True)
            (base / "scripts" / "upgrade.py").write_text(
                f"from pathlib import Path\nPath({str(upgrade_ran_file)!r}).write_text('ok', encoding='utf-8')\n",
                encoding="utf-8",
            )

            # Cria bot.py simulado: 1ª execução sai com 42, 2ª sai com 43, 3ª sai com 0
            (base / "bot.py").write_text(
                "import sys\n"
                "from pathlib import Path\n"
                f"p = Path({str(state_file)!r})\n"
                "runs = int(p.read_text()) if p.exists() else 0\n"
                "runs += 1\n"
                "p.write_text(str(runs))\n"
                "if runs == 1:\n"
                "    sys.exit(42)\n"
                "elif runs == 2:\n"
                "    sys.exit(43)\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )

            deployer.set_active_release_atomic("v1.0.0", base, Path(sys.executable))
            supervisor = UpgradeSupervisor(
                base_dir=base,
                hmac_secret=HMAC_SECRET,
                allowed_artifact_roots=[artifacts],
                health_check_timeout=0.3,
                install_venv_deps=False,
            )
            supervisor.run_forever(poll_interval=0.1)

            self.assertEqual(state_file.read_text(encoding="utf-8"), "3")
            self.assertTrue(upgrade_ran_file.is_file())

    def test_bot_polling_resiliente_reconecta_apos_falha_rede_telegram(self):
        """Queda de rede no bot.me() / start_polling() não derruba o painel nem sai com exit 0."""
        import asyncio
        from bot import _executar_polling_resiliente

        chamadas = {"n": 0}
        stop_event = asyncio.Event()

        class FakeDispatcher:
            async def start_polling(self, _bot, allowed_updates=None):
                chamadas["n"] += 1
                if chamadas["n"] == 1:
                    raise RuntimeError("ClientConnectorError: Cannot connect to host api.telegram.org:443")
                stop_event.set()

        rc = asyncio.run(
            _executar_polling_resiliente(
                FakeDispatcher(),
                object(),
                stop_event,
                retry_delays=(0.01,),
            )
        )
        self.assertEqual(rc, 0)
        self.assertEqual(chamadas["n"], 2)

    def test_supervisor_restart_on_zero_exit_em_producao(self):
        """Em produção (restart_on_zero_exit=True), até um exit 0 inesperado religa o Worker; só exit 2 para."""
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            artifacts = base / "data" / "artifacts"
            deployer = ReleaseDeployer(base)
            state_file = base / "runs_zero.txt"

            (base / "bot.py").write_text(
                "import sys\n"
                "from pathlib import Path\n"
                f"p = Path({str(state_file)!r})\n"
                "runs = int(p.read_text()) if p.exists() else 0\n"
                "runs += 1\n"
                "p.write_text(str(runs))\n"
                "sys.exit(0 if runs == 1 else 2)\n",
                encoding="utf-8",
            )
            deployer.set_active_release_atomic("v1.0.0", base, Path(sys.executable))
            supervisor = UpgradeSupervisor(
                base_dir=base,
                hmac_secret=HMAC_SECRET,
                allowed_artifact_roots=[artifacts],
                health_check_timeout=0.2,
                install_venv_deps=False,
                restart_on_zero_exit=True,
            )
            with unittest.mock.patch("updater.supervisor.time.sleep", return_value=None):
                supervisor.run_forever(poll_interval=0.05)

            self.assertEqual(state_file.read_text(encoding="utf-8"), "2")


if __name__ == "__main__":
    unittest.main()
