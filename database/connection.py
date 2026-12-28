import os
from pathlib import Path
from contextlib import asynccontextmanager
import aiosqlite
from config import settings

@asynccontextmanager
async def get_db():
    db_path = Path(settings.DATABASE_PATH)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(db_path)) as conn:
        conn.row_factory = aiosqlite.Row
        yield conn

async def init_db():
    async with get_db() as conn:
        # Tabela de Técnicos vinculados
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS tecnicos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER UNIQUE NOT NULL,
                username TEXT,
                nome TEXT NOT NULL,
                cpf TEXT,
                matricula TEXT,
                ixc_id INTEGER NOT NULL,
                ativo BOOLEAN NOT NULL DEFAULT 1,
                data_vinculo TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                data_atualizacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Tabela de cache de OLTs do IXC
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS olts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ixc_id INTEGER UNIQUE NOT NULL,
                nome TEXT NOT NULL,
                ip TEXT,
                modelo TEXT,
                data_atualizacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Tabela de Logs de Autorização
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS logs_autorizacao (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                tecnico_nome TEXT,
                contrato TEXT,
                serial TEXT,
                olt TEXT,
                slot TEXT,
                pon TEXT,
                status TEXT NOT NULL,
                detalhe TEXT,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Feed de mensagens do grupo (visualização no painel)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS mensagens_grupo (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                telegram_id INTEGER,
                autor TEXT,
                username TEXT,
                texto TEXT,
                eh_onu BOOLEAN NOT NULL DEFAULT 0,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Fila de solicitações de autorização (aprovação manual)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS solicitacoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                telegram_id INTEGER NOT NULL,
                tecnico_nome TEXT,
                contrato TEXT, serial TEXT, olt TEXT, slot TEXT, pon TEXT,
                mac TEXT, perfil TEXT,
                status TEXT NOT NULL DEFAULT 'PENDENTE',
                resultado TEXT,
                decidido_por TEXT,
                decidido_em TIMESTAMP,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Trilha de auditoria (append-only)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS auditoria (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                evento TEXT NOT NULL,
                solicitacao_id INTEGER,
                ator TEXT,
                detalhe TEXT,
                antes_json TEXT,
                depois_json TEXT,
                modo TEXT,
                correlation_id TEXT,
                hash_anterior TEXT,
                hash_atual TEXT,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Passos planejados/executados de cada solicitação
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS solicitacao_passos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                solicitacao_id INTEGER NOT NULL,
                ordem INTEGER NOT NULL,
                codigo TEXT NOT NULL,
                titulo TEXT NOT NULL,
                modo TEXT NOT NULL DEFAULT 'AUTO',
                destrutivo BOOLEAN NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'PENDENTE',
                antes_json TEXT,
                depois_json TEXT,
                detalhe TEXT,
                atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(solicitacao_id, codigo)
            )
        """)

        # Tabela de Colaboradores sincronizados do IXC (gestão de permissão pelo Admin)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS colaboradores (
                ixc_id INTEGER PRIMARY KEY,
                nome TEXT NOT NULL,
                cpf TEXT,
                email TEXT,
                celular TEXT,
                ativo_ixc BOOLEAN NOT NULL DEFAULT 1,
                permissao BOOLEAN NOT NULL DEFAULT 0,
                telegram_id INTEGER UNIQUE,
                telegram_username TEXT,
                telegram_nome TEXT,
                decidido_por TEXT,
                data_atualizacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Inbox de Aprendizado Inteligente (mensagens não reconhecidas / typos / variações)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS aprendizado_amostras (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                texto_hash TEXT UNIQUE NOT NULL,
                texto TEXT NOT NULL,
                autor TEXT,
                motivo TEXT NOT NULL,
                trecho TEXT,
                sugestao_json TEXT,
                ocorrencias INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'PENDENTE',
                decidido_por TEXT,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Regras aprendidas pelo operador (sincronizadas com learned_rules.json)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS regras_aprendidas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tipo_regra TEXT NOT NULL,
                origem TEXT NOT NULL,
                destino TEXT NOT NULL,
                exemplo_texto TEXT,
                ativa BOOLEAN NOT NULL DEFAULT 1,
                criado_por TEXT,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tipo_regra, origem)
            )
        """)

        # Migra vínculos antigos da tabela 'tecnicos' para 'colaboradores' se existirem
        await conn.execute("""
            INSERT OR IGNORE INTO colaboradores
                (ixc_id, nome, cpf, ativo_ixc, permissao, telegram_id, telegram_username, telegram_nome)
            SELECT ixc_id, nome, cpf, ativo, ativo, telegram_id, username, nome
            FROM tecnicos WHERE ixc_id IS NOT NULL
        """)

        # Migração: colunas do fluxo por tipo de serviço (bancos já existentes)
        for coluna in (
            "tipo TEXT",
            "nome_cliente TEXT",
            "cto TEXT",
            "porta TEXT",
            "mac4 TEXT",
            "taxa TEXT",
            "extras TEXT",
            "resolucao TEXT",
            "nivel TEXT",
            "plano TEXT",
            "classificacao TEXT",
        ):
            try:
                await conn.execute(f"ALTER TABLE solicitacoes ADD COLUMN {coluna}")
            except Exception:
                pass  # já existe

        # Previne solicitações duplicadas para o mesmo (chat_id, message_id)
        try:
            await conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_solicitacoes_chat_msg "
                "ON solicitacoes(chat_id, message_id)"
            )
        except Exception:
            pass

        # Migração segura da tabela auditoria
        for coluna in (
            "antes_json TEXT",
            "depois_json TEXT",
            "modo TEXT",
            "correlation_id TEXT",
            "hash_anterior TEXT",
            "hash_atual TEXT",
        ):
            try:
                await conn.execute(f"ALTER TABLE auditoria ADD COLUMN {coluna}")
            except Exception:
                pass  # já existe

        # Triggers de imutabilidade (RNF-A2: auditoria append-only)
        await conn.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_auditoria_no_update
            BEFORE UPDATE ON auditoria
            BEGIN
                SELECT RAISE(ABORT, 'Auditoria e imutavel (append-only)');
            END;
        """)
        await conn.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_auditoria_no_delete
            BEFORE DELETE ON auditoria
            BEGIN
                SELECT RAISE(ABORT, 'Auditoria e imutavel (append-only)');
            END;
        """)

        try:
            await conn.execute("ALTER TABLE mensagens_grupo ADD COLUMN username TEXT")
        except Exception:
            pass

        # Migração segura da tabela colaboradores (Escopo, SbD e Janela/Titularidade O.S.)
        for coluna in (
            "escopo_servicos TEXT",
            "escopo_pops TEXT",
            "permissao_expira_em TEXT",
            "ixc_grupo_id TEXT",
            "ixc_usuario_status TEXT",
            "ixc_setores_json TEXT",
            "inmap_ativo INTEGER DEFAULT 0",
            "elegivel_operacional INTEGER DEFAULT 1",
            "motivo_elegibilidade TEXT",
            "override_elegibilidade INTEGER DEFAULT 0",
            "override_por TEXT",
            "override_motivo TEXT",
            "janela_inicio TEXT",
            "janela_fim TEXT",
            "exigir_titularidade_os INTEGER DEFAULT 0",
            "coringa_os INTEGER DEFAULT 0",
        ):
            try:
                await conn.execute(f"ALTER TABLE colaboradores ADD COLUMN {coluna}")
            except Exception:
                pass

        # Canais Telegram homologados por Administrador (SbD Default-Deny)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS telegram_destinos (
                chat_id TEXT PRIMARY KEY,
                titulo TEXT,
                tipo TEXT,
                status TEXT NOT NULL DEFAULT 'PENDENTE',
                escopos_json TEXT,
                solicitado_por TEXT,
                aprovado_por TEXT,
                aprovado_em TIMESTAMP,
                atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Histórico de cooldown / disparo de alertas proativos
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS alertas_proativos_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chave TEXT NOT NULL,
                tipo TEXT NOT NULL,
                chat_id TEXT,
                mensagem TEXT,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_alertas_proativos_chave ON alertas_proativos_log(chave, criado_em)"
        )
        await conn.commit()

    from database.kb_connection import init_kb_db
    from database.geo_connection import init_geo_db
    await init_kb_db()
    await init_geo_db()
