"""Validação pré-upgrade em ambiente de staging isolado."""

from __future__ import annotations

import ast
import os
import py_compile
import subprocess
import sys
from pathlib import Path
from typing import Sequence


class UpgradeValidationError(Exception):
    """Exceção lançada quando a versão candidata falha na validação de staging."""


def validate_python_syntax_static(staging_dir: Path) -> list[Path]:
    """
    Executa análise puramente estática (ast.parse + py_compile) em todos os .py.
    Nenhum código do pacote candidato é executado nesta fase.
    """
    py_files = sorted(staging_dir.rglob("*.py"))
    if not py_files:
        raise UpgradeValidationError("Nenhum arquivo Python encontrado no pacote de staging.")

    for py_file in py_files:
        try:
            source = py_file.read_text(encoding="utf-8")
            ast.parse(source, filename=str(py_file))
            py_compile.compile(str(py_file), doraise=True)
        except Exception as exc:
            raise UpgradeValidationError(
                f"Erro de sintaxe em '{py_file.relative_to(staging_dir)}': {exc}"
            ) from exc

    return py_files


def create_isolated_venv(
    release_dir: Path,
    requirements_file: Path | None = None,
    install_deps: bool = True,
) -> Path:
    """
    Cria um ambiente virtual exclusivo para a release (releases/vX.Y.Z/.venv),
    sem nunca modificar o .venv da versão atualmente em produção.
    """
    venv_dir = release_dir / ".venv"
    subprocess.run(
        [sys.executable, "-m", "venv", str(venv_dir)],
        check=True,
        capture_output=True,
        text=True,
        shell=False,
    )

    python_bin = _venv_python(venv_dir)
    if install_deps and requirements_file and requirements_file.is_file():
        res = subprocess.run(
            [str(python_bin), "-m", "pip", "install", "--no-input", "-r", str(requirements_file)],
            capture_output=True,
            text=True,
            timeout=300,
            shell=False,
        )
        if res.returncode != 0:
            raise UpgradeValidationError(
                f"Falha ao instalar dependências isoladas: {res.stderr.strip()}"
            )

    return python_bin


def run_clean_smoke_test(
    staging_dir: Path,
    python_executable: Path,
    modules_to_check: Sequence[str],
    timeout_seconds: int = 10,
) -> None:
    """
    Executa smoke test de importação em subprocesso isolado com ambiente limpo
    (sem credenciais do .env de produção) e timeout curto.
    """
    if not modules_to_check:
        return

    # Ambiente mínimo: remove tokens de produção (IXC_TOKEN, TELEGRAM_TOKEN, etc.)
    clean_env = {
        "PYTHONPATH": str(staging_dir),
        "PYTHONDONTWRITEBYTECODE": "1",
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PATH": os.environ.get("PATH", ""),
    }

    import_script = (
        f"import sys; sys.path.insert(0, {str(staging_dir)!r}); "
        + "; ".join(f"import {mod}" for mod in modules_to_check)
    )
    try:
        res = subprocess.run(
            [str(python_executable), "-I", "-c", import_script],
            cwd=str(staging_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise UpgradeValidationError(
            f"Smoke test excedeu timeout de {timeout_seconds}s (possível loop/bloqueio no import)."
        ) from exc

    if res.returncode != 0:
        raise UpgradeValidationError(
            f"Smoke test de importação falhou: {res.stderr.strip() or res.stdout.strip()}"
        )


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"
