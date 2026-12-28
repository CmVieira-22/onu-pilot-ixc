import base64
import csv
import hashlib
import hmac
import inspect
import io
import logging
import os
import re
import secrets
import time
import webbrowser
from pathlib import Path
from typing import Dict, Any, List, Optional

from aiohttp import web

from config import settings
from database import panel
from database.connection import get_db
from database.models import (
    list_colaboradores,
    get_colaborador_by_ixc_id,
    set_permissao_colaborador,
    set_escopo_colaborador,
    set_override_elegibilidade,
    vincular_telegram_colaborador,
    list_usuarios_telegram_vistos,
    buscar_usuario_telegram_local,
    _norm_nome,
)
from services import adm_service, provisioning, rbac
from services.sync_service import sincronizar_colaboradores, LAST_COLAB_SYNC_INFO

logger = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
_avatar_cache: Dict[int, bytes] = {}
BUILD_ID = time.strftime("v%Y.%m.%d-%H%M%S") + "-" + secrets.token_hex(2)

# Sessão assinada HMAC-SHA256 com revogação real no servidor, CSRF e rate limit por IP
SESSION_COOKIE = "onupilot_session"
SESSION_TTL_SHORT = 4 * 3600       # Sessão padrão (4h)
SESSION_TTL_REMEMBER = 12 * 3600   # "Manter conectado" (12h)
SESSION_IDLE_TIMEOUT = 2 * 3600    # Inatividade máxima (2h)


def _derive_session_secret() -> bytes:
    """Deriva chave de sessão web separada de HMAC_SECRET via HKDF-SHA256 (OWASP A02/A07)."""
    explicit = (os.getenv("SESSION_SECRET") or "").strip()
    if explicit:
        return explicit.encode("utf-8")
    base = (getattr(settings, "HMAC_SECRET", "") or "").strip()
    if base:
        return hashlib.pbkdf2_hmac("sha256", base.encode("utf-8"), b"onu-pilot-web-session-v1", 10_000, dklen=32)
    return secrets.token_bytes(32)


_SESSION_SECRET = _derive_session_secret()
_ACTIVE_SESSIONS: Dict[str, Dict[str, Any]] = {}
_LOGIN_FAILS: Dict[str, List[float]] = {}
_LOGIN_USER_FAILS: Dict[str, List[float]] = {}
_MAX_LOGIN_FAILS = 5
_MAX_USER_LOGIN_FAILS = 8
_LOGIN_WINDOW_SECONDS = 300


def _sanitize_csv_cell(val: Any) -> Any:
    """Previne CSV / Formula Injection (OWASP CWE-1236) ao abrir exportações no Excel/LibreOffice."""
    if val is None:
        return ""
    if isinstance(val, (int, float, bool)):
        return val
    s = str(val)
    if s and (s[0] in ("=", "+", "-", "@", "\t", "\r") or (s.lstrip()[:1] in ("=", "+", "@"))):
        # Preserva números negativos puros (ex.: "-18.4" ou "-19.50 dBm") sem prefixar apóstrofo
        stripped = s.strip()
        if not re.match(r"^-\d+(?:[.,]\d+)?(?:\s*(?:dBm|%|ms|s|m|km))?$", stripped, re.I):
            return "'" + s
    return s


def _prune_security_state(now: Optional[float] = None) -> None:
    now = now or time.time()
    exp_jtis = [
        jti for jti, info in _ACTIVE_SESSIONS.items()
        if info["exp"] < now or (now - info["last_seen"]) > info["idle_ttl"]
    ]
    for jti in exp_jtis:
        _ACTIVE_SESSIONS.pop(jti, None)
    for ip in list(_LOGIN_FAILS.keys()):
        recentes = [t for t in _LOGIN_FAILS[ip] if (now - t) < _LOGIN_WINDOW_SECONDS]
        if recentes:
            _LOGIN_FAILS[ip] = recentes
        else:
            _LOGIN_FAILS.pop(ip, None)
    for usr in list(_LOGIN_USER_FAILS.keys()):
        recentes_u = [t for t in _LOGIN_USER_FAILS[usr] if (now - t) < _LOGIN_WINDOW_SECONDS]
        if recentes_u:
            _LOGIN_USER_FAILS[usr] = recentes_u
        else:
            _LOGIN_USER_FAILS.pop(usr, None)


def _create_session(user: str, ip: str, remember: bool = False) -> tuple[str, Dict[str, Any]]:
    now = int(time.time())
    ttl = SESSION_TTL_REMEMBER if remember else SESSION_TTL_SHORT
    idle_ttl = SESSION_TTL_REMEMBER if remember else SESSION_IDLE_TIMEOUT
    exp = now + ttl
    jti = secrets.token_hex(16)
    csrf = secrets.token_hex(24)
    payload = f"{jti}|{user}|{exp}".encode("utf-8")
    sig = hmac.new(_SESSION_SECRET, payload, hashlib.sha256).hexdigest()
    token = base64.urlsafe_b64encode(f"{jti}|{user}|{exp}|{sig}".encode("utf-8")).decode("ascii")
    info = {
        "jti": jti,
        "user": user,
        "exp": exp,
        "last_seen": now,
        "idle_ttl": idle_ttl,
        "csrf": csrf,
        "ip": ip,
        "remember": remember,
    }
    _ACTIVE_SESSIONS[jti] = info
    return token, info


def _verify_session_info(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
        jti, user, exp_str, sig = raw.split("|", 3)
        exp = int(exp_str)
        now = int(time.time())
        if exp < now:
            _ACTIVE_SESSIONS.pop(jti, None)
            return None
        expected = hmac.new(_SESSION_SECRET, f"{jti}|{user}|{exp}".encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        info = _ACTIVE_SESSIONS.get(jti)
        if not info or info["user"] != user:
            return None
        if (now - info["last_seen"]) > info["idle_ttl"]:
            _ACTIVE_SESSIONS.pop(jti, None)
            return None
        info["last_seen"] = now
        return info
    except Exception:
        return None


def _verify_session(token: Optional[str]) -> Optional[str]:
    info = _verify_session_info(token)
    return info["user"] if info else None


def _trusted_proxies() -> set[str]:
    raw = str(getattr(settings, "TRUSTED_PROXY_IPS", "") or "").strip()
    if not raw:
        return set()
    return {p.strip() for p in raw.replace(";", ",").split(",") if p.strip()}


def _client_ip(request: web.Request) -> str:
    remote = (request.remote or "local").strip()
    if remote in _trusted_proxies():
        xff = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if xff:
            return xff
    return remote


def _is_https_request(request: web.Request) -> bool:
    if request.secure:
        return True
    remote = (request.remote or "").strip()
    if remote in _trusted_proxies():
        return request.headers.get("X-Forwarded-Proto", "").lower() == "https"
    return False


def _check_credentials(u: str, p: str) -> bool:
    fn = getattr(settings, "verify_dashboard_credentials", None)
    if callable(fn):
        return bool(fn(u, p))
    if not u or not p or not settings.DASHBOARD_PASSWORD:
        return False
    return hmac.compare_digest(u, settings.DASHBOARD_USER) and hmac.compare_digest(p, settings.DASHBOARD_PASSWORD)


def _is_admin_user(u: str) -> bool:
    fn = getattr(settings, "is_admin_user", None)
    if callable(fn):
        return bool(fn(u))
    norm_u = (u or "").strip().lower()
    if not norm_u:
        return False
    return hmac.compare_digest(norm_u, (settings.DASHBOARD_USER or "admin").strip().lower())


async def _verificar_senha_usuario(usuario: str, senha: str) -> bool:
    """Revalida a senha do usuário autenticado (banco com hash tem precedência sobre .env)."""
    if not usuario or not senha:
        return False
    try:
        u_db = await rbac.obter(usuario)
    except Exception:
        u_db = None
    if u_db:
        return bool(u_db["ativo"] and rbac.verificar_hash(senha, u_db["senha_hash"]))
    return _check_credentials(usuario, senha)


_MODO_REAL_EXPIRA_EM: Optional[float] = None
_MODO_REAL_MOTIVO: str = ""
_MODO_REAL_ATIVADO_POR: str = ""
_MODO_REAL_TASK: Optional[Any] = None


def _cancelar_timer_modo_real() -> None:
    global _MODO_REAL_TASK
    if _MODO_REAL_TASK is not None:
        try:
            _MODO_REAL_TASK.cancel()
        except Exception:
            pass
        _MODO_REAL_TASK = None


async def _reverter_modo_real(motivo_reversao: str = "Tempo limite do Modo Real expirado") -> bool:
    global _MODO_REAL_EXPIRA_EM, _MODO_REAL_MOTIVO, _MODO_REAL_ATIVADO_POR
    _cancelar_timer_modo_real()
    era_real = not settings.IXC_DRY_RUN
    motivo_ant = _MODO_REAL_MOTIVO
    ativado_por = _MODO_REAL_ATIVADO_POR
    _MODO_REAL_EXPIRA_EM = None
    _MODO_REAL_MOTIVO = ""
    _MODO_REAL_ATIVADO_POR = ""
    if not era_real:
        return False
    settings.IXC_DRY_RUN = True
    try:
        _persistir_ixc_dry_run_env(True)
    except Exception as e:
        logger.warning("Não foi possível persistir reversão de IXC_DRY_RUN no .env: %s", e)
    try:
        await panel.add_auditoria(
            "MODO_REAL_REVERSAO_AUTO",
            None,
            "sistema",
            f"{motivo_reversao} (ativado por {ativado_por or 'admin'}; motivo original: {motivo_ant or '—'})",
            antes={"IXC_DRY_RUN": False},
            depois={"IXC_DRY_RUN": True},
            modo="SIMULADO",
        )
    except Exception:
        pass
    logger.info("Modo Real revertido automaticamente para Simulação: %s", motivo_reversao)
    return True


async def _verificar_expiracao_modo_real() -> bool:
    if not settings.IXC_DRY_RUN and _MODO_REAL_EXPIRA_EM is not None and time.time() >= _MODO_REAL_EXPIRA_EM:
        return await _reverter_modo_real()
    return False


def _agendar_reversao_modo_real(delay_s: float) -> None:
    import asyncio as _asyncio
    global _MODO_REAL_TASK
    _cancelar_timer_modo_real()

    async def _worker():
        try:
            await _asyncio.sleep(max(0.05, delay_s))
            await _verificar_expiracao_modo_real()
        except _asyncio.CancelledError:
            return
        except Exception as e:
            logger.warning("Erro no timer de reversão do Modo Real: %s", e)

    try:
        loop = _asyncio.get_running_loop()
        _MODO_REAL_TASK = loop.create_task(_worker())
    except RuntimeError:
        _MODO_REAL_TASK = None


async def _exigir_perm_destrutivo_se_necessario(
    request: web.Request, sid: int, body: Dict[str, Any]
) -> Optional[web.Response]:
    """Garante permissão `fila.destrutivo` quando a solicitação tem passo destrutivo pendente."""
    papel = request.get("papel")
    if rbac.papel_tem(papel, "fila.destrutivo"):
        return None
    tem_destrutivo = bool(body.get("confirmar_destrutivos")) or bool(body.get("confirmacoes"))
    if not tem_destrutivo:
        sol = await panel.get_solicitacao(sid)
        if sol:
            import json as _json
            raw = sol.get("resolucao")
            try:
                res_obj = _json.loads(raw) if isinstance(raw, str) else (raw or {})
            except Exception:
                res_obj = {}
            plano = res_obj.get("plano") if isinstance(res_obj, dict) else None
            passos = plano.get("passos", []) if isinstance(plano, dict) else []
            tem_destrutivo = any(
                isinstance(p, dict)
                and p.get("destrutivo")
                and p.get("status") not in ("CONCLUIDO", "JA_APLICADA")
                for p in passos
            )
    if tem_destrutivo:
        user = request.get("operador") or "operador"
        try:
            await panel.add_auditoria(
                "ACESSO_NEGADO",
                sid,
                user,
                f"{request.method} {request.path} contém ação destrutiva e exige 'fila.destrutivo' (papel={papel})",
            )
        except Exception:
            pass
        return web.json_response(
            {
                "ok": False,
                "erro": "Esta solicitação contém ação destrutiva e exige perfil supervisor ou admin (fila.destrutivo).",
                "permissao": "fila.destrutivo",
            },
            status=403,
        )
    return None


async def _resolver_papel(user: str) -> Optional[str]:
    """Papel efetivo: usuário do banco (hash) tem precedência sobre o .env. None = desativado."""
    try:
        u = await rbac.obter(user)
    except Exception:
        u = None
    if u:
        return u["papel"] if u["ativo"] else None
    return "admin" if _is_admin_user(user) else "operador"


def _require_admin(request: web.Request) -> Optional[web.Response]:
    papel = request.get("papel")
    eh_admin = (papel == "admin") if papel else _is_admin_user(request.get("operador", ""))
    if not eh_admin:
        return web.json_response(
            {"ok": False, "erro": "Acesso restrito ao administrador."},
            status=403,
        )
    return None


def _check_basic_header(request: web.Request) -> Optional[str]:
    header = request.headers.get("Authorization", "")
    if header.startswith("Basic "):
        try:
            u, _, p = base64.b64decode(header[6:]).decode().partition(":")
            if _check_credentials(u, p):
                return u
        except Exception:
            pass
    return None


def _apply_security_headers(request: web.Request, resp: web.StreamResponse) -> web.StreamResponse:
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    resp.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    if _is_https_request(request):
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; media-src 'self'; connect-src 'self'; font-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
    )
    if request.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    elif request.path.startswith("/static/") or request.path in ("/", "/login"):
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


_PUBLIC_PATHS = {
    "/", "/login", "/favicon.ico", "/static/favicon.svg",
    "/api/auth/login", "/api/auth/logout", "/api/health", "/health",
    "/static/home.js", "/static/home.css", "/api/v1/kml/sync",
}
MAX_HTTP_REQUEST_BYTES = 28 * 1024 * 1024  # 28 MB (acomoda KML/KMZ de até 15 MB + overhead Base64/AEAD)


@web.middleware
async def basic_auth(request: web.Request, handler):
    try:
        path = request.path
        sess_info = _verify_session_info(request.cookies.get(SESSION_COOKIE))
        basic_user = None if sess_info else _check_basic_header(request)
        user = sess_info["user"] if sess_info else basic_user

        if sess_info:
            request["session_info"] = sess_info
        if user:
            request["operador"] = user

        # Rotas públicas seguras (Homepage, JS de login, Login/Logout — zero dados sensíveis expostos)
        if path in _PUBLIC_PATHS:
            resp = await handler(request)
            return _apply_security_headers(request, resp)

        if not user:
            if path.startswith("/api/"):
                headers = {}
                # Evita popup nativo de Basic Auth em chamadas fetch/XHR do navegador
                if request.headers.get("X-Requested-With") != "fetch" and "application/json" not in request.headers.get("Accept", ""):
                    headers["WWW-Authenticate"] = 'Basic realm="Painel ONU"'
                resp = web.json_response(
                    {"ok": False, "erro": "Autenticação obrigatória."},
                    status=401,
                    headers=headers,
                )
                return _apply_security_headers(request, resp)
            raise web.HTTPFound("/?expired=1")

        # RBAC / PoLP: papel efetivo + permissão exigida pela rota (deny-by-default p/ escrita)
        papel = await _resolver_papel(user)
        if papel is None:
            if sess_info:
                _ACTIVE_SESSIONS.pop(sess_info["jti"], None)
            resp = web.json_response({"ok": False, "erro": "Usuário desativado."}, status=401)
            return _apply_security_headers(request, resp)
        request["papel"] = papel
        perm = rbac.permissao_exigida(request.method, path)
        if perm and not rbac.papel_tem(papel, perm):
            try:
                await panel.add_auditoria(
                    "ACESSO_NEGADO", None, user,
                    f"{request.method} {path} exige '{perm}' (papel={papel}, ip={request.remote})",
                )
            except Exception:
                pass
            resp = web.json_response(
                {"ok": False, "erro": f"Sem permissão para esta ação ({perm}).", "permissao": perm},
                status=403,
            )
            return _apply_security_headers(request, resp)

        # Proteção CSRF para requisições POST autenticadas via cookie
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and sess_info is not None:
            csrf_hdr = request.headers.get("X-CSRF-Token", "")
            if not csrf_hdr or not hmac.compare_digest(csrf_hdr, sess_info["csrf"]):
                resp = web.json_response(
                    {"ok": False, "erro": "Token CSRF inválido ou ausente. Recarregue a página."},
                    status=403,
                )
                return _apply_security_headers(request, resp)

        # Rate-limit por usuário em ações sensíveis (aprovar, upgrade, git)
        bucket = rbac.bucket_rate_limit(request.method, path)
        if bucket:
            ok_rl, retry_after = rbac.checar_rate_limit(user, bucket)
            if not ok_rl:
                try:
                    await panel.add_auditoria(
                        "RATE_LIMIT_EXCEDIDO",
                        None,
                        user,
                        f"{request.method} {path} bloqueado por rate-limit (bucket={bucket}, retry_after={retry_after}s, ip={request.remote})",
                    )
                except Exception:
                    pass
                resp = web.json_response(
                    {
                        "ok": False,
                        "erro": f"Muitas requisições em '{bucket}'. Aguarde {retry_after}s para tentar novamente.",
                        "retry_after": retry_after,
                        "bucket": bucket,
                    },
                    status=429,
                    headers={"Retry-After": str(retry_after)},
                )
                return _apply_security_headers(request, resp)

        resp = await handler(request)
        return _apply_security_headers(request, resp)
    except web.HTTPRequestEntityTooLarge:
        if request.path.startswith("/api/"):
            resp = web.json_response(
                {
                    "ok": False,
                    "erro": "O arquivo excede o tamanho máximo permitido na requisição HTTP (limite de 15 MB para KML/KMZ).",
                },
                status=413,
            )
            return _apply_security_headers(request, resp)
        raise


def _render_home_html() -> web.Response:
    html = (STATIC / "home.html").read_text(encoding="utf-8")
    html = html.replace('href="/static/home.css"', f'href="/static/home.css?v={BUILD_ID}"')
    html = html.replace('src="/static/home.js"', f'src="/static/home.js?v={BUILD_ID}"')
    return web.Response(text=html, content_type="text/html", charset="utf-8")


async def index(request):
    if request.get("operador"):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        html = html.replace('href="/static/style.css"', f'href="/static/style.css?v={BUILD_ID}"')
        html = html.replace('src="/static/app.js"', f'src="/static/app.js?v={BUILD_ID}"')
        return web.Response(text=html, content_type="text/html", charset="utf-8")
    return _render_home_html()


async def login_page(request):
    if request.get("operador"):
        raise web.HTTPFound("/")
    return _render_home_html()


async def api_auth_login(request):
    _prune_security_state()
    ip = _client_ip(request)
    now = time.time()
    falhas = [t for t in _LOGIN_FAILS.get(ip, []) if (now - t) < _LOGIN_WINDOW_SECONDS]
    _LOGIN_FAILS[ip] = falhas
    if len(falhas) >= _MAX_LOGIN_FAILS:
        return web.json_response(
            {"ok": False, "erro": "Muitas tentativas inválidas. Aguarde 5 minutos."},
            status=429,
        )

    body = await _body(request)
    u = str(body.get("usuario") or "").strip()
    p = str(body.get("senha") or "")
    remember = bool(body.get("lembrar", False))
    u_key = u.lower()[:64] if u else ""
    if u_key:
        u_falhas = [t for t in _LOGIN_USER_FAILS.get(u_key, []) if (now - t) < _LOGIN_WINDOW_SECONDS]
        _LOGIN_USER_FAILS[u_key] = u_falhas
        if len(u_falhas) >= _MAX_USER_LOGIN_FAILS:
            return web.json_response(
                {"ok": False, "erro": "Conta temporariamente bloqueada por tentativas excessivas. Aguarde 5 minutos."},
                status=429,
            )
    u_db = await rbac.obter(u)
    if u_db:
        login_ok = (await rbac.autenticar(u, p)) is not None
        if login_ok:
            u = u_db["usuario"]
    else:
        login_ok = _check_credentials(u, p)
    if login_ok:
        _LOGIN_FAILS.pop(ip, None)
        if u_key:
            _LOGIN_USER_FAILS.pop(u_key, None)
        papel_login = await _resolver_papel(u)
        token, info = _create_session(u, ip, remember=remember)
        try:
            await panel.add_auditoria("LOGIN_PAINEL", None, u, f"Login realizado via homepage ({ip})")
        except Exception:
            pass
        resp = web.json_response({
            "ok": True,
            "operador": u,
            "is_admin": papel_login == "admin",
            "papel": papel_login,
            "csrf_token": info["csrf"],
            "expira_em": info["exp"],
        })
        resp.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=(SESSION_TTL_REMEMBER if remember else SESSION_TTL_SHORT),
            httponly=True,
            samesite="Strict",
            secure=_is_https_request(request),
            path="/",
        )
        return resp

    falhas.append(now)
    _LOGIN_FAILS[ip] = falhas
    if u_key:
        _LOGIN_USER_FAILS.setdefault(u_key, []).append(now)
    restantes = max(0, _MAX_LOGIN_FAILS - len(falhas))
    try:
        await panel.add_auditoria("LOGIN_FALHA", None, u or "desconhecido", f"Tentativa de login inválida ({ip})")
    except Exception:
        pass
    msg = "Usuário ou senha inválidos." if restantes > 0 else "Muitas tentativas inválidas. Aguarde 5 minutos."
    return web.json_response({"ok": False, "erro": msg, "tentativas_restantes": restantes}, status=401)


