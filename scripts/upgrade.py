"""Rotina segura de Upgrade de Sistema (exit code 43 no iniciar.bat).

Etapas:
  1. Backup rotativo do banco SQLite (mantém os últimos 10 backups).
  2. Git pull opcional (--git-pull ou arquivo marcador data/.upgrade_git_pull).
  3. Reinstalação inteligente de dependências (somente se requirements.txt mudou).
  4. Pré-voo: validação de sintaxe Python (py_compile) nos módulos do projeto.
  5. Migração de banco de dados (init_db).
  6. Gravação do relatório em data/upgrade_status.json.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import py_compile
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_DIR = ROOT / "data"
BACKUPS_DIR = DATA_DIR / "backups"
REQ_PATH = ROOT / "requirements.txt"
REQ_HASH_FILE = DATA_DIR / ".requirements.sha256"
STATUS_FILE = DATA_DIR / "upgrade_status.json"
GIT_PULL_MARKER = DATA_DIR / ".upgrade_git_pull"
MAX_BACKUPS = 10


def _sha256_file(path: Path) -> str:
    if not path.exists():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def criar_backup_sqlite(db_path: Path) -> str:
    """Cria backup consistente datado do SQLite e rotaciona mantendo os últimos MAX_BACKUPS."""
    if not db_path.exists():
        return ""
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    destino = BACKUPS_DIR / f"{db_path.stem}_{ts}{db_path.suffix}"
    try:
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(destino))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    except Exception:
        shutil.copy2(db_path, destino)

    existentes = sorted(BACKUPS_DIR.glob(f"{db_path.stem}_*{db_path.suffix}"), key=lambda p: p.stat().st_mtime, reverse=True)
    for antigo in existentes[MAX_BACKUPS:]:
        try:
            antigo.unlink()
        except OSError:
            pass
    return str(destino)


def verificar_e_instalar_deps() -> bool:
    """Instala requirements.txt apenas se o hash SHA-256 mudou desde o último upgrade."""
    if not REQ_PATH.exists():
        return False
    atual = _sha256_file(REQ_PATH)
    anterior = REQ_HASH_FILE.read_text(encoding="utf-8").strip() if REQ_HASH_FILE.exists() else ""
    if atual == anterior:
        return False

    print("[UPGRADE] requirements.txt alterado — atualizando dependências...")
    proc = subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "-r", str(REQ_PATH)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pip install falhou: {(proc.stderr or proc.stdout).strip()[:400]}")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REQ_HASH_FILE.write_text(atual, encoding="utf-8")
    return True


def executar_git_pull() -> str:
    """Executa git pull --ff-only quando solicitado explicitamente."""
    print("[UPGRADE] Sincronizando código via git pull --ff-only...")
    proc = subprocess.run(
        ["git", "pull", "--ff-only"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    saida = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode != 0:
        raise RuntimeError(f"git pull falhou: {saida[:400]}")
    return saida[:300]


def validar_sintaxe_projeto() -> int:
    """Compila todos os arquivos .py do projeto para evitar subir código quebrado."""
    alvos: List[Path] = []
    for p in ROOT.glob("*.py"):
        alvos.append(p)
    for pasta in ("services", "database", "handlers", "web", "scripts", "updater"):
        d = ROOT / pasta
        if d.is_dir():
            alvos.extend(d.rglob("*.py"))
    for arq in alvos:
        py_compile.compile(str(arq), doraise=True)
    return len(alvos)


def run_upgrade(usar_git_pull: bool = False) -> Dict[str, Any]:
    from config import settings
    from database.connection import init_db

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if GIT_PULL_MARKER.exists():
        usar_git_pull = True
        try:
            GIT_PULL_MARKER.unlink()
        except OSError:
            pass

    relatorio: Dict[str, Any] = {
        "ok": False,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "backup_path": "",
        "git_pull": "",
        "deps_atualizadas": False,
        "arquivos_validados": 0,
        "migracao_ok": False,
        "erro": "",
    }

    try:
        print("[UPGRADE 1/5] Criando backup do banco SQLite...")
        relatorio["backup_path"] = criar_backup_sqlite(Path(settings.DATABASE_PATH))
        criar_backup_sqlite(Path(getattr(settings, "KB_DATABASE_PATH", DATA_DIR / "knowledge_base.db")))
        criar_backup_sqlite(Path(getattr(settings, "GEO_DATABASE_PATH", DATA_DIR / "geo_cto.db")))

        if usar_git_pull:
            print("[UPGRADE 2/5] Atualizando código via git...")
            relatorio["git_pull"] = executar_git_pull()
        else:
            print("[UPGRADE 2/5] Modo local-first (mantendo alterações locais).")

        print("[UPGRADE 3/5] Verificando dependências (requirements.txt)...")
        relatorio["deps_atualizadas"] = verificar_e_instalar_deps()

        print("[UPGRADE 4/5] Validando sintaxe dos módulos Python...")
        relatorio["arquivos_validados"] = validar_sintaxe_projeto()

        print("[UPGRADE 5/5] Aplicando migrações de banco (init_db)...")
        asyncio.run(init_db())
        relatorio["migracao_ok"] = True
        relatorio["ok"] = True
        print("[UPGRADE] Concluído com sucesso!")
    except Exception as e:
        relatorio["erro"] = str(e)
        print(f"[UPGRADE] ERRO: {e}", file=sys.stderr)

    STATUS_FILE.write_text(json.dumps(relatorio, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return relatorio


if __name__ == "__main__":
    flag_git = "--git-pull" in sys.argv
    res = run_upgrade(usar_git_pull=flag_git)
    sys.exit(0 if res["ok"] else 1)
