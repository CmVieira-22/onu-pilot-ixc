"""Modo de demonstracao local do Painel Web (sem IXC ou Telegram reais).

Popula um banco SQLite isolado (`data/demo_database.db`) com dados ficticios e
inicia o painel em `http://127.0.0.1:8080` com `IXC_DRY_RUN=true`.

Uso:
    python scripts/demo_panel.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

os.environ.setdefault("ONUPILOT_DEMO_MODE", "1")
os.environ.setdefault("DATABASE_PATH", str(ROOT_DIR / "data" / "demo_database.db"))
os.environ.setdefault("KB_DATABASE_PATH", str(ROOT_DIR / "data" / "demo_kb.db"))
os.environ.setdefault("GEO_DATABASE_PATH", str(ROOT_DIR / "data" / "demo_geo.db"))
os.environ.setdefault("IXC_DRY_RUN", "true")
os.environ.setdefault("DASHBOARD_USER", "admin")
os.environ.setdefault("DASHBOARD_PASSWORD", "demo1234")

from config import settings  # noqa: E402
from database import connection, models, panel  # noqa: E402
from services import adm_service, inconformidades_service, ixc_api, provisioning, resolver, sync_service  # noqa: E402
from services.ixc_api import IXCClient  # noqa: E402
from web.server import start_dashboard  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("demo_panel")


class DemoIXCClient:
    """Cliente IXC simulado em memoria com registros ficticios para demonstracao."""

    def __init__(self) -> None:
        self.transmissores: List[Dict[str, Any]] = [
            {"id": "10", "descricao": "Huawei - OLT 01 - POP 01"},
            {"id": "20", "descricao": "Huawei - OLT 01 - POP 02"},
        ]
        self.caixas_ftth: List[Dict[str, Any]] = [
            {"id": "501", "descricao": "CTO-12-1/04-01", "capacidade": "16"},
            {"id": "502", "descricao": "CTO-18-1/06-02", "capacidade": "16"},
            {"id": "503", "descricao": "CTO-25-2/02-01", "capacidade": "8"},
        ]
        self.clientes: List[Dict[str, Any]] = [
            {"id": "1001", "razao": "CLIENTE EXEMPLO ALPHA (DEMO)"},
            {"id": "1002", "razao": "CLIENTE EXEMPLO BETA (DEMO)"},
            {"id": "1003", "razao": "CLIENTE EXEMPLO GAMA (DEMO)"},
            {"id": "1004", "razao": "CLIENTE EXEMPLO DELTA (DEMO)"},
        ]
        self.contratos: Dict[str, Dict[str, Any]] = {
            "2001": {"id": "2001", "id_cliente": "1001", "status": "P", "status_internet": "A"},
            "2002": {"id": "2002", "id_cliente": "1002", "status": "A", "status_internet": "A"},
            "2003": {"id": "2003", "id_cliente": "1003", "status": "A", "status_internet": "A"},
            "2004": {"id": "2004", "id_cliente": "1004", "status": "A", "status_internet": "A"},
        }
        self.logins: Dict[str, Dict[str, Any]] = {
            "3001": {
                "id": "3001", "id_cliente": "1001", "id_contrato": "2001",
                "login": "2001_PRE", "autenticacao": "IPoE", "vlan": "1101",
                "id_caixa_ftth": "0", "ftth_porta": "0",
            },
            "3002": {
                "id": "3002", "id_cliente": "1002", "id_contrato": "2002",
                "login": "1/4/485754430000AA10", "autenticacao": "IPoE", "vlan": "1101",
                "id_caixa_ftth": "501", "ftth_porta": "3",
            },
            "3003": {
                "id": "3003", "id_cliente": "1003", "id_contrato": "2003",
                "login": "cliente.gama.demo", "autenticacao": "L", "vlan": "1200",
                "id_caixa_ftth": "502", "ftth_porta": "7",
            },
            "3004": {
                "id": "3004", "id_cliente": "1004", "id_contrato": "2004",
                "login": "1/4/485754430000DD44", "autenticacao": "IPoE", "vlan": "1101",
                "id_caixa_ftth": "501", "ftth_porta": "2", "ip": "100.64.12.45",
            },
        }
        self.fibras: Dict[str, Dict[str, Any]] = {
            "4001": {
                "id": "4001", "id_cliente": "1001", "id_contrato": "2001", "id_login": "3001",
                "id_transmissor": "10", "mac": "485754430000A1B2", "ponid": "0/1/4",
                "id_caixa_ftth": "0", "porta_ftth": "0", "ftth_porta": "0",
            },
            "4002": {
                "id": "4002", "id_cliente": "1002", "id_contrato": "2002", "id_login": "3002",
                "id_transmissor": "10", "mac": "485754430000AA10", "ponid": "0/1/4",
                "id_caixa_ftth": "501", "porta_ftth": "3", "ftth_porta": "3",
            },
            "4004": {
                "id": "4004", "id_cliente": "1004", "id_contrato": "2004", "id_login": "3004",
                "id_transmissor": "10", "mac": "485754430000DD44", "ponid": "0/1/4",
                "id_caixa_ftth": "501", "porta_ftth": "2", "ftth_porta": "2",
            },
        }
        self.onus_nao_autorizadas: List[Dict[str, Any]] = [
            {
                "id": "na-1", "id_transmissor": "10", "olt_nome": "Huawei - OLT 01 - POP 01",
                "ponid": "0/1/4", "slotno": "1", "ponno": "4",
                "mac": "485754430000BB22", "modelo": "EG8145X6",
            },
            {
                "id": "na-2", "id_transmissor": "20", "olt_nome": "Huawei - OLT 01 - POP 02",
                "ponid": "0/1/6", "slotno": "1", "ponno": "6",
                "mac": "485754430000CC33", "modelo": "HG8245H",
            },
        ]
        self.ordens_servico: List[Dict[str, Any]] = [
            {"id": "9001", "id_cliente": "1001", "id_contrato_kit": "2001", "status": "A", "assunto": "Instalacao FTTH"},
            {"id": "9002", "id_cliente": "1002", "id_contrato_kit": "2002", "status": "A", "assunto": "Troca de ONT"},
            {"id": "9003", "id_cliente": "1003", "id_contrato_kit": "2003", "status": "A", "assunto": "Mudanca de Endereco"},
            {"id": "9004", "id_cliente": "1004", "id_contrato_kit": "2004", "status": "A", "assunto": "Instalacao FTTH"},
        ]

    async def todas_onus(self) -> List[Dict[str, Any]]:
        return list(self.fibras.values())

    async def listar_onus_nao_autorizadas(self, id_olt: Optional[str] = None) -> List[Dict[str, Any]]:
        if id_olt:
            return [o for o in self.onus_nao_autorizadas if str(o.get("id_transmissor")) == str(id_olt)]
        return list(self.onus_nao_autorizadas)

    async def listar_transmissores(self) -> List[Dict[str, Any]]:
        return list(self.transmissores)

    async def buscar_olt(self, termo: str) -> Optional[Dict[str, Any]]:
        for t in self.transmissores:
            if str(t.get("id")) == str(termo) or str(termo).lower() in str(t.get("descricao", "")).lower():
                return t
        return None

    async def listar_caixas_ftth(self, termo: Optional[str] = None) -> List[Dict[str, Any]]:
        if not termo:
            return list(self.caixas_ftth)
        q = str(termo).lower()
        return [c for c in self.caixas_ftth if q in str(c.get("descricao", "")).lower() or q == str(c.get("id"))]

    async def buscar_cliente_por_id(self, id_cliente: str) -> Optional[Dict[str, Any]]:
        for c in self.clientes:
            if str(c.get("id")) == str(id_cliente):
                return c
        return None

    async def buscar_clientes_por_nome(self, nome: str) -> List[Dict[str, Any]]:
        n_low = nome.lower()
        return [c for c in self.clientes if n_low in str(c.get("razao", "")).lower()]

    async def contratos_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return [c for c in self.contratos.values() if str(c.get("id_cliente")) == str(id_cliente)]

    async def buscar_contrato(self, id_contrato: str) -> Optional[Dict[str, Any]]:
        return self.contratos.get(str(id_contrato))

    async def logins_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return [lg for lg in self.logins.values() if str(lg.get("id_cliente")) == str(id_cliente)]

    async def os_abertas_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return [o for o in self.ordens_servico if str(o.get("id_cliente")) == str(id_cliente)]

    async def listar_os_agenda_dia(self, data_iso: Optional[str] = None) -> List[Dict[str, Any]]:
        return list(self.ordens_servico)

    async def logins_da_caixa_porta(self, id_caixa_ftth: str, porta: str) -> List[Dict[str, Any]]:
        return [
            lg for lg in self.logins.values()
            if str(lg.get("id_caixa_ftth")) == str(id_caixa_ftth)
            and IXCClient._porta_equivale(lg.get("ftth_porta"), porta)
        ]

    async def fibras_da_caixa_porta(self, id_caixa_ftth: str, porta: str) -> List[Dict[str, Any]]:
        return [
            f for f in self.fibras.values()
            if str(f.get("id_caixa_ftth")) == str(id_caixa_ftth)
            and IXCClient._porta_equivale(f.get("porta_ftth"), porta)
        ]

    async def listar_todos(self, tabela: str, *_args: Any, **_kwargs: Any) -> List[Dict[str, Any]]:
        mapa = {
            "radpop_radio": self.transmissores,
            "rad_caixa_ftth": self.caixas_ftth,
            "fh_onu_nao_autorizadas": self.onus_nao_autorizadas,
            "radpop_radio_cliente_fibra": list(self.fibras.values()),
        }
        return list(mapa.get(tabela, []))

    async def listar_colaboradores_ixc(self) -> List[Dict[str, Any]]:
        return []


async def popular_demo(fake: DemoIXCClient) -> None:
    """Insere solicitacoes ficticias caso o banco demo ainda esteja vazio."""
    existentes = await panel.list_solicitacoes(limit=5)
    if existentes:
        return

    agora = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

    # Colaboradores fictícios para a aba Equipe de Campo
    await models.upsert_colaboradores_ixc([
        {"id": 701, "funcionario": "Lucas Campo (Demo)", "cpf": "00000000191", "_ativo_ixc": True, "_ixc_grupo_id": "4"},
        {"id": 702, "funcionario": "Mariana Rede (Demo)", "cpf": "00000000272", "_ativo_ixc": True, "_ixc_grupo_id": "23"},
    ])
    await models.vincular_telegram_colaborador(701, 5001, "lucas_demo", "Lucas Campo", "admin")
    await models.set_permissao_colaborador(701, True, "admin")
    await models.vincular_telegram_colaborador(702, 5002, "mariana_demo", "Mariana Rede", "admin")
    await models.set_permissao_colaborador(702, True, "admin")

    # 1) Instalação IPoE pronta na fila
    s1 = await panel.criar_solicitacao(
        "-100900001", 101, 5001, "Lucas Campo (Demo)",
        SimpleNamespace(
            tipo="instalacao", nome="CLIENTE EXEMPLO ALPHA (DEMO)",
            cto="CTO-12-1/04-01", porta="05", mac4="A1B2", taxa="Isento",
            extras={"id_cliente_msg": "1001"}, correcoes=[], confianca=1.0, faltando=[],
        ),
    )
    sol1 = await panel.get_solicitacao(s1)
    await panel.set_resolucao(s1, await resolver.resolver(sol1, client=fake))

    # 2) Troca de equipamento com confirmação de desautorização
    s2 = await panel.criar_solicitacao(
        "-100900001", 102, 5002, "Mariana Rede (Demo)",
        SimpleNamespace(
            tipo="troca_equipamento", nome="CLIENTE EXEMPLO BETA (DEMO)",
            cto="CTO-12-1/04-01", porta="03", mac4="BB22", taxa="Isento",
            extras={"id_cliente_msg": "1002", "mac_antigo": "AA10"},
            correcoes=[], confianca=1.0, faltando=[],
        ),
    )
    sol2 = await panel.get_solicitacao(s2)
    await panel.set_resolucao(s2, await resolver.resolver(sol2, client=fake))

    # 3) PPPoE (Cola Rápida manual, PPPOE-ASSISTIDO)
    s3 = await panel.criar_solicitacao(
        "-100900001", 103, 5001, "Lucas Campo (Demo)",
        SimpleNamespace(
            tipo="mudanca_endereco", nome="CLIENTE EXEMPLO GAMA (DEMO)",
            cto="CTO-18-1/06-02", porta="08", mac4="CC33", taxa="Isento",
            extras={"id_cliente_msg": "1003"}, correcoes=[], confianca=1.0, faltando=[],
        ),
    )
    sol3 = await panel.get_solicitacao(s3)
    await panel.set_resolucao(s3, await resolver.resolver(sol3, client=fake))

    # 4) Histórico concluído com diagnóstico óptico para popular KPIs e Auditoria SHA-256
    s4 = await panel.criar_solicitacao(
        "-100900001", 104, 5002, "Mariana Rede (Demo)",
        SimpleNamespace(
            tipo="instalacao", nome="CLIENTE EXEMPLO DELTA (DEMO)",
            cto="CTO-12-1/04-01", porta="02", mac4="DD44", taxa="Isento",
            extras={"id_cliente_msg": "1004"}, correcoes=[], confianca=1.0, faltando=[],
        ),
    )
    diag_demo = {
        "plano": {"tipo": "instalacao", "classificacao": "AUTOMATICO_COM_CONFIRMACAO", "vlan": "1101", "perfil": "10"},
        "diagnostico": {
            "veredito": "OK",
            "titulo_veredito": "ONT online com sinal dentro do padrão",
            "sinal_rx": "-18.6",
            "sinal_tx": "2.1",
            "nivel_sinal": "Normal",
            "run_state": "online",
            "ip_recebido": "100.64.12.45",
        },
    }
    await panel.set_resolucao(s4, diag_demo)
    t_criado = (agora - timedelta(minutes=12)).strftime("%Y-%m-%d %H:%M:%S")
    t_decidido = (agora - timedelta(minutes=11)).strftime("%Y-%m-%d %H:%M:%S")
    async with connection.get_db() as conn:
        await conn.execute(
            """UPDATE solicitacoes
               SET status = 'EXECUTADA', classificacao = 'AUTOMATICO_COM_CONFIRMACAO',
                   resultado = '[SIMULAÇÃO] Provisionamento IPoE concluído',
                   decidido_por = 'admin', criado_em = ?, decidido_em = ?
               WHERE id = ?""",
            (t_criado, t_decidido, s4),
        )
        await conn.commit()
    await panel.add_auditoria("DEMO_INICIALIZADA", s4, "sistema", "Ambiente de demonstração populado com dados fictícios.", modo="SIMULADO")


async def main() -> None:
    settings.IXC_DRY_RUN = True
    if not settings.DASHBOARD_PASSWORD:
        settings.DASHBOARD_PASSWORD = "demo1234"

    await connection.init_db()
    fake = DemoIXCClient()
    provisioning.ixc_client = fake  # type: ignore[assignment]
    resolver.ixc = fake  # type: ignore[assignment]
    adm_service.IXCClient = lambda *_a, **_kw: fake  # type: ignore[misc,assignment]
    inconformidades_service.IXCClient = lambda *_a, **_kw: fake  # type: ignore[misc,assignment]
    sync_service.IXCClient = lambda *_a, **_kw: fake  # type: ignore[misc,assignment]
    ixc_api.IXCClient = lambda *_a, **_kw: fake  # type: ignore[misc,assignment]
    await popular_demo(fake)

    runner = await start_dashboard(bot=None)
    url = f"http://{settings.DASHBOARD_HOST}:{settings.DASHBOARD_PORT}"
    logger.info("Painel de demonstracao ativo em %s (usuario=%s | senha=%s | IXC_DRY_RUN=true)",
                url, settings.DASHBOARD_USER, settings.DASHBOARD_PASSWORD)
    stop = asyncio.Event()
    try:
        await stop.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
