"""Conexão SQLite dedicada e isolada para a Malha Geográfica (`data/geo_cto.db`).

Isolamento físico e criptográfico (Defense in Depth):
- Separado de `bot_database.db` e `knowledge_base.db`.
- Nenhuma coordenada geográfica (`latitude`/`longitude`), código de CTO (`codigo_erp`)
  ou posição GPS de técnico é armazenada em texto claro: todos os dados sensíveis residem
  exclusivamente em `payload_cifrado` (`AES-256-GCM` autenticado via `services/geo_crypto.py`).
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import aiosqlite

from config import BASE_DIR, settings

_DEFAULT_BOT_DB = (BASE_DIR / "data" / "bot_database.db").resolve()
_DEFAULT_GEO_DB = (BASE_DIR / "data" / "geo_cto.db").resolve()


def get_geo_db_path() -> Path:
    """Resolve o caminho de `geo_cto.db`, redirecionando em testes quando `DATABASE_PATH` é temporário."""
    raw_geo = getattr(settings, "GEO_DATABASE_PATH", "") or str(BASE_DIR / "data" / "geo_cto.db")
    geo_path = Path(raw_geo)
    bot_path = Path(settings.DATABASE_PATH)
    try:
        geo_resolved = geo_path.resolve()
        bot_resolved = bot_path.resolve()
        if geo_resolved == _DEFAULT_GEO_DB and bot_resolved != _DEFAULT_BOT_DB:
            return bot_resolved.parent / "geo_cto.db"
    except Exception:
        pass
    return geo_path


async def _ensure_geo_schema(conn: aiosqlite.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS caixas_atendimento (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            codigo_blind_hash TEXT UNIQUE NOT NULL,
            ixc_caixa_id TEXT,
            payload_cifrado TEXT NOT NULL,
            ativo INTEGER NOT NULL DEFAULT 1,
            lote_sync_id TEXT NOT NULL,
            atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_geo_caixas_ativo ON caixas_atendimento(ativo)"
    )

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sessoes_selecao (
            id TEXT PRIMARY KEY,
            solicitacao_id INTEGER,
            os_externa_id TEXT NOT NULL,
            telegram_user_id INTEGER NOT NULL,
            chat_id TEXT,
            payload_cifrado TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'AGUARDANDO_LOCALIZACAO',
            criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_geo_sessoes_tg_status ON sessoes_selecao(telegram_user_id, status)"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_geo_sessoes_sol ON sessoes_selecao(solicitacao_id)"
    )

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS auditoria_ativacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            solicitacao_id INTEGER,
            os_externa_id TEXT NOT NULL,
            telegram_user_id INTEGER NOT NULL,
            tecnico_nome TEXT,
            nivel_alerta TEXT NOT NULL,
            origem_selecao TEXT NOT NULL DEFAULT 'BOTAO_TELEGRAM',
            status_validacao TEXT NOT NULL DEFAULT 'PENDENTE',
            payload_cifrado TEXT NOT NULL,
            validado_por TEXT,
            validado_em TIMESTAMP,
            criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_geo_aud_status_nivel ON auditoria_ativacoes(status_validacao, nivel_alerta)"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_geo_aud_criado ON auditoria_ativacoes(criado_em)"
    )


@asynccontextmanager
async def get_geo_db():
    geo_path = get_geo_db_path()
    geo_path.parent.mkdir(parents=True, exist_ok=True)
    precisa_init = not geo_path.exists()
    async with aiosqlite.connect(str(geo_path)) as conn:
        conn.row_factory = aiosqlite.Row
        if precisa_init:
            await _ensure_geo_schema(conn)
            await conn.commit()
        yield conn


async def init_geo_db() -> None:
    """Garante inicialização das tabelas de `geo_cto.db`."""
    geo_path = get_geo_db_path()
    geo_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(geo_path)) as conn:
        conn.row_factory = aiosqlite.Row
        await _ensure_geo_schema(conn)
        await conn.commit()
