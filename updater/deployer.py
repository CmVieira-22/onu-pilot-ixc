"""Gestão de releases imutáveis, ponteiro atômico, backup SQLite consistente e rollback."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from updater.security import parse_semver


class DeployerError(Exception):
    """Erro durante backup, ativação de release, migração ou rollback."""


class ReleaseDeployer:
    def __init__(self, base_dir: Path, db_path: Path | None = None):
        self.base_dir = base_dir.resolve()
        self.data_dir = self.base_dir / "data"
        self.releases_dir = self.base_dir / "releases"
        self.staging_dir = self.base_dir / "staging"
        self.backups_dir = self.base_dir / "backups"
        self.pointer_file = self.data_dir / "active_release.json"
        self.lock_file = self.data_dir / "upgrade.lock"
        if db_path is not None:
            self.db_path = db_path.resolve()
        elif (self.data_dir / "bot_database.db").is_file() and not (self.data_dir / "app.db").is_file():
            self.db_path = self.data_dir / "bot_database.db"
        else:
            self.db_path = self.data_dir / "app.db"

        for folder in (self.data_dir, self.releases_dir, self.staging_dir, self.backups_dir):
            folder.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def acquire_upgrade_lock(self) -> Iterator[None]:
        """Lock exclusivo via criação atômica (O_CREAT | O_EXCL) contra upgrades concorrentes."""
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        try:
            fd = os.open(str(self.lock_file), flags)
        except FileExistsError as exc:
            raise DeployerError("Já existe um upgrade em andamento (upgrade.lock ativo).") from exc

        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"pid": os.getpid(), "started_at": time.time()}))
            yield
        finally:
            try:
                self.lock_file.unlink(missing_ok=True)
            except OSError:
                pass

    def get_active_release(self) -> dict | None:
        if not self.pointer_file.is_file():
            return None
        return json.loads(self.pointer_file.read_text(encoding="utf-8"))

    def set_active_release_atomic(self, version: str, release_path: Path, python_bin: Path) -> None:
        """Atualiza active_release.json atomicamente (sem depender de symlinks no Windows)."""
        parse_semver(version)
        payload = {
            "version": version,
            "release_path": str(release_path.resolve()),
            "python_bin": str(python_bin.resolve()),
            "activated_at": time.time(),
        }
        tmp = self.pointer_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self.pointer_file)

    def promote_staging_to_release(self, staging_path: Path, version: str) -> Path:
        """Move o conteúdo validado de staging para um diretório de release imutável."""
        parse_semver(version)
        target = self.releases_dir / version
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(staging_path, target)
        return target

    def backup_sqlite_consistent(self, label: str) -> Path | None:
        """
        Cria backup consistente do banco SQLite usando a API nativa Connection.backup().
        Deve ser chamado APÓS o Worker estar 100% encerrado.
        """
        if not self.db_path.is_file():
            return None

        ts = int(time.time())
        backup_file = self.backups_dir / f"app_{label}_{ts}.sqlite"
        src_conn = sqlite3.connect(str(self.db_path))
        dst_conn = sqlite3.connect(str(backup_file))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        return backup_file

    def restore_sqlite_backup(self, backup_file: Path | None) -> None:
        """Restaura backup consistente do SQLite durante rollback."""
        if not backup_file or not backup_file.is_file():
            return

        tmp_restore = self.db_path.with_suffix(".restore.tmp")
        src_conn = sqlite3.connect(str(backup_file))
        dst_conn = sqlite3.connect(str(tmp_restore))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        # Remove arquivos WAL/SHM antigos antes da substituição atômica
        for suffix in ("-wal", "-shm"):
            Path(f"{self.db_path}{suffix}").unlink(missing_ok=True)

        os.replace(tmp_restore, self.db_path)