async def api_auth_logout(request):
    sess_info = request.get("session_info")
    op = request.get("operador") or "operador"
    body = await _body(request)
    encerrar_todas = bool(body.get("todas", False))

    if sess_info:
        if encerrar_todas:
            alvos = [k for k, v in _ACTIVE_SESSIONS.items() if v.get("user") == op]
            for k in alvos:
                _ACTIVE_SESSIONS.pop(k, None)
        else:
            _ACTIVE_SESSIONS.pop(sess_info["jti"], None)

    try:
        detalhe = "Todas as sessões encerradas pelo operador" if encerrar_todas else "Sessão encerrada pelo operador"
        await panel.add_auditoria("LOGOUT_PAINEL", None, op, detalhe)
    except Exception:
        pass
    resp = web.json_response({"ok": True})
    resp.del_cookie(SESSION_COOKIE, path="/")
    return resp


async def api_auth_me(request):
    sess_info = request.get("session_info")
    op = request["operador"]
    return web.json_response({
        "ok": True,
        "operador": op,
        "is_admin": request.get("papel") == "admin",
        "papel": request.get("papel"),
        "permissoes": rbac.permissoes_do_papel(request.get("papel")),
        "csrf_token": sess_info["csrf"] if sess_info else "",
        "expira_em": sess_info["exp"] if sess_info else None,
        "sessoes_ativas": sum(1 for v in _ACTIVE_SESSIONS.values() if v.get("user") == op),
    })


async def api_admin_usuarios_listar(request):
    lista = await rbac.listar()
    for u in lista:
        u["sessoes"] = sum(1 for v in _ACTIVE_SESSIONS.values() if v.get("user") == u["usuario"])
    return web.json_response({"ok": True, "usuarios": lista, "papeis": list(rbac.PAPEIS)})


async def api_admin_usuarios_criar(request):
    body = await _body(request)
    ator = request.get("operador", "admin")
    erro = await rbac.criar(
        str(body.get("usuario") or ""), str(body.get("senha") or ""), str(body.get("papel") or ""), ator
    )
    if erro:
        return web.json_response({"ok": False, "erro": erro}, status=400)
    novo = rbac.normalizar_usuario(str(body.get("usuario")))
    await panel.add_auditoria("USUARIO_CRIADO", None, ator, f"{novo} papel={body.get('papel')}")
    return web.json_response({"ok": True})


async def api_admin_usuarios_acao(request):
    alvo = rbac.normalizar_usuario(request.match_info["usuario"])
    acao = request.match_info["acao"]
    ator = request.get("operador", "admin")
    body = await _body(request)
    if acao in ("papel", "ativo") and alvo == rbac.normalizar_usuario(ator):
        return web.json_response({"ok": False, "erro": "Você não pode alterar o próprio papel/status."}, status=400)
    if acao == "papel":
        erro = await rbac.atualizar(alvo, papel=str(body.get("papel") or ""))
        detalhe = f"{alvo} papel={body.get('papel')}"
    elif acao == "ativo":
        ativo = bool(body.get("ativo"))
        erro = await rbac.atualizar(alvo, ativo=ativo)
        detalhe = f"{alvo} ativo={ativo}"
        if not erro and not ativo:
            for k in [k for k, v in _ACTIVE_SESSIONS.items() if v.get("user") == alvo]:
                _ACTIVE_SESSIONS.pop(k, None)
    elif acao == "senha":
        erro = await rbac.atualizar(alvo, senha=str(body.get("senha") or ""))
        detalhe = f"{alvo} senha redefinida"
        if not erro:
            for k in [k for k, v in _ACTIVE_SESSIONS.items() if v.get("user") == alvo]:
                _ACTIVE_SESSIONS.pop(k, None)
    elif acao == "encerrar-sessoes":
        erro = None
        n = 0
        for k in [k for k, v in _ACTIVE_SESSIONS.items() if v.get("user") == alvo]:
            _ACTIVE_SESSIONS.pop(k, None)
            n += 1
        detalhe = f"{alvo} sessões encerradas={n}"
    else:
        return web.json_response({"ok": False, "erro": "Ação inválida."}, status=404)
    if erro:
        return web.json_response({"ok": False, "erro": erro}, status=400)
    await panel.add_auditoria("USUARIO_ALTERADO", None, ator, detalhe)
    return web.json_response({"ok": True})


async def api_health(request):
    return web.json_response({"ok": True, "build_id": BUILD_ID})


async def api_sistema_ping(request):
    t0 = time.perf_counter()
    db_ms = None
    try:
        t_db = time.perf_counter()
        async with get_db() as conn:
            await conn.execute("SELECT 1")
        db_ms = round((time.perf_counter() - t_db) * 1000.0, 2)
    except Exception:
        db_ms = None
    app_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return web.json_response({
        "ok": True,
        "pong": True,
        "app_ms": app_ms,
        "db_ms": db_ms,
        "build_id": BUILD_ID,
    })


def _disparar_exit(on_restart, codigo: int) -> None:
    try:
        on_restart(codigo)
    except TypeError:
        on_restart()


async def api_sistema_reiniciar(request):
    denied = _require_admin(request)
    if denied:
        return denied
    import asyncio as _asyncio
    on_restart = request.app.get("on_restart")
    op = request.get("operador") or "operador"
    await panel.add_auditoria("REINICIAR_SISTEMA", None, op, f"Reinício rápido solicitado pelo painel web ({BUILD_ID})")
    if callable(on_restart):
        loop = _asyncio.get_running_loop()
        loop.call_later(0.4, _disparar_exit, on_restart, 42)
        return web.json_response({"ok": True, "build_id": BUILD_ID, "mensagem": "Reiniciando bot e painel…"})
    return web.json_response(
        {"ok": False, "erro": "Reinício automático indisponível neste modo de execução."},
        status=501,
    )


