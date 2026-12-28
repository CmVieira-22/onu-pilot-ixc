"""Camada Criptográfica Portável do Geo-CTO (Em Repouso + Em Trânsito).

Implementa:
- Hierarquia de chaves isoladas via HKDF-SHA256 (RFC 5869) a partir de `GEO_MASTER_KEY`
  (ou derivação segura de contingência a partir de `HMAC_SECRET`).
- Criptografia autenticada AEAD `AES-256-GCM` (NIST SP 800-38D):
  usa aceleração nativa OpenSSL via `cryptography` quando instalada e inclui implementação
  pura Python 3.11 bit-a-bit compatível com NIST SP 800-38D e Web Crypto API (`crypto.subtle`)
  para 100% de portabilidade offline.
- Envelope criptográfico em trânsito com proteção Anti-Replay (timestamp + cache de nonces + AAD).
- Índices cegos HMAC-SHA256 para busca/upsert sem expor `codigo_erp` em texto claro no SQLite.
- Assinatura compacta de `callback_data` (< 64 bytes) vinculada ao `telegram_user_id` do técnico.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from typing import Any, Dict, Optional, Tuple

from config import settings

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _NativeAESGCM  # type: ignore
except Exception:  # pragma: no cover - fallback puro stdlib sempre testado
    _NativeAESGCM = None


class GeoCryptoError(ValueError):
    """Erro de integridade, autenticidade ou decifragem no subsistema Geo-CTO."""


class GeoCryptoReplayError(GeoCryptoError):
    """Tentativa de replay ou pacote expirado detectada no trânsito Geo-CTO."""


# =====================================================================
# 1. AES-256-GCM Puro Python (NIST SP 800-38D) — Fallback 100% Portável
# =====================================================================
_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)
_XTIME = tuple(((i << 1) ^ 0x1B) & 0xFF if (i & 0x80) else (i << 1) for i in range(256))


def _aes256_expand_key(key: bytes) -> list[list[int]]:
    if len(key) != 32:
        raise GeoCryptoError("Chave AES-256 deve possuir exatamente 32 bytes.")
    w: list[list[int]] = [list(key[i : i + 4]) for i in range(0, 32, 4)]
    for i in range(8, 60):
        temp = list(w[i - 1])
        if i % 8 == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[i // 8], _SBOX[temp[2]], _SBOX[temp[3]], _SBOX[temp[0]]]
        elif i % 8 == 4:
            temp = [_SBOX[b] for b in temp]
        w.append([w[i - 8][j] ^ temp[j] for j in range(4)])
    round_keys: list[list[int]] = []
    for r in range(15):
        rk: list[int] = []
        for c in range(4):
            rk.extend(w[r * 4 + c])
        round_keys.append(rk)
    return round_keys


def _aes256_encrypt_block(block: bytes, round_keys: list[list[int]]) -> bytes:
    s = [block[i] ^ round_keys[0][i] for i in range(16)]
    for r in range(1, 14):
        rk = round_keys[r]
        # SubBytes + ShiftRows combinados (state column-major: idx = col*4 + row)
        t0 = _SBOX[s[0]];  t1 = _SBOX[s[5]];  t2 = _SBOX[s[10]]; t3 = _SBOX[s[15]]
        t4 = _SBOX[s[4]];  t5 = _SBOX[s[9]];  t6 = _SBOX[s[14]]; t7 = _SBOX[s[3]]
        t8 = _SBOX[s[8]];  t9 = _SBOX[s[13]]; t10 = _SBOX[s[2]]; t11 = _SBOX[s[7]]
        t12 = _SBOX[s[12]]; t13 = _SBOX[s[1]]; t14 = _SBOX[s[6]]; t15 = _SBOX[s[11]]

        # MixColumns + AddRoundKey
        u = t0 ^ t1 ^ t2 ^ t3
        s[0] = t0 ^ u ^ _XTIME[t0 ^ t1] ^ rk[0]
        s[1] = t1 ^ u ^ _XTIME[t1 ^ t2] ^ rk[1]
        s[2] = t2 ^ u ^ _XTIME[t2 ^ t3] ^ rk[2]
        s[3] = t3 ^ u ^ _XTIME[t3 ^ t0] ^ rk[3]

        u = t4 ^ t5 ^ t6 ^ t7
        s[4] = t4 ^ u ^ _XTIME[t4 ^ t5] ^ rk[4]
        s[5] = t5 ^ u ^ _XTIME[t5 ^ t6] ^ rk[5]
        s[6] = t6 ^ u ^ _XTIME[t6 ^ t7] ^ rk[6]
        s[7] = t7 ^ u ^ _XTIME[t7 ^ t4] ^ rk[7]

        u = t8 ^ t9 ^ t10 ^ t11
        s[8] = t8 ^ u ^ _XTIME[t8 ^ t9] ^ rk[8]
        s[9] = t9 ^ u ^ _XTIME[t9 ^ t10] ^ rk[9]
        s[10] = t10 ^ u ^ _XTIME[t10 ^ t11] ^ rk[10]
        s[11] = t11 ^ u ^ _XTIME[t11 ^ t8] ^ rk[11]

        u = t12 ^ t13 ^ t14 ^ t15
        s[12] = t12 ^ u ^ _XTIME[t12 ^ t13] ^ rk[12]
        s[13] = t13 ^ u ^ _XTIME[t13 ^ t14] ^ rk[13]
        s[14] = t14 ^ u ^ _XTIME[t14 ^ t15] ^ rk[14]
        s[15] = t15 ^ u ^ _XTIME[t15 ^ t12] ^ rk[15]

    rk14 = round_keys[14]
    return bytes([
        _SBOX[s[0]] ^ rk14[0],   _SBOX[s[5]] ^ rk14[1],   _SBOX[s[10]] ^ rk14[2],  _SBOX[s[15]] ^ rk14[3],
        _SBOX[s[4]] ^ rk14[4],   _SBOX[s[9]] ^ rk14[5],   _SBOX[s[14]] ^ rk14[6],  _SBOX[s[3]] ^ rk14[7],
        _SBOX[s[8]] ^ rk14[8],   _SBOX[s[13]] ^ rk14[9],  _SBOX[s[2]] ^ rk14[10],  _SBOX[s[7]] ^ rk14[11],
        _SBOX[s[12]] ^ rk14[12], _SBOX[s[1]] ^ rk14[13],  _SBOX[s[6]] ^ rk14[14],  _SBOX[s[11]] ^ rk14[15],
    ])


def _gf128_mul(x: int, y: int) -> int:
    """Multiplicação em GF(2^128) conforme NIST SP 800-38D (polinômio R = 0xE1 << 120)."""
    z = 0
    v = y
    for i in range(127, -1, -1):
        if (x >> i) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ (0xE1 << 120)
        else:
            v >>= 1
    return z


def _ghash(h_int: int, aad: bytes, ciphertext: bytes) -> int:
    y = 0
    for data in (aad, ciphertext):
        n = len(data)
        for off in range(0, n, 16):
            blk = data[off : off + 16]
            if len(blk) < 16:
                blk = blk + b"\x00" * (16 - len(blk))
            y = _gf128_mul(y ^ int.from_bytes(blk, "big"), h_int)
    len_blk = struct.pack(">QQ", len(aad) * 8, len(ciphertext) * 8)
    y = _gf128_mul(y ^ int.from_bytes(len_blk, "big"), h_int)
    return y


def _aes256_gcm_ctr(round_keys: list[list[int]], nonce12: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 2
    for off in range(0, len(data), 16):
        cb = nonce12 + struct.pack(">I", counter)
        counter = (counter + 1) & 0xFFFFFFFF
        ks = _aes256_encrypt_block(cb, round_keys)
        chunk = data[off : off + 16]
        for j, b in enumerate(chunk):
            out[off + j] = b ^ ks[j]
    return bytes(out)


def aes256_gcm_encrypt_pure(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    if len(nonce) != 12:
        raise GeoCryptoError("Nonce AES-256-GCM deve possuir 12 bytes (96 bits).")
    rks = _aes256_expand_key(key)
    h_int = int.from_bytes(_aes256_encrypt_block(b"\x00" * 16, rks), "big")
    j0_enc = int.from_bytes(_aes256_encrypt_block(nonce + b"\x00\x00\x00\x01", rks), "big")
    ct = _aes256_gcm_ctr(rks, nonce, plaintext)
    tag_int = j0_enc ^ _ghash(h_int, aad, ct)
    return ct + tag_int.to_bytes(16, "big")


def aes256_gcm_decrypt_pure(key: bytes, nonce: bytes, ct_and_tag: bytes, aad: bytes = b"") -> bytes:
    if len(nonce) != 12 or len(ct_and_tag) < 16:
        raise GeoCryptoError("Payload cifrado AES-256-GCM inválido ou truncado.")
    ct, tag = ct_and_tag[:-16], ct_and_tag[-16:]
    rks = _aes256_expand_key(key)
    h_int = int.from_bytes(_aes256_encrypt_block(b"\x00" * 16, rks), "big")
    j0_enc = int.from_bytes(_aes256_encrypt_block(nonce + b"\x00\x00\x00\x01", rks), "big")
    expected_tag = (j0_enc ^ _ghash(h_int, aad, ct)).to_bytes(16, "big")
    if not hmac.compare_digest(tag, expected_tag):
        raise GeoCryptoError("Falha de autenticidade AES-256-GCM (chave incorreta ou dados adulterados).")
    return _aes256_gcm_ctr(rks, nonce, ct)


def aead_encrypt(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    """Cifra com AES-256-GCM (usa C/OpenSSL se `cryptography` disponível, ou motor puro NIST)."""
    if _NativeAESGCM is not None:
        return _NativeAESGCM(key).encrypt(nonce, plaintext, aad or None)
    return aes256_gcm_encrypt_pure(key, nonce, plaintext, aad)


def aead_decrypt(key: bytes, nonce: bytes, ct_and_tag: bytes, aad: bytes = b"") -> bytes:
    """Decifra e autentica AES-256-GCM em tempo constante."""
    if _NativeAESGCM is not None:
        try:
            return _NativeAESGCM(key).decrypt(nonce, ct_and_tag, aad or None)
        except Exception as exc:
            raise GeoCryptoError("Falha de autenticidade AES-256-GCM (dados adulterados ou chave inválida).") from exc
    return aes256_gcm_decrypt_pure(key, nonce, ct_and_tag, aad)


# =====================================================================
# 2. Derivação de Chaves Isoladas (HKDF-SHA256 — RFC 5869)
# =====================================================================
def hkdf_sha256(ikm: bytes, *, salt: bytes, info: bytes, length: int = 32) -> bytes:
    if not salt:
        salt = b"\x00" * 32
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm = bytearray()
    t = b""
    counter = 1
    while len(okm) < length:
        t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
        okm.extend(t)
        counter += 1
    return bytes(okm[:length])


def _get_master_ikm() -> bytes:
    raw = (getattr(settings, "GEO_MASTER_KEY", "") or "").strip()
    if raw:
        return raw.encode("utf-8")
    fallback = (getattr(settings, "HMAC_SECRET", "") or "").strip()
    if not fallback:
        raise RuntimeError("GEO_MASTER_KEY ou HMAC_SECRET precisa estar definido para cifrar o Geo-CTO.")
    return f"geo-fallback|{fallback}".encode("utf-8")


def derive_subkey(purpose: str) -> bytes:
    return hkdf_sha256(
        _get_master_ikm(),
        salt=b"onu-pilot-geo-cto-hkdf-salt-v1",
        info=f"onu-pilot-geo-cto:{purpose}".encode("utf-8"),
        length=32,
    )


def _b64u_enc(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_dec(text: str) -> bytes:
    s = (text or "").strip()
    pad = "=" * ((4 - len(s) % 4) % 4)
    try:
        return base64.urlsafe_b64decode((s + pad).encode("ascii"))
    except Exception as exc:
        raise GeoCryptoError("Codificação Base64URL inválida no envelope criptográfico.") from exc


# =====================================================================
# 3. Criptografia em Repouso (At-Rest para `data/geo_cto.db`)
# =====================================================================
def blind_index_codigo_erp(codigo_erp: str) -> str:
    """Gera índice cego HMAC-SHA256 determinístico para `codigo_erp` (sem expor o nome no banco)."""
    norm = " ".join(str(codigo_erp or "").strip().upper().split())
    key = derive_subkey("blind-index-erp-v1")
    return hmac.new(key, norm.encode("utf-8"), hashlib.sha256).hexdigest()


def encrypt_at_rest(data: Dict[str, Any], *, table_ctx: str) -> str:
    """Cifra um dicionário JSON para armazenamento em repouso (`v1.<nonce>.<ct_tag>`)."""
    key = derive_subkey("at-rest-db-v1")
    nonce = os.urandom(12)
    aad = f"at-rest|v1|{table_ctx}".encode("utf-8")
    plaintext = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ct = aead_encrypt(key, nonce, plaintext, aad)
    return f"v1.{_b64u_enc(nonce)}.{_b64u_enc(ct)}"


def decrypt_at_rest(token: str, *, table_ctx: str) -> Dict[str, Any]:
    """Decifra e valida integridade de um registro em repouso do `geo_cto.db`."""
    if not token or not isinstance(token, str):
        raise GeoCryptoError("Registro cifrado ausente ou inválido.")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        raise GeoCryptoError("Versão de cifragem em repouso incompatível.")
    nonce = _b64u_dec(parts[1])
    ct = _b64u_dec(parts[2])
    key = derive_subkey("at-rest-db-v1")
    aad = f"at-rest|v1|{table_ctx}".encode("utf-8")
    raw = aead_decrypt(key, nonce, ct, aad)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise GeoCryptoError("Conteúdo JSON decifrado corrompido.") from exc
    if not isinstance(parsed, dict):
        raise GeoCryptoError("Estrutura decifrada inválida.")
    return parsed


# =====================================================================
# 4. Criptografia em Trânsito (Envelope AEAD + Anti-Replay + WebCrypto)
# =====================================================================
_SEEN_NONCES: Dict[str, float] = {}
_EPHEMERAL_TICKETS: Dict[str, Dict[str, Any]] = {}
TRANSIT_MAX_SKEW_SECONDS = 120
EPHEMERAL_TICKET_TTL = 300


def _prune_transit_caches(now: float) -> None:
    cutoff_nonce = now - (TRANSIT_MAX_SKEW_SECONDS * 2)
    for k in [k for k, ts in _SEEN_NONCES.items() if ts < cutoff_nonce]:
        _SEEN_NONCES.pop(k, None)
    for tid in [tid for tid, info in _EPHEMERAL_TICKETS.items() if info["exp"] < now]:
        _EPHEMERAL_TICKETS.pop(tid, None)


def issue_ephemeral_transit_ticket(operador: str) -> Dict[str, Any]:
    """Emite chave efêmera de uso único (Forward Secrecy) para cifrar upload no navegador (`crypto.subtle`)."""
    now = time.time()
    _prune_transit_caches(now)
    ticket_id = secrets.token_urlsafe(12)
    ephemeral_key = os.urandom(32)
    _EPHEMERAL_TICKETS[ticket_id] = {
        "key": ephemeral_key,
        "operador": str(operador or ""),
        "exp": now + EPHEMERAL_TICKET_TTL,
    }
    return {
        "ticket_id": ticket_id,
        "key_b64": base64.b64encode(ephemeral_key).decode("ascii"),
        "alg": "AES-256-GCM",
        "expires_in": EPHEMERAL_TICKET_TTL,
    }


def consume_ephemeral_transit_key(ticket_id: str, operador: Optional[str] = None) -> bytes:
    now = time.time()
    _prune_transit_caches(now)
    info = _EPHEMERAL_TICKETS.pop(str(ticket_id or ""), None)
    if not info or info["exp"] < now:
        raise GeoCryptoReplayError("Chave efêmera de trânsito expirada ou já utilizada.")
    if operador and info["operador"] and info["operador"] != str(operador):
        raise GeoCryptoError("Chave efêmera pertence a outro operador.")
    return info["key"]


def encrypt_transit_envelope(
    plaintext: bytes,
    *,
    context: str = "geo-bridge",
    custom_key: Optional[bytes] = None,
    ticket_id: Optional[str] = None,
    now_ts: Optional[int] = None,
) -> Dict[str, Any]:
    """Empacota bytes arbitrários (JSON ou arquivo KML/KMZ) em envelope AEAD AES-256-GCM anti-replay."""
    ts = int(now_ts if now_ts is not None else time.time())
    key = custom_key if custom_key is not None else derive_subkey("in-transit-envelope-v1")
    nonce = os.urandom(12)
    aad_str = f"v1|AES-256-GCM|{ts}|{context}|{ticket_id or 'bridge'}"
    ct = aead_encrypt(key, nonce, plaintext, aad_str.encode("utf-8"))
    env: Dict[str, Any] = {
        "v": 1,
        "alg": "AES-256-GCM",
        "ts": ts,
        "context": context,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ct).decode("ascii"),
    }
    if ticket_id:
        env["ticket_id"] = ticket_id
    return env


def decrypt_transit_envelope(
    envelope: Dict[str, Any],
    *,
    expected_context: Optional[str] = None,
    operador: Optional[str] = None,
    max_skew_seconds: int = TRANSIT_MAX_SKEW_SECONDS,
    now_ts: Optional[float] = None,
) -> bytes:
    """Valida janela temporal, bloqueia replay de nonce e decifra envelope AEAD em trânsito."""
    if not isinstance(envelope, dict) or envelope.get("v") != 1:
        raise GeoCryptoError("Formato de envelope criptográfico inválido.")
    alg = str(envelope.get("alg") or "")
    if alg != "AES-256-GCM":
        raise GeoCryptoError(f"Algoritmo de trânsito não suportado: {alg!r}.")

    now = float(now_ts if now_ts is not None else time.time())
    _prune_transit_caches(now)

    try:
        ts = int(envelope["ts"])
    except (KeyError, TypeError, ValueError) as exc:
        raise GeoCryptoError("Timestamp ausente ou inválido no envelope.") from exc

    if abs(now - ts) > max_skew_seconds:
        raise GeoCryptoReplayError("Envelope criptográfico fora da janela temporal permitida (anti-replay).")

    ctx = str(envelope.get("context") or "")
    if expected_context and ctx != expected_context:
        raise GeoCryptoError("Contexto do envelope criptográfico divergente.")

    try:
        nonce = base64.b64decode(str(envelope.get("nonce") or ""), validate=True)
        ct = base64.b64decode(str(envelope.get("ciphertext") or ""), validate=True)
    except Exception as exc:
        raise GeoCryptoError("Base64 inválido em nonce/ciphertext do envelope.") from exc

    if len(nonce) != 12:
        raise GeoCryptoError("Nonce do envelope deve ter 12 bytes.")

    nonce_cache_key = f"{ctx}:{base64.b64encode(nonce).decode('ascii')}"
    if nonce_cache_key in _SEEN_NONCES:
        raise GeoCryptoReplayError("Replay detectado: nonce já utilizado anteriormente.")

    ticket_id = str(envelope.get("ticket_id") or "").strip()
    if ticket_id:
        key = consume_ephemeral_transit_key(ticket_id, operador=operador)
        aad_str = f"v1|AES-256-GCM|{ts}|{ctx}|{ticket_id}"
    else:
        key = derive_subkey("in-transit-envelope-v1")
        aad_str = f"v1|AES-256-GCM|{ts}|{ctx}|bridge"

    plaintext = aead_decrypt(key, nonce, ct, aad_str.encode("utf-8"))
    _SEEN_NONCES[nonce_cache_key] = now
    return plaintext


# =====================================================================
# 5. Tokens Compactos Assinados para Botões Inline do Telegram (< 64B)
# =====================================================================
def sign_telegram_callback(sessao_id: str, slot_idx: int, telegram_user_id: int) -> str:
    """Gera `callback_data` opaco (< 45 bytes) amarrado ao `telegram_user_id` do técnico."""
    key = derive_subkey("telegram-inline-cb-v1")
    msg = f"{sessao_id}:{int(slot_idx)}:{int(telegram_user_id)}".encode("utf-8")
    sig = hmac.new(key, msg, hashlib.sha256).hexdigest()[:16]
    return f"gcto:{sessao_id}:{int(slot_idx)}:{sig}"


def verify_telegram_callback(callback_data: str, clicking_user_id: int) -> Tuple[str, int]:
    """Valida autenticidade HMAC e garante que quem clicou é o técnico dono da sessão."""
    raw = str(callback_data or "").strip()
    parts = raw.split(":")
    if len(parts) != 4 or parts[0] != "gcto":
        raise GeoCryptoError("Formato de callback Geo-CTO inválido.")
    sessao_id, idx_str, sig_in = parts[1], parts[2], parts[3]
    try:
        slot_idx = int(idx_str)
    except ValueError as exc:
        raise GeoCryptoError("Índice de opção inválido.") from exc

    key = derive_subkey("telegram-inline-cb-v1")
    msg = f"{sessao_id}:{slot_idx}:{int(clicking_user_id)}".encode("utf-8")
    expected = hmac.new(key, msg, hashlib.sha256).hexdigest()[:16]
    if not hmac.compare_digest(sig_in, expected):
        raise GeoCryptoError("Assinatura inválida ou tentativa de clique por outro usuário.")
    return sessao_id, slot_idx


def obter_status_criptografia() -> Dict[str, Any]:
    """Retorna metadados seguros sobre o estado criptográfico (sem vazar segredos)."""
    chave_dedicada = bool((getattr(settings, "GEO_MASTER_KEY", "") or "").strip())
    return {
        "algoritmo_repouso": "AES-256-GCM (HKDF-SHA256)",
        "algoritmo_transito": "AES-256-GCM + Anti-Replay (Nonces + Janela 120s)",
        "engine_aceleracao": "OpenSSL Nativo (cryptography)" if _NativeAESGCM is not None else "NIST Puro Python 3.11",
        "chave_dedicada_configurada": chave_dedicada,
        "coordenadas_texto_claro_disco": False,
    }
