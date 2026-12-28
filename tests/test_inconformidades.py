"""Testes unitários (R1-R7) e HTTP RBAC (Admin-Only) do Módulo de Inconformidades."""
import base64
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import AioHTTPTestCase

from config import settings
from database.connection import init_db
from services import inconformidades_service as inc
from services import rbac
from web.server import create_app


class TestInconformidadesRegras(unittest.TestCase):
    def test_todas_as_7_regras_com_casos_reais(self):
        agora = datetime(2026, 12, 2, 18, 0, 0)
        setores = {"8": "Manutenções", "7": "Call Center", "4": "Instalação", "16": "Infra"}
        assuntos = {"93": "CDNTV", "172": "INCONFORMIDADES", "173": "OCORRÊNCIAS", "7": "Sem Conexão", "91": "Instalação", "99": "Reboot - Rede Normalizada"}
        usuarios = {"144": "Operador Alpha", "121": "Supervisor QA", "138": "Operador SAC"}
        clientes = {"14108": "Cliente 246144", "17458": "Cliente Dup OS", "9001": "Cliente SLA", "9002": "Cliente Reab"}

        tickets = [
            # R2: Caso real #246144 (id_usuarios=0 mas operador=144 na aba Mensagens)
            {
                "id": "246144", "id_cliente": "14108", "id_assunto": "93", "id_ticket_setor": "8",
                "id_usuarios": "0", "updated_user": "144", "su_status": "S", "status": "C",
                "data_criacao": "2026-11-29 00:03:40", "data_ultima_alteracao": "2026-11-30 12:16:56",
            },
            # R1: SLA invertido (antigo #300001 fechado enquanto novo #300002 fica aberto)
            {
                "id": "300001", "id_cliente": "9001", "id_assunto": "7", "id_ticket_setor": "8",
                "id_usuarios": "0", "updated_user": "144", "su_status": "S", "status": "C",
                "data_criacao": "2026-11-28 08:00:00", "data_ultima_alteracao": "2026-11-30 10:00:00",
            },
            {
                "id": "300002", "id_cliente": "9001", "id_assunto": "7", "id_ticket_setor": "8",
                "id_usuarios": "0", "updated_user": "0", "su_status": "P", "status": "T",
                "data_criacao": "2026-11-29 14:00:00", "data_ultima_alteracao": "2026-12-01 10:00:00",
            },
            # R5: Assunto #172 com 0 mensagens e #173 com promessa vaga
            {
                "id": "245513", "id_cliente": "14108", "id_assunto": "172", "id_ticket_setor": "8",
                "id_usuarios": "0", "updated_user": "121", "su_status": "S", "status": "C",
                "data_criacao": "2026-11-25 10:00:00", "data_ultima_alteracao": "2026-11-26 10:00:00",
            },
            {
                "id": "242687", "id_cliente": "14108", "id_assunto": "173", "id_ticket_setor": "8",
                "id_usuarios": "0", "updated_user": "121", "su_status": "S", "status": "C",
                "data_criacao": "2026-11-25 11:00:00", "data_ultima_alteracao": "2026-11-26 11:00:00",
            },
            # R6: Fila parada há > 5 dias + assunto vazio
            {
                "id": "232700", "id_cliente": "14108", "id_assunto": "", "id_ticket_setor": "8",
                "id_usuarios": "0", "updated_user": "0", "su_status": "P", "status": "T",
                "titulo": "Cliente sem internet",
                "data_criacao": "2026-11-10 10:00:00", "data_ultima_alteracao": "2026-11-10 17:00:00",
            },
            # Caso real #246774: Reboot - Rede Normalizada resolvido na abertura com relato detalhado -> NÃO deve gerar R2
            {
                "id": "246774", "id_cliente": "14108", "id_assunto": "99", "id_ticket_setor": "8",
                "id_usuarios": "0", "updated_user": "0", "su_status": "S", "status": "C",
                "menssagem": "Cliente relatou falta de internet e luz vermelha no aparelho. Realizou reinicialização retirando da tomada e informou que a conexão voltou a funcionar normalmente.",
                "data_criacao": "2026-12-01 08:00:00", "data_ultima_alteracao": "2026-12-01 08:01:00",
            },
            # R7: Reabertura rápida (< 48h após solucionado)
            {
                "id": "400001", "id_cliente": "9002", "id_assunto": "7", "id_ticket_setor": "7",
                "id_usuarios": "138", "updated_user": "138", "su_status": "S", "status": "C",
                "data_criacao": "2026-11-30 08:00:00", "data_ultima_alteracao": "2026-11-30 09:00:00",
            },
            {
                "id": "400002", "id_cliente": "9002", "id_assunto": "7", "id_ticket_setor": "8",
                "id_usuarios": "0", "updated_user": "0", "su_status": "N", "status": "T",
                "data_criacao": "2026-11-30 20:00:00", "data_ultima_alteracao": "2026-11-30 20:00:00",
            },
        ]

        msgs_por_ticket = {
            "246144": [{"id": "1016423", "data": "2026-11-30 12:16:56", "operador": "144", "mensagem": "Chamado finalizado.", "observacao": "", "id_su_diagnostico": "0"}],
            "300001": [{"id": "1", "data": "2026-11-30 10:00:00", "operador": "144", "mensagem": "Chamado em duplicidade.", "observacao": "", "id_su_diagnostico": "0"}],
            "245513": [],
            "242687": [{"id": "2", "data": "2026-11-26 11:00:00", "operador": "121", "mensagem": "Será realizado a correção.", "observacao": "", "id_su_diagnostico": "0"}],
            "400001": [{"id": "3", "data": "2026-11-30 09:00:00", "operador": "138", "mensagem": "Realizados testes completos de sinal e reset de roteador com cliente acompanhando.", "observacao": "OK", "id_su_diagnostico": "5"}],
        }

        ordens = [
            # R3 + R4: Caso real de 2 O.S. em 16 segundos com descrição curta (< 30 chars)
            {"id": "165862", "id_cliente": "17458", "id_assunto": "91", "setor": "4", "id_ticket": "0", "status": "A", "data_abertura": "2026-12-01 11:53:18", "mensagem": "Instalar ponto"},
            {"id": "165863", "id_cliente": "17458", "id_assunto": "91", "setor": "4", "id_ticket": "0", "status": "F", "data_abertura": "2026-12-01 11:53:34", "data_fechamento": "2026-12-01 11:55:00", "mensagem": "Instalar ponto", "mensagem_resposta": "ok"},
            # O.S. interna id_cliente="0" DEVE SER IGNORADA
            {"id": "165904", "id_cliente": "0", "id_assunto": "19", "setor": "16", "id_ticket": "0", "status": "AG", "data_abertura": "2026-12-02 11:15:19", "mensagem": "Interna"},
            {"id": "165905", "id_cliente": "0", "id_assunto": "19", "setor": "16", "id_ticket": "0", "status": "AG", "data_abertura": "2026-12-02 11:16:00", "mensagem": "Interna"},
        ]

        res = inc.analisar_dados_inconformidades(
            tickets=tickets,
            msgs_por_ticket=msgs_por_ticket,
            ordens_servico=ordens,
            setores_map=setores,
            assuntos_map=assuntos,
            usuarios_map=usuarios,
            clientes_map=clientes,
            agora=agora,
        )

        regras_hit = {e["regra"] for e in res["evidencias"]}
        for cod in ("R1", "R2", "R3", "R4", "R5", "R6", "R7"):
            self.assertIn(cod, regras_hit, f"Regra {cod} deveria ter sido detectada")

        # Duplicidade de O.S. conta SOMENTE O.S. e ignora id_cliente=0
        self.assertEqual(res["resumo"]["duplicidades_os"], 1)
        # Operador real de #246144 deve ser Operador Alpha
        ev_246144 = [e for e in res["evidencias"] if e["entidade_id"] == "246144" and e["regra"] == "R2"]
        self.assertEqual(len(ev_246144), 1)
        self.assertEqual(ev_246144[0]["operador"], "Operador Alpha")
        # Caso #246774 (Reboot - Rede Normalizada documentado na abertura) NÃO pode gerar R2
        ev_246774 = [e for e in res["evidencias"] if e["entidade_id"] == "246774" and e["regra"] == "R2"]
        self.assertEqual(len(ev_246774), 0)

        # Exportadores CSV e HTML
        csv_txt = inc.gerar_csv_inconformidades(res)
        self.assertTrue(csv_txt.startswith("\ufeff"))
        self.assertIn("Operador Alpha", csv_txt)
        html_txt = inc.gerar_html_relatorio_inconformidades(res)
        self.assertIn("Relatório Executivo de Inconformidades", html_txt)
        self.assertIn("246144", html_txt)