def _detectar_ip_lan() -> str:
    import socket as _socket
    try:
        with _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    try:
        ip = _socket.gethostbyname(_socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def _atualizar_env_chave(chave: str, valor: str) -> None:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    linhas = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    prefixo = f"{chave}="
    achou = False
    novas = []
    for ln in linhas:
        if ln.strip().startswith(prefixo):
            novas.append(f"{chave}={valor}")
            achou = True
        else:
            novas.append(ln)
    if not achou:
        novas.append(f"{chave}={valor}")
    env_path.write_text("\n".join(novas) + "\n", encoding="utf-8")


async def _tentar_liberar_firewall_windows(porta: int) -> tuple[bool, str]:
    import asyncio as _asyncio
    import sys as _sys
    cmd_hint = (
        f'New-NetFirewallRule -DisplayName "Painel ONU Pilot IXC ({porta})" '
        f'-Direction Inbound -Protocol TCP -LocalPort {porta} -Action Allow -Profile Private,Domain'
    )
    if _sys.platform != "win32":
        return True, ""
    rule_name = f"Painel ONU Pilot IXC ({porta})"
    try:
        chk = await _asyncio.create_subprocess_exec(
            "netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}",
            stdout=_asyncio.subprocess.PIPE, stderr=_asyncio.subprocess.PIPE,
        )
        await _asyncio.wait_for(chk.communicate(), timeout=5.0)
        if chk.returncode == 0:
            return True, ""
        add = await _asyncio.create_subprocess_exec(
            "netsh", "advfirewall", "firewall", "add", "rule",
            f"name={rule_name}", "dir=in", "action=allow", "protocol=TCP",
            f"localport={porta}", "profile=private,domain",
            stdout=_asyncio.subprocess.PIPE, stderr=_asyncio.subprocess.PIPE,
        )
        await _asyncio.wait_for(add.communicate(), timeout=6.0)
        return (add.returncode == 0), ("" if add.returncode == 0 else cmd_hint)
    except Exception:
        return False, cmd_hint


async def _tentar_remover_firewall_windows(porta: int) -> tuple[bool, str]:
    import asyncio as _asyncio
    import sys as _sys
    cmd_hint = f'Remove-NetFirewallRule -DisplayName "Painel ONU Pilot IXC ({porta})"'
    if _sys.platform != "win32":
        return True, ""
    rule_name = f"Painel ONU Pilot IXC ({porta})"
    try:
        rm = await _asyncio.create_subprocess_exec(
            "netsh", "advfirewall", "firewall", "delete", "rule", f"name={rule_name}",
            stdout=_asyncio.subprocess.PIPE, stderr=_asyncio.subprocess.PIPE,
        )
        await _asyncio.wait_for(rm.communicate(), timeout=6.0)
        return (rm.returncode == 0), ("" if rm.returncode == 0 else cmd_hint)
    except Exception:
        return False, cmd_hint


async def api_sistema_lan_get(request):
    host = (settings.DASHBOARD_HOST or "127.0.0.1").strip()
    porta = int(request.app.get("active_port") or settings.DASHBOARD_PORT or 8080)
    ip_lan = request.app.get("lan_ip") or _detectar_ip_lan()
    aberta = bool(request.app.get("lan_site")) or host in ("0.0.0.0", "::", "*")
    return web.json_response({
        "ok": True,
        "lan_aberta": aberta,
        "host_atual": host,
        "porta": porta,
        "ip_lan": ip_lan,
        "url_lan": f"http://{ip_lan}:{porta}",
        "url_local": f"http://127.0.0.1:{porta}",
    })


async def api_sistema_lan_post(request):
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:
        body = {}
    abrir = bool(body.get("abrir", True))
    porta = int(request.app.get("active_port") or settings.DASHBOARD_PORT or 8080)
    ip_lan = _detectar_ip_lan()
    op = request.get("operador") or "admin"
    runner = request.app.get("web_runner")

    fw_ok = True
    fw_cmd = ""
    sessoes_encerradas = 0

    if abrir:
        if ip_lan == "127.0.0.1":
            return web.json_response(
                {"ok": False, "erro": "Nenhum IP de rede local (Wi-Fi/Cabo) detectado neste computador."},
                status=400,
            )
        if not request.app.get("lan_site") and (settings.DASHBOARD_HOST or "").strip() not in ("0.0.0.0", "::", "*"):
            if runner is None:
                return web.json_response({"ok": False, "erro": "Runner HTTP indisponível para abrir listener LAN."}, status=500)
            try:
                lan_site = web.TCPSite(runner, ip_lan, porta)
                await lan_site.start()
                request.app["lan_site"] = lan_site
                request.app["lan_ip"] = ip_lan
                logger.info("LAN aberta dinamicamente em http://%s:%s (ativa enquanto o servidor estiver aberto)", ip_lan, porta)
            except OSError as e:
                return web.json_response({"ok": False, "erro": f"Não foi possível abrir porta {porta} em {ip_lan}: {e}"}, status=500)
        fw_ok, fw_cmd = await _tentar_liberar_firewall_windows(porta)
    else:
        lan_site = request.app.get("lan_site")
        if lan_site is not None:
            try:
                await lan_site.stop()
            except Exception as e:
                logger.warning("Aviso ao encerrar listener LAN: %s", e)
            request.app["lan_site"] = None
            request.app["lan_ip"] = None
            logger.info("LAN fechada dinamicamente por %s", op)
        # Se o .env tinha ficado com 0.0.0.0 anteriormente, restaura para 127.0.0.1
        if (settings.DASHBOARD_HOST or "").strip() in ("0.0.0.0", "::", "*"):
            _atualizar_env_chave("DASHBOARD_HOST", "127.0.0.1")
            settings.DASHBOARD_HOST = "127.0.0.1"
        fw_ok, fw_cmd = await _tentar_remover_firewall_windows(porta)
        sess_atual = _verify_session_info(request.cookies.get(SESSION_COOKIE))
        jti_atual = (sess_atual or {}).get("jti", "")
        sessoes_encerradas = len([k for k in list(_ACTIVE_SESSIONS.keys()) if k != jti_atual])
        for k in list(_ACTIVE_SESSIONS.keys()):
            if k != jti_atual:
                _ACTIVE_SESSIONS.pop(k, None)

    await panel.add_auditoria(
        "LAN_ABERTA" if abrir else "LAN_FECHADA",
        None,
        op,
        f"Acesso LAN {'aberto em tempo real' if abrir else 'encerrado'} ({ip_lan}:{porta}, sessoes_derrubadas={sessoes_encerradas})",
    )

    return web.json_response({
        "ok": True,
        "lan_aberta": abrir,
        "porta": porta,
        "ip_lan": ip_lan,
        "url_lan": f"http://{ip_lan}:{porta}",
        "reiniciando": False,
        "firewall_ok": fw_ok,
        "comando_firewall": fw_cmd,
        "sessoes_encerradas": sessoes_encerradas,
    })


async def api_sistema_upgrade_status(request):
    import json as _json
    status_path = Path(__file__).resolve().parent.parent / "data" / "upgrade_status.json"
    ultimo = None
    if status_path.exists():
        try:
            ultimo = _json.loads(status_path.read_text(encoding="utf-8"))
        except Exception:
            ultimo = None
    return web.json_response({"ok": True, "build_id": BUILD_ID, "ultimo_upgrade": ultimo})


async def _run_git(args: List[str], timeout: float = 25.0) -> tuple[int, str, str]:
    """Executa um comando git no diretório raiz do projeto sem shell (previne injeção)."""
    import asyncio as _asyncio
    root = str(Path(__file__).resolve().parent.parent)
    proc = await _asyncio.create_subprocess_exec(
        "git", *args,
        cwd=root,
        stdout=_asyncio.subprocess.PIPE,
        stderr=_asyncio.subprocess.PIPE,
    )
    try:
        out_b, err_b = await _asyncio.wait_for(proc.communicate(), timeout=timeout)
    except _asyncio.TimeoutError:
        proc.kill()
        return -1, "", "Tempo esgotado ao executar git."
    return (
        int(proc.returncode or 0),
        (out_b or b"").decode("utf-8", errors="replace").strip(),
        (err_b or b"").decode("utf-8", errors="replace").strip(),
    )


async def api_sistema_git_status(request):
    do_fetch = str(request.query.get("fetch") or "").lower() in ("1", "true", "sim")
    aviso_fetch = None
    if do_fetch:
        rc_f, _, err_f = await _run_git(["fetch", "--quiet", "origin"], timeout=20.0)
        if rc_f != 0:
            aviso_fetch = err_f or "Não foi possível consultar o remoto origin."

    rc_br, branch, _ = await _run_git(["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch if rc_br == 0 and branch else "main"
    rc_sha, commit, _ = await _run_git(["rev-parse", "--short", "HEAD"])
    commit = commit if rc_sha == 0 else "—"
    rc_st, porcelain, err_st = await _run_git(["status", "--porcelain"])
    if rc_st != 0:
        return web.json_response({"ok": False, "erro": err_st or "Repositório Git indisponível."}, status=500)

    alteracoes = [ln for ln in porcelain.splitlines() if ln.strip()]
    ahead = behind = 0
    rc_ab, ab_txt, _ = await _run_git(["rev-list", "--left-right", "--count", f"HEAD...origin/{branch}"])
    if rc_ab == 0 and ab_txt:
        partes = ab_txt.split()
        if len(partes) == 2 and partes[0].isdigit() and partes[1].isdigit():
            ahead, behind = int(partes[0]), int(partes[1])

    return web.json_response({
        "ok": True,
        "branch": branch,
        "commit": commit,
        "build_id": BUILD_ID,
        "alteracoes_locais": len(alteracoes),
        "para_enviar": ahead,
        "para_receber": behind,
        "aviso": aviso_fetch,
    })


async def api_sistema_git_enviar(request):
    denied = _require_admin(request)
    if denied:
        return denied
    op = request.get("operador") or "operador"
    body = await _body(request)
    msg_custom = str(body.get("mensagem") or "").strip()

    rc_br, branch, _ = await _run_git(["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch if rc_br == 0 and branch else "main"

    rc_add, _, err_add = await _run_git(["add", "-A"])
    if rc_add != 0:
        return web.json_response({"ok": False, "erro": f"Falha no git add: {err_add}"}, status=500)

    rc_st, porcelain, _ = await _run_git(["status", "--porcelain"])
    commit_criado = False
    if porcelain.strip():
        msg = msg_custom or f"chore(painel): sync local por {op} ({time.strftime('%Y-%m-%d %H:%M')})"
        rc_c, out_c, err_c = await _run_git(["commit", "-m", msg])
        if rc_c != 0:
            return web.json_response({"ok": False, "erro": f"Falha no git commit: {err_c or out_c}"}, status=500)
        commit_criado = True

    rc_p, out_p, err_p = await _run_git(["push", "origin", branch], timeout=35.0)
    if rc_p != 0:
        return web.json_response({"ok": False, "erro": f"Falha no git push: {err_p or out_p}"}, status=500)

    _, commit_sha, _ = await _run_git(["rev-parse", "--short", "HEAD"])
    await panel.add_auditoria(
        "GIT_ENVIAR",
        None,
        op,
        f"Envio para GitHub origin/{branch} concluído (commit {commit_sha}; novo_commit={commit_criado})",
    )
    return web.json_response({
        "ok": True,
        "branch": branch,
        "commit": commit_sha,
        "commit_criado": commit_criado,
        "mensagem": f"Enviado para origin/{branch} ({commit_sha}) com sucesso!",
    })


async def api_sistema_git_receber(request):
    denied = _require_admin(request)
    if denied:
        return denied
    import asyncio as _asyncio
    op = request.get("operador") or "operador"
    rc_br, branch, _ = await _run_git(["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch if rc_br == 0 and branch else "main"

    _, sha_antes, _ = await _run_git(["rev-parse", "--short", "HEAD"])
    rc_pull, out_pull, err_pull = await _run_git(["pull", "--ff-only", "origin", branch], timeout=35.0)
    if rc_pull != 0:
        return web.json_response(
            {"ok": False, "erro": f"Não foi possível receber (git pull): {err_pull or out_pull}"},
            status=409,
        )
    _, sha_depois, _ = await _run_git(["rev-parse", "--short", "HEAD"])
    atualizou = bool(sha_depois and sha_depois != sha_antes)

    await panel.add_auditoria(
        "GIT_RECEBER",
        None,
        op,
        f"Recebimento de GitHub origin/{branch}: {sha_antes} -> {sha_depois} (atualizou={atualizou})",
    )

    on_restart = request.app.get("on_restart")
    reiniciando = False
    if atualizou and callable(on_restart):
        loop = _asyncio.get_running_loop()
        loop.call_later(0.5, _disparar_exit, on_restart, 43)
        reiniciando = True

    return web.json_response({
        "ok": True,
        "branch": branch,
        "commit_antes": sha_antes,
        "commit_depois": sha_depois,
        "atualizou": atualizou,
        "reiniciando": reiniciando,
        "build_id": BUILD_ID,
        "mensagem": (
            f"Atualizado ({sha_antes} → {sha_depois}). Aplicando upgrade e recarregando…"
            if reiniciando
            else (f"Atualizado ({sha_antes} → {sha_depois})." if atualizou else f"Já está na última versão ({sha_depois}).")
        ),
    })


async def api_sistema_upgrade(request):
    denied = _require_admin(request)
    if denied:
        return denied
    import asyncio as _asyncio
    on_restart = request.app.get("on_restart")
    op = request.get("operador") or "operador"
    body = await _body(request)
    git_pull = bool(body.get("git_pull", False))

    if git_pull:
        marker = Path(__file__).resolve().parent.parent / "data" / ".upgrade_git_pull"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("1", encoding="utf-8")

    await panel.add_auditoria(
        "UPGRADE_SISTEMA",
        None,
        op,
        f"Upgrade de sistema iniciado pelo painel (de {BUILD_ID}; git_pull={git_pull})",
    )
    if callable(on_restart):
        loop = _asyncio.get_running_loop()
        loop.call_later(0.4, _disparar_exit, on_restart, 43)
        return web.json_response({
            "ok": True,
            "build_id": BUILD_ID,
            "mensagem": "Iniciando upgrade completo (backup + dependências + pré-voo + migração)…",
        })
    return web.json_response(
        {"ok": False, "erro": "Upgrade automático indisponível neste modo de execução (inicie via iniciar.bat)."},
        status=501,
    )


def _persistir_ixc_dry_run_env(dry_run: bool) -> None:
    """Atualiza apenas a linha IXC_DRY_RUN no .env mantendo todas as demais chaves intactas."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    valor = "true" if dry_run else "false"
    linhas = env_path.read_text(encoding="utf-8").splitlines()
    achou = False
    novas = []
    for ln in linhas:
        if ln.strip().startswith("IXC_DRY_RUN="):
            novas.append(f"IXC_DRY_RUN={valor}")
            achou = True
        else:
            novas.append(ln)
    if not achou:
        novas.append(f"IXC_DRY_RUN={valor}")
    env_path.write_text("\n".join(novas) + "\n", encoding="utf-8")


_CONN_STATUS_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_CONN_LAST_STATE: Dict[str, Optional[bool]] = {"ixc": None, "telegram": None}
_CONN_LAST_AUDIT_TS: Dict[str, float] = {"ixc": 0.0, "telegram": 0.0}
_CONN_RECENT_FAILS: List[Dict[str, Any]] = []


async def _ping_dominio_ixc() -> Dict[str, Any]:
    """Somente ping TCP ao domínio do IXC (sem chamadas pesadas na API)."""
    import asyncio as _asyncio
    from urllib.parse import urlparse

    if os.environ.get("ONUPILOT_DEMO_MODE") == "1":
        return {"ok": True, "destino": "ixc.demo.local", "porta": 443, "latencia_ms": 2, "erro": None, "modo_demo": True}

    url = (settings.IXC_URL or "").strip()
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme != "http" else 80)
    if not host:
        return {"ok": False, "destino": url or "não configurado", "latencia_ms": None, "erro": "IXC_URL não configurado no .env"}

    if os.environ.get("ONUPILOT_DEMO_MODE") == "1":
        return {"ok": True, "destino": "@onu_pilot_demo_bot", "via": "Simulado", "latencia_ms": 3, "erro": None, "modo_demo": True}

    t0 = time.monotonic()
    try:
        reader, writer = await _asyncio.wait_for(_asyncio.open_connection(host, port), timeout=4.0)
        lat_ms = round((time.monotonic() - t0) * 1000)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return {"ok": True, "destino": host, "porta": port, "latencia_ms": lat_ms, "erro": None}
    except Exception as e:
        return {
            "ok": False,
            "destino": host,
            "porta": port,
            "latencia_ms": None,
            "erro": str(e) or e.__class__.__name__,
        }


async def _ping_telegram(bot) -> Dict[str, Any]:
    """Verifica conectividade com a API do Telegram (get_me ou TCP IPv6/IPv4 api.telegram.org:443)."""
    import asyncio as _asyncio
    import socket as _socket

    if os.environ.get("ONUPILOT_DEMO_MODE") == "1":
        return {"ok": True, "destino": "@onu_pilot_demo_bot", "via": "Simulado", "latencia_ms": 3, "erro": None, "modo_demo": True}

    t0 = time.monotonic()
    if bot is not None:
        try:
            me = await _asyncio.wait_for(bot.get_me(), timeout=6.5)
            lat_ms = round((time.monotonic() - t0) * 1000)
            uname = f"@{me.username}" if getattr(me, "username", None) else "Bot conectado"
            fam_cfg = getattr(getattr(bot, "session", None), "_connector_init", {}).get("family")
            via = "IPv6" if fam_cfg == _socket.AF_INET6 else ("IPv4" if fam_cfg == _socket.AF_INET else "HTTPS")
            return {"ok": True, "destino": uname, "via": via, "latencia_ms": lat_ms, "erro": None}
        except Exception as e:
            err_first = str(e) or e.__class__.__name__
            # Se falhou por rota IPv4 travada numa sessão antiga, tenta fallback direto IPv6 antes de acusar queda
            try:
                import aiohttp as _aiohttp
                t_fb = time.monotonic()
                conn6 = _aiohttp.TCPConnector(family=_socket.AF_INET6)
                async with _aiohttp.ClientSession(connector=conn6, timeout=_aiohttp.ClientTimeout(total=5.0)) as s6:
                    url_me = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/getMe"
                    async with s6.get(url_me) as r6:
                        j6 = await r6.json()
                        if r6.status == 200 and j6.get("ok"):
                            lat_ms = round((time.monotonic() - t_fb) * 1000)
                            uname = f"@{j6['result'].get('username')}" if j6.get("result", {}).get("username") else "Bot conectado"
                            # Corrige também o conector da sessão viva do bot para IPv6
                            sess_obj = getattr(bot, "session", None)
                            if sess_obj is not None and hasattr(sess_obj, "_connector_init"):
                                sess_obj._connector_init["family"] = _socket.AF_INET6
                                sess_obj._should_reset_connector = True
                            return {"ok": True, "destino": uname, "via": "IPv6", "latencia_ms": lat_ms, "erro": None}
            except Exception:
                pass
            return {"ok": False, "destino": "api.telegram.org", "latencia_ms": None, "erro": err_first}

    # Fallback TCP quando rodando sem instância do bot (ex.: testes)
    for fam in (_socket.AF_INET6, _socket.AF_INET):
        try:
            t_tcp = time.monotonic()
            reader, writer = await _asyncio.wait_for(
                _asyncio.open_connection("api.telegram.org", 443, family=fam),
                timeout=3.5,
            )
            lat_ms = round((time.monotonic() - t_tcp) * 1000)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            via = "IPv6" if fam == _socket.AF_INET6 else "IPv4"
            return {"ok": True, "destino": "api.telegram.org", "via": via, "latencia_ms": lat_ms, "erro": None}
        except Exception as e:
            last_err = str(e) or e.__class__.__name__
    return {"ok": False, "destino": "api.telegram.org", "latencia_ms": None, "erro": last_err}


async def _registrar_transicao_conexao(servico: str, resultado: Dict[str, Any], now: float) -> None:
    """Registra na auditoria SHA-256 quando há falha (ou restauração) de conexão com IXC ou Telegram."""
    anterior = _CONN_LAST_STATE.get(servico)
    atual_ok = bool(resultado.get("ok"))
    _CONN_LAST_STATE[servico] = atual_ok

    if not atual_ok:
        # Registra na primeira falha ou a cada 5 min se persistir fora do ar
        if anterior is not False or (now - _CONN_LAST_AUDIT_TS.get(servico, 0.0)) >= 300:
            _CONN_LAST_AUDIT_TS[servico] = now
            ts_str = time.strftime("%Y-%m-%d %H:%M:%S")
            det = f"Falha de conexão com {servico.upper()} ({resultado.get('destino')}): {resultado.get('erro')}"
            _CONN_RECENT_FAILS.insert(0, {"horario": ts_str, "servico": servico.upper(), "erro": resultado.get("erro")})
            del _CONN_RECENT_FAILS[10:]
            try:
                await panel.add_auditoria(f"FALHA_CONEXAO_{servico.upper()}", None, "monitor", det)
            except Exception:
                pass
    elif anterior is False and atual_ok:
        try:
            await panel.add_auditoria(
                f"CONEXAO_RESTAURADA_{servico.upper()}",
                None,
                "monitor",
                f"Conexão com {servico.upper()} ({resultado.get('destino')}) restaurada ({resultado.get('latencia_ms')} ms).",
            )
        except Exception:
            pass


async def api_sistema_status_conexoes(request):
    import asyncio as _asyncio
    forcar = str(request.query.get("forcar") or "").lower() in ("1", "true", "sim")
    alvo = str(request.query.get("alvo") or "ambos").strip().lower()
    now = time.time()

    if alvo == "telegram":
        t_app0 = time.perf_counter()
        db_ms = None
        try:
            async with get_db() as conn:
                await conn.execute("SELECT 1")
            db_ms = round((time.perf_counter() - t_app0) * 1000.0, 2)
        except Exception:
            db_ms = None
        app_ms = round((time.perf_counter() - t_app0) * 1000.0, 2)

        tg_res = await _ping_telegram(request.app.get("bot"))
        await _registrar_transicao_conexao("telegram", tg_res, now)

        prev = _CONN_STATUS_CACHE.get("data") if isinstance(_CONN_STATUS_CACHE.get("data"), dict) else {}
        ixc_prev = prev.get("ixc")
        data_tg = {
            "ok": bool(tg_res["ok"] and (ixc_prev["ok"] if isinstance(ixc_prev, dict) and "ok" in ixc_prev else True)),
            "alvo": "telegram",
            "verificado_em": time.strftime("%H:%M:%S"),
            "app": {"ok": True, "latencia_ms": app_ms, "db_ms": db_ms},
            "ixc": ixc_prev,
            "telegram": tg_res,
            "falhas_recentes": list(_CONN_RECENT_FAILS[:5]),
        }
        if isinstance(ixc_prev, dict):
            _CONN_STATUS_CACHE["ts"] = now
            _CONN_STATUS_CACHE["data"] = data_tg
        return web.json_response(data_tg)

    if not forcar and _CONN_STATUS_CACHE["data"] and (now - _CONN_STATUS_CACHE["ts"]) < 15:
        return web.json_response(_CONN_STATUS_CACHE["data"])

    t_app0 = time.perf_counter()
    db_ms = None
    try:
        async with get_db() as conn:
            await conn.execute("SELECT 1")
        db_ms = round((time.perf_counter() - t_app0) * 1000.0, 2)
    except Exception:
        db_ms = None
    app_ms = round((time.perf_counter() - t_app0) * 1000.0, 2)

    ixc_res, tg_res = await _asyncio.gather(
        _ping_dominio_ixc(),
        _ping_telegram(request.app.get("bot")),
    )
    await _registrar_transicao_conexao("ixc", ixc_res, now)
    await _registrar_transicao_conexao("telegram", tg_res, now)

    geo_sync_info = {}
    try:
        from services import geo_cto as _geo_st
        st_geo = await _geo_st.obter_status_malha()
        geo_sync_info = {
            "total_ctos": st_geo.get("total_ctos", 0),
            "atualizado_em": st_geo.get("ultima_sync") or st_geo.get("atualizado_em"),
        }
    except Exception:
        pass

    fila_info = {"pendentes": 0, "processando": 0}
    try:
        async with get_db() as conn:
            cur_f = await conn.execute(
                "SELECT status, COUNT(*) as c FROM solicitacoes WHERE status IN ('PENDENTE', 'PROCESSANDO') GROUP BY status"
            )
            for row_f in await cur_f.fetchall():
                st_f = str(row_f["status"] or "").upper()
                if st_f == "PENDENTE":
                    fila_info["pendentes"] = int(row_f["c"])
                elif st_f == "PROCESSANDO":
                    fila_info["processando"] = int(row_f["c"])
    except Exception:
        pass

    data = {
        "ok": bool(ixc_res["ok"] and tg_res["ok"]),
        "alvo": "ambos",
        "verificado_em": time.strftime("%H:%M:%S"),
        "app": {"ok": True, "latencia_ms": app_ms, "db_ms": db_ms},
        "ixc": ixc_res,
        "telegram": tg_res,
        "sincronizacoes": {
            "colaboradores": dict(LAST_COLAB_SYNC_INFO),
            "geo_cto": geo_sync_info,
        },
        "fila": fila_info,
        "falhas_recentes": list(_CONN_RECENT_FAILS[:10]),
    }
    _CONN_STATUS_CACHE["ts"] = now
    _CONN_STATUS_CACHE["data"] = data
    return web.json_response(data)


async def api_sistema_modo(request):
    denied = _require_admin(request)
    if denied:
        return denied
    global _MODO_REAL_EXPIRA_EM, _MODO_REAL_MOTIVO, _MODO_REAL_ATIVADO_POR
    body = await _body(request)
    if "dry_run" in body:
        novo_dry = bool(body["dry_run"])
    else:
        modo = str(body.get("modo") or "").strip().lower()
        if modo not in ("simulacao", "real"):
            return web.json_response({"ok": False, "erro": "Informe modo='simulacao' ou modo='real'."}, status=400)
        novo_dry = (modo == "simulacao")

    op = request.get("operador") or "operador"
    motivo = str(body.get("motivo") or "").strip()
    delay_s: Optional[float] = None

    if not novo_dry:
        if len(motivo) < 5:
            return web.json_response(
                {"ok": False, "erro": "Informe o motivo para ativar o Modo Real (mínimo 5 caracteres)."},
                status=400,
            )
        senha = str(body.get("senha") or "")
        if not await _verificar_senha_usuario(op, senha):
            try:
                await panel.add_auditoria(
                    "ACESSO_NEGADO",
                    None,
                    op,
                    f"Reconfirmação de senha inválida ao tentar ativar Modo Real (ip={request.remote})",
                )
            except Exception:
                pass
            return web.json_response(
                {"ok": False, "erro": "Senha inválida. Reconfirme sua senha de administrador para ativar o Modo Real."},
                status=403,
            )
        rev_min = body.get("reverter_em_minutos")
        rev_hrs = body.get("reverter_em_horas")
        if rev_min is not None and str(rev_min).strip() != "":
            try:
                m_val = float(rev_min)
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "erro": "reverter_em_minutos inválido."}, status=400)
            if m_val < 0 or m_val > 4320:
                return web.json_response({"ok": False, "erro": "reverter_em_minutos deve estar entre 0 e 4320."}, status=400)
            delay_s = m_val * 60.0 if m_val > 0 else None
        elif rev_hrs is not None and str(rev_hrs).strip() != "":
            try:
                h_val = float(rev_hrs)
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "erro": "reverter_em_horas inválido."}, status=400)
            if h_val < 0 or h_val > 72:
                return web.json_response({"ok": False, "erro": "reverter_em_horas deve estar entre 0 e 72."}, status=400)
            delay_s = h_val * 3600.0 if h_val > 0 else None

    antes_str = "SIMULACAO" if settings.IXC_DRY_RUN else "REAL"
    depois_str = "SIMULACAO" if novo_dry else "REAL"
    settings.IXC_DRY_RUN = novo_dry
    try:
        _persistir_ixc_dry_run_env(novo_dry)
    except Exception as e:
        logger.warning("Não foi possível persistir IXC_DRY_RUN no .env: %s", e)

    if novo_dry:
        _cancelar_timer_modo_real()
        _MODO_REAL_EXPIRA_EM = None
        _MODO_REAL_MOTIVO = ""
        _MODO_REAL_ATIVADO_POR = ""
    else:
        _MODO_REAL_MOTIVO = motivo
        _MODO_REAL_ATIVADO_POR = op
        if delay_s:
            _MODO_REAL_EXPIRA_EM = time.time() + delay_s
            _agendar_reversao_modo_real(delay_s)
        else:
            _cancelar_timer_modo_real()
            _MODO_REAL_EXPIRA_EM = None

    detalhe = f"Modo IXC alterado pelo painel: {antes_str} → {depois_str}"
    if not novo_dry:
        detalhe += f" | motivo: {motivo}"
        if delay_s:
            detalhe += f" | reversão automática em {round(delay_s / 60.0, 1)} min"
    await panel.add_auditoria(
        "ALTERAR_MODO_IXC",
        None,
        op,
        detalhe,
        antes={"IXC_DRY_RUN": antes_str == "SIMULACAO"},
        depois={"IXC_DRY_RUN": novo_dry, "motivo": motivo or None, "expira_em": _MODO_REAL_EXPIRA_EM},
        modo="SIMULADO" if novo_dry else "REAL",
    )
    return web.json_response({
        "ok": True,
        "modo": "simulacao" if novo_dry else "real",
        "dry_run": novo_dry,
        "motivo": _MODO_REAL_MOTIVO,
        "expira_em": _MODO_REAL_EXPIRA_EM,
    })


async def _maybe_await(val: Any) -> Any:
    if inspect.isawaitable(val):
        return await val
    return val


def _default_politicas_operacionais() -> Dict[str, Any]:
    return {
        "onu_antiga_ausente": "inferir_ixc_confirmar",
        "incompleta_para_fila_assistida": True,
        "detectar_intencao_composta": True,
        "usar_id_cliente_topo": True,
        "limiar_ocorrencias_proposta": 2,
        "mapa_cto_avulso_habilitado": True,
        "gatilhos_mapa_cto": [
            "mapa das ctos",
            "mapa de ctos",
            "mapa de cto",
            "mapa cto",
            "mapa das caixas",
            "mapa de caixa",
            "enviar o mapa",
            "encaminhar um mapa",
            "manda o mapa",
            "mandar o mapa",
            "/mapa",
        ],
        "gatilhos_troca_ont_observacao": [
            "trocar o equipamento",
            "trocar equipamento",
            "troca de equipamento",
            "trocar onu",
            "trocar ont",
            "troca de onu",
            "troca de ont",
            "piscando los",
            "aparelho queimado",
            "equipamento queimado",
            "onu queimada",
            "ont queimada",
        ],
    }


def _obter_politicas_atuais() -> Dict[str, Any]:
    try:
        from services import rules
        fn = getattr(rules, "get_politicas_operacionais", None)
        if callable(fn):
            return dict(fn())
    except Exception as e:
        logger.debug("Fallback de políticas operacionais: %s", e)
    return _default_politicas_operacionais()


def _get_kb_llm():
    try:
        from services import kb_llm
        return kb_llm
    except Exception as e:
        logger.debug("Módulo services.kb_llm indisponível: %s", e)
        return None


async def api_sistema_politicas_get(request):
    return web.json_response({
        "ok": True,
        "politicas": _obter_politicas_atuais(),
    })


async def api_sistema_politicas_post(request):
    from services import rules
    op = request.get("operador") or "operador"
    body = await _body(request)
    antes = _obter_politicas_atuais()
    fn = getattr(rules, "save_politicas_operacionais", None)
    if not callable(fn):
        return web.json_response(
            {"ok": False, "erro": "Função save_politicas_operacionais indisponível em services.rules."},
            status=501,
        )
    try:
        novas = await _maybe_await(fn(body))
    except (ValueError, TypeError) as e:
        return web.json_response({"ok": False, "erro": str(e)}, status=400)
    except Exception as e:
        logger.warning("Erro ao salvar políticas operacionais: %s", e)
        return web.json_response({"ok": False, "erro": str(e)}, status=400)

    await panel.add_auditoria(
        "ALTERAR_POLITICAS",
        None,
        op,
        "Políticas operacionais de blindagem atualizadas pelo painel web",
        antes=antes,
        depois=novas,
    )
    return web.json_response({"ok": True, "politicas": novas})


async def _sincronizar_passos_db(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    fn = getattr(panel, "listar_passos_solicitacao", None)
    if not callable(fn):
        return items
    for s in items:
        try:
            db_passos = await fn(s["id"])
            if not db_passos:
                continue
            s["passos"] = db_passos
            plano = (s.get("resolucao") or {}).get("plano")
            if isinstance(plano, dict) and isinstance(plano.get("passos"), list):
                por_cod = {p.get("codigo"): p for p in db_passos if p.get("codigo")}
                for p in plano["passos"]:
                    db_p = por_cod.get(p.get("codigo"))
                    if db_p:
                        p["status"] = db_p.get("status", p.get("status"))
                        if db_p.get("detalhe"):
                            p["detalhe"] = db_p["detalhe"]
                        if db_p.get("antes_json") and not p.get("antes"):
                            p["antes_json"] = db_p["antes_json"]
                        if db_p.get("depois_json") and not p.get("depois"):
                            p["depois_json"] = db_p["depois_json"]
        except Exception:
            pass
    return items


async def api_state(request):
    await _verificar_expiracao_modo_real()
    after = int(request.query.get("after_msg", 0) or 0)
    pendentes = list(await panel.list_solicitacoes("PENDENTE"))
    try:
        for st_extra in ("PROCESSANDO", "EM_EXECUCAO", "PLANEJADA", "FALHA_PARCIAL"):
            extras = await panel.list_solicitacoes(st_extra)
            ids_vistos = {s.get("id") for s in pendentes}
            for s in (extras or []):
                if s.get("id") not in ids_vistos:
                    pendentes.append(s)
    except Exception:
        pass
    await _sincronizar_passos_db(pendentes)
    return web.json_response({
        "modo": "simulacao" if settings.IXC_DRY_RUN else "real",
        "modo_real_expira_em": _MODO_REAL_EXPIRA_EM if not settings.IXC_DRY_RUN else None,
        "modo_real_motivo": _MODO_REAL_MOTIVO if not settings.IXC_DRY_RUN else "",
        "stats": await panel.stats(),
        "mensagens": await panel.list_mensagens(100, after),
        "pendentes": pendentes,
    })


async def api_solicitacoes(request):
    items = await panel.list_solicitacoes(request.query.get("status") or None)
    await _sincronizar_passos_db(items)
    return web.json_response(items)


async def api_auditoria(request):
    return web.json_response(await panel.list_auditoria())


async def api_auditoria_integridade(request):
    fn = getattr(panel, "verificar_integridade_auditoria", None)
    if callable(fn):
        res = await fn()
    else:
        rows = await panel.list_auditoria(1000)
        res = {"integro": True, "total_verificados": len(rows), "falha_id": None}
    return web.json_response(res)


async def api_auditoria_csv(request):
    rows = await panel.list_auditoria(1000)
    cols = [
        "id", "criado_em", "evento", "solicitacao_id", "ator",
        "modo", "detalhe", "antes_json", "depois_json", "hash_atual",
    ]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(cols)
    for r in (rows or []):
        writer.writerow([_sanitize_csv_cell(r.get(c)) for c in cols])
    return web.Response(
        text=buf.getvalue(),
        content_type="text/csv",
        charset="utf-8",
        headers={"Content-Disposition": 'attachment; filename="auditoria.csv"'},
    )


async def _body(request) -> dict:
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:
        return {}


async def api_aprovar(request):
    await _verificar_expiracao_modo_real()
    sid = int(request.match_info["id"])
    body = await _body(request)
    denied = await _exigir_perm_destrutivo_se_necessario(request, sid, body)
    if denied is not None:
        return denied
    res = await provisioning.aprovar(request.app["bot"], sid, request["operador"], body)
    return web.json_response(res, status=200 if res["ok"] else 409)


async def api_retomar(request):
    await _verificar_expiracao_modo_real()
    sid = int(request.match_info["id"])
    body = await _body(request)
    denied = await _exigir_perm_destrutivo_se_necessario(request, sid, body)
    if denied is not None:
        return denied
    fn = getattr(provisioning, "retomar", None)
    if callable(fn):
        res = await fn(request.app["bot"], sid, request["operador"], body)
    else:
        res = await provisioning.aprovar(request.app["bot"], sid, request["operador"], body)
    return web.json_response(res, status=200 if res.get("ok") else 409)


async def api_manual(request):
    sid = int(request.match_info["id"])
    body = await _body(request)
    obs = str(body.get("observacao", ""))
    fn = getattr(provisioning, "marcar_manual", None)
    if callable(fn):
        res = await fn(request.app["bot"], sid, request["operador"], obs)
    else:
        sol = await panel.get_solicitacao(sid)
        if not sol:
            res = {"ok": False, "erro": "Solicitação não encontrada"}
        else:
            resumo = f"Concluído manualmente por {request['operador']}" + (f": {obs}" if obs else "")
            await panel.finalizar_solicitacao(sid, "SUCESSO", resumo)
            await panel.add_auditoria("MANUAL_CONCLUIDO", sid, request["operador"], resumo)
            res = {"ok": True, "resultado": resumo}
    return web.json_response(res, status=200 if res.get("ok") else 409)


async def api_reconsultar(request):
    sid = int(request.match_info["id"])
    sol = await panel.get_solicitacao(sid)
    if not sol or sol["status"] not in ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"):
        return web.json_response({"ok": False, "erro": "Solicitação não está pendente"}, status=409)
    try:
        await provisioning.preparar(sid, request["operador"], forcar_consulta_olt=True)
    except TypeError:
        await provisioning.preparar(sid, request["operador"])
    return web.json_response({"ok": True})


async def api_autenticacao(request):
    sid = int(request.match_info["id"])
    body = await _body(request)
    auth = str(body.get("autenticacao") or "").strip()
    res = await provisioning.definir_autenticacao(sid, auth, request["operador"])
    return web.json_response(res, status=200 if res.get("ok") else 400)



async def api_contrato(request):
    sid = int(request.match_info["id"])
    body = await _body(request)
    id_contrato = str(body.get("id_contrato") or "").strip()
    res = await provisioning.definir_contrato(sid, id_contrato, request["operador"])
    return web.json_response(res, status=200 if res.get("ok") else 400)



async def api_ixc_caixas_ftth(request):
    termo = (request.query.get("q") or "").strip()
    try:
        try:
            brutas = await provisioning.ixc_client.listar_caixas_ftth(termo or None, limit=50)
        except TypeError:
            brutas = await provisioning.ixc_client.listar_caixas_ftth(termo or None)
    except Exception as e:
        logger.warning("Erro ao consultar caixas FTTH no IXC (q=%r): %s", termo, e)
        return web.json_response(
            {
                "ok": False,
                "caixas": [],
                "erro": f"Não foi possível consultar caixas FTTH no IXC: {e}",
            },
            status=200,
        )

    caixas: List[Dict[str, str]] = []
    vistos: set[str] = set()
    for c in (brutas or []):
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id") or "").strip()
        desc = str(c.get("descricao") or c.get("nome") or "").strip()
        cap = str(c.get("capacidade") or c.get("qtd_portas") or c.get("portas") or "").strip()
        chave = cid or desc
        if not chave or chave in vistos:
            continue
        vistos.add(chave)
        caixas.append({
            "id": cid,
            "descricao": desc,
            "capacidade": cap,
        })
        if len(caixas) >= 50:
            break

    return web.json_response({"ok": True, "caixas": caixas})


async def api_caixa_porta(request):
    sid = int(request.match_info["id"])
    body = await _body(request)
    id_caixa_ftth = str(body.get("id_caixa_ftth") or "").strip()
    cto_descricao = str(body.get("cto_descricao") or "").strip()
    porta = str(body.get("porta") or "").strip()
    fn = getattr(provisioning, "definir_caixa_porta", None)
    if not callable(fn):
        return web.json_response(
            {"ok": False, "erro": "Função definir_caixa_porta indisponível no serviço de provisionamento."},
            status=501,
        )
    res = await fn(
        request.app.get("bot"),
        sid,
        request["operador"],
        id_caixa_ftth=id_caixa_ftth,
        cto_descricao=cto_descricao,
        porta=porta,
    )
    return web.json_response(res, status=200 if res.get("ok") else 400)



async def api_solicitacao_corrigir(request):
    try:
        sid = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "erro": "ID de solicitação inválido."}, status=400)
    body = await _body(request)
    op = request.get("operador") or "operador"
    fn = getattr(provisioning, "corrigir_solicitacao", None)
    if not callable(fn):
        return web.json_response(
            {"ok": False, "erro": "Função corrigir_solicitacao indisponível no serviço de provisionamento."},
            status=501,
        )
    try:
        res = await fn(request.app.get("bot"), sid, op, body)
    except ValueError as e:
        return web.json_response({"ok": False, "erro": str(e)}, status=400)
    return web.json_response(res, status=200 if res.get("ok") else 400)



async def api_config(request):
    from services.templates import load_config
    return web.json_response(load_config())


async def api_templates_list(request):
    from services.templates import load_config, TEMPLATE_VARIAVEIS, gerar_modelo_telegram
    cfg = load_config()
    modelos = {k: gerar_modelo_telegram(k) for k in cfg}
    return web.json_response({"servicos": cfg, "variaveis": TEMPLATE_VARIAVEIS, "modelos": modelos})


async def api_templates_save(request):
    from services.templates import load_config, save_service_template, gerar_modelo_telegram
    tipo = request.match_info["tipo"]
    body = await _body(request)
    cfg_antes = load_config().get(tipo)
    if not cfg_antes:
        return web.json_response({"ok": False, "erro": f"Serviço '{tipo}' não encontrado."}, status=404)
    try:
        novo = save_service_template(tipo, body)
    except Exception as e:
        return web.json_response({"ok": False, "erro": str(e)}, status=400)
    await panel.add_auditoria(
        "EDITAR_TEMPLATE",
        None,
        request["operador"],
        f"Template do serviço '{tipo}' ({novo.get('rotulo')}) atualizado",
        antes={"template": cfg_antes.get("template"), "habilitado": cfg_antes.get("habilitado")},
        depois={"template": novo.get("template"), "habilitado": novo.get("habilitado")},
    )
    return web.json_response({"ok": True, "servico": novo, "modelo": gerar_modelo_telegram(tipo)})


async def api_templates_testar(request):
    from services.templates import parse_servico, load_config
    from services.learning import detectar_sugestao_aprendizado
    body = await _body(request)
    texto = str(body.get("texto") or "")
    res = parse_servico(texto)
    if not res:
        sug = detectar_sugestao_aprendizado(texto, None, load_config())
        return web.json_response({
            "ok": False,
            "reconhecido": False,
            "erro": "Mensagem não reconhecida como solicitação de serviço.",
            "sugestao_aprendizado": sug,
        })
    sug = detectar_sugestao_aprendizado(texto, res, load_config()) if res.faltando else None
    return web.json_response({
        "ok": True,
        "reconhecido": True,
        "dados": res.model_dump(),
        "sugestao_aprendizado": sug,
    })


# ==========================================================
# Aprendizado Inteligente de Mensagens & Regras do Parser
# ==========================================================
TIPOS_REGRA_APRENDIZADO = {
    "sinonimo_servico",
    "sinonimo_rotulo",
    "alias_taxa",
    "gatilho_troca_ont",
    "alias_caixa_ftth",
    "ignorar_ruido",
}


async def api_aprendizado_listar(request):
    from database import learning as learning_db
    status = request.query.get("status") or "PENDENTE"
    estagio_filtro = (request.query.get("estagio") or "").strip().upper()
    amostras = await learning_db.listar_amostras(status=status)
    if estagio_filtro and estagio_filtro != "TODOS":
        amostras = [
            a for a in amostras
            if str(a.get("estagio") or "OBSERVADA").upper() == estagio_filtro
        ]
    versoes: List[Dict[str, Any]] = []
    fn_versoes = getattr(learning_db, "listar_versoes", None)
    if callable(fn_versoes):
        try:
            versoes = await _maybe_await(fn_versoes(limit=10))
        except Exception:
            versoes = []
    kb_llm = _get_kb_llm()
    llm_status: Optional[Dict[str, Any]] = None
    if kb_llm and callable(getattr(kb_llm, "obter_status_kb_llm", None)):
        try:
            llm_status = await _maybe_await(kb_llm.obter_status_kb_llm())
        except Exception:
            llm_status = None
    return web.json_response({
        "ok": True,
        "amostras": amostras,
        "regras": await learning_db.listar_regras(),
        "metricas": await learning_db.metricas_aprendizado(),
        "versoes": versoes,
        "llm_status": llm_status,
    })


async def api_aprendizado_aprender(request):
    from database import learning as learning_db
    from services import learning as learning_svc
    body = await _body(request)
    tipo_regra = str(body.get("tipo_regra") or "").strip()
    origem = str(body.get("origem") or "").strip()
    destino = str(body.get("destino") or "").strip()
    amostra_id = body.get("amostra_id")
    exemplo_texto = str(body.get("exemplo_texto") or "").strip()

    if not tipo_regra or not origem:
        return web.json_response({"ok": False, "erro": "Informe o tipo de regra e o termo de origem."}, status=400)
    if tipo_regra not in TIPOS_REGRA_APRENDIZADO:
        return web.json_response({"ok": False, "erro": f"Tipo de regra inválido: {tipo_regra}."}, status=400)
    if tipo_regra == "ignorar_ruido" and not destino:
        destino = "ruido"
    elif tipo_regra == "gatilho_troca_ont" and not destino:
        destino = "troca_ont"
    elif tipo_regra not in ("ignorar_ruido", "gatilho_troca_ont") and not destino:
        return web.json_response({"ok": False, "erro": "Informe o campo, serviço ou ID de destino."}, status=400)

    # Teste de regressão automático contra o corpus de ouro antes de ativar
    reg = learning_svc.executar_teste_regressao(tipo_regra, origem, destino)
    if not reg["aprovado"] and not bool(body.get("forcar", False)):
        return web.json_response({
            "ok": False,
            "erro": "Regra bloqueada pelo teste de regressão automático (quebraria padrões já validados).",
            "regressao": reg,
        }, status=409)

    try:
        regra = await learning_db.salvar_regra(
            tipo_regra, origem, destino, request["operador"], exemplo_texto=exemplo_texto
        )
    except ValueError as e:
        return web.json_response({"ok": False, "erro": str(e)}, status=400)

    if amostra_id:
        try:
            await learning_db.marcar_amostra(int(amostra_id), "APRENDIDA", request["operador"])
        except Exception:
            pass

    await panel.add_auditoria(
        "APRENDER_REGRA_PARSER",
        None,
        request["operador"],
        f"Regra aprendida ({tipo_regra}): '{origem}' -> '{destino or 'ruido'}' (regressão: {reg['total_casos']} OK)",
        depois=regra,
    )
    return web.json_response({"ok": True, "regra": regra, "regressao": reg})


async def api_aprendizado_simular_decisao(request):
    """Simulador ponta-a-ponta (Dry-Run) sem escrita no IXC ou banco operacional."""
    body = await _body(request)
    texto = str(body.get("texto") or "").strip()
    if not texto:
        return web.json_response({"ok": False, "erro": "Informe o texto da solicitação para simular."}, status=400)

    from services import templates as tpl_svc, rules as rules_svc
    from database.models import get_tecnico_by_telegram_id, verificar_escopo_colaborador

    etapas = []
    dados = tpl_svc.parse_servico(texto)
    if not dados:
        etapas.append({"etapa": "1. Parser", "status": "BLOQUEADO", "detalhe": "Mensagem não reconhecida pelos padrões/KB."})
        return web.json_response({
            "ok": True,
            "veredito": "RECUSARIA / NÃO RECONHECIDO",
            "cor": "bad",
            "etapas": etapas,
        })

    etapas.append({
        "etapa": "1. Parser",
        "status": "OK" if not dados.faltando else "ATENCAO",
        "detalhe": f"Tipo: {dados.rotulo} · Cliente: {dados.nome or '—'} · CTO: {dados.cto or '—'} · Faltando: {', '.join(dados.faltando) or 'nenhum'}",
    })

    # 2. Escopo / Janela / Titularidade
    tg_id_raw = body.get("telegram_id")
    escopo_ok = True
    motivo_escopo = "Simulação genérica (sem técnico selecionado)"
    if tg_id_raw not in (None, "", 0, "0"):
        try:
            tec = await get_tecnico_by_telegram_id(int(tg_id_raw))
            if not tec:
                escopo_ok = False
                motivo_escopo = f"Telegram ID {tg_id_raw} sem vínculo ativo"
            elif not tec.get("permissao") or tec.get("permissao_expirada"):
                escopo_ok = False
                motivo_escopo = "Técnico sem permissão ativa ou expirada"
            else:
                escopo_ok, motivo_escopo = verificar_escopo_colaborador(
                    tec,
                    dados.tipo,
                    cto=dados.cto,
                    os_tecnico_id=str(body.get("os_tecnico_id") or "").strip() or None,
                )
                if escopo_ok:
                    motivo_escopo = f"Permitido para {tec.get('nome')}"
        except Exception as exc_t:
            escopo_ok = False
            motivo_escopo = str(exc_t)
    etapas.append({"etapa": "2. Escopo & Janela", "status": "OK" if escopo_ok else "ATENCAO", "detalhe": motivo_escopo})

    # 3. Geo-CTO (opcional)
    lat_r, lon_r = body.get("latitude"), body.get("longitude")
    if lat_r not in (None, "") and lon_r not in (None, ""):
        try:
            from services import geo_cto
            busca = await geo_cto.buscar_caixas_proximas(float(lat_r), float(lon_r), limite=3)
            caixas = busca.get("caixas") or []
            if caixas:
                etapas.append({
                    "etapa": "3. Geo-CTO",
                    "status": "OK",
                    "detalhe": f"{len(caixas)} CTO(s) próximas (mais próxima: {caixas[0].get('codigo_erp')} a {caixas[0].get('distancia_metros')}m)",
                })
            else:
                etapas.append({"etapa": "3. Geo-CTO", "status": "ATENCAO", "detalhe": "Nenhuma CTO encontrada num raio de 600m"})
        except Exception as exc_g:
            etapas.append({"etapa": "3. Geo-CTO", "status": "ATENCAO", "detalhe": str(exc_g)})
    else:
        etapas.append({"etapa": "3. Geo-CTO", "status": "INFO", "detalhe": "Coordenadas GPS não informadas na simulação"})

    # 4. Regras de Decisão
    pol = rules_svc.get_politicas_operacionais()
    if dados.faltando and not pol.get("incompleta_para_fila_assistida", True):
        veredito = "RECUSARIA NO TELEGRAM"
        cor = "bad"
        mot_dec = f"Campos faltantes ({', '.join(dados.faltando)}) com fila assistida desativada."
    elif dados.faltando or not escopo_ok or dados.nivel_confianca in ("revisao", "incompleto"):
        veredito = "CAIRIA NA FILA MANUAL (REVISÃO ASSISTIDA)"
        cor = "warn"
        mot_dec = "Exige conferência do operador da central antes de gravar no IXC."
    else:
        veredito = "APROVARIA AUTOMÁTICO (ZERO-TOUCH / 1-CLIQUE)"
        cor = "ok"
        mot_dec = "Todos os campos obrigatórios, escopo e confiança validados."
    etapas.append({"etapa": "4. Motor de Regras", "status": "OK" if cor == "ok" else "ATENCAO", "detalhe": mot_dec})

    return web.json_response({
        "ok": True,
        "veredito": veredito,
        "cor": cor,
        "etapas": etapas,
    })


async def api_aprendizado_simular(request):
    from services import learning as learning_svc
    body = await _body(request)
    tipo_regra = str(body.get("tipo_regra") or "").strip()
    origem = str(body.get("origem") or "").strip()
    destino = str(body.get("destino") or "").strip()

    if not tipo_regra or not origem:
        return web.json_response({"ok": False, "erro": "Informe tipo_regra e origem para simular."}, status=400)
    if tipo_regra not in TIPOS_REGRA_APRENDIZADO:
        return web.json_response({"ok": False, "erro": f"Tipo de regra inválido: {tipo_regra}."}, status=400)
    if tipo_regra == "ignorar_ruido" and not destino:
        destino = "ruido"
    elif tipo_regra == "gatilho_troca_ont" and not destino:
        destino = "troca_ont"
    elif tipo_regra not in ("ignorar_ruido", "gatilho_troca_ont") and not destino:
        return web.json_response({"ok": False, "erro": "Informe o destino da regra para simular."}, status=400)

    msgs = await panel.list_mensagens(100)
    historico_textos = [
        str(m.get("texto") or "")
        for m in (msgs or [])
        if isinstance(m, dict) and str(m.get("texto") or "").strip()
    ]
    fn_sim = getattr(learning_svc, "executar_shadow_replay", None)
    if callable(fn_sim):
        sim = await _maybe_await(fn_sim(tipo_regra, origem, destino, historico_textos))
    else:
        reg = learning_svc.executar_teste_regressao(tipo_regra, origem, destino)
        falhas_reg = list(reg.get("falhas") or [])
        sim = {
            "aprovado": reg.get("aprovado", False),
            "total_casos": reg.get("total_casos", 0),
            "recuperadas_do_historico": 0,
            "regressoes": len(falhas_reg),
            "falhas": falhas_reg,
            "exemplos_recuperados": [],
        }
    return web.json_response({"ok": True, "simulacao": sim})


async def api_aprendizado_exportar(request):
    from database import learning as learning_db
    fn_exp = getattr(learning_db, "exportar_base_conhecimento", None)
    if callable(fn_exp):
        dados_kb = await _maybe_await(fn_exp())
    else:
        dados_kb = {"regras": await learning_db.listar_regras()}
    if not isinstance(dados_kb, dict):
        dados_kb = {"dados": dados_kb}
    politicas = dados_kb.get("politicas_operacionais") or _obter_politicas_atuais()
    payload = {
        "ok": True,
        **dados_kb,
        "politicas_operacionais": politicas,
    }
    return web.json_response(payload)


async def api_aprendizado_importar(request):
    from database import learning as learning_db
    from services import rules
    op = request.get("operador") or "operador"
    body = await _body(request)
    if not body:
        return web.json_response({"ok": False, "erro": "Payload de importação vazio ou inválido."}, status=400)

    fn_imp = getattr(learning_db, "importar_base_conhecimento", None)
    if not callable(fn_imp):
        return web.json_response(
            {"ok": False, "erro": "Função importar_base_conhecimento indisponível."},
            status=501,
        )
    try:
        resumo = await _maybe_await(fn_imp(body, op))
    except (ValueError, TypeError) as e:
        return web.json_response({"ok": False, "erro": str(e)}, status=400)

    if isinstance(body.get("politicas_operacionais"), dict):
        fn_pol = getattr(rules, "save_politicas_operacionais", None)
        if callable(fn_pol):
            try:
                await _maybe_await(fn_pol(body["politicas_operacionais"]))
            except Exception as e:
                logger.warning("Aviso ao importar politicas_operacionais: %s", e)

    res_dict = resumo if isinstance(resumo, dict) else {"resumo": resumo}
    await panel.add_auditoria(
        "IMPORTAR_BASE_CONHECIMENTO",
        None,
        op,
        "Base de Conhecimento importada via arquivo JSON pelo painel web",
        depois=res_dict,
    )
    return web.json_response({"ok": True, "resumo": resumo, **res_dict})


async def api_aprendizado_versoes(request):
    from database import learning as learning_db
    try:
        limit = max(1, min(100, int(request.query.get("limit", 20) or 20)))
    except ValueError:
        limit = 20
    fn_ver = getattr(learning_db, "listar_versoes", None)
    versoes = await _maybe_await(fn_ver(limit=limit)) if callable(fn_ver) else []
    return web.json_response({"ok": True, "versoes": versoes})


async def api_aprendizado_rollback(request):
    from database import learning as learning_db
    try:
        vid = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "erro": "ID de versão inválido."}, status=400)
    op = request.get("operador") or "operador"
    fn_rb = getattr(learning_db, "rollback_versao", None)
    if not callable(fn_rb):
        return web.json_response(
            {"ok": False, "erro": "Função rollback_versao indisponível."},
            status=501,
        )
    try:
        res = await _maybe_await(fn_rb(vid, op))
    except ValueError as e:
        return web.json_response({"ok": False, "erro": str(e)}, status=404)

    if not res or (isinstance(res, dict) and res.get("ok") is False):
        erro_msg = res.get("erro") if isinstance(res, dict) else f"Versão #{vid} não encontrada."
        return web.json_response({"ok": False, "erro": erro_msg or "Falha no rollback."}, status=404)

    res_dict = res if isinstance(res, dict) else {"versao_id": vid, "restaurado": bool(res)}
    await panel.add_auditoria(
        "ROLLBACK_BASE_CONHECIMENTO",
        None,
        op,
        f"Rollback da Base de Conhecimento executado para a versão #{vid}",
        depois=res_dict,
    )
    return web.json_response({"ok": True, "versao_id": vid, **res_dict})


async def api_aprendizado_llm_status(request):
    kb_llm = _get_kb_llm()
    if kb_llm and callable(getattr(kb_llm, "obter_status_kb_llm", None)):
        st = await _maybe_await(kb_llm.obter_status_kb_llm())
        if isinstance(st, dict):
            return web.json_response({"ok": True, **st})
    provider = str(getattr(settings, "KB_LLM_PROVIDER", "off") or "off").strip().lower()
    return web.json_response({
        "ok": True,
        "provider": provider,
        "habilitado": provider not in ("", "off", "none", "false", "0"),
        "modelo": str(getattr(settings, "KB_LLM_MODEL", "qwen2.5:3b") or ""),
        "base_url": str(getattr(settings, "KB_LLM_BASE_URL", "http://127.0.0.1:11434") or ""),
        "kb_db_path": str(getattr(settings, "KB_DATABASE_PATH", "data/knowledge_base.db") or "data/knowledge_base.db"),
        "air_gap": True,
        "pii_anonimizado": True,
    })


async def api_aprendizado_llm_testar(request):
    kb_llm = _get_kb_llm()
    if not kb_llm or not callable(getattr(kb_llm, "testar_conexao_kb_llm", None)):
        return web.json_response({
            "ok": False,
            "provider": str(getattr(settings, "KB_LLM_PROVIDER", "off") or "off"),
            "erro": "Adaptador services.kb_llm não está disponível.",
        })
    res = await _maybe_await(kb_llm.testar_conexao_kb_llm())
    if isinstance(res, dict):
        return web.json_response({"ok": bool(res.get("ok", False)), **res})
    return web.json_response({"ok": bool(res), "resultado": res})


async def api_aprendizado_llm_analisar(request):
    try:
        amostra_id = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "erro": "ID de amostra inválido."}, status=400)
    kb_llm = _get_kb_llm()
    if not kb_llm or not callable(getattr(kb_llm, "analisar_amostra_kb_llm", None)):
        return web.json_response({
            "ok": False,
            "erro": "Motor IA da Base de Conhecimento indisponível ou desligado.",
        })
    op = request.get("operador") or "operador"
    res = await _maybe_await(kb_llm.analisar_amostra_kb_llm(amostra_id))
    res_dict = res if isinstance(res, dict) else {"ok": bool(res), "resultado": res}
    if res_dict.get("ok"):
        try:
            await panel.add_auditoria(
                "ANALISAR_AMOSTRA_LLM",
                None,
                op,
                f"Amostra #{amostra_id} analisada pelo Motor IA isolado (PII anonimizado)",
                depois={"amostra_id": amostra_id, "propostas": len(res_dict.get("propostas") or [])},
            )
        except Exception:
            pass
    return web.json_response(res_dict, status=200 if res_dict.get("ok") else 400)


async def api_aprendizado_ignorar(request):
    from database import learning as learning_db
    amostra_id = int(request.match_info["id"])
    body = await _body(request)
    amostra = await learning_db.get_amostra(amostra_id)
    if not amostra:
        return web.json_response({"ok": False, "erro": "Amostra não encontrada."}, status=404)
    await learning_db.marcar_amostra(amostra_id, "IGNORADA", request["operador"])
    if bool(body.get("bloquear_ruido", False)):
        try:
            await learning_db.salvar_regra(
                "ignorar_ruido", amostra["texto"][:80], "ruido", request["operador"], exemplo_texto=amostra["texto"]
            )
        except Exception:
            pass
    return web.json_response({"ok": True})


async def api_aprendizado_toggle_regra(request):
    from database import learning as learning_db
    regra_id = int(request.match_info["id"])
    body = await _body(request)
    ativa = bool(body.get("ativa", False))
    regra = await learning_db.alternar_regra(regra_id, ativa)
    if not regra:
        return web.json_response({"ok": False, "erro": "Regra não encontrada."}, status=404)
    await panel.add_auditoria(
        "ATIVAR_REGRA_PARSER" if ativa else "REVOGAR_REGRA_PARSER",
        None,
        request["operador"],
        f"Regra #{regra_id} ({regra['tipo_regra']}: '{regra['origem']}' -> '{regra['destino']}') {'ativada' if ativa else 'desativada'}",
    )
    return web.json_response({"ok": True, "regra": regra})


async def api_aprendizado_remover_regra(request):
    from database import learning as learning_db
    regra_id = int(request.match_info["id"])
    ok = await learning_db.remover_regra(regra_id)
    if not ok:
        return web.json_response({"ok": False, "erro": "Regra não encontrada."}, status=404)
    await panel.add_auditoria(
        "REMOVER_REGRA_PARSER",
        None,
        request["operador"],
        f"Regra aprendida #{regra_id} removida",
    )
    return web.json_response({"ok": True})


# ==========================================================
# Visão ADM: Equipamentos a Subir, Agenda do Dia & Recibo
# ==========================================================
async def api_adm_equipamentos_a_subir(request):
    forcar = str(request.query.get("forcar") or "").lower() in ("1", "true", "sim")
    data = await adm_service.listar_equipamentos_a_subir(forcar_consulta=forcar, nao_bloqueante=True)
    return web.json_response(data)


async def api_adm_autorizar(request):
    body = await _body(request)
    res = await adm_service.autorizar_via_adm(request.app["bot"], request["operador"], body)
    return web.json_response(res, status=200 if res.get("ok") else 409)


async def api_adm_agenda_do_dia(request):
    q = request.query
    data = await adm_service.listar_agenda_do_dia(
        data_iso=q.get("data") or None,
        operador=q.get("operador") or None,
        tecnico=q.get("tecnico") or None,
        status_potencia=q.get("status_potencia") or None,
    )
    return web.json_response(data)


async def api_adm_auditoria_verificar(request):
    return await api_auditoria_integridade(request)


async def api_adm_auditoria_recibo(request):
    sid = int(request.match_info["id"])
    recibo = await adm_service.gerar_recibo_auditoria(sid)
    if not recibo:
        return web.json_response({"ok": False, "erro": "Solicitação não encontrada."}, status=404)
    return web.json_response({"ok": True, "recibo": recibo})


# ==========================================================
# Dashboard Executiva Admin-Only: KPIs, Erros & Adaptação
# ==========================================================
_KPI_IXC_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}


async def _coletar_insights_ixc_kpi(forcar: bool = False) -> Dict[str, Any]:
    """Consulta leve e com cache (60s) ao IXC para Agenda do Dia e CTOs >= 80% ocupadas."""
    import time as _time
    from datetime import datetime as _dt
    now = _time.monotonic()
    if not forcar and _KPI_IXC_CACHE["data"] is not None and (now - _KPI_IXC_CACHE["ts"]) < 60.0:
        return _KPI_IXC_CACHE["data"]

    vazio = {
        "disponivel": False,
        "agenda_ixc": {"os_abertas_hoje": 0, "os_concluidas_central_hoje": 0, "taxa_aderencia_pct": None},
        "ctos_lotacao": [],
        "atualizado_em": _dt.now().strftime("%H:%M:%S"),
    }
    if not (settings.IXC_TOKEN or "").strip() or "seu-ixc" in (settings.IXC_URL or "").lower():
        return vazio

    try:
        from services.ixc_api import IXCClient
        ixc_client = IXCClient()
        hoje_str = _dt.now().strftime("%Y-%m-%d")

        # 1. O.S. agendadas/abertas para hoje no IXC
        os_hoje = []
        try:
            os_resp = await ixc_client.listar("su_oss_chamado", "data_agenda", hoje_str, oper="L", rp=200)
            os_hoje = [
                o for o in (os_resp or [])
                if str(o.get("status") or "").upper() in ("A", "AN", "EN", "AS", "AG", "EX", "F")
            ]
        except Exception:
            os_hoje = []

        sols_all = await panel.listar_solicitacoes(limite=300)
        central_hoje_ok = sum(
            1 for s in (sols_all or [])
            if str(s.get("criado_em") or "").startswith(hoje_str)
            and str(s.get("status") or "").upper() in ("SUCESSO", "CONCLUIDO", "CONCLUIDA_MANUAL")
        )
        tot_os = len(os_hoje)
        aderencia = round(min(100.0, (central_hoje_ok / tot_os) * 100.0), 1) if tot_os > 0 else None

        # 2. CTOs próximas da lotação (>= 80% ocupadas) em rad_caixa_ftth
        ctos_lotacao = []
        try:
            caixas = await ixc_client.listar("rad_caixa_ftth", "id", "0", oper=">", rp=300)
            for cx in (caixas or []):
                try:
                    cap = int(cx.get("capacidade") or cx.get("qtd_portas") or 0)
                    ocup = int(cx.get("portas_ocupadas") or cx.get("ocupacao") or 0)
                except (TypeError, ValueError):
                    continue
                if cap <= 0:
                    continue
                pct = round((ocup / cap) * 100.0, 1)
                if pct >= 80.0:
                    ctos_lotacao.append({
                        "id": cx.get("id"),
                        "descricao": cx.get("descricao") or f"CTO #{cx.get('id')}",
                        "ocupadas": ocup,
                        "capacidade": cap,
                        "livres": max(0, cap - ocup),
                        "pct": pct,
                    })
            ctos_lotacao.sort(key=lambda x: (-x["pct"], x["livres"], x["descricao"]))
            ctos_lotacao = ctos_lotacao[:10]
        except Exception:
            ctos_lotacao = []

        res = {
            "disponivel": True,
            "agenda_ixc": {
                "os_abertas_hoje": tot_os,
                "os_concluidas_central_hoje": central_hoje_ok,
                "taxa_aderencia_pct": aderencia,
            },
            "ctos_lotacao": ctos_lotacao,
            "atualizado_em": _dt.now().strftime("%H:%M:%S"),
        }
        _KPI_IXC_CACHE["ts"] = now
        _KPI_IXC_CACHE["data"] = res
        return res
    except Exception as exc:
        logger.debug("Consulta IXC para KPIs ignorada: %s", exc)
        return vazio


async def api_admin_kpis_relatorio(request: web.Request) -> web.Response:
    from services import kpi_service
    q = request.query
    dados = await kpi_service.calcular_dashboard_kpis(
        periodo=str(q.get("periodo") or "30d"),
        data_inicio=str(q.get("data_inicio") or ""),
        data_fim=str(q.get("data_fim") or ""),
        tipo=str(q.get("tipo") or ""),
        tecnico=str(q.get("tecnico") or ""),
    )
    html_txt = kpi_service.gerar_html_relatorio_executivo_kpis(dados)
    return web.Response(text=html_txt, content_type="text/html", charset="utf-8")


async def api_admin_kpis_tecnico_dossie(request: web.Request) -> web.Response:
    from services import kpi_service
    nome = str(request.query.get("tecnico") or "").strip()
    res = await kpi_service.obter_dossie_tecnico(nome)
    return web.json_response(res, status=200 if res.get("ok") else 400)


async def api_admin_kpis_tecnico_feedback(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    body = await _body(request)
    tecnico = str(body.get("tecnico") or "").strip()
    mensagem = str(body.get("mensagem") or "").strip()
    if not tecnico or len(mensagem) < 5:
        return web.json_response({"ok": False, "erro": "Informe técnico e mensagem (mín. 5 caracteres)."}, status=400)

    from services import kpi_service, alerts_service
    dossie = await kpi_service.obter_dossie_tecnico(tecnico)
    colab = dossie.get("colaborador") or {}
    tg_id = colab.get("telegram_id")
    permissao_ok = bool(colab.get("permissao"))

    bot = request.app.get("bot")
    if not bot:
        return web.json_response({"ok": False, "erro": "Bot do Telegram offline no momento."}, status=503)

    enviado_para = None
    if tg_id and permissao_ok:
        try:
            await bot.send_message(chat_id=int(tg_id), text=mensagem)
            enviado_para = f"DM Técnico #{tg_id}"
        except Exception:
            enviado_para = None

    if not enviado_para:
        destinos = await alerts_service.obter_destinos_aprovados("orientacao_tecnicos")
        if not destinos:
            return web.json_response(
                {
                    "ok": False,
                    "erro": "Técnico sem vínculo Telegram validado/ativo e nenhum canal de orientação homologado pelo ADM.",
                },
                status=403,
            )
        await bot.send_message(chat_id=int(destinos[0]["chat_id"]), text=f"👷 <b>Orientação para {tecnico}</b>\n{mensagem}", parse_mode="HTML")
        enviado_para = f"Canal homologado {destinos[0]['chat_id']}"

    await panel.add_auditoria(
        "FEEDBACK_TECNICO_TELEGRAM",
        None,
        request["operador"],
        f"Orientação enviada para {tecnico} via {enviado_para}",
    )
    return web.json_response({"ok": True, "enviado_para": enviado_para})


async def api_admin_telegram_destinos_get(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    from services import alerts_service
    destinos = await alerts_service.listar_destinos_telegram()
    return web.json_response({"ok": True, "destinos": destinos})


async def api_admin_telegram_destinos_registrar(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    body = await _body(request)
    chat_id = str(body.get("chat_id") or "").strip()
    titulo = str(body.get("titulo") or "").strip()
    tipo = str(body.get("tipo") or "group").strip()
    if not chat_id:
        return web.json_response({"ok": False, "erro": "chat_id obrigatório."}, status=400)
    from services import alerts_service
    reg = await alerts_service.registrar_destino_pendente(chat_id, titulo, tipo, request["operador"])
    return web.json_response({"ok": True, "destino": reg})


async def api_admin_telegram_destinos_aprovar(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    chat_id = str(request.match_info["chat_id"])
    body = await _body(request)
    escopos = body.get("escopos") or ["alertas_cto_sla", "resumo_turno"]
    from services import alerts_service
    reg = await alerts_service.aprovar_destino_telegram(chat_id, escopos, request["operador"])
    if not reg:
        return web.json_response({"ok": False, "erro": "Destino Telegram não encontrado."}, status=404)
    await panel.add_auditoria(
        "HOMOLOGACAO_DESTINO_TELEGRAM",
        None,
        request["operador"],
        f"Destino Telegram {chat_id} ({reg.get('titulo')}) APROVADO com escopos={reg.get('escopos')}",
    )
    return web.json_response({"ok": True, "destino": reg})


async def api_admin_telegram_destinos_revogar(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    chat_id = str(request.match_info["chat_id"])
    from services import alerts_service
    ok = await alerts_service.revogar_destino_telegram(chat_id, request["operador"])
    if not ok:
        return web.json_response({"ok": False, "erro": "Destino Telegram não encontrado."}, status=404)
    await panel.add_auditoria(
        "HOMOLOGACAO_DESTINO_TELEGRAM",
        None,
        request["operador"],
        f"Destino Telegram {chat_id} REVOGADO",
    )
    return web.json_response({"ok": True})


async def api_admin_telegram_destinos_testar(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    chat_id = str(request.match_info["chat_id"])
    from services import alerts_service
    destinos = await alerts_service.listar_destinos_telegram()
    alvo = next((d for d in destinos if str(d["chat_id"]) == chat_id), None)
    if not alvo or alvo.get("status") != "APROVADO":
        return web.json_response({"ok": False, "erro": "Bloqueio SbD: canal não homologado pelo ADM."}, status=403)
    bot = request.app.get("bot")
    if not bot:
        return web.json_response({"ok": False, "erro": "Bot Telegram offline."}, status=503)
    try:
        await bot.send_message(
            chat_id=int(chat_id),
            text=f"✅ <b>Validação de Canal Homologado</b>\nHomologado por: <code>{request['operador']}</code>",
            parse_mode="HTML",
        )
        return web.json_response({"ok": True})
    except Exception as exc:
        return web.json_response({"ok": False, "erro": str(exc)}, status=502)


async def api_admin_kpis(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    from services import kpi_service

    q = request.query
    periodo = (q.get("periodo") or "30d").strip() or "30d"
    data_inicio = (q.get("data_inicio") or "").strip() or None
    data_fim = (q.get("data_fim") or "").strip() or None
    tecnico = (q.get("tecnico") or "").strip() or None
    tipo = (q.get("tipo") or "").strip() or None
    incluir_ixc = (q.get("ixc") or "1").strip() != "0"

    dados = await kpi_service.calcular_dashboard_kpis(
        periodo=periodo,
        data_inicio=data_inicio,
        data_fim=data_fim,
        tecnico=tecnico,
        tipo=tipo,
    )
    if incluir_ixc:
        dados["ixc_insights"] = await _coletar_insights_ixc_kpi(forcar=(q.get("forcar") == "1"))
    return web.json_response({"ok": True, **(dados or {})})


# ==========================================================
# Módulo de Auditoria de Inconformidades (Admin-Only · Somente Leitura IXC)
# ==========================================================
_LAST_INCONF_REPORT: Dict[str, Any] = {}


async def api_inconformidades_meta(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    from services import inconformidades_service as inc
    try:
        lookups = await inc.carregar_lookups_ixc()
        setores = sorted(
            [{"id": k, "nome": v} for k, v in lookups["setores"].items()],
            key=lambda x: (x["id"] != inc.SETOR_MANUTENCOES_ID, x["nome"].lower()),
        )
    except Exception:
        setores = [{"id": inc.SETOR_MANUTENCOES_ID, "nome": "Manutenções"}]
    return web.json_response({
        "ok": True,
        "setor_padrao": inc.SETOR_MANUTENCOES_ID,
        "setores": setores,
        "regras": list(inc.REGRAS_META.values()),
        "params_padrao": {
            "min_chars_fechamento": 25,
            "janela_dup_os_horas": 72,
            "janela_reabertura_horas": 48,
            "limite_fila_parada_horas": 48,
            "min_chars_os": 30,
            "frases_fechamento_raso": inc.FRASES_FECHAMENTO_RASO_PADRAO,
            "frases_promessa_vaga": inc.FRASES_PROMESSA_VAGA_PADRAO,
        },
        "tem_ultimo": bool(_LAST_INCONF_REPORT.get("dados")),
    })


async def api_inconformidades_ultimo(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    dados = _LAST_INCONF_REPORT.get("dados")
    if not dados:
        return web.json_response({"ok": True, "tem_dados": False})
    return web.json_response({"ok": True, "tem_dados": True, **dados})


async def api_inconformidades_analisar(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    from services import inconformidades_service as inc
    try:
        body = await request.json()
    except Exception:
        body = {}

    dias = int(body.get("dias") or 15)
    data_inicio = (body.get("data_inicio") or "").strip() or None
    data_fim = (body.get("data_fim") or "").strip() or None
    setor_id = str(body.get("setor_id") if body.get("setor_id") is not None else inc.SETOR_MANUTENCOES_ID).strip()
    incluir_172_173 = bool(body.get("incluir_172_173", True))
    params = body.get("params") if isinstance(body.get("params"), dict) else {}

    try:
        dados = await inc.executar_auditoria_ixc(
            dias=dias,
            data_inicio=data_inicio,
            data_fim=data_fim,
            setor_id=setor_id,
            incluir_172_173=incluir_172_173,
            params=params,
        )
    except Exception as exc:
        logger.exception("Erro ao executar auditoria de inconformidades no IXC")
        return web.json_response({"ok": False, "erro": f"Falha ao consultar IXC: {exc}"}, status=502)

    _LAST_INCONF_REPORT["dados"] = dados
    op = request.get("operador") or "admin"
    res = dados.get("resumo") or {}
    await panel.add_auditoria(
        "AUDITORIA_INCONFORMIDADES",
        None,
        op,
        f"Auditoria IXC executada (setor={setor_id or 'todos'}, dias={dias}): "
        f"{res.get('total_inconformidades', 0)} inconformidades, {res.get('duplicidades_os', 0)} O.S. duplicadas",
    )
    return web.json_response({"ok": True, "tem_dados": True, **dados})


async def api_inconformidades_csv(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    from services import inconformidades_service as inc
    dados = _LAST_INCONF_REPORT.get("dados")
    if not dados:
        return web.json_response({"ok": False, "erro": "Execute uma análise antes de exportar o CSV."}, status=400)
    csv_txt = inc.gerar_csv_inconformidades(dados)
    return web.Response(
        text=csv_txt,
        content_type="text/csv",
        charset="utf-8",
        headers={"Content-Disposition": 'attachment; filename="inconformidades_ixc.csv"'},
    )


async def api_inconformidades_relatorio(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    from services import inconformidades_service as inc
    dados = _LAST_INCONF_REPORT.get("dados")
    if not dados:
        return web.Response(
            text="<html><body><p>Execute uma análise no módulo Inconformidades antes de gerar o relatório.</p></body></html>",
            content_type="text/html",
            charset="utf-8",
            status=400,
        )
    html_txt = inc.gerar_html_relatorio_inconformidades(dados)
    return web.Response(text=html_txt, content_type="text/html", charset="utf-8")


async def api_inconformidades_ticket_msgs(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    from services import inconformidades_service as inc
    tid = (request.match_info.get("id") or "").strip()
    if not tid.isdigit():
        return web.json_response({"ok": False, "erro": "ID de atendimento inválido."}, status=400)
    try:
        res = await inc.obter_mensagens_ticket_ixc(tid)
        return web.json_response(res)
    except Exception as exc:
        return web.json_response({"ok": False, "erro": f"Falha ao consultar mensagens: {exc}"}, status=502)


async def api_admin_kpis_csv(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied is not None:
        return denied
    from services import kpi_service

    q = request.query
    periodo = (q.get("periodo") or "30d").strip() or "30d"
    data_inicio = (q.get("data_inicio") or "").strip() or None
    data_fim = (q.get("data_fim") or "").strip() or None
    tecnico = (q.get("tecnico") or "").strip() or None
    tipo = (q.get("tipo") or "").strip() or None

    csv_text = await kpi_service.gerar_csv_kpis(
        periodo=periodo,
        data_inicio=data_inicio,
        data_fim=data_fim,
        tecnico=tecnico,
        tipo=tipo,
    )
    op = request.get("operador") or "admin"
    try:
        await panel.add_auditoria(
            "EXPORTAR_KPIS_CSV",
            None,
            op,
            f"Relatório CSV de KPIs exportado (periodo={periodo}, tecnico={tecnico or 'todos'}, tipo={tipo or 'todos'})",
        )
    except Exception:
        pass
    return web.Response(
        text=csv_text,
        content_type="text/csv",
        charset="utf-8",
        headers={"Content-Disposition": 'attachment; filename="relatorio_kpis_onupilot.csv"'},
    )


# ==========================================================
# Malha Geográfica Cifrada Geo-CTO (Admin + Bridge Criptografado)
# ==========================================================
async def _extrair_bytes_kml_requisicao(
    request: web.Request,
    *,
    operador: Optional[str] = None,
    expected_context: str = "kml-upload",
) -> tuple[bytes, str, str]:
    """Extrai bytes de `.kml`/`.kmz` a partir de Envelope AEAD AES-256-GCM, base64 JSON ou multipart."""
    from services import geo_crypto

    ctype = (request.content_type or "").lower()
    if ctype.startswith("multipart/"):
        reader = await request.multipart()
        part = await reader.next()
        while part is not None:
            if part.name == "file":
                fname = part.filename or "malha.kml"
                raw = await part.read(decode=False)
                return raw, fname, "MULTIPART"
            part = await reader.next()
        raise ValueError("Campo 'file' não encontrado no upload multipart.")

    body = await _body(request)
    fname = str(body.get("filename") or "malha.kml").strip()
    envelope = body.get("envelope") if isinstance(body.get("envelope"), dict) else (body if body.get("v") == 1 else None)
    if envelope:
        raw = geo_crypto.decrypt_transit_envelope(
            envelope,
            expected_context=expected_context,
            operador=operador,
        )
        return raw, fname, "AES-256-GCM"

    b64_fallback = str(body.get("file_b64") or "").strip()
    if b64_fallback:
        raw = base64.b64decode(b64_fallback.encode("ascii"), validate=True)
        return raw, fname, "SESSAO_AUTENTICADA"

    raise ValueError("Nenhum envelope criptográfico ou arquivo KML/KMZ enviado.")


async def api_v1_kml_sync_bridge(request: web.Request) -> web.Response:
    """Endpoint compatível com cron externo (`POST /api/v1/kml/sync` + `X-Api-Key` + Envelope AEAD)."""
    from services import geo_cto, geo_crypto

    expected_key = (getattr(settings, "GEO_BRIDGE_API_KEY", "") or "").strip()
    supplied_key = (request.headers.get("X-Api-Key") or "").strip()
    if not expected_key or not supplied_key or not hmac.compare_digest(supplied_key, expected_key):
        return web.json_response({"ok": False, "erro": "Chave X-Api-Key inválida ou não configurada."}, status=401)

    try:
        raw_bytes, fname, modo_transito = await _extrair_bytes_kml_requisicao(
            request,
            operador=None,
            expected_context="geo-bridge",
        )
        res = await geo_cto.sincronizar_kml(raw_bytes, ixc_client=provisioning.ixc_client, vincular_ixc=True)
    except geo_crypto.GeoCryptoError as exc:
        return web.json_response({"ok": False, "erro": str(exc)}, status=401)
    except ValueError as exc:
        return web.json_response({"ok": False, "erro": str(exc)}, status=400)

    await panel.add_auditoria(
        "GEO_SYNC_KML_BRIDGE",
        None,
        "bridge_api",
        f"Arquivo '{fname}' sincronizado via Bridge ({modo_transito}): {res['processadas']} CTOs, {res['vinculadas_ixc']} IXC, {res['inativadas']} inativadas",
    )
    return web.json_response({**res, "modo_transito": modo_transito})


async def api_admin_geo_status(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    from services import geo_cto
    return web.json_response(await geo_cto.obter_status_malha())


async def api_admin_geo_transit_key(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    from services import geo_crypto
    op = request.get("operador") or "admin"
    ticket = geo_crypto.issue_ephemeral_transit_ticket(op)
    return web.json_response({"ok": True, **ticket})


async def api_admin_geo_kml_sync(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    from services import geo_cto, geo_crypto
    op = request.get("operador") or "admin"
    try:
        raw_bytes, fname, modo_transito = await _extrair_bytes_kml_requisicao(
            request,
            operador=op,
            expected_context="kml-upload",
        )
        res = await geo_cto.sincronizar_kml(raw_bytes, ixc_client=provisioning.ixc_client, vincular_ixc=True)
    except geo_crypto.GeoCryptoError as exc:
        return web.json_response({"ok": False, "erro": str(exc)}, status=400)
    except ValueError as exc:
        return web.json_response({"ok": False, "erro": str(exc)}, status=400)

    await panel.add_auditoria(
        "GEO_SYNC_KML",
        None,
        op,
        f"Malha '{fname}' importada ({modo_transito}): {res['processadas']} CTOs cifradas em repouso · {res['vinculadas_ixc']} vinculadas ao IXC · {res['inativadas']} inativadas",
    )
    return web.json_response({**res, "modo_transito": modo_transito})


async def api_admin_geo_vincular_ixc(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    from services import geo_cto
    op = request.get("operador") or "admin"
    res = await geo_cto.revincular_caixas_com_ixc(provisioning.ixc_client)
    if res.get("ok"):
        await panel.add_auditoria(
            "GEO_VINCULAR_IXC",
            None,
            op,
            f"Revinculação Geo-CTO ↔ rad_caixa_ftth: {res.get('novos_vinculos', 0)} novos vínculos em {res.get('total_ativas', 0)} CTOs ativas",
        )
    return web.json_response(res, status=200 if res.get("ok") else 400)



async def api_admin_geo_auditoria_get(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    from services import geo_cto
    q = request.query
    itens = await geo_cto.listar_auditoria_geo(
        data=(q.get("data") or "").strip() or None,
        nivel=(q.get("nivel") or "").strip() or None,
        status=(q.get("status") or "TODOS").strip(),
    )
    return web.json_response({"ok": True, "itens": itens})


async def api_admin_geo_aprovar_lote(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    from services import geo_cto
    op = request.get("operador") or "admin"
    body = await _body(request)
    data_alvo = str(body.get("data") or "").strip() or None
    res = await geo_cto.aprovar_lote_verde(op, data=data_alvo)
    await panel.add_auditoria(
        "GEO_APROVAR_LOTE_VERDE",
        None,
        op,
        f"Aprovação em lote geográfica (VERDE <= 80m): {res.get('aprovados_em_lote', 0)} ativação(ões) aprovada(s)",
    )
    return web.json_response(res)


async def api_admin_geo_validar_item(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    from services import geo_cto
    try:
        aud_id = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "erro": "ID de auditoria inválido."}, status=400)
    op = request.get("operador") or "admin"
    body = await _body(request)
    st_val = str(body.get("status_validacao") or "APROVADO").strip().upper()
    obs = str(body.get("observacao") or "").strip()
    res = await geo_cto.validar_item_auditoria(aud_id, st_val, op, observacao=obs)
    if res.get("ok"):
        await panel.add_auditoria(
            "GEO_VALIDAR_AUDITORIA",
            None,
            op,
            f"Auditoria geográfica #{aud_id} marcada como {st_val}" + (f" ({obs})" if obs else ""),
        )
    return web.json_response(res, status=200 if res.get("ok") else 400)


async def api_solicitacao_mapa_png(request: web.Request) -> web.Response:
    papel = request.get("papel") or "operador"
    if not rbac.papel_tem(papel, "fila.ver"):
        return web.json_response({"ok": False, "erro": "Permissão insuficiente."}, status=403)
    try:
        sid = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "erro": "ID de solicitação inválido."}, status=400)

    sol = await panel.get_solicitacao(sid)
    if not sol:
        return web.json_response({"ok": False, "erro": "Solicitação não encontrada."}, status=404)

    extras = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}
    lat_raw = extras.get("latitude")
    lon_raw = extras.get("longitude")
    if lat_raw is None or lon_raw is None:
        return web.json_response({"ok": False, "erro": "Solicitação sem coordenadas GPS anexadas."}, status=404)
    try:
        lat_f = float(lat_raw)
        lon_f = float(lon_raw)
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "erro": "Coordenadas GPS inválidas na solicitação."}, status=400)

    prec_raw = extras.get("precisao_gps_metros")
    prec_f = float(prec_raw) if prec_raw not in (None, "") else None
    resol = sol.get("resolucao") if isinstance(sol.get("resolucao"), dict) else {}
    pon_olt = str((resol.get("onu_encontrada") or {}).get("ponid") or "").strip() or None

    from services import geo_cto, geo_map
    busca = await geo_cto.buscar_caixas_proximas(lat_f, lon_f, pon_id_olt=pon_olt, limite=5, incluir_contexto=True)
    caixas = list(busca.get("caixas") or [])
    if not caixas:
        return web.json_response({"ok": False, "erro": "Nenhuma CTO encontrada num raio de 600m."}, status=404)

    png_bytes = await geo_map.gerar_mapa_ctos_png(
        lat_tecnico=lat_f,
        lon_tecnico=lon_f,
        caixas=caixas,
        caixas_contexto=busca.get("caixas_contexto"),
        solicitacao_id=sid,
        precisao_gps_metros=prec_f,
        raio_expandido=bool(busca.get("raio_expandido")),
        modo_interativo=False,
        caixa_destacada_codigo=str(sol.get("cto") or "").strip() or None,
    )
    if not png_bytes:
        return web.json_response({"ok": False, "erro": "Não foi possível gerar o mapa PNG."}, status=500)

    return web.Response(
        body=png_bytes,
        content_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


async def api_admin_geo_auditoria_mapa_png(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        aud_id = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "erro": "ID de auditoria inválido."}, status=400)

    from services import geo_cto, geo_map
    dados = await geo_cto.gerar_dados_mapa_auditoria(aud_id)
    if not dados or not dados.get("caixas"):
        return web.json_response({"ok": False, "erro": "Auditoria sem coordenadas ou CTOs disponíveis."}, status=404)

    png_bytes = await geo_map.gerar_mapa_ctos_png(
        lat_tecnico=float(dados["lat_tecnico"]),
        lon_tecnico=float(dados["lon_tecnico"]),
        caixas=dados["caixas"],
        caixas_contexto=dados.get("caixas_contexto"),
        solicitacao_id=dados.get("solicitacao_id"),
        precisao_gps_metros=dados.get("precisao_gps_metros"),
        raio_expandido=bool(dados.get("raio_expandido")),
        modo_interativo=False,
        titulo_custom=f"AUDITORIA GEO #{aud_id} · {dados.get('nivel_alerta', '')}".strip(),
        caixa_destacada_codigo=dados.get("codigo_erp_selecionado") or None,
    )
    if not png_bytes:
        return web.json_response({"ok": False, "erro": "Não foi possível gerar o mapa da auditoria."}, status=500)

    return web.Response(
        body=png_bytes,
        content_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


async def api_rejeitar(request):
    body = await _body(request)
    res = await provisioning.rejeitar(request.app["bot"], int(request.match_info["id"]),
                                      request["operador"], str(body.get("motivo", "")))
    return web.json_response(res, status=200 if res["ok"] else 409)


async def api_geo_tile_png(request: web.Request) -> web.Response:
    try:
        z = int(request.match_info["z"])
        x = int(request.match_info["x"])
        y = int(request.match_info["y"])
    except (KeyError, ValueError):
        return web.Response(status=400)
    if z < 0 or z > 20:
        return web.Response(status=400)
    from services import geo_map
    png_bytes, is_fb = await geo_map.obter_tile_osm_bytes(z, x, y)
    if not png_bytes:
        return web.Response(status=503)
    return web.Response(
        body=png_bytes,
        content_type="image/png",
        headers={
            "Cache-Control": "public, max-age=86400",
            "X-Tile-Fallback": "1" if is_fb else "0",
        },
    )


async def api_admin_geo_mapa_interativo(request: web.Request) -> web.Response:
    denied = _require_admin(request)
    if denied:
        return denied
    from services import geo_cto
    ctos = await geo_cto.listar_ctos_para_mapa_interativo()
    aud = await geo_cto.listar_auditoria_geo(limit=60)
    return web.json_response({
        "ok": True,
        "ctos": ctos,
        "auditorias": aud,
    })


async def api_colaboradores(request):
    colabs = await list_colaboradores(apenas_ativos_ixc=True)
    if not colabs:
        await sincronizar_colaboradores()
        colabs = await list_colaboradores(apenas_ativos_ixc=True)
    return web.json_response({
        "colaboradores": colabs,
        "usuarios_telegram": await list_usuarios_telegram_vistos(),
    })


async def api_colaboradores_sync(request):
    res = await sincronizar_colaboradores()
    await panel.add_auditoria(
        "SYNC_COLABORADORES", None, request["operador"],
        f"Sincronizados do IXC: {res.get('ativos', 0)} ativos, {res.get('inativos', 0)} inativos"
    )
    return web.json_response(res)


async def api_colaborador_permissao(request):
    ixc_id = int(request.match_info["id"])
    body = await _body(request)
    permissao = bool(body.get("permissao"))
    colab = await get_colaborador_by_ixc_id(ixc_id)
    if not colab:
        return web.json_response({"ok": False, "erro": "Colaborador não encontrado"}, status=404)
    if permissao and not colab.get("elegivel_operacional", True) and not colab.get("override_elegibilidade"):
        motivo_ovr = str(body.get("override_motivo") or "").strip()
        if bool(body.get("override_admin")) and _require_admin(request) is None and len(motivo_ovr) >= 5:
            await set_override_elegibilidade(ixc_id, True, request["operador"], motivo_ovr)
            await panel.add_auditoria(
                "OVERRIDE_ELEGIBILIDADE_SBD",
                None,
                request["operador"],
                f"Colaborador #{ixc_id} ({colab['nome']}): exceção ADM ({motivo_ovr})",
            )
        else:
            return web.json_response(
                {
                    "ok": False,
                    "erro": f"Bloqueio SbD: conta classificada como não-operacional ({colab.get('motivo_elegibilidade') or 'sem grupo/setor técnico'}). Exige override explícito de Administrador.",
                    "bloqueio_sbd": True,
                },
                status=403,
            )
    await set_permissao_colaborador(ixc_id, permissao, request["operador"])
    acao_str = "LIBERADA" if permissao else "REVOGADA"
    await panel.add_auditoria(
        "PERMISSAO_COLABORADOR", None, request["operador"],
        f"Colaborador #{ixc_id} ({colab['nome']}): permissão {acao_str}"
    )
    return web.json_response({"ok": True, "permissao": permissao})


async def api_colaborador_override_elegibilidade(request):
    denied = _require_admin(request)
    if denied is not None:
        return denied
    ixc_id = int(request.match_info["id"])
    body = await _body(request)
    colab = await get_colaborador_by_ixc_id(ixc_id)
    if not colab:
        return web.json_response({"ok": False, "erro": "Colaborador não encontrado"}, status=404)
    override = bool(body.get("override", True))
    motivo = str(body.get("motivo") or "").strip()
    if override and len(motivo) < 5:
        return web.json_response(
            {"ok": False, "erro": "Informe uma justificativa mínima (5+ caracteres) para o override SbD."},
            status=400,
        )
    await set_override_elegibilidade(ixc_id, override, request["operador"], motivo)
    atualizado = await get_colaborador_by_ixc_id(ixc_id)
    await panel.add_auditoria(
        "OVERRIDE_ELEGIBILIDADE_SBD",
        None,
        request["operador"],
        f"Colaborador #{ixc_id} ({colab['nome']}): override={'ATIVO' if override else 'REMOVIDO'} ({motivo or '—'})",
    )
    return web.json_response({"ok": True, "colaborador": atualizado})


async def api_colaborador_escopo(request):
    ixc_id = int(request.match_info["id"])
    body = await _body(request)
    colab = await get_colaborador_by_ixc_id(ixc_id)
    if not colab:
        return web.json_response({"ok": False, "erro": "Colaborador não encontrado"}, status=404)
    escopo_servicos = body.get("escopo_servicos")
    escopo_pops = body.get("escopo_pops")
    expira_em = str(body.get("permissao_expira_em") or "").strip() or None
    janela_inicio = str(body.get("janela_inicio") or "").strip() or None
    janela_fim = str(body.get("janela_fim") or "").strip() or None
    exigir_titularidade_os = bool(body.get("exigir_titularidade_os", False))
    coringa_os = bool(body.get("coringa_os", False))
    if expira_em:
        from datetime import datetime as _dt
        valido_dt = False
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                _dt.strptime(expira_em[:19], fmt)
                valido_dt = True
                break
            except ValueError:
                continue
        if not valido_dt:
            return web.json_response(
                {"ok": False, "erro": "Data de expiração inválida. Use formato YYYY-MM-DD."},
                status=400,
            )
    import re as _re_hhmm
    for h_val, h_lbl in ((janela_inicio, "início"), (janela_fim, "fim")):
        if h_val and not _re_hhmm.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", h_val):
            return web.json_response(
                {"ok": False, "erro": f"Horário de {h_lbl} inválido. Use formato HH:MM."},
                status=400,
            )
    await set_escopo_colaborador(
        ixc_id,
        escopo_servicos,
        escopo_pops,
        expira_em,
        request["operador"],
        janela_inicio=janela_inicio,
        janela_fim=janela_fim,
        exigir_titularidade_os=exigir_titularidade_os,
        coringa_os=coringa_os,
    )
    atualizado = await get_colaborador_by_ixc_id(ixc_id)
    await panel.add_auditoria(
        "ESCOPO_COLABORADOR",
        None,
        request["operador"],
        f"Colaborador #{ixc_id} ({colab['nome']}): servicos={atualizado['escopo_servicos'] or 'todos'}, "
        f"pops={atualizado['escopo_pops'] or 'todos'}, expira_em={atualizado['permissao_expira_em'] or 'sem_expiracao'}, "
        f"janela={atualizado.get('janela_inicio') or '*'}..{atualizado.get('janela_fim') or '*'}, "
        f"titular_os={atualizado.get('exigir_titularidade_os')}",
    )
    return web.json_response({"ok": True, "colaborador": atualizado})


async def api_colaborador_vincular(request):
    ixc_id = int(request.match_info["id"])
    body = await _body(request)
    colab = await get_colaborador_by_ixc_id(ixc_id)
    if not colab:
        return web.json_response({"ok": False, "erro": "Colaborador não encontrado"}, status=404)
    raw_tg = body.get("telegram_id")
    tg_id = int(raw_tg) if raw_tg not in (None, "", 0, "0") else None
    tg_nome = str(body.get("telegram_nome") or "").strip() or None
    tg_user = str(body.get("telegram_username") or "").strip().lstrip("@") or None
    liberar_perm = bool(body.get("liberar_permissao", False))

    if tg_id and liberar_perm and not colab.get("elegivel_operacional", True) and not colab.get("override_elegibilidade"):
        return web.json_response(
            {
                "ok": False,
                "erro": f"Bloqueio SbD: conta não-operacional ({colab.get('motivo_elegibilidade') or 'sem grupo/setor técnico'}). Faça override de Administrador antes de liberar permissão.",
                "bloqueio_sbd": True,
            },
            status=403,
        )

    await vincular_telegram_colaborador(ixc_id, tg_id, tg_user, tg_nome, request["operador"])

    if tg_id and liberar_perm:
        await set_permissao_colaborador(ixc_id, True, request["operador"])

    detalhe = f"Vinculado ao Telegram ID {tg_id} (@{tg_user or 'sem_user'} - {tg_nome or ''})" if tg_id else "Desvinculado do Telegram"
    if tg_id and liberar_perm:
        detalhe += " [Permissão liberada imediatamente]"
    await panel.add_auditoria(
        "VINCULO_TELEGRAM", None, request["operador"],
        f"Colaborador #{ixc_id} ({colab['nome']}): {detalhe}"
    )
    return web.json_response({"ok": True, "permissao": liberar_perm if tg_id else False})


async def api_telegram_avatar(request):
    bot = request.app.get("bot")
    if not bot:
        return web.Response(status=404)
    try:
        user_id = int(request.match_info["user_id"])
    except (KeyError, ValueError):
        return web.Response(status=400)

    if user_id in _avatar_cache:
        return web.Response(body=_avatar_cache[user_id], content_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=86400"})

    try:
        photos = await bot.get_user_profile_photos(user_id=user_id, limit=1)
        if photos and photos.total_count > 0 and photos.photos:
            file_info = await bot.get_file(photos.photos[0][-1].file_id)
            if file_info and file_info.file_path:
                bio = io.BytesIO()
                await bot.download_file(file_info.file_path, destination=bio)
                data = bio.getvalue()
                if data:
                    _avatar_cache[user_id] = data
                    return web.Response(body=data, content_type="image/jpeg",
                                        headers={"Cache-Control": "public, max-age=86400"})
    except Exception as e:
        logger.debug("Falha ao obter avatar do Telegram para %s: %s", user_id, e)

    return web.Response(status=404)


async def api_telegram_buscar(request):
    bot = request.app.get("bot")
    termo = (request.query.get("q") or "").strip()
    if not termo:
        return web.json_response({"ok": False, "erro": "Informe um @username ou ID numérico do Telegram."}, status=400)

    # 1. Busca local nas mensagens capturadas e colaboradores
    local_info = await buscar_usuario_telegram_local(termo)

    # 2. Tenta consultar o Telegram ao vivo via Bot API
    tg_usuario = None
    if bot:
        alvo = int(termo) if termo.isdigit() else f"@{termo.lstrip('@')}"
        try:
            chat = await bot.get_chat(alvo)
            if chat:
                nome = f"{chat.first_name or ''} {chat.last_name or ''}".strip() or chat.title or termo
                tg_usuario = {
                    "telegram_id": chat.id,
                    "username": chat.username,
                    "nome": nome,
                    "bio": chat.bio,
                    "tem_foto": bool(chat.photo),
                    "avatar_url": f"/api/telegram/avatar/{chat.id}" if chat.photo else None,
                    "origem": "telegram_api",
                }
        except Exception as e:
            logger.debug("bot.get_chat(%s) falhou: %s", alvo, e)

    # 3. Se a API do Telegram não achou (ou usuário bloqueou busca global), mas temos nas mensagens do grupo:
    if not tg_usuario and local_info:
        tg_usuario = {
            "telegram_id": local_info["telegram_id"],
            "username": local_info.get("username") or None,
            "nome": local_info.get("autor") or f"Usuário {local_info['telegram_id']}",
            "bio": None,
            "tem_foto": True,
            "avatar_url": f"/api/telegram/avatar/{local_info['telegram_id']}",
            "ultimo_texto": local_info.get("ultimo_texto"),
            "ultima_msg": local_info.get("ultima_msg"),
            "origem": "mensagens_grupo",
        }

    if not tg_usuario:
        return web.json_response({
            "ok": False,
            "erro": f"Usuário '{termo}' não encontrado no Telegram. Verifique se o @username está correto ou se o técnico já enviou ao menos uma mensagem no grupo operacional.",
        }, status=404)

    # 4. Verifica vínculo existente com colaboradores
    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT ixc_id, nome, permissao FROM colaboradores WHERE telegram_id = ?",
            (tg_usuario["telegram_id"],)
        )
        c_row = await cur.fetchone()
        if c_row:
            c_dict = dict(c_row)
            tg_usuario["vinculado_ixc_id"] = c_dict["ixc_id"]
            tg_usuario["vinculado_nome"] = c_dict["nome"]
            tg_usuario["permissao"] = bool(c_dict["permissao"])

    # 5. Sugestões de colaboradores ativos no IXC com nomes semelhantes para conferência ágil
    todos_colabs = await list_colaboradores(apenas_ativos_ixc=True)
    nome_norm = _norm_nome(tg_usuario["nome"])
    sugestoes = []
    partes = [p for p in nome_norm.split() if len(p) >= 3 and p not in ("net", "fibra", "telecom")]
    for c in todos_colabs:
        cnorm = _norm_nome(c["nome"])
        if (partes and any(p in cnorm for p in partes)) or cnorm in nome_norm or (termo.isdigit() and str(c["ixc_id"]) == termo):
            sugestoes.append({
                "ixc_id": c["ixc_id"],
                "nome": c["nome"],
                "cpf": c["cpf"],
                "cpf_valido": c["cpf_valido"],
                "celular": c["celular"],
                "permissao": bool(c["permissao"]),
                "telegram_id": c["telegram_id"],
                "ja_vinculado": bool(c["telegram_id"]),
            })
    tg_usuario["sugestoes_ixc"] = sugestoes[:6]

    return web.json_response({"ok": True, "usuario": tg_usuario})


async def favicon_svg(_request: web.Request) -> web.StreamResponse:
    return web.FileResponse(STATIC / "favicon.svg", headers={"Content-Type": "image/svg+xml"})


def create_app(bot, on_restart=None) -> web.Application:
    app = web.Application(middlewares=[basic_auth], client_max_size=MAX_HTTP_REQUEST_BYTES)
    app["bot"] = bot
    app["on_restart"] = on_restart
    app.router.add_get("/", index)
    app.router.add_get("/login", login_page)
    app.router.add_get("/favicon.ico", favicon_svg)
    app.router.add_get("/api/health", api_health)
    app.router.add_get("/health", api_health)
    app.router.add_get("/api/sistema/ping", api_sistema_ping)
    app.router.add_post("/api/sistema/reiniciar", api_sistema_reiniciar)
    app.router.add_get("/api/sistema/lan", api_sistema_lan_get)
    app.router.add_post("/api/sistema/lan", api_sistema_lan_post)
    app.router.add_post("/api/sistema/upgrade", api_sistema_upgrade)
    app.router.add_get("/api/sistema/upgrade-status", api_sistema_upgrade_status)
    app.router.add_get("/api/sistema/git-status", api_sistema_git_status)
    app.router.add_post("/api/sistema/git-enviar", api_sistema_git_enviar)
    app.router.add_post("/api/sistema/git-receber", api_sistema_git_receber)
    app.router.add_post("/api/sistema/modo", api_sistema_modo)
    app.router.add_get("/api/sistema/politicas", api_sistema_politicas_get)
    app.router.add_post("/api/sistema/politicas", api_sistema_politicas_post)
    app.router.add_get("/api/sistema/status-conexoes", api_sistema_status_conexoes)
    app.router.add_post("/api/auth/login", api_auth_login)
    app.router.add_post("/api/auth/logout", api_auth_logout)
    app.router.add_get("/api/auth/me", api_auth_me)
    app.router.add_get("/api/state", api_state)
    app.router.add_get("/api/config", api_config)
    app.router.add_get("/api/templates", api_templates_list)
    app.router.add_post("/api/templates/testar", api_templates_testar)
    app.router.add_post("/api/templates/{tipo}", api_templates_save)
    app.router.add_get("/api/aprendizado", api_aprendizado_listar)
    app.router.add_post("/api/aprendizado/aprender", api_aprendizado_aprender)
    app.router.add_post("/api/aprendizado/simular", api_aprendizado_simular)
    app.router.add_post("/api/aprendizado/simular-decisao", api_aprendizado_simular_decisao)
    app.router.add_get("/api/aprendizado/exportar", api_aprendizado_exportar)
    app.router.add_post("/api/aprendizado/importar", api_aprendizado_importar)
    app.router.add_get("/api/aprendizado/versoes", api_aprendizado_versoes)
    app.router.add_post("/api/aprendizado/rollback/{id}", api_aprendizado_rollback)
    app.router.add_get("/api/aprendizado/llm/status", api_aprendizado_llm_status)
    app.router.add_post("/api/aprendizado/llm/testar", api_aprendizado_llm_testar)
    app.router.add_post("/api/aprendizado/llm/analisar/{id}", api_aprendizado_llm_analisar)
    app.router.add_post("/api/aprendizado/amostras/{id}/ignorar", api_aprendizado_ignorar)
    app.router.add_post("/api/aprendizado/regras/{id}/toggle", api_aprendizado_toggle_regra)
    app.router.add_post("/api/aprendizado/regras/{id}/remover", api_aprendizado_remover_regra)
    app.router.add_get("/api/solicitacoes", api_solicitacoes)
    app.router.add_get("/api/solicitacoes/{id}/mapa.png", api_solicitacao_mapa_png)
    app.router.add_get("/api/auditoria", api_auditoria)
    app.router.add_get("/api/auditoria/integridade", api_auditoria_integridade)
    app.router.add_get("/api/auditoria/verificar-integridade", api_auditoria_integridade)
    app.router.add_get("/api/auditoria/csv", api_auditoria_csv)
    app.router.add_get("/api/adm/equipamentos-a-subir", api_adm_equipamentos_a_subir)
    app.router.add_post("/api/adm/autorizar", api_adm_autorizar)
    app.router.add_get("/api/adm/agenda-do-dia", api_adm_agenda_do_dia)
    app.router.add_get("/api/adm/auditoria/verificar-integridade", api_adm_auditoria_verificar)
    app.router.add_get("/api/adm/auditoria/recibo/{id}", api_adm_auditoria_recibo)
    app.router.add_get("/api/admin/usuarios", api_admin_usuarios_listar)
    app.router.add_post("/api/admin/usuarios", api_admin_usuarios_criar)
    app.router.add_post("/api/admin/usuarios/{usuario}/{acao}", api_admin_usuarios_acao)
    app.router.add_get("/api/admin/kpis", api_admin_kpis)
    app.router.add_get("/api/admin/kpis/csv", api_admin_kpis_csv)
    app.router.add_get("/api/admin/kpis/relatorio", api_admin_kpis_relatorio)
    app.router.add_get("/api/admin/kpis/tecnico-dossie", api_admin_kpis_tecnico_dossie)
    app.router.add_post("/api/admin/kpis/tecnico-feedback", api_admin_kpis_tecnico_feedback)
    app.router.add_get("/api/admin/telegram/destinos", api_admin_telegram_destinos_get)
    app.router.add_post("/api/admin/telegram/destinos/registrar", api_admin_telegram_destinos_registrar)
    app.router.add_post("/api/admin/telegram/destinos/{chat_id}/aprovar", api_admin_telegram_destinos_aprovar)
    app.router.add_post("/api/admin/telegram/destinos/{chat_id}/revogar", api_admin_telegram_destinos_revogar)
    app.router.add_post("/api/admin/telegram/destinos/{chat_id}/testar", api_admin_telegram_destinos_testar)
    app.router.add_get("/api/inconformidades/meta", api_inconformidades_meta)
    app.router.add_get("/api/inconformidades/ultimo", api_inconformidades_ultimo)
    app.router.add_post("/api/inconformidades/analisar", api_inconformidades_analisar)
    app.router.add_get("/api/inconformidades/csv", api_inconformidades_csv)
    app.router.add_get("/api/inconformidades/relatorio", api_inconformidades_relatorio)
    app.router.add_get("/api/inconformidades/ticket/{id}/mensagens", api_inconformidades_ticket_msgs)
    app.router.add_post("/api/v1/kml/sync", api_v1_kml_sync_bridge)
    app.router.add_get("/api/admin/geo/status", api_admin_geo_status)
    app.router.add_post("/api/admin/geo/transit-key", api_admin_geo_transit_key)
    app.router.add_post("/api/admin/geo/kml/sync", api_admin_geo_kml_sync)
    app.router.add_post("/api/admin/geo/vincular-ixc", api_admin_geo_vincular_ixc)
    app.router.add_get("/api/admin/geo/auditoria", api_admin_geo_auditoria_get)
    app.router.add_get("/api/admin/geo/auditoria/{id}/mapa.png", api_admin_geo_auditoria_mapa_png)
    app.router.add_get("/api/admin/geo/mapa-interativo", api_admin_geo_mapa_interativo)
    app.router.add_get("/api/geo/tiles/{z}/{x}/{y}.png", api_geo_tile_png)
    app.router.add_post("/api/admin/geo/auditoria/aprovar-lote", api_admin_geo_aprovar_lote)
    app.router.add_post("/api/admin/geo/auditoria/{id}/validar", api_admin_geo_validar_item)
    app.router.add_get("/api/colaboradores", api_colaboradores)
    app.router.add_get("/api/telegram/avatar/{user_id}", api_telegram_avatar)
    app.router.add_get("/api/telegram/buscar", api_telegram_buscar)
    app.router.add_post("/api/colaboradores/sync", api_colaboradores_sync)
    app.router.add_post("/api/colaboradores/{id}/permissao", api_colaborador_permissao)
    app.router.add_post("/api/colaboradores/{id}/override-elegibilidade", api_colaborador_override_elegibilidade)
    app.router.add_post("/api/colaboradores/{id}/escopo", api_colaborador_escopo)
    app.router.add_post("/api/colaboradores/{id}/vincular", api_colaborador_vincular)
    app.router.add_get("/api/ixc/caixas-ftth", api_ixc_caixas_ftth)
    app.router.add_post("/api/solicitacoes/{id}/aprovar", api_aprovar)
    app.router.add_post("/api/solicitacoes/{id}/retomar", api_retomar)
    app.router.add_post("/api/solicitacoes/{id}/manual", api_manual)
    app.router.add_post("/api/solicitacoes/{id}/autenticacao", api_autenticacao)
    app.router.add_post("/api/solicitacoes/{id}/contrato", api_contrato)
    app.router.add_post("/api/solicitacoes/{id}/caixa-porta", api_caixa_porta)
    app.router.add_post("/api/solicitacoes/{id}/corrigir", api_solicitacao_corrigir)
    app.router.add_post("/api/solicitacoes/{id}/reconsultar", api_reconsultar)
    app.router.add_post("/api/solicitacoes/{id}/rejeitar", api_rejeitar)
    try:
        app.router.add_static("/static/", STATIC)
    except PermissionError:
        static_root = STATIC.resolve()

        async def _static_fallback(request):
            rel = request.match_info.get("filename", "")
            if not rel or ".." in rel or rel.startswith(("/", "\\")) or "\\" in rel:
                return web.Response(status=400)
            alvo = (STATIC / rel).resolve()
            if not alvo.is_relative_to(static_root) or not alvo.is_file():
                return web.Response(status=404)
            return web.FileResponse(alvo)

        app.router.add_get("/static/{filename:.+}", _static_fallback)
    return app


async def start_dashboard(bot, on_restart=None):
    if not settings.DASHBOARD_PASSWORD:
        logger.error("DASHBOARD_PASSWORD não definido no .env — painel web NÃO iniciado.")
        return None
    app = create_app(bot, on_restart=on_restart)
    runner = web.AppRunner(app)
    app["web_runner"] = runner
    app["lan_site"] = None
    app["lan_ip"] = None
    await runner.setup()

    port = settings.DASHBOARD_PORT
    for tentativa in range(10):
        try:
            await web.TCPSite(runner, settings.DASHBOARD_HOST, port).start()
            break
        except OSError as e:
            if tentativa == 9:
                await runner.cleanup()
                raise
            logger.warning("Porta %s já está em uso (%s). Tentando porta %s...", port, e, port + 1)
            port += 1
    app["active_port"] = port

    logger.info("Painel iniciado em http://%s:%s", settings.DASHBOARD_HOST, port)
    if os.environ.pop("OPEN_BROWSER", None) == "1":
        host = "127.0.0.1" if settings.DASHBOARD_HOST == "0.0.0.0" else settings.DASHBOARD_HOST
        webbrowser.open(f"http://{host}:{port}")
    return runner
