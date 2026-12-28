"""RBAC / PoLP do painel: papéis (operador < supervisor < admin), mapa rota→permissão
(deny-by-default para escrita) e usuários do painel com senha em hash (scrypt)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import math
import re
import secrets
import time
from typing import Dict, List, Optional, Tuple

from database.connection import get_db

PAPEIS = ("operador", "supervisor", "admin")
_NIVEL = {p: i for i, p in enumerate(PAPEIS)}

# permissão -> papel mínimo
PERMISSOES: Dict[str, str] = {
    "fila.ver": "operador",
    "fila.decidir": "operador",
    "fila.destrutivo": "supervisor",
    "equipe.ver": "supervisor",
    "equipe.gerir": "supervisor",
    "auditoria.ver": "supervisor",
    "auditoria.exportar": "supervisor",
    "modelos.editar": "admin",
    "kb.importar": "admin",
    "kpis.ver": "admin",
    "qualidade.inconformidades": "admin",
    "geo.gerir": "admin",
    "sistema.modo_real": "admin",
    "sistema.politicas": "admin",
    "sistema.servidor": "admin",
    "usuarios.gerir": "admin",
}

# (método, regex do path completo) -> permissão. Primeira que casar vence.
_REGRAS: List[Tuple[str, "re.Pattern[str]", str]] = [
    (m, re.compile(p), perm)
    for m, p, perm in [
        ("*", r"^/api/admin/usuarios(/.*)?$", "usuarios.gerir"),
        ("*", r"^/api/admin/telegram(/.*)?$", "usuarios.gerir"),
        ("*", r"^/api/admin/kpis(/.*)?$", "kpis.ver"),
        ("*", r"^/api/inconformidades(/.*)?$", "qualidade.inconformidades"),
        ("*", r"^/api/admin/geo(/.*)?$", "geo.gerir"),
        ("POST", r"^/api/v1/kml/sync$", "geo.gerir"),
        ("POST", r"^/api/sistema/(reiniciar|upgrade|git-enviar|git-receber|lan)$", "sistema.servidor"),
        ("GET", r"^/api/sistema/(politicas|git-status|lan)$", "sistema.servidor"),
        ("POST", r"^/api/sistema/modo$", "sistema.modo_real"),
        ("POST", r"^/api/sistema/politicas$", "sistema.politicas"),
        ("GET", r"^/api/templates$", "modelos.editar"),
        ("POST", r"^/api/templates/.+$", "modelos.editar"),
        ("POST", r"^/api/aprendizado/importar$", "kb.importar"),
        ("POST", r"^/api/aprendizado/.+$", "modelos.editar"),
        ("GET", r"^/api/aprendizado(/.*)?$", "modelos.editar"),
        ("GET", r"^/api/colaboradores$", "equipe.ver"),
        ("GET", r"^/api/telegram/.*$", "equipe.ver"),
        ("POST", r"^/api/colaboradores/.*$", "equipe.gerir"),
        ("GET", r"^/api/auditoria/csv$", "auditoria.exportar"),
        ("GET", r"^/api/auditoria(/.*)?$", "auditoria.ver"),
        ("GET", r"^/api/solicitacoes$", "auditoria.ver"),
        ("GET", r"^/api/adm(/.*)?$", "fila.destrutivo"),
        ("POST", r"^/api/solicitacoes/[^/]+/(rejeitar|manual)$", "fila.destrutivo"),
        ("POST", r"^/api/adm/autorizar$", "fila.destrutivo"),
        ("POST", r"^/api/solicitacoes/.+$", "fila.decidir"),
    ]
]
_PUBLICAS_PERM = {"/api/auth/me", "/api/auth/logout", "/api/auth/login"}


def papel_tem(papel: Optional[str], perm: str) -> bool:
    minimo = PERMISSOES.get(perm)
    if papel not in _NIVEL or minimo is None:
        return False
    return _NIVEL[papel] >= _NIVEL[minimo]


def permissoes_do_papel(papel: Optional[str]) -> List[str]:
    return sorted(p for p in PERMISSOES if papel_tem(papel, p))


def permissao_exigida(metodo: str, path: str) -> Optional[str]:
    """Permissão exigida pela rota. Escrita não mapeada em /api/ => admin (deny-by-default)."""
    metodo = metodo.upper()
    if path in _PUBLICAS_PERM:
        return None
    for m, rx, perm in _REGRAS:
        if (m == "*" or m == metodo) and rx.match(path):
            return perm
    if path.startswith("/api/") and metodo in ("POST", "PUT", "PATCH", "DELETE"):
        return "usuarios.gerir"
    return None


# ----------------------------- rate limit por usuário -----------------------------
# bucket -> (max_requisicoes, janela_segundos)
RATE_LIMITS: Dict[str, Tuple[int, int]] = {
    "aprovar": (15, 60),
    "upgrade": (3, 300),
    "git": (5, 300),
}

_RATE_BUCKETS: List[Tuple[str, "re.Pattern[str]", str]] = [
    ("POST", re.compile(r"^/api/solicitacoes/[^/]+/(aprovar|retomar)$"), "aprovar"),
    ("POST", re.compile(r"^/api/adm/autorizar$"), "aprovar"),
    ("POST", re.compile(r"^/api/sistema/(upgrade|reiniciar)$"), "upgrade"),
    ("POST", re.compile(r"^/api/sistema/git-(enviar|receber)$"), "git"),
]
_RATE_HIST: Dict[Tuple[str, str], List[float]] = {}


def bucket_rate_limit(metodo: str, path: str) -> Optional[str]:
    m = metodo.upper()
    for rm, rx, bucket in _RATE_BUCKETS:
        if rm == m and rx.match(path):
            return bucket
    return None


def checar_rate_limit(usuario: str, bucket: str, now: Optional[float] = None) -> Tuple[bool, int]:
    """Janela deslizante por (usuario, bucket). Retorna (permitido, retry_after_segundos)."""
    cfg = RATE_LIMITS.get(bucket)
    if not cfg:
        return True, 0
    limite, janela = cfg
    ts = time.monotonic() if now is None else float(now)
    chave = (normalizar_usuario(usuario) or "anon", bucket)
    hist = [t for t in _RATE_HIST.get(chave, []) if (ts - t) < janela]
    if len(hist) >= limite:
        _RATE_HIST[chave] = hist
        retry = max(1, int(math.ceil(janela - (ts - hist[0]))))
        return False, retry
    hist.append(ts)
    _RATE_HIST[chave] = hist
    return True, 0


def limpar_rate_limits() -> None:
    _RATE_HIST.clear()


# ----------------------------- hash de senha -----------------------------
_N, _R, _P = 2 ** 14, 8, 1


def hash_senha(senha: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(senha.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt${}${}${}${}${}".format(
        _N, _R, _P, base64.b64encode(salt).decode(), base64.b64encode(h).decode()
    )


def verificar_hash(senha: str, armazenado: str) -> bool:
    try:
        _, n, r, p, salt, h = armazenado.split("$")
        calc = hashlib.scrypt(
            senha.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
        return hmac.compare_digest(calc, base64.b64decode(h))
    except Exception:
        return False


_HASH_FALSO = None


def validar_nova_senha(senha: str) -> Optional[str]:
    if len(senha or "") < 10:
        return "A senha deve ter ao menos 10 caracteres."
    if senha.lower() == senha or senha.upper() == senha or not any(c.isdigit() for c in senha):
        return "Use letras maiúsculas, minúsculas e ao menos um número."
    return None


def normalizar_usuario(u: str) -> str:
    return re.sub(r"[^a-z0-9._-]", "", (u or "").strip().lower())[:40]


# ----------------------------- armazenamento -----------------------------
_CACHE: Dict[str, Dict] = {}
_CARREGADO = False


async def garantir_tabela() -> None:
    async with get_db() as db:
        await db.execute(
            """CREATE TABLE IF NOT EXISTS usuarios_painel (
                usuario TEXT PRIMARY KEY,
                senha_hash TEXT NOT NULL,
                papel TEXT NOT NULL,
                ativo INTEGER NOT NULL DEFAULT 1,
                criado_por TEXT,
                criado_em TEXT DEFAULT (datetime('now','localtime')),
                ultimo_login TEXT
            )"""
        )
        await db.commit()


async def _recarregar() -> None:
    global _CARREGADO
    await garantir_tabela()
    async with get_db() as db:
        cur = await db.execute(
            "SELECT usuario, senha_hash, papel, ativo, criado_por, criado_em, ultimo_login FROM usuarios_painel"
        )
        rows = await cur.fetchall()
    _CACHE.clear()
    for r in rows:
        _CACHE[r[0]] = {
            "usuario": r[0], "senha_hash": r[1], "papel": r[2], "ativo": bool(r[3]),
            "criado_por": r[4], "criado_em": r[5], "ultimo_login": r[6],
        }
    _CARREGADO = True


async def _garantir_cache() -> None:
    global _CACHE_DB
    from config import settings
    if not _CARREGADO or _CACHE_DB != settings.DATABASE_PATH:
        _CACHE_DB = settings.DATABASE_PATH
        await _recarregar()


_CACHE_DB: Optional[str] = None


async def obter(usuario: str) -> Optional[Dict]:
    await _garantir_cache()
    return _CACHE.get(normalizar_usuario(usuario))


async def listar() -> List[Dict]:
    await _recarregar()
    return [
        {k: v for k, v in u.items() if k != "senha_hash"}
        for u in sorted(_CACHE.values(), key=lambda x: x["usuario"])
    ]


async def autenticar(usuario: str, senha: str) -> Optional[Dict]:
    """Devolve o usuário se (usuário ativo + senha ok). None se não existe no banco ou falhou.
    Use `obter()` para saber se o usuário pertence ao banco (nesse caso o .env NÃO vale)."""
    global _HASH_FALSO
    u = await obter(usuario)
    if not u:
        return None
    if _HASH_FALSO is None:
        _HASH_FALSO = hash_senha("x")
    ok = verificar_hash(senha, u["senha_hash"])
    if not u["ativo"] or not ok:
        return None
    async with get_db() as db:
        await db.execute(
            "UPDATE usuarios_painel SET ultimo_login=datetime('now','localtime') WHERE usuario=?", (u["usuario"],)
        )
        await db.commit()
    return u


async def criar(usuario: str, senha: str, papel: str, criado_por: str) -> Optional[str]:
    """Retorna mensagem de erro ou None."""
    usuario = normalizar_usuario(usuario)
    if len(usuario) < 3:
        return "Usuário inválido (mín. 3 caracteres: a-z, 0-9, . _ -)."
    if papel not in PAPEIS:
        return "Papel inválido."
    erro = validar_nova_senha(senha)
    if erro:
        return erro
    await _garantir_cache()
    if usuario in _CACHE:
        return "Usuário já existe."
    async with get_db() as db:
        await db.execute(
            "INSERT INTO usuarios_painel (usuario, senha_hash, papel, criado_por) VALUES (?,?,?,?)",
            (usuario, hash_senha(senha), papel, criado_por),
        )
        await db.commit()
    await _recarregar()
    return None


async def atualizar(usuario: str, *, papel: Optional[str] = None, ativo: Optional[bool] = None,
                    senha: Optional[str] = None) -> Optional[str]:
    u = await obter(usuario)
    if not u:
        return "Usuário não encontrado."
    sets, vals = [], []
    if papel is not None:
        if papel not in PAPEIS:
            return "Papel inválido."
        sets.append("papel=?"); vals.append(papel)
    if ativo is not None:
        sets.append("ativo=?"); vals.append(1 if ativo else 0)
    if senha is not None:
        erro = validar_nova_senha(senha)
        if erro:
            return erro
        sets.append("senha_hash=?"); vals.append(hash_senha(senha))
    if not sets:
        return "Nada para atualizar."
    vals.append(u["usuario"])
    async with get_db() as db:
        await db.execute(f"UPDATE usuarios_painel SET {', '.join(sets)} WHERE usuario=?", vals)
        await db.commit()
    await _recarregar()
    return None
