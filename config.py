import hmac
import logging
import os
import secrets
from pathlib import Path
from pydantic_settings import BaseSettings
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
_SECRET_FILE = BASE_DIR / "data" / ".hmac_secret"


def resolve_hmac_secret() -> str:
    """Retorna o HMAC_SECRET do ambiente ou um segredo local gerado no primeiro boot.

    Nunca existe valor padrão fixo no código: sem `HMAC_SECRET` no `.env`, um segredo
    aleatório de 256 bits é criado em `data/.hmac_secret` (fora do Git) e reutilizado
    pelo bot e pelo supervisor.
    """
    env_val = (os.getenv("HMAC_SECRET") or "").strip()
    if env_val:
        return env_val
    try:
        if _SECRET_FILE.is_file():
            saved = _SECRET_FILE.read_text(encoding="utf-8").strip()
            if len(saved) >= 32:
                return saved
        _SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        novo = secrets.token_hex(32)
        _SECRET_FILE.write_text(novo, encoding="utf-8")
        try:
            os.chmod(_SECRET_FILE, 0o600)
        except OSError:
            pass
        logging.getLogger(__name__).warning(
            "HMAC_SECRET não definido: segredo aleatório gerado em %s. "
            "Defina HMAC_SECRET no .env para controlar esse valor.", _SECRET_FILE
        )
        return novo
    except OSError:
        # Disco somente leitura: segredo efêmero (válido apenas neste processo)
        return secrets.token_hex(32)


