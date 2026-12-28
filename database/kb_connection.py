"""Conexão SQLite dedicada para a Base de Conhecimento Isolada (`knowledge_base.db`).

Totalmente separada de `bot_database.db` (air-gap lógico):
- Contém apenas amostras anonimizadas (sem PII), regras aprendidas e snapshots de versão.
- Se `knowledge_base.db` for removido ou recriado, a operação principal (fila, IXC e auditoria)
  permanece 100% intacta.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import json
from pathlib import Path
import aiosqlite

from config import BASE_DIR, settings
from services.kb_sanitizer import sanitizar_texto_kb

_DEFAULT_BOT_DB = (BASE_DIR / "data" / "bot_database.db").resolve()
_DEFAULT_KB_DB = (BASE_DIR / "data" / "knowledge_base.db").resolve()


def get_kb_db_path() -> Path:
    """Resolve o caminho do banco isolado da Base de Conhecimento.

    Em suítes de teste legadas que sobrescrevem apenas `settings.DATABASE_PATH` para um
    diretório temporário (mantendo `KB_DATABASE_PATH` no valor padrão), deriva
    `knowledge_base.db` no mesmo diretório temporário para garantir isolamento entre testes
    sem poluir `data/knowledge_base.db`.
    """
    kb_path = Path(settings.KB_DATABASE_PATH)
    bot_path = Path(settings.DATABASE_PATH)
    try:
        kb_resolved = kb_path.resolve()
        bot_resolved = bot_path.resolve()
        if kb_resolved == _DEFAULT_KB_DB and bot_resolved != _DEFAULT_BOT_DB:
            return bot_resolved.parent / "knowledge_base.db"
    except Exception:
        pass
    return kb_path


async def _ensure_kb_schema(conn: aiosqlite.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_amostras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            texto_hash TEXT UNIQUE NOT NULL,
            texto TEXT NOT NULL,
            autor TEXT,
            motivo TEXT NOT NULL,
            trecho TEXT,
            sugestao_json TEXT,
            impacto_json TEXT,
            estagio TEXT NOT NULL DEFAULT 'OBSERVADA',
            origem_feedback TEXT NOT NULL DEFAULT 'parser',
            ocorrencias INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'PENDENTE',
            decidido_por TEXT,
            criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_regras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo_regra TEXT NOT NULL,
            origem TEXT NOT NULL,
            destino TEXT NOT NULL,
            exemplo_texto TEXT,
            ativa BOOLEAN NOT NULL DEFAULT 1,
            criado_por TEXT,
            origem_criacao TEXT NOT NULL DEFAULT 'manual',
            usos INTEGER NOT NULL DEFAULT 0,
            correcoes_apos_uso INTEGER NOT NULL DEFAULT 0,
            ultimo_uso TIMESTAMP,
            criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(tipo_regra, origem)
        )
        """
    )

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kb_versoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            operador TEXT,
            motivo TEXT,
            snapshot_json TEXT NOT NULL
        )
        """
    )


@asynccontextmanager
async def get_kb_db():
    kb_path = get_kb_db_path()
    kb_path.parent.mkdir(parents=True, exist_ok=True)
    precisa_init = not kb_path.exists()
    async with aiosqlite.connect(str(kb_path)) as conn:
        conn.row_factory = aiosqlite.Row
        if precisa_init:
            await _ensure_kb_schema(conn)
            await conn.commit()
        yield conn


async def init_kb_db() -> None:
    """Inicializa `knowledge_base.db` e migra regras legadas de `bot_database.db` uma única vez."""
    kb_path = get_kb_db_path()
    kb_path.parent.mkdir(parents=True, exist_ok=True)

    async with aiosqlite.connect(str(kb_path)) as kb_conn:
        kb_conn.row_factory = aiosqlite.Row
        await _ensure_kb_schema(kb_conn)
        await kb_conn.commit()

        cur_count = await kb_conn.execute("SELECT COUNT(*) FROM kb_regras")
        qtd_regras = (await cur_count.fetchone())[0]
        cur_am = await kb_conn.execute("SELECT COUNT(*) FROM kb_amostras")
        qtd_amostras = (await cur_am.fetchone())[0]

        bot_path = Path(settings.DATABASE_PATH)
        if (qtd_regras == 0 or qtd_amostras == 0) and bot_path.exists():
            try:
                if bot_path.resolve() != kb_path.resolve():
                    async with aiosqlite.connect(str(bot_path)) as legacy_conn:
                        legacy_conn.row_factory = aiosqlite.Row
                        if qtd_regras == 0:
                            cur_tbl = await legacy_conn.execute(
                                "SELECT name FROM sqlite_master WHERE type='table' AND name='regras_aprendidas'"
                            )
                            if await cur_tbl.fetchone():
                                cur_r = await legacy_conn.execute(
                                    "SELECT tipo_regra, origem, destino, exemplo_texto, ativa, criado_por, criado_em "
                                    "FROM regras_aprendidas ORDER BY id ASC"
                                )
                                legacy_rules = await cur_r.fetchall()
                                for lr in legacy_rules:
                                    ex_san = sanitizar_texto_kb(lr["exemplo_texto"] or "")[:300]
                                    await kb_conn.execute(
                                        """
                                        INSERT OR IGNORE INTO kb_regras
                                            (tipo_regra, origem, destino, exemplo_texto, ativa, criado_por, origem_criacao, criado_em)
                                        VALUES (?, ?, ?, ?, ?, ?, 'migrado', COALESCE(?, CURRENT_TIMESTAMP))
                                        """,
                                        (
                                            lr["tipo_regra"],
                                            lr["origem"],
                                            lr["destino"],
                                            ex_san,
                                            lr["ativa"],
                                            lr["criado_por"],
                                            lr["criado_em"],
                                        ),
                                    )
                                if legacy_rules:
                                    cur_snap = await kb_conn.execute(
                                        "SELECT tipo_regra, origem, destino, exemplo_texto, ativa, criado_por, "
                                        "origem_criacao, usos, correcoes_apos_uso, ultimo_uso FROM kb_regras ORDER BY id ASC"
                                    )
                                    snap_rows = [dict(x) for x in await cur_snap.fetchall()]
                                    await kb_conn.execute(
                                        "INSERT INTO kb_versoes (operador, motivo, snapshot_json) VALUES (?, ?, ?)",
                                        (
                                            "sistema",
                                            "migracao_legado_bot_database",
                                            json.dumps({"regras": snap_rows}, ensure_ascii=False),
                                        ),
                                    )

                        if qtd_amostras == 0:
                            cur_tbl_a = await legacy_conn.execute(
                                "SELECT name FROM sqlite_master WHERE type='table' AND name='aprendizado_amostras'"
                            )
                            if await cur_tbl_a.fetchone():
                                cur_a = await legacy_conn.execute(
                                    "SELECT texto_hash, texto, autor, motivo, trecho, sugestao_json, "
                                    "ocorrencias, status, decidido_por, criado_em, atualizado_em "
                                    "FROM aprendizado_amostras ORDER BY id ASC"
                                )
                                for la in await cur_a.fetchall():
                                    txt_san = sanitizar_texto_kb(la["texto"] or "")
                                    estagio = (
                                        "CONFIRMADA"
                                        if la["status"] == "APRENDIDA"
                                        else ("IGNORADA" if la["status"] == "IGNORADA" else "OBSERVADA")
                                    )
                                    await kb_conn.execute(
                                        """
                                        INSERT OR IGNORE INTO kb_amostras
                                            (texto_hash, texto, autor, motivo, trecho, sugestao_json,
                                             estagio, origem_feedback, ocorrencias, status, decidido_por, criado_em, atualizado_em)
                                        VALUES (?, ?, ?, ?, ?, ?, ?, 'migrado', ?, ?, ?,
                                                COALESCE(?, CURRENT_TIMESTAMP), COALESCE(?, CURRENT_TIMESTAMP))
                                        """,
                                        (
                                            la["texto_hash"],
                                            txt_san,
                                            la["autor"],
                                            la["motivo"],
                                            sanitizar_texto_kb(la["trecho"] or ""),
                                            la["sugestao_json"],
                                            estagio,
                                            la["ocorrencias"],
                                            la["status"],
                                            la["decidido_por"],
                                            la["criado_em"],
                                            la["atualizado_em"],
                                        ),
                                    )
                        await kb_conn.commit()
            except Exception:
                pass
