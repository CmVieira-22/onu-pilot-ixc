"""Camada de segurança para recebimento de triggers e extração de pacotes de upgrade."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Set

SEMVER_REGEX = re.compile(r"^v(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$")
MAX_ARCHIVE_FILES = 2000
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB
TRIGGER_TTL_SECONDS = 300  # 5 minutos


class UpgradeSecurityError(Exception):
    """Exceção lançada quando qualquer validação de segurança de upgrade falha."""


@dataclass(frozen=True)
class UpgradeTrigger:
    version: str
    artifact_path: str
    expected_sha256: str
    timestamp: float
    nonce: str
    requested_by: str
    force_downgrade: bool = False
    signature: str = ""


def parse_semver(version: str) -> tuple[int, int, int]:
    """Valida versão contra regex estrita (bloqueia command/option injection)."""
    if not isinstance(version, str):
        raise UpgradeSecurityError("Versão deve ser uma string.")
    match = SEMVER_REGEX.fullmatch(version.strip())
    if not match:
        raise UpgradeSecurityError(
            f"Formato de versão inválido: '{version}'. Esperado: vMAJOR.MINOR.PATCH"
        )
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
    )


def ensure_no_downgrade(
    current_version: str | None,
    target_version: str,
    force_downgrade: bool = False,
) -> None:
    """Impede downgrade acidental salvo quando explicitamente autorizado."""
    target_tuple = parse_semver(target_version)
    if not current_version:
        return
    current_tuple = parse_semver(current_version)
    if target_tuple < current_tuple and not force_downgrade:
        raise UpgradeSecurityError(
            f"Downgrade bloqueado ({current_version} -> {target_version}). "
            "Use force_downgrade=True para autorizar explicitamente."
        )


def _canonical_payload(data: dict) -> bytes:
    """Serializa payload sem a assinatura de forma determinística para HMAC."""
    filtered = {k: v for k, v in data.items() if k != "signature"}
    return json.dumps(filtered, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_trigger_payload(payload: dict, secret_key: str) -> str:
    """Gera assinatura HMAC-SHA256 para um trigger de upgrade."""
    if not secret_key or len(secret_key) < 16:
        raise UpgradeSecurityError("Chave HMAC ausente ou fraca (mínimo 16 caracteres).")
    return hmac.new(
        secret_key.encode("utf-8"),
        _canonical_payload(payload),
        hashlib.sha256,
    ).hexdigest()


def write_signed_trigger_atomic(
    trigger_file: Path,
    version: str,
    artifact_path: str,
    expected_sha256: str,
    requested_by: str,
    secret_key: str,
    force_downgrade: bool = False,
    nonce: str | None = None,
) -> Path:
    """Grava o arquivo de gatilho assinado de forma atômica (.tmp -> os.replace)."""
    parse_semver(version)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise UpgradeSecurityError("SHA-256 esperado inválido.")

    payload = {
        "version": version,
        "artifact_path": artifact_path,
        "expected_sha256": expected_sha256.lower(),
        "timestamp": time.time(),
        "nonce": nonce or os.urandom(16).hex(),
        "requested_by": requested_by,
        "force_downgrade": bool(force_downgrade),
    }
    payload["signature"] = sign_trigger_payload(payload, secret_key)

    trigger_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = trigger_file.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp_path, trigger_file)
    return trigger_file


def validate_trigger_file(
    trigger_file: Path,
    secret_key: str,
    used_nonces: Set[str],
    allowed_artifact_roots: Iterable[Path],
    ttl_seconds: int = TRIGGER_TTL_SECONDS,
) -> UpgradeTrigger:
    """Valida HMAC, expiração (TTL), nonce único, versão e origem permitida do artefato."""
    try:
        raw = json.loads(trigger_file.read_text(encoding="utf-8"))
    except Exception as exc:
        raise UpgradeSecurityError(f"Trigger JSON inválido ou corrompido: {exc}") from exc

    required = {
        "version",
        "artifact_path",
        "expected_sha256",
        "timestamp",
        "nonce",
        "requested_by",
        "signature",
    }
    missing = required - set(raw.keys())
    if missing:
        raise UpgradeSecurityError(f"Campos obrigatórios ausentes no trigger: {sorted(missing)}")

    expected_sig = sign_trigger_payload(raw, secret_key)
    if not hmac.compare_digest(str(raw["signature"]), expected_sig):
        raise UpgradeSecurityError("Assinatura HMAC do trigger inválida.")

    now = time.time()
    ts = float(raw["timestamp"])
    if abs(now - ts) > ttl_seconds:
        raise UpgradeSecurityError("Trigger expirado ou com timestamp fora da janela permitida.")

    nonce = str(raw["nonce"])
    if not nonce or nonce in used_nonces:
        raise UpgradeSecurityError("Replay detectado: nonce já utilizado ou vazio.")

    parse_semver(str(raw["version"]))

    expected_sha = str(raw["expected_sha256"]).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        raise UpgradeSecurityError("Hash SHA-256 malformado no trigger.")

    artifact = Path(str(raw["artifact_path"])).resolve()
    allowed = [root.resolve() for root in allowed_artifact_roots]
    if not any(_is_within(artifact, root) for root in allowed):
        raise UpgradeSecurityError(
            f"Origem do artefato não autorizada (fora da allowlist): {artifact}"
        )

    if not artifact.is_file():
        raise UpgradeSecurityError(f"Artefato de upgrade não encontrado: {artifact}")

    used_nonces.add(nonce)
    return UpgradeTrigger(
        version=str(raw["version"]),
        artifact_path=str(artifact),
        expected_sha256=expected_sha,
        timestamp=ts,
        nonce=nonce,
        requested_by=str(raw["requested_by"]),
        force_downgrade=bool(raw.get("force_downgrade", False)),
        signature=str(raw["signature"]),
    )


def compute_sha256(file_path: Path) -> str:
    """Calcula SHA-256 em streaming para arquivos grandes."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_artifact_sha256(file_path: Path, expected_sha256: str) -> None:
    """Verifica integridade do artefato contra o SHA-256 esperado."""
    actual = compute_sha256(file_path)
    if not hmac.compare_digest(actual, expected_sha256.lower()):
        raise UpgradeSecurityError(
            f"SHA-256 divergente! Esperado={expected_sha256.lower()} Atual={actual}"
        )


