import asyncio
import logging
from typing import Dict, Any
from datetime import datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from database.models import upsert_colaboradores_ixc
from services.ixc_api import IXCClient
from config import settings

logger = logging.getLogger(__name__)
LAST_COLAB_SYNC_INFO: Dict[str, Any] = {"ts": None, "ativos": 0, "total": 0}


async def sincronizar_colaboradores(ixc_client: IXCClient | None = None) -> Dict[str, Any]:
    """Busca todos os colaboradores da tabela 'funcionarios' do IXC e atualiza o banco local."""
    client = ixc_client or IXCClient()
    registros = await client.listar_colaboradores_ixc()
    if not registros:
        logger.warning("Nenhum colaborador retornado pela API do IXC.")
        return {"ok": False, "ativos": 0, "inativos": 0, "total": 0, "revogados_drift": []}
    resumo = await upsert_colaboradores_ixc(registros)
    LAST_COLAB_SYNC_INFO.update({
        "ts": datetime.now().strftime("%H:%M:%S"),
        "ativos": resumo["ativos"],
        "total": resumo["total"],
    })
    revogados = resumo.get("revogados_drift") or []
    if revogados:
        try:
            from database import panel
            for rv in revogados:
                await panel.add_auditoria(
                    "REVOGACAO_AUTOMATICA_SBD",
                    None,
                    "AUTO_SBD_DRIFT",
                    f"Colaborador #{rv['ixc_id']} ({rv['nome']}) revogado por drift: {rv['motivo']}",
                )
        except Exception as exc:
            logger.warning("Falha ao auditar revogação SbD: %s", exc)
    logger.info("Colaboradores sincronizados do IXC: %s ativos, %s inativos.", resumo["ativos"], resumo["inativos"])
    return {"ok": True, **resumo}


class SyncService:
    def __init__(self, ixc_client: IXCClient):
        self.ixc_client = ixc_client
        self.scheduler = AsyncIOScheduler()

    async def sync_tecnicos_status(self):
        try:
            await sincronizar_colaboradores(self.ixc_client)
        except Exception as e:
            logger.error(f"Erro ao sincronizar colaboradores com o IXC: {e}")

    def start(self):
        """Inicia o agendador periódico e dispara uma sincronização inicial em background."""
        interval_hours = max(1, settings.SYNC_INTERVAL_HOURS)
        self.scheduler.add_job(
            self.sync_tecnicos_status,
            trigger="interval",
            hours=interval_hours,
            id="sync_tecnicos_job",
            replace_existing=True
        )
        self.scheduler.start()
        asyncio.create_task(self.sync_tecnicos_status())
        logger.info(f"Scheduler de sincronização iniciado (execução a cada {interval_hours}h).")

    def stop(self):
        """Para o agendador."""
        if self.scheduler.running:
            self.scheduler.shutdown()