class Settings(BaseSettings):
    # Telegram
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_GROUP_ID: str = os.getenv("TELEGRAM_GROUP_ID", "")
    TELEGRAM_VALIDATION_GROUP_ID: str = os.getenv("TELEGRAM_VALIDATION_GROUP_ID", "")
    TELEGRAM_VALIDATION_USERS: str = os.getenv("TELEGRAM_VALIDATION_USERS", "")
    TELEGRAM_IP_FAMILY: str = os.getenv("TELEGRAM_IP_FAMILY", "auto").lower()  # auto | ipv4 | ipv6

    def is_validation_user(self, telegram_id: int) -> bool:
        raw = (self.TELEGRAM_VALIDATION_USERS or "").strip()
        if not raw:
            return False
        if raw == "*":
            return True
        ids = {p.strip() for p in raw.split(",") if p.strip()}
        return str(telegram_id) in ids
    
    # IXC Provedor
    IXC_URL: str = os.getenv("IXC_URL", "https://seu-ixc.com.br/webservice/v1")
    IXC_TOKEN: str = os.getenv("IXC_TOKEN", "")
    # OWASP A02: verificação TLS habilitada por padrão; defina IXC_VERIFY_SSL=false apenas para certificado autoassinado em LAN
    IXC_VERIFY_SSL: bool = os.getenv("IXC_VERIFY_SSL", "true").lower() not in ("0", "false", "no", "nao", "off")
    AUTH_METHOD: str = os.getenv("AUTH_METHOD", "cpf").lower()
    
    # Banco de Dados & Sincronização
    DATABASE_PATH: str = os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "bot_database.db"))
    KB_DATABASE_PATH: str = os.getenv("KB_DATABASE_PATH", str(BASE_DIR / "data" / "knowledge_base.db"))
    GEO_DATABASE_PATH: str = os.getenv("GEO_DATABASE_PATH", str(BASE_DIR / "data" / "geo_cto.db"))
    SYNC_INTERVAL_HOURS: int = int(os.getenv("SYNC_INTERVAL_HOURS", "12"))

    # Malha Geográfica Geo-CTO (Criptografia em Trânsito + Repouso)
    GEO_MASTER_KEY: str = os.getenv("GEO_MASTER_KEY", "")
    GEO_BRIDGE_API_KEY: str = os.getenv("GEO_BRIDGE_API_KEY", "")
    GEO_RAIO_PADRAO_METROS: int = int(os.getenv("GEO_RAIO_PADRAO_METROS", "250"))
    GEO_RAIO_EXPANDIDO_METROS: int = int(os.getenv("GEO_RAIO_EXPANDIDO_METROS", "600"))
    GEO_LIMITE_CAIXAS: int = int(os.getenv("GEO_LIMITE_CAIXAS", "5"))
    GEO_AUDITORIA_VERDE_METROS: float = float(os.getenv("GEO_AUDITORIA_VERDE_METROS", "80"))
    GEO_AUDITORIA_AMARELO_METROS: float = float(os.getenv("GEO_AUDITORIA_AMARELO_METROS", "200"))
    GEO_OSRM_URL: str = os.getenv("GEO_OSRM_URL", "https://router.project-osrm.org")

    # Base de Conhecimento Isolada — Motor LLM Portável (off | ollama | openai_compat)
    KB_LLM_PROVIDER: str = os.getenv("KB_LLM_PROVIDER", "off").lower()
    KB_LLM_BASE_URL: str = os.getenv("KB_LLM_BASE_URL", "http://127.0.0.1:11434")
    # OWASP A10 (SSRF): por padrão só permite endpoints LLM em loopback (127.0.0.1 / ::1 / localhost)
    KB_LLM_ALLOW_REMOTE_HOSTS: str = os.getenv("KB_LLM_ALLOW_REMOTE_HOSTS", "")
    KB_LLM_MODEL: str = os.getenv("KB_LLM_MODEL", "qwen2.5:3b")
    KB_LLM_API_KEY: str = os.getenv("KB_LLM_API_KEY", "")
    KB_LLM_TIMEOUT_SECONDS: int = int(os.getenv("KB_LLM_TIMEOUT_SECONDS", "12"))

    # Painel web
    # Enquanto true, nenhuma escrita é enviada ao IXC (apenas simulada e registrada)
    IXC_DRY_RUN: bool = os.getenv("IXC_DRY_RUN", "true").lower() in ("1", "true", "yes", "sim")
    APPROVAL_MODE: str = os.getenv("APPROVAL_MODE", "manual").lower()  # manual | auto
    DASHBOARD_HOST: str = os.getenv("DASHBOARD_HOST", "127.0.0.1")
    DASHBOARD_PORT: int = int(os.getenv("DASHBOARD_PORT", "8080"))
    # OWASP A05/A07: IPs de proxies reversos confiáveis (CSV) autorizados a enviar X-Forwarded-Proto/X-Forwarded-For
    TRUSTED_PROXY_IPS: str = os.getenv("TRUSTED_PROXY_IPS", "")
    DASHBOARD_USER: str = os.getenv("DASHBOARD_USER", "admin")
    DASHBOARD_PASSWORD: str = os.getenv("DASHBOARD_PASSWORD", "")
    DASHBOARD_ADMIN_USERS: str = os.getenv("DASHBOARD_ADMIN_USERS", "")
    DASHBOARD_OPERATORS: str = os.getenv("DASHBOARD_OPERATORS", "")
    HMAC_SECRET: str = resolve_hmac_secret()
    HEALTH_PORT: int = int(os.getenv("HEALTH_PORT", "8765"))

    def verify_dashboard_credentials(self, usuario: str, senha: str) -> bool:
        u_in = (usuario or "").strip()
        p_in = senha if isinstance(senha, str) else str(senha or "")
        if not u_in or not p_in:
            return False

        matched = False
        admin_user = (self.DASHBOARD_USER or "").strip()
        admin_pass = self.DASHBOARD_PASSWORD or ""
        if admin_user and admin_pass:
            u_ok = hmac.compare_digest(u_in.encode("utf-8"), admin_user.encode("utf-8"))
            p_ok = hmac.compare_digest(p_in.encode("utf-8"), admin_pass.encode("utf-8"))
            if u_ok and p_ok:
                matched = True

        ops_raw = (self.DASHBOARD_OPERATORS or "").strip()
        if ops_raw:
            for entry in ops_raw.replace(";", ",").split(","):
                item = entry.strip()
                if not item or ":" not in item:
                    continue
                op_u, _, op_p = item.partition(":")
                op_u = op_u.strip()
                if not op_u or not op_p:
                    continue
                u_ok = hmac.compare_digest(u_in.encode("utf-8"), op_u.encode("utf-8"))
                p_ok = hmac.compare_digest(p_in.encode("utf-8"), op_p.encode("utf-8"))
                if u_ok and p_ok:
                    matched = True

        return matched

    def is_admin_user(self, usuario: str) -> bool:
        u = (usuario or "").strip().lower()
        if not u:
            return False
        admins_raw = (self.DASHBOARD_ADMIN_USERS or "").strip()
        if admins_raw:
            admins = {
                x.strip().lower()
                for x in admins_raw.replace(";", ",").split(",")
                if x.strip()
            }
            return u in admins
        default_admin = (self.DASHBOARD_USER or "admin").strip().lower()
        return hmac.compare_digest(u.encode("utf-8"), default_admin.encode("utf-8"))

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()