class TestInconformidadesHttpRbac(AioHTTPTestCase):
    async def get_application(self):
        import os, tempfile
        import web.server as web_server
        self._tmp = tempfile.TemporaryDirectory()
        self._old = (
            settings.DATABASE_PATH, settings.DASHBOARD_USER, settings.DASHBOARD_PASSWORD,
            settings.DASHBOARD_ADMIN_USERS, settings.DASHBOARD_OPERATORS,
        )
        settings.DATABASE_PATH = os.path.join(self._tmp.name, "test_inconf.db")
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "AdminPassword123"
        settings.DASHBOARD_ADMIN_USERS = ""
        settings.DASHBOARD_OPERATORS = ""
        web_server._LOGIN_FAILS.clear()
        web_server._ACTIVE_SESSIONS.clear()
        rbac.limpar_rate_limits()
        await init_db()
        await rbac.garantir_tabela()
        await rbac._recarregar()
        return create_app(bot=None)

    async def tearDownAsync(self):
        import web.server as web_server
        await super().tearDownAsync()
        (
            settings.DATABASE_PATH, settings.DASHBOARD_USER, settings.DASHBOARD_PASSWORD,
            settings.DASHBOARD_ADMIN_USERS, settings.DASHBOARD_OPERATORS,
        ) = self._old
        web_server._ACTIVE_SESSIONS.clear()
        self._tmp.cleanup()

    def _auth_hdr(self, u: str, p: str) -> dict:
        tok = base64.b64encode(f"{u}:{p}".encode()).decode()
        return {"Authorization": f"Basic {tok}", "X-Requested-With": "fetch"}

    async def test_rbac_admin_only_bloqueia_operador_e_supervisor(self):
        adm_hdr = self._auth_hdr("admin", "AdminPassword123")
        r1 = await self.client.post("/api/admin/usuarios", json={"usuario": "op_inconf_t", "senha": "OperadorPass123", "papel": "operador"}, headers=adm_hdr)
        self.assertEqual(r1.status, 200, await r1.text())
        r2 = await self.client.post("/api/admin/usuarios", json={"usuario": "sup_inconf_t", "senha": "SupervisorPass123", "papel": "supervisor"}, headers=adm_hdr)
        self.assertEqual(r2.status, 200, await r2.text())

        for u, p in (("op_inconf_t", "OperadorPass123"), ("sup_inconf_t", "SupervisorPass123")):
            self.client.session.cookie_jar.clear()
            r_login = await self.client.post("/api/auth/login", json={"usuario": u, "senha": p}, headers={"X-Requested-With": "fetch"})
            self.assertEqual(r_login.status, 200, await r_login.text())
            me = await (await self.client.get("/api/auth/me")).json()
            csrf = me.get("csrf_token", "")
            r_meta = await self.client.get("/api/inconformidades/meta")
            self.assertEqual(r_meta.status, 403, f"{u} não deveria acessar /api/inconformidades/meta")
            r_post = await self.client.post("/api/inconformidades/analisar", json={"dias": 7}, headers={"X-CSRF-Token": csrf, "X-Requested-With": "fetch"})
            self.assertEqual(r_post.status, 403, f"{u} não deveria acessar /api/inconformidades/analisar")

    async def test_admin_analisa_e_exporta_csv_e_relatorio(self):
        fake_report = {
            "gerado_em": "03/12/2026 08:15:00",
            "filtros": {"setor_nome": "Manutenções", "data_inicio": "2026-11-18", "data_fim": "2026-12-03"},
            "resumo": {"tickets_analisados": 10, "os_analisadas": 5, "total_inconformidades": 1, "duplicidades_os": 1, "fechamento_raso_e_sla": 0, "inconf_172_173_sem_resolucao": 0},
            "pareto_regras": [],
            "por_setor": [],
            "por_operador": [],
            "evidencias": [{"regra": "R3", "regra_nome": "Duplicidade O.S.", "severidade": "ALTA", "tipo_entidade": "OS", "entidade_id": "165863", "cliente": "Teste", "setor": "Instalação", "assunto": "Instalação", "operador": "SAC", "data_abertura": "01/12/2026", "data_evento": "01/12/2026", "relacionado": "O.S. #165862", "evidencia": "Duplicada em 16s"}],
        }
        hdr = self._auth_hdr("admin", "AdminPassword123")
        with patch.object(inc, "executar_auditoria_ixc", new=AsyncMock(return_value=fake_report)):
            r = await self.client.post("/api/inconformidades/analisar", json={"dias": 15, "setor_id": "8"}, headers=hdr)
            self.assertEqual(r.status, 200)
            body = await r.json()
            self.assertTrue(body["ok"])
            self.assertEqual(body["resumo"]["duplicidades_os"], 1)

        r_csv = await self.client.get("/api/inconformidades/csv", headers=hdr)
        self.assertEqual(r_csv.status, 200)
        self.assertIn("165863", await r_csv.text())

        r_html = await self.client.get("/api/inconformidades/relatorio", headers=hdr)
        self.assertEqual(r_html.status, 200)
        self.assertIn("Relatório Executivo de Inconformidades", await r_html.text())


if __name__ == "__main__":
    unittest.main()
