"""Suíte completa de testes da Dashboard Executiva de KPIs, Taxonomia de Erros,
Adaptação de Técnicos, Exportação CSV, RBAC Admin-Only e Conformidade CSP/UI.
"""
from __future__ import annotations

import base64
import csv
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
from typing import Any, Dict, Optional
import unittest

from aiohttp.test_utils import TestClient, TestServer

from config import settings
from database import connection, panel
from services import kpi_service
from web import server as web_server
from web.server import create_app


ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT_DIR / "web" / "static"


def _basic_headers(user: str, password: str) -> Dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _fmt_ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


class TestKpiDashboard(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp_dir = Path(self._tmp.name)

        self._orig_db = settings.DATABASE_PATH
        self._orig_kb_db = getattr(settings, "KB_DATABASE_PATH", None)
        self._orig_user = settings.DASHBOARD_USER
        self._orig_pass = settings.DASHBOARD_PASSWORD
        self._orig_admins = getattr(settings, "DASHBOARD_ADMIN_USERS", "")
        self._orig_ops = getattr(settings, "DASHBOARD_OPERATORS", "")

        settings.DATABASE_PATH = str(tmp_dir / "kpi_bot_test.db")
        if hasattr(settings, "KB_DATABASE_PATH"):
            settings.KB_DATABASE_PATH = str(tmp_dir / "kpi_kb_test.db")
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "segredo_admin_123"
        if hasattr(settings, "DASHBOARD_ADMIN_USERS"):
            settings.DASHBOARD_ADMIN_USERS = ""
        if hasattr(settings, "DASHBOARD_OPERATORS"):
            settings.DASHBOARD_OPERATORS = "operador_noc:senha_op_123"

        web_server._LOGIN_FAILS.clear()
        web_server._ACTIVE_SESSIONS.clear()

        await connection.init_db()

    async def asyncTearDown(self):
        web_server._LOGIN_FAILS.clear()
        web_server._ACTIVE_SESSIONS.clear()

        settings.DATABASE_PATH = self._orig_db
        if self._orig_kb_db is not None:
            settings.KB_DATABASE_PATH = self._orig_kb_db
        settings.DASHBOARD_USER = self._orig_user
        settings.DASHBOARD_PASSWORD = self._orig_pass
        if hasattr(settings, "DASHBOARD_ADMIN_USERS"):
            settings.DASHBOARD_ADMIN_USERS = self._orig_admins
        if hasattr(settings, "DASHBOARD_OPERATORS"):
            settings.DASHBOARD_OPERATORS = self._orig_ops

        self._tmp.cleanup()

    async def _inserir_solicitacao_completa(
        self,
        *,
        msg_id: int,
        tecnico_nome: str,
        tipo: str = "instalacao",
        nome_cliente: str = "Cliente Teste",
        status: str = "EXECUTADA",
        classificacao: str = "AUTOMATICO_COM_CONFIRMACAO",
        criado_em: Optional[str] = None,
        decidido_em: Optional[str] = None,
        decidido_por: Optional[str] = "admin",
        resultado: Optional[str] = "Plano executado com sucesso",
        cto: str = "12",
        porta: str = "04",
        mac4: str = "A1B2",
        extras: Optional[Dict[str, Any]] = None,
        resolucao: Optional[Dict[str, Any]] = None,
        correcoes: Optional[list] = None,
        confianca: Optional[float] = None,
        faltando: Optional[list] = None,
    ) -> int:
        dados_obj = SimpleNamespace(
            tipo=tipo,
            nome=nome_cliente,
            cto=cto,
            porta=porta,
            mac4=mac4,
            taxa="isento",
            extras=dict(extras or {}),
            correcoes=correcoes,
            confianca=confianca,
            faltando=faltando,
        )
        sid = await panel.criar_solicitacao(
            chat_id="-100999888",
            message_id=msg_id,
            telegram_id=1000 + msg_id,
            tecnico_nome=tecnico_nome,
            dados=dados_obj,
        )
        if resolucao is not None:
            await panel.set_resolucao(sid, resolucao)

        async with connection.get_db() as conn:
            await conn.execute(
                """UPDATE solicitacoes
                   SET status = ?,
                       classificacao = COALESCE(?, classificacao),
                       resultado = ?,
                       decidido_por = ?,
                       criado_em = COALESCE(?, criado_em),
                       decidido_em = ?
                   WHERE id = ?""",
                (
                    status,
                    classificacao,
                    resultado,
                    decidido_por,
                    criado_em,
                    decidido_em,
                    sid,
                ),
            )
            await conn.commit()
        return sid

    async def test_1_calculo_kpis_executivos_contagens_taxas_e_sla(self):
        """Valida contagens exatas, taxas percentuais, Zero-Touch e SLA médio em calcular_dashboard_kpis."""
        agora = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        diag_ok = {
            "diagnostico": {
                "veredito": "OK",
                "sinal_rx": "-19.4",
                "nivel_sinal": "Normal",
                "run_state": "online",
            },
            "plano": {"tipo": "instalacao", "classificacao": "AUTOMATICO_COM_CONFIRMACAO"},
        }

        # 1) Sucesso automático #1 (SLA = 60s, Zero-Touch)
        await self._inserir_solicitacao_completa(
            msg_id=1,
            tecnico_nome="Carlos Silva",
            tipo="instalacao",
            status="EXECUTADA",
            classificacao="AUTOMATICO_COM_CONFIRMACAO",
            criado_em=_fmt_ts(agora - timedelta(seconds=120)),
            decidido_em=_fmt_ts(agora - timedelta(seconds=60)),
            resolucao=diag_ok,
        )
        # 2) Sucesso automático #2 (SLA = 120s, Zero-Touch)
        await self._inserir_solicitacao_completa(
            msg_id=2,
            tecnico_nome="Carlos Silva",
            tipo="troca_equipamento",
            status="EXECUTADA",
            classificacao="AUTOMATICO_COM_CONFIRMACAO",
            criado_em=_fmt_ts(agora - timedelta(seconds=180)),
            decidido_em=_fmt_ts(agora - timedelta(seconds=60)),
            resolucao=diag_ok,
        )
        # 3) Sucesso manual PPPoE (SLA = 90s, teve revisão assistida -> não é Zero-Touch)
        await self._inserir_solicitacao_completa(
            msg_id=3,
            tecnico_nome="Marcos Rede",
            tipo="mudanca_endereco",
            status="CONCLUIDO_MANUAL",
            classificacao="MANUAL",
            criado_em=_fmt_ts(agora - timedelta(seconds=150)),
            decidido_em=_fmt_ts(agora - timedelta(seconds=60)),
            extras={"revisao_assistida": "1", "campos_faltando_msg": ["porta"]},
        )
        # 4) Rejeitada (SLA = 50s)
        await self._inserir_solicitacao_completa(
            msg_id=4,
            tecnico_nome="Marcos Rede",
            tipo="instalacao",
            status="REJEITADA",
            criado_em=_fmt_ts(agora - timedelta(seconds=110)),
            decidido_em=_fmt_ts(agora - timedelta(seconds=60)),
            resultado="Cliente ausente no local",
        )
        # 5) Falha Parcial (SLA = 80s)
        await self._inserir_solicitacao_completa(
            msg_id=5,
            tecnico_nome="Marcos Rede",
            tipo="instalacao",
            status="FALHA_PARCIAL",
            criado_em=_fmt_ts(agora - timedelta(seconds=140)),
            decidido_em=_fmt_ts(agora - timedelta(seconds=60)),
            resultado="Falha no passo AUTORIZAR_ONU_OLT",
        )
        # 6) Erro (SLA = 80s)
        await self._inserir_solicitacao_completa(
            msg_id=6,
            tecnico_nome="Marcos Rede",
            tipo="troca_equipamento",
            status="ERRO",
            criado_em=_fmt_ts(agora - timedelta(seconds=140)),
            decidido_em=_fmt_ts(agora - timedelta(seconds=60)),
            resultado="Timeout API IXC",
        )
        # 7) Pendente na fila (não decidida)
        await self._inserir_solicitacao_completa(
            msg_id=7,
            tecnico_nome="Carlos Silva",
            tipo="instalacao",
            status="PENDENTE",
            criado_em=_fmt_ts(agora - timedelta(seconds=30)),
            decidido_em=None,
            decidido_por=None,
            resultado=None,
        )

        kpis = await kpi_service.calcular_dashboard_kpis(periodo="30d")
        resumo = kpis["resumo"]

        self.assertEqual(resumo["total_solicitacoes"], 7)
        self.assertEqual(resumo["sucessos"], 3)
        self.assertEqual(resumo["sucessos_automaticos"], 2)
        self.assertEqual(resumo["sucessos_manuais"], 1)
        self.assertEqual(resumo["rejeitadas"], 1)
        self.assertEqual(resumo["falhas"], 2)
        self.assertEqual(resumo["pendentes"], 1)

        # Decididas = 3 sucessos + 1 rejeitada + 2 falhas = 6
        self.assertAlmostEqual(resumo["taxa_sucesso_pct"], 50.0, places=1)
        self.assertAlmostEqual(resumo["taxa_rejeicao_pct"], 16.7, places=1)
        # Zero-touch: 2 solicitações perfeitas e concluídas com sucesso (2/7=28.6% ou 2/6=33.3%)
        self.assertIn(round(float(resumo["taxa_zero_touch_pct"]), 1), (28.6, 33.3))
        # SLA médio sobre as 6 decididas: (60 + 120 + 90 + 50 + 80 + 80) / 6 = 80s
        self.assertAlmostEqual(float(resumo["sla_medio_segundos"]), 80.0, delta=1.0)
        self.assertTrue(bool(resumo.get("sla_medio_formatado")))

    async def test_2_filtros_periodo_tecnico_tipo_e_datas_customizadas(self):
        """Valida filtragem isolada e combinada por período, técnico, tipo e intervalo de datas."""
        agora = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        ontem = _fmt_ts(agora - timedelta(days=1))
        antiga_60d = _fmt_ts(agora - timedelta(days=60))

        await self._inserir_solicitacao_completa(
            msg_id=10,
            tecnico_nome="Tecnico Alfa",
            tipo="instalacao",
            status="EXECUTADA",
            criado_em=ontem,
            decidido_em=ontem,
        )
        await self._inserir_solicitacao_completa(
            msg_id=11,
            tecnico_nome="Tecnico Alfa",
            tipo="troca_equipamento",
            status="REJEITADA",
            criado_em=ontem,
            decidido_em=ontem,
            resultado="MAC divergente",
        )
        await self._inserir_solicitacao_completa(
            msg_id=12,
            tecnico_nome="Tecnico Beta",
            tipo="mudanca_endereco",
            status="EXECUTADA",
            criado_em=antiga_60d,
            decidido_em=antiga_60d,
        )

        # Filtro 7d exclui a de 60 dias atrás
        r_7d = await kpi_service.calcular_dashboard_kpis(periodo="7d")
        self.assertEqual(r_7d["resumo"]["total_solicitacoes"], 2)

        # Filtro 'tudo' traz todas as 3
        r_tudo = await kpi_service.calcular_dashboard_kpis(periodo="tudo")
        self.assertEqual(r_tudo["resumo"]["total_solicitacoes"], 3)
        self.assertIn("Tecnico Alfa", r_tudo["filtros"]["tecnicos_disponiveis"])
        self.assertIn("Tecnico Beta", r_tudo["filtros"]["tecnicos_disponiveis"])

        # Filtro por técnico (case-insensitive)
        r_alfa = await kpi_service.calcular_dashboard_kpis(periodo="tudo", tecnico="tecnico alfa")
        self.assertEqual(r_alfa["resumo"]["total_solicitacoes"], 2)
        self.assertEqual(r_alfa["resumo"]["sucessos"], 1)
        self.assertEqual(r_alfa["resumo"]["rejeitadas"], 1)

        # Filtro por tipo de serviço
        r_mud = await kpi_service.calcular_dashboard_kpis(periodo="tudo", tipo="mudanca_endereco")
        self.assertEqual(r_mud["resumo"]["total_solicitacoes"], 1)
        self.assertEqual(r_mud["resumo"]["sucessos"], 1)

        # Filtro por data_inicio / data_fim explícito cobrindo apenas o registro antigo (60d atrás)
        dt_alvo = (agora - timedelta(days=60)).strftime("%Y-%m-%d")
        r_custom = await kpi_service.calcular_dashboard_kpis(
            data_inicio=dt_alvo,
            data_fim=dt_alvo,
        )
        self.assertEqual(r_custom["resumo"]["total_solicitacoes"], 1)
        self.assertEqual(r_custom["resumo"]["sucessos"], 1)

    async def test_3_inteligencia_e_taxonomia_erros_4_familias_causa_raiz_e_acao(self):
        """Valida classificação das 4 famílias de erro com causa_raiz e acao_recomendada compreensíveis."""
        # 1) Família envio_tecnico: revisão assistida com campos faltando + inversão ANTIGA_JA_CADASTRADA
        await self._inserir_solicitacao_completa(
            msg_id=20,
            tecnico_nome="Lucas Campo",
            tipo="instalacao",
            status="PENDENTE",
            extras={"revisao_assistida": "1", "campos_faltando_msg": ["cto", "porta"]},
            faltando=["cto", "porta"],
            decidido_em=None,
        )
        await self._inserir_solicitacao_completa(
            msg_id=21,
            tecnico_nome="Lucas Campo",
            tipo="troca_equipamento",
            status="PENDENTE",
            decidido_em=None,
            resolucao={
                "nivel": "validar",
                "papel_mac": "ANTIGA_JA_CADASTRADA",
                "alertas": [
                    "⚠️ Possível inversão: o GPON 1111 pertence à ONU ANTIGA já cadastrada no cliente."
                ],
                "plano": {
                    "tipo": "troca_equipamento",
                    "classificacao": "REQUER_ESCOLHA",
                    "papel_mac": "ANTIGA_JA_CADASTRADA",
                },
            },
        )

        # 2) Família regras_negocio: SEM_OS_ABERTA e PORTA_OCUPADA
        await self._inserir_solicitacao_completa(
            msg_id=22,
            tecnico_nome="Pedro Fibra",
            tipo="instalacao",
            status="PENDENTE",
            decidido_em=None,
            resolucao={
                "nivel": "bloqueado",
                "validacao_os": {
                    "status": "SEM_OS_ABERTA",
                    "aprovada": False,
                    "motivos": ["Nenhuma O.S. aberta encontrada para este cliente."],
                },
                "alertas": ["SEM_OS_ABERTA: Nenhuma O.S. aberta encontrada."],
                "plano": {
                    "tipo": "instalacao",
                    "classificacao": "BLOQUEADO",
                    "motivos_bloqueio": ["SEM_OS_ABERTA"],
                },
            },
        )
        await self._inserir_solicitacao_completa(
            msg_id=23,
            tecnico_nome="Pedro Fibra",
            tipo="instalacao",
            status="PENDENTE",
            decidido_em=None,
            resolucao={
                "nivel": "validar",
                "contexto_plano": {"ocupante": {"ocupada": True, "contrato_ativo": True}},
                "alertas": ["PORTA_OCUPADA: Porta 04 ocupada por outro contrato ativo."],
                "plano": {
                    "tipo": "instalacao",
                    "classificacao": "AUTOMATICO_COM_CONFIRMACAO",
                    "passos": [
                        {
                            "ordem": 1,
                            "codigo": "LIBERAR_PORTA_OCUPANTE",
                            "titulo": "Liberar porta ocupada",
                            "destrutivo": True,
                            "status": "BLOQUEADO",
                            "detalhe": "PORTA_OCUPADA na CTO 12 porta 04",
                        }
                    ],
                },
            },
        )

        # 3) Família infra_ixc_olt: passo AUTORIZAR_ONU_OLT falho + sinal RX crítico -29.5 dBm + FALHA_CONEXAO_IXC
        sid_olt = await self._inserir_solicitacao_completa(
            msg_id=24,
            tecnico_nome="Rafael OLT",
            tipo="instalacao",
            status="FALHA_PARCIAL",
            resultado="Falha no passo AUTORIZAR_ONU_OLT: System is busy",
            resolucao={
                "nivel": "pronto",
                "diagnostico": {
                    "veredito": "ERRO",
                    "sinal_rx": "-29.5",
                    "nivel_sinal": "Crítico",
                    "run_state": "online",
                },
                "plano": {
                    "tipo": "instalacao",
                    "classificacao": "AUTOMATICO_COM_CONFIRMACAO",
                    "passos": [
                        {
                            "ordem": 1,
                            "codigo": "AUTORIZAR_ONU_OLT",
                            "titulo": "Autorizar ONU na OLT",
                            "status": "FALHOU",
                            "detalhe": "Failure: System is busy",
                        }
                    ],
                },
            },
        )
        await panel.atualizar_passo_solicitacao(
            sid_olt,
            "AUTORIZAR_ONU_OLT",
            "FALHOU",
            detalhe="Failure: System is busy",
        )
        await panel.add_auditoria(
            "FALHA_CONEXAO_IXC",
            None,
            "monitor",
            "Falha de conexão com IXC (ixc.provedor.com.br): TimeoutError",
        )

        # 4) Família rejeicao_operacional: solicitação REJEITADA com motivo do operador
        sid_rej = await self._inserir_solicitacao_completa(
            msg_id=25,
            tecnico_nome="Lucas Campo",
            tipo="troca_equipamento",
            status="REJEITADA",
            resultado="Solicitação duplicada enviada duas vezes no grupo",
        )
        await panel.add_auditoria(
            "REJEITADA",
            sid_rej,
            "admin",
            "Solicitação duplicada enviada duas vezes no grupo",
        )

        kpis = await kpi_service.calcular_dashboard_kpis(periodo="30d")
        intel = kpis["inteligencia_erros"]

        self.assertGreaterEqual(intel["total_ocorrencias"], 5)
        familias_map = {f["familia"]: f for f in intel["por_familia"]}
        for fam_esperada in ("envio_tecnico", "regras_negocio", "infra_ixc_olt", "rejeicao_operacional"):
            self.assertIn(fam_esperada, familias_map)
            self.assertGreaterEqual(
                familias_map[fam_esperada]["quantidade"],
                1,
                f"Família {fam_esperada} deveria ter pelo menos 1 ocorrência classificada",
            )

        self.assertTrue(len(intel["top_causas"]) >= 4)
        for causa in intel["top_causas"]:
            self.assertTrue(bool((causa.get("explicacao") or "").strip()))
            self.assertTrue(bool((causa.get("acao_recomendada") or "").strip()))

        self.assertTrue(len(intel["incidentes_recentes"]) >= 4)
        for inc in intel["incidentes_recentes"]:
            self.assertTrue(len((inc.get("causa_raiz") or "").strip()) >= 8)
            self.assertTrue(len((inc.get("acao_recomendada") or "").strip()) >= 8)

    async def test_4_adaptacao_tecnicos_e_persistencia_telemetria_parser(self):
        """Valida persistência de correcoes_parser/confianca_parser e ranking/nível de adaptação."""
        # Verifica persistência direta via panel.criar_solicitacao
        sid_meta = await self._inserir_solicitacao_completa(
            msg_id=30,
            tecnico_nome="Beto Em Treinamento",
            tipo="instalacao",
            status="PENDENTE",
            correcoes=["rotulo:cxa->cto"],
            confianca=0.88,
            faltando=["porta"],
            extras={"revisao_assistida": "1"},
            decidido_em=None,
        )
        sol_salva = await panel.get_solicitacao(sid_meta)
        self.assertIsNotNone(sol_salva)
        self.assertEqual(sol_salva["extras"].get("correcoes_parser"), ["rotulo:cxa->cto"])
        self.assertAlmostEqual(float(sol_salva["extras"].get("confianca_parser")), 0.88, places=2)
        self.assertTrue(bool(sol_salva["extras"].get("campos_faltando_msg")))

        # Técnico A: 100% envios perfeitos e RX -19.2 dBm -> excelente (>= 85)
        for idx in range(4):
            await self._inserir_solicitacao_completa(
                msg_id=40 + idx,
                tecnico_nome="Ana Excelencia",
                tipo="instalacao",
                status="EXECUTADA",
                confianca=1.0,
                resolucao={
                    "diagnostico": {
                        "veredito": "OK",
                        "sinal_rx": "-19.2",
                        "nivel_sinal": "Normal",
                        "run_state": "online",
                    },
                    "plano": {"tipo": "instalacao", "classificacao": "AUTOMATICO_COM_CONFIRMACAO"},
                },
            )

        # Técnico B: revisões assistidas, correção pelo operador, INCOMPLETA no grupo e rejeição
        sid_b2 = await self._inserir_solicitacao_completa(
            msg_id=50,
            tecnico_nome="Beto Em Treinamento",
            tipo="troca_equipamento",
            status="REJEITADA",
            extras={"revisao_assistida": "1", "campos_faltando_msg": ["mac4"]},
            faltando=["mac4"],
            resultado="Faltou informar o MAC novo da ONT",
        )
        await panel.add_auditoria(
            "CORRIGIR_DADOS_SOLICITACAO",
            sid_meta,
            "admin",
            "Operador preencheu porta ausente no card",
        )
        await panel.add_auditoria(
            "INCOMPLETA",
            None,
            "Beto Em Treinamento",
            "Instalação: faltando ['cto', 'porta']",
        )
        await panel.add_auditoria(
            "REJEITADA",
            sid_b2,
            "admin",
            "Faltou informar o MAC novo da ONT",
        )

        kpis = await kpi_service.calcular_dashboard_kpis(periodo="30d")
        por_tec = {t["tecnico"]: t for t in kpis["adaptacao_tecnicos"]}

        self.assertIn("Ana Excelencia", por_tec)
        self.assertIn("Beto Em Treinamento", por_tec)

        ana = por_tec["Ana Excelencia"]
        beto = por_tec["Beto Em Treinamento"]

        self.assertGreaterEqual(float(ana["indice_adaptacao"]), 85.0)
        self.assertEqual(ana["nivel_adaptacao"], "excelente")
        self.assertEqual(ana["envios_perfeitos"], 4)
        self.assertIsNotNone(ana["rx_medio_dbm"])
        self.assertAlmostEqual(float(ana["rx_medio_dbm"]), -19.2, places=1)

        self.assertLess(float(beto["indice_adaptacao"]), float(ana["indice_adaptacao"]))
        self.assertLess(float(beto["indice_adaptacao"]), 65.0)
        self.assertIn(beto["nivel_adaptacao"], ("amostra_insuficiente", "requer_apoio"))
        self.assertGreaterEqual(beto["incompletas_grupo"], 1)
        self.assertGreaterEqual(beto["corrigidos_operador"], 1)
        self.assertTrue(bool((beto.get("principal_erro") or "").strip()))
        self.assertNotEqual(beto.get("principal_erro"), "Nenhum desvio recorrente")
        self.assertTrue(len((beto.get("orientacao_construtiva") or "").strip()) >= 12)

    async def test_5_exportacao_csv_kpis_completa(self):
        """Valida estrutura e conteúdo da exportação CSV gerada por gerar_csv_kpis."""
        await self._inserir_solicitacao_completa(
            msg_id=60,
            tecnico_nome="Tecnico CSV",
            tipo="instalacao",
            status="EXECUTADA",
            resolucao={
                "diagnostico": {"veredito": "OK", "sinal_rx": "-18.7", "nivel_sinal": "Normal"}
            },
        )
        await self._inserir_solicitacao_completa(
            msg_id=61,
            tecnico_nome="Tecnico CSV",
            tipo="troca_equipamento",
            status="REJEITADA",
            resultado="CTO informada incorreta",
        )

        csv_texto = await kpi_service.gerar_csv_kpis(periodo="30d")
        self.assertTrue(isinstance(csv_texto, str) and len(csv_texto) > 50)
        limpo = csv_texto.lstrip("\ufeff")
        linhas = [row for row in csv.reader(io.StringIO(limpo)) if any(c.strip() for c in row)]
        self.assertGreaterEqual(len(linhas), 6)
        self.assertIn("Tecnico CSV", limpo)
        # Confirma presença de dados de resumo, erros e adaptação
        texto_low = limpo.lower()
        self.assertTrue("sucesso" in texto_low)
        self.assertTrue("rejeitad" in texto_low)
        self.assertTrue("adapta" in texto_low or "tecnico csv" in texto_low)

    async def test_6_rbac_estrito_admin_only_rotas_http_cookie_e_basic(self):
        """Valida RBAC 401 (anônimo), 200 (admin) e 403 Forbidden (operador não-admin) em /api/admin/kpis*."""
        await self._inserir_solicitacao_completa(
            msg_id=70,
            tecnico_nome="Tecnico RBAC",
            tipo="instalacao",
            status="EXECUTADA",
        )

        app = create_app(bot=None)

        # 1) Sem autenticação -> 401 Unauthorized
        async with TestClient(TestServer(app)) as anon_client:
            r_unauth_json = await anon_client.get("/api/admin/kpis")
            self.assertEqual(r_unauth_json.status, 401)
            r_unauth_csv = await anon_client.get("/api/admin/kpis/csv")
            self.assertEqual(r_unauth_csv.status, 401)

        # 2) Login como ADMIN (DASHBOARD_USER) -> is_admin=True e acesso liberado (200)
        async with TestClient(TestServer(app)) as admin_client:
            r_login_adm = await admin_client.post(
                "/api/auth/login",
                json={"usuario": "admin", "senha": "segredo_admin_123"},
            )
            self.assertEqual(r_login_adm.status, 200)
            d_login_adm = await r_login_adm.json()
            self.assertTrue(d_login_adm["ok"])
            self.assertIs(d_login_adm.get("is_admin"), True)

            r_me_adm = await admin_client.get("/api/auth/me")
            self.assertEqual(r_me_adm.status, 200)
            d_me_adm = await r_me_adm.json()
            self.assertIs(d_me_adm.get("is_admin"), True)

            r_kpis = await admin_client.get("/api/admin/kpis?periodo=30d")
            self.assertEqual(r_kpis.status, 200)
            d_kpis = await r_kpis.json()
            self.assertTrue(d_kpis["ok"])
            self.assertEqual(d_kpis["resumo"]["total_solicitacoes"], 1)

            r_csv = await admin_client.get("/api/admin/kpis/csv?periodo=30d")
            self.assertEqual(r_csv.status, 200)
            self.assertIn("text/csv", r_csv.headers.get("Content-Type", ""))
            csv_body = await r_csv.text()
            self.assertIn("Tecnico RBAC", csv_body)

        # Confirma registro de EXPORTAR_KPIS_CSV na auditoria SHA-256
        auds = await panel.list_auditoria(20)
        eventos_aud = [a["evento"] for a in auds]
        self.assertIn("EXPORTAR_KPIS_CSV", eventos_aud)

        # 3) Login como OPERADOR NÃO-ADMIN (DASHBOARD_OPERATORS) -> login 200 (is_admin=False), KPIs -> 403!
        async with TestClient(TestServer(app)) as op_client:
            r_login_op = await op_client.post(
                "/api/auth/login",
                json={"usuario": "operador_noc", "senha": "senha_op_123"},
            )
            self.assertEqual(r_login_op.status, 200)
            d_login_op = await r_login_op.json()
            self.assertTrue(d_login_op["ok"])
            self.assertIs(d_login_op.get("is_admin"), False)

            r_me_op = await op_client.get("/api/auth/me")
            self.assertEqual(r_me_op.status, 200)
            d_me_op = await r_me_op.json()
            self.assertEqual(d_me_op.get("operador"), "operador_noc")
            self.assertIs(d_me_op.get("is_admin"), False)

            # Rotas operacionais normais funcionam para o operador (200)
            r_state_op = await op_client.get("/api/state")
            self.assertEqual(r_state_op.status, 200)

            # Rotas Admin-Only retornam estritamente 403 Forbidden!
            r_kpis_op = await op_client.get("/api/admin/kpis")
            self.assertEqual(r_kpis_op.status, 403)
            d_kpis_op = await r_kpis_op.json()
            self.assertFalse(d_kpis_op["ok"])

            r_csv_op = await op_client.get("/api/admin/kpis/csv")
            self.assertEqual(r_csv_op.status, 403)

        # Basic Auth como operador não-admin também deve receber 403 em /api/admin/kpis
        async with TestClient(TestServer(app)) as basic_op_client:
            r_basic_403 = await basic_op_client.get(
                "/api/admin/kpis",
                headers=_basic_headers("operador_noc", "senha_op_123"),
            )
            self.assertEqual(r_basic_403.status, 403)

        # 4) Lista explícita DASHBOARD_ADMIN_USERS promove gestor específico e mantém demais operadores em 403
        if hasattr(settings, "DASHBOARD_ADMIN_USERS") and hasattr(settings, "DASHBOARD_OPERATORS"):
            settings.DASHBOARD_ADMIN_USERS = "admin, coord_noc"
            settings.DASHBOARD_OPERATORS = "coord_noc:senha_coord_99;operador_noc:senha_op_123"
            self.assertTrue(settings.is_admin_user("coord_noc"))
            self.assertFalse(settings.is_admin_user("operador_noc"))
            self.assertFalse(settings.is_admin_user(""))
            async with TestClient(TestServer(app)) as coord_client:
                r_coord = await coord_client.get(
                    "/api/admin/kpis",
                    headers=_basic_headers("coord_noc", "senha_coord_99"),
                )
                self.assertEqual(r_coord.status, 200)

    def test_7_auditoria_estatica_csp_anti_flicker_e_cabecalho_limpo(self):
        """Garante CSP script-src 'self' (zero inline JS/handlers), #nav-tab-kpis hidden e #stats limpo."""
        index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        home_html = (STATIC_DIR / "home.html").read_text(encoding="utf-8")
        app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        home_js = (STATIC_DIR / "home.js").read_text(encoding="utf-8")

        # 1) Zero <script> inline em index.html e home.html (todo <script> precisa ter src=)
        for nome, html in (("index.html", index_html), ("home.html", home_html)):
            scripts = re.findall(r"<script\b[^>]*>", html, flags=re.IGNORECASE)
            self.assertGreaterEqual(len(scripts), 1, f"{nome} deve referenciar script externo")
            for tag in scripts:
                self.assertRegex(tag, r'\bsrc\s*=\s*["\']/static/', f"Script inline proibido em {nome}: {tag}")

        # 2) Zero event handlers inline HTML (onclick="...", onchange="...", oninput="...") em HTML e templates JS
        html_inline_attr_re = re.compile(r"\bon(?:click|change|input|submit|keyup|keydown)\s*=", re.IGNORECASE)
        for nome, conteudo in (("index.html", index_html), ("home.html", home_html)):
            m = html_inline_attr_re.search(conteudo)
            self.assertIsNone(m, f"Atributo de evento inline proibido em {nome}: {m.group(0) if m else ''}")

        js_inline_html_attr_re = re.compile(
            r"(?<![.\w])on(?:click|change|input|submit|keyup|keydown)\s*=\s*[\"']",
            re.IGNORECASE,
        )
        for nome, conteudo in (("app.js", app_js), ("home.js", home_js)):
            m = js_inline_html_attr_re.search(conteudo)
            self.assertIsNone(m, f"Handler HTML inline em template JS proibido em {nome}: {m.group(0) if m else ''}")

        # 3) Zero CDNs externos (100% offline/LAN)
        cdn_re = re.compile(r"https?://(?:cdn\.|unpkg\.com|cdn\.jsdelivr|cdnjs\.cloudflare|fonts\.googleapis)", re.I)
        for nome, conteudo in (("index.html", index_html), ("app.js", app_js)):
            self.assertIsNone(cdn_re.search(conteudo), f"Referência CDN externa proibida em {nome}")

        # 4) Anti-flicker RBAC: #nav-tab-kpis e #tab-kpis devem nascer com atributo hidden no index.html
        nav_match = re.search(r'<button\b[^>]*\bid=["\']nav-tab-kpis["\'][^>]*>', index_html)
        self.assertIsNotNone(nav_match, "Botão #nav-tab-kpis deve existir em web/static/index.html")
        self.assertRegex(nav_match.group(0), r"\bhidden\b", "#nav-tab-kpis deve iniciar oculto (hidden)")

        sec_match = re.search(r'<section\b[^>]*\bid=["\']tab-kpis["\'][^>]*>', index_html)
        self.assertIsNotNone(sec_match, "Seção #tab-kpis deve existir em web/static/index.html")
        self.assertRegex(sec_match.group(0), r"\bhidden\b", "#tab-kpis deve iniciar oculta (hidden)")

        # 5) Cabeçalho #stats limpo: REJEITADA e EXECUTADA não devem ser exibidos em #stats
        stats_block_match = re.search(
            r"(?:getElementById\(['\"]stats['\"]\)|\$?\(['\"]#stats['\"]\))[\s\S]{0,600}",
            app_js,
        )
        if stats_block_match:
            trecho_stats = stats_block_match.group(0)
            self.assertNotIn("REJEITADA", trecho_stats)
            self.assertNotIn("EXECUTADA", trecho_stats)


if __name__ == "__main__":
    unittest.main()