def safe_extract_zip(
    archive_path: Path,
    dest_dir: Path,
    max_files: int = MAX_ARCHIVE_FILES,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> Path:
    """Extrai pacote ZIP com proteção contra Zip Slip (path traversal), symlinks e Zip Bomb."""
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(archive_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise UpgradeSecurityError(
                f"Pacote excede o limite de arquivos ({len(infos)} > {max_files})."
            )

        total_size = 0
        for info in infos:
            # Bloqueia symlinks (Unix mode 0o120000)
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise UpgradeSecurityError(
                    f"Symlink proibido detectado no pacote: {info.filename}"
                )

            # Bloqueia caminhos absolutos ou traversal (Zip Slip)
            raw_name = info.filename.replace("\\", "/")
            if raw_name.startswith("/") or ".." in Path(raw_name).parts:
                raise UpgradeSecurityError(
                    f"Zip Slip detectado no pacote: {info.filename}"
                )

            target_path = (dest_resolved / raw_name).resolve()
            if not _is_within(target_path, dest_resolved):
                raise UpgradeSecurityError(
                    f"Caminho fora do diretório de staging: {info.filename}"
                )

            total_size += info.file_size
            if total_size > max_uncompressed_bytes:
                raise UpgradeSecurityError(
                    f"Zip Bomb detectado: tamanho descomprimido excede {max_uncompressed_bytes} bytes."
                )

        # Extração efetiva controlando bytes lidos (defesa contra header file_size falsificado)
        bytes_written = 0
        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            target_path = (dest_resolved / raw_name).resolve()
            if info.is_dir():
                target_path.mkdir(parents=True, exist_ok=True)
                continue

            target_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target_path.open("wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    bytes_written += len(chunk)
                    if bytes_written > max_uncompressed_bytes:
                        raise UpgradeSecurityError(
                            "Zip Bomb detectado durante a extração (tamanho real excedido)."
                        )
                    dst.write(chunk)

    return dest_resolved


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False
