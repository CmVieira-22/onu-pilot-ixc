from .connection import init_db, get_db
from .models import (
    get_tecnico_by_telegram_id,
    save_tecnico,
    update_tecnico_status,
    list_all_tecnicos,
    save_autorizacao_log,
    get_recent_logs,
)

__all__ = [
    "init_db",
    "get_db",
    "get_tecnico_by_telegram_id",
    "save_tecnico",
    "update_tecnico_status",
    "list_all_tecnicos",
    "save_autorizacao_log",
    "get_recent_logs",
]
