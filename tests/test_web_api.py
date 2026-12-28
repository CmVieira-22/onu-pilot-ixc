import base64
import csv
import io
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from config import settings
from database import panel
from services import provisioning
from web.server import create_app


def _auth_headers(user: str = "admin", password: str = "segredo123") -> dict:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


class TestWebAPI(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._orig_user = settings.DASHBOARD_USER
        self._orig_pass = settings.DASHBOARD_PASSWORD
        self._orig_admins = getattr(settings, "DASHBOARD_ADMIN_USERS", "")
        self._orig_ops = getattr(settings, "DASHBOARD_OPERATORS", "")
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "segredo123"
        if hasattr(settings, "DASHBOARD_ADMIN_USERS"):
            settings.DASHBOARD_ADMIN_USERS = ""
        if hasattr(settings, "DASHBOARD_OPERATORS"):
            settings.DASHBOARD_OPERATORS = ""

    def tearDown(self):
        settings.DASHBOARD_USER = self._orig_user
        settings.DASHBOARD_PASSWORD = self._orig_pass
        if hasattr(settings, "DASHBOARD_ADMIN_USERS"):
            settings.DASHBOARD_ADMIN_USERS = self._orig_admins
        if hasattr(settings, "DASHBOARD_OPERATORS"):
            settings.DASHBOARD_OPERATORS = self._orig_ops

    async def test_basic_auth_required(self):
        app = create_app(bot=None)
        async with TestClient(TestServer(app)) as client:
            resp = await client.get("/api/auditoria/integridade")
            self.assertEqual(resp.status, 401)

    async def test_api_auditoria_csv(self):
        fake_rows = [
            {
                "id": 10,
                "criado_em": "2026-11-23 11:00:00",
                "evento": "PASSO_CONCLUIDO",
                "solicitacao_id": 42,
                "ator": "admin",
                "modo": "SIMULADO",
                "detalhe": "PREENCHER_CLIENTE_FIBRA",
                "antes_json": '{"id_caixa_ftth":"0"}',
                "depois_json": '{"id_caixa_ftth":"15"}',
                "hash_atual": "abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890",
            }
        ]
        mock_list = AsyncMock(return_value=fake_rows)
        with patch.object(panel, "list_auditoria", mock_list):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                resp = await client.get("/api/auditoria/csv", headers=_auth_headers())
                self.assertEqual(resp.status, 200)
                self.assertIn("text/csv", resp.headers.get("Content-Type", ""))
                text = await resp.text()

        mock_list.assert_awaited_once_with(1000)
        reader = list(csv.reader(io.StringIO(text)))
        self.assertEqual(
            reader[0],
            [
                "id",
                "criado_em",
                "evento",
                "solicitacao_id",
                "ator",
                "modo",
                "detalhe",
                "antes_json",
                "depois_json",
                "hash_atual",
            ],
        )
        self.assertEqual(reader[1][0], "10")
        self.assertEqual(reader[1][2], "PASSO_CONCLUIDO")
        self.assertEqual(reader[1][3], "42")
        self.assertEqual(reader[1][5], "SIMULADO")
        self.assertTrue(reader[1][9].startswith("abcdef1234"))

    async def test_api_auditoria_integridade(self):
        expected = {"integro": True, "total_verificados": 12, "falha_id": None}
        mock_verif = AsyncMock(return_value=expected)
        with patch.object(panel, "verificar_integridade_auditoria", mock_verif, create=True):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                resp = await client.get("/api/auditoria/integridade", headers=_auth_headers())
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertEqual(data, expected)
        mock_verif.assert_awaited_once()

    async def test_api_solicitacao_manual(self):
        fake_bot = object()
        mock_manual = AsyncMock(return_value={"ok": True, "resultado": "PPPoE concluído manualmente"})
        with patch.object(provisioning, "marcar_manual", mock_manual, create=True):
            app = create_app(bot=fake_bot)
            async with TestClient(TestServer(app)) as client:
                resp = await client.post(
                    "/api/solicitacoes/77/manual",
                    json={"observacao": "Configurado PPPoE na OLT e Winbox"},
                    headers=_auth_headers(),
                )
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertTrue(data["ok"])
                self.assertIn("manualmente", data["resultado"])

        mock_manual.assert_awaited_once_with(
            fake_bot, 77, "admin", "Configurado PPPoE na OLT e Winbox"
        )

    async def test_api_solicitacao_retomar(self):
        fake_bot = object()
        mock_retomar = AsyncMock(return_value={"ok": True, "resultado": "Execução retomada e concluída"})
        payload = {
            "confirmacoes": ["DESAUTORIZAR_ONU_ANTIGA"],
            "id_caixa_temporaria": "88",
        }
        with patch.object(provisioning, "retomar", mock_retomar, create=True):
            app = create_app(bot=fake_bot)
            async with TestClient(TestServer(app)) as client:
                resp = await client.post(
                    "/api/solicitacoes/55/retomar",
                    json=payload,
                    headers=_auth_headers(),
                )
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertTrue(data["ok"])

        mock_retomar.assert_awaited_once_with(fake_bot, 55, "admin", payload)

    async def test_api_solicitacao_aprovar(self):
        fake_bot = object()
        mock_aprovar = AsyncMock(return_value={"ok": True, "resultado": "Plano IPoE executado com sucesso"})
        payload = {
            "id_fibra": "101",
            "id_caixa_ftth": "12",
            "id_caixa_temporaria": "99",
            "confirmacoes": ["LIBERAR_PORTA_OCUPANTE", "ATIVAR_CONTRATO"],
            "justificativa": "",
        }
        with patch.object(provisioning, "aprovar", mock_aprovar):
            app = create_app(bot=fake_bot)
            async with TestClient(TestServer(app)) as client:
                resp = await client.post(
                    "/api/solicitacoes/19/aprovar",
                    json=payload,
                    headers=_auth_headers(),
                )
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertTrue(data["ok"])

        mock_aprovar.assert_awaited_once_with(fake_bot, 19, "admin", payload)

    async def test_api_solicitacao_aprovar_conflito_409(self):
        mock_aprovar = AsyncMock(return_value={"ok": False, "erro": "Ação destrutiva não confirmada"})
        with patch.object(provisioning, "aprovar", mock_aprovar):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                resp = await client.post(
                    "/api/solicitacoes/19/aprovar",
                    json={"confirmacoes": []},
                    headers=_auth_headers(),
                )
                self.assertEqual(resp.status, 409)
                data = await resp.json()
                self.assertFalse(data["ok"])
                self.assertIn("destrutiva", data["erro"])

    async def test_api_state_includes_falha_parcial_and_syncs_passos(self):
        async def fake_list_solicitacoes(status=None, limit=200):
            if status == "PENDENTE":
                return [{"id": 1, "status": "PENDENTE", "resolucao": {"plano": {"passos": [{"codigo": "P1", "status": "PENDENTE"}]}}}]
            if status == "FALHA_PARCIAL":
                return [{"id": 2, "status": "FALHA_PARCIAL", "resolucao": {"plano": {"passos": [{"codigo": "P2", "status": "PENDENTE"}]}}}]
            return []

        async def fake_listar_passos(sid):
            if sid == 2:
                return [{"codigo": "P2", "status": "FALHOU", "detalhe": "System is busy"}]
            return []

        with patch.object(panel, "list_solicitacoes", side_effect=fake_list_solicitacoes), \
             patch.object(panel, "stats", AsyncMock(return_value={"PENDENTE": 1, "FALHA_PARCIAL": 1})), \
             patch.object(panel, "list_mensagens", AsyncMock(return_value=[])), \
             patch.object(panel, "listar_passos_solicitacao", side_effect=fake_listar_passos, create=True):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                resp = await client.get("/api/state", headers=_auth_headers())
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                ids = [s["id"] for s in data["pendentes"]]
                self.assertEqual(ids, [1, 2])
                passo_p2 = data["pendentes"][1]["resolucao"]["plano"]["passos"][0]
                self.assertEqual(passo_p2["status"], "FALHOU")
                self.assertEqual(passo_p2["detalhe"], "System is busy")

    async def test_definir_autenticacao_alterna_ipoe_e_pppoe(self):
        sol_fake = {
            "id": 31,
            "status": "PENDENTE",
            "tipo": "instalacao",
            "nome_cliente": "João Pedro Ferreira",
            "cto": "54",
            "porta": "02",
            "mac4": "ACE0",
            "extras": {},
            "resolucao": {
                "candidatos": [{"id_cliente": "10", "razao": "João Pedro Ferreira", "contratos": [{"id": "10501", "status": "A"}], "logins": [{"id": "20501", "id_contrato": "10501", "login": "joao.ferreira", "autenticacao": "IPoE"}], "fibras": []}],
                "onus_final": [{"id": "500", "mac": "485754430000ACE0", "ponid": "0/2/13"}],
                "contexto_plano": {
                    "candidatos": [{"id_cliente": "10", "razao": "João Pedro Ferreira", "contratos": [{"id": "10501", "status": "A"}], "logins": [{"id": "20501", "id_contrato": "10501", "login": "joao.ferreira", "autenticacao": "IPoE"}], "fibras": []}],
                    "onu": {"id": "500", "mac": "485754430000ACE0", "ponid": "0/2/13"},
                    "cto": {"id": "118", "descricao": "CTO-01-2/13-54"},
                    "transmissor": {"id": "3", "descricao": "Huawei - OLT 01 - POP 01"},
                    "pon_id": "0/2/13",
                    "ocupante": {"ocupada": False, "contrato_ativo": False},
                },
            },
        }
        res_salva = {}

        async def fake_atualizar_extras(sid, novos):
            sol_fake["extras"].update(novos)
            return dict(sol_fake["extras"])

        async def fake_set_resolucao(sid, res):
            sol_fake["resolucao"] = res
            res_salva["ultima"] = res

        with patch.object(panel, "get_solicitacao", AsyncMock(return_value=sol_fake)), \
             patch.object(panel, "atualizar_extras_solicitacao", side_effect=fake_atualizar_extras), \
             patch.object(panel, "set_resolucao", side_effect=fake_set_resolucao), \
             patch.object(panel, "add_auditoria", AsyncMock(return_value=1)):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                # Troca para PPPoE -> VLAN 2000 + modo MANUAL
                r1 = await client.post(
                    "/api/solicitacoes/31/autenticacao",
                    json={"autenticacao": "PPPoE"},
                    headers=_auth_headers(),
                )
                self.assertEqual(r1.status, 200)
                d1 = await r1.json()
                self.assertTrue(d1["ok"])
                self.assertEqual(d1["autenticacao"], "PPPoE")
                self.assertEqual(d1["vlan"], "1100")
                self.assertEqual(d1["classificacao"], "MANUAL")

                # Volta para IPoE -> VLAN 2001 + modo AUTOMATICO_COM_CONFIRMACAO
                r2 = await client.post(
                    "/api/solicitacoes/31/autenticacao",
                    json={"autenticacao": "IPoE"},
                    headers=_auth_headers(),
                )
                self.assertEqual(r2.status, 200)
                d2 = await r2.json()
                self.assertTrue(d2["ok"])
                self.assertEqual(d2["autenticacao"], "IPoE")
                self.assertEqual(d2["vlan"], "1101")
                self.assertEqual(d2["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")

                # Valor inválido -> 400
                r3 = await client.post(
                    "/api/solicitacoes/31/autenticacao",
                    json={"autenticacao": "Hotspot"},
                    headers=_auth_headers(),
                )
                self.assertEqual(r3.status, 400)

    async def test_api_templates_list_and_testar(self):
        app = create_app(bot=None)
        async with TestClient(TestServer(app)) as client:
            r1 = await client.get("/api/templates", headers=_auth_headers())
            self.assertEqual(r1.status, 200)
            d1 = await r1.json()
            self.assertIn("instalacao", d1["servicos"])
            self.assertTrue(len(d1["variaveis"]) >= 5)

            msg = "Instalação\n\nJoão Pedro Ferreira\n\nCTO: 54\nPorta: 14\nMac: E6C0\nTaxa: isento"
            r2 = await client.post("/api/templates/testar", json={"texto": msg}, headers=_auth_headers())
            self.assertEqual(r2.status, 200)
            d2 = await r2.json()
            self.assertTrue(d2["reconhecido"])
            self.assertEqual(d2["dados"]["cto"], "54")
            self.assertEqual(d2["dados"]["porta"], "14")
            self.assertEqual(d2["dados"]["mac4"], "E6C0")
            self.assertEqual(d2["dados"]["taxa"], "isento")

    async def test_homepage_segura_login_cookie_logout_e_rate_limit(self):
        from web import server as web_server
        web_server._LOGIN_FAILS.clear()
        web_server._ACTIVE_SESSIONS.clear()
        app = create_app(bot=None)
        with patch.object(panel, "add_auditoria", AsyncMock(return_value=1)):
            async with TestClient(TestServer(app)) as client:
                # 1. GET / sem autenticação retorna homepage pública com headers de segurança e CSP
                r_home = await client.get("/")
                self.assertEqual(r_home.status, 200)
                self.assertEqual(r_home.headers.get("X-Frame-Options"), "DENY")
                self.assertEqual(r_home.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertIn("script-src 'self'", r_home.headers.get("Content-Security-Policy", ""))
                self.assertIn("camera=()", r_home.headers.get("Permissions-Policy", ""))
                html_home = await r_home.text()
                self.assertIn("Acesso Restrito", html_home)
                self.assertNotIn(settings.DASHBOARD_PASSWORD, html_home)

                # /static/home.js e /static/home.css acessíveis publicamente para o formulário de login
                r_js = await client.get("/static/home.js")
                self.assertEqual(r_js.status, 200)
                r_css = await client.get("/static/home.css")
                self.assertEqual(r_css.status, 200)

                # 2. Login válido gera cookie HttpOnly + token CSRF e libera /api/auth/me
                r_login = await client.post(
                    "/api/auth/login",
                    json={"usuario": settings.DASHBOARD_USER, "senha": settings.DASHBOARD_PASSWORD},
                )
                self.assertEqual(r_login.status, 200)
                self.assertIn("onupilot_session", r_login.cookies)
                self.assertTrue(r_login.cookies["onupilot_session"]["httponly"])
                cookie_val = r_login.cookies["onupilot_session"].value
                d_login = await r_login.json()
                csrf_token = d_login.get("csrf_token", "")
                self.assertTrue(len(csrf_token) >= 32)

                r_me = await client.get("/api/auth/me")
                self.assertEqual(r_me.status, 200)
                d_me = await r_me.json()
                self.assertEqual(d_me["operador"], settings.DASHBOARD_USER)
                self.assertEqual(d_me["csrf_token"], csrf_token)

                # 3. POST autenticado por cookie SEM X-CSRF-Token é bloqueado (403)
                r_no_csrf = await client.post("/api/templates/testar", json={"texto": "teste"})
                self.assertEqual(r_no_csrf.status, 403)

                # POST COM X-CSRF-Token válido funciona (200)
                r_with_csrf = await client.post(
                    "/api/templates/testar",
                    json={"texto": "Instalação\n\nJoão Pedro Ferreira\nCTO: 54\nPorta: 14\nMac: E6C0"},
                    headers={"X-CSRF-Token": csrf_token},
                )
                self.assertEqual(r_with_csrf.status, 200)

                # 4. Logout revoga a sessão no servidor (nem replay do cookie antigo funciona)
                r_out = await client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_token})
                self.assertEqual(r_out.status, 200)
                r_me2 = await client.get("/api/auth/me")
                self.assertEqual(r_me2.status, 401)
                r_replay = await client.get("/api/auth/me", cookies={"onupilot_session": cookie_val})
                self.assertEqual(r_replay.status, 401)

                # 5. Proteção contra força bruta (429 após 5 falhas)
                for _ in range(5):
                    r_bad = await client.post("/api/auth/login", json={"usuario": "admin", "senha": "errada"})
                    self.assertEqual(r_bad.status, 401)
                r_block = await client.post("/api/auth/login", json={"usuario": "admin", "senha": "errada"})
                self.assertEqual(r_block.status, 429)
                web_server._LOGIN_FAILS.clear()
                web_server._ACTIVE_SESSIONS.clear()

    async def test_api_status_conexoes_registra_falha_em_auditoria(self):
        from web import server as web_server
        web_server._CONN_STATUS_CACHE["data"] = None
        web_server._CONN_LAST_STATE["ixc"] = None
        web_server._CONN_LAST_STATE["telegram"] = None
        mock_aud = AsyncMock(return_value=1)
        with patch.object(web_server, "_ping_dominio_ixc", AsyncMock(return_value={"ok": False, "destino": "ixc.provedor-demo.local", "latencia_ms": None, "erro": "TimeoutError"})), \
             patch.object(web_server, "_ping_telegram", AsyncMock(return_value={"ok": True, "destino": "@onu_pilot_bot", "latencia_ms": 35, "erro": None})), \
             patch.object(panel, "add_auditoria", mock_aud):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                resp = await client.get("/api/sistema/status-conexoes?forcar=1", headers=_auth_headers())
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertFalse(data["ok"])
                self.assertFalse(data["ixc"]["ok"])
                self.assertTrue(data["telegram"]["ok"])
                self.assertEqual(data["ixc"]["erro"], "TimeoutError")
        mock_aud.assert_awaited_once()
        self.assertEqual(mock_aud.call_args.args[0], "FALHA_CONEXAO_IXC")

    async def test_api_git_status_e_envio_recebimento(self):
        from web import server as web_server

        async def fake_run_git(args, timeout=25.0):
            cmd = " ".join(args)
            if cmd.startswith("rev-parse --abbrev-ref"):
                return 0, "main", ""
            if cmd.startswith("rev-parse --short"):
                return 0, "c01da54", ""
            if cmd.startswith("status --porcelain"):
                return 0, " M README.md", ""
            if cmd.startswith("rev-list --left-right --count"):
                return 0, "2\t1", ""
            return 0, "", ""

        with patch.object(web_server, "_run_git", side_effect=fake_run_git), \
             patch.object(panel, "add_auditoria", AsyncMock(return_value=1)) as mock_aud:
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                resp = await client.get("/api/sistema/git-status?fetch=1", headers=_auth_headers())
                self.assertEqual(resp.status, 200)
                data = await resp.json()
                self.assertTrue(data["ok"])
                self.assertEqual(data["branch"], "main")
                self.assertEqual(data["commit"], "c01da54")
                self.assertEqual(data["alteracoes_locais"], 1)
                self.assertEqual(data["para_enviar"], 2)
                self.assertEqual(data["para_receber"], 1)

                r_env = await client.post(
                    "/api/sistema/git-enviar",
                    json={"mensagem": "test sync"},
                    headers=_auth_headers(),
                )
                self.assertEqual(r_env.status, 200)
                d_env = await r_env.json()
                self.assertTrue(d_env["ok"])
                self.assertTrue(d_env["commit_criado"])
                self.assertEqual(d_env["branch"], "main")
        mock_aud.assert_awaited_once()
        self.assertEqual(mock_aud.call_args.args[0], "GIT_ENVIAR")

    async def test_api_ixc_caixas_ftth_sucesso_deduplicacao_e_erro_rede(self):
        fake_caixas = [
            {"id": "55", "descricao": "CTO-01-2/13-54", "capacidade": "16"},
            {"id": "55", "descricao": "CTO-01-2/13-54", "capacidade": "16"},  # duplicada
            {"id": "88", "nome": "CTO-NOVA-88", "qtd_portas": "8"},
        ]
        mock_listar = AsyncMock(return_value=fake_caixas)
        with patch.object(provisioning.ixc_client, "listar_caixas_ftth", mock_listar):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                # Sem autenticação -> 401
                r_unauth = await client.get("/api/ixc/caixas-ftth?q=54")
                self.assertEqual(r_unauth.status, 401)

                # Autenticado -> 200 com lista deduplicada e normalizada
                r_ok = await client.get("/api/ixc/caixas-ftth?q=54", headers=_auth_headers())
                self.assertEqual(r_ok.status, 200)
                data = await r_ok.json()
                self.assertTrue(data["ok"])
                self.assertEqual(len(data["caixas"]), 2)
                self.assertEqual(data["caixas"][0], {"id": "55", "descricao": "CTO-01-2/13-54", "capacidade": "16"})
                self.assertEqual(data["caixas"][1], {"id": "88", "descricao": "CTO-NOVA-88", "capacidade": "8"})

        # Erro de rede no IXC tratado graciosamente (HTTP 200 + ok=False + caixas=[])
        mock_err = AsyncMock(side_effect=RuntimeError("Timeout IXC"))
        with patch.object(provisioning.ixc_client, "listar_caixas_ftth", mock_err):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                r_err = await client.get("/api/ixc/caixas-ftth?q=99", headers=_auth_headers())
                self.assertEqual(r_err.status, 200)
                d_err = await r_err.json()
                self.assertFalse(d_err["ok"])
                self.assertEqual(d_err["caixas"], [])
                self.assertIn("Timeout IXC", d_err["erro"])

    async def test_api_solicitacao_caixa_porta_sucesso_e_erro_400(self):
        fake_bot = object()
        esperado_ok = {
            "ok": True,
            "id_caixa_ftth": "88",
            "cto_descricao": "P01-88-10/14-88",
            "porta": "6",
            "ocupante": {"ocupada": False, "contrato_ativo": False},
            "classificacao": "AUTOMATICO_COM_CONFIRMACAO",
            "nivel": "pronto",
            "plano": {"tipo": "mudanca_endereco", "classificacao": "AUTOMATICO_COM_CONFIRMACAO"},
        }
        mock_def = AsyncMock(return_value=esperado_ok)
        with patch.object(provisioning, "definir_caixa_porta", mock_def):
            app = create_app(bot=fake_bot)
            async with TestClient(TestServer(app)) as client:
                r = await client.post(
                    "/api/solicitacoes/44/caixa-porta",
                    json={"id_caixa_ftth": "88", "cto_descricao": "P01-88-10/14-88", "porta": "06"},
                    headers=_auth_headers(),
                )
                self.assertEqual(r.status, 200)
                d = await r.json()
                self.assertTrue(d["ok"])
                self.assertEqual(d["id_caixa_ftth"], "88")
                self.assertEqual(d["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")

        mock_def.assert_awaited_once_with(
            fake_bot,
            44,
            "admin",
            id_caixa_ftth="88",
            cto_descricao="P01-88-10/14-88",
            porta="06",
        )

        # Erro de validação -> 400
        mock_fail = AsyncMock(return_value={"ok": False, "erro": "Informe a Caixa de Atendimento (CTO) e/ou a Porta."})
        with patch.object(provisioning, "definir_caixa_porta", mock_fail):
            app = create_app(bot=fake_bot)
            async with TestClient(TestServer(app)) as client:
                r_bad = await client.post(
                    "/api/solicitacoes/44/caixa-porta",
                    json={},
                    headers=_auth_headers(),
                )
                self.assertEqual(r_bad.status, 400)
                d_bad = await r_bad.json()
                self.assertFalse(d_bad["ok"])
                self.assertIn("Caixa de Atendimento", d_bad["erro"])

    async def test_api_admin_kpis_rbac_admin_vs_operador(self):
        from web import server as web_server
        from services import kpi_service

        web_server._LOGIN_FAILS.clear()
        web_server._ACTIVE_SESSIONS.clear()
        if hasattr(settings, "DASHBOARD_OPERATORS"):
            settings.DASHBOARD_OPERATORS = "operador_noc:senha_op_123"

        fake_kpis = {
            "gerado_em": "2026-11-27T11:00:00Z",
            "filtros": {"periodo": "30d", "tecnicos_disponiveis": []},
            "resumo": {"total_solicitacoes": 5, "sucessos": 4, "rejeitadas": 1, "falhas": 0, "pendentes": 0},
            "inteligencia_erros": {"total_ocorrencias": 1, "por_familia": [], "top_causas": [], "incidentes_recentes": []},
            "adaptacao_tecnicos": [],
        }
        with patch.object(kpi_service, "calcular_dashboard_kpis", AsyncMock(return_value=fake_kpis)), \
             patch.object(kpi_service, "gerar_csv_kpis", AsyncMock(return_value="secao,metrica,valor\nresumo,sucessos,4\n")), \
             patch.object(panel, "add_auditoria", AsyncMock(return_value=1)):
            app = create_app(bot=None)
            async with TestClient(TestServer(app)) as client:
                # Admin via Basic Auth -> 200 em /api/admin/kpis e /api/admin/kpis/csv
                r_adm = await client.get("/api/admin/kpis", headers=_auth_headers("admin", "segredo123"))
                self.assertEqual(r_adm.status, 200)
                d_adm = await r_adm.json()
                self.assertTrue(d_adm["ok"])
                self.assertEqual(d_adm["resumo"]["sucessos"], 4)

                r_csv = await client.get("/api/admin/kpis/csv", headers=_auth_headers("admin", "segredo123"))
                self.assertEqual(r_csv.status, 200)
                self.assertIn("text/csv", r_csv.headers.get("Content-Type", ""))

                # Operador não-admin -> login 200 com is_admin=False, mas 403 em /api/admin/kpis*
                r_login = await client.post(
                    "/api/auth/login",
                    json={"usuario": "operador_noc", "senha": "senha_op_123"},
                )
                self.assertEqual(r_login.status, 200)
                d_login = await r_login.json()
                self.assertIs(d_login.get("is_admin"), False)

                r_forb_1 = await client.get("/api/admin/kpis")
                self.assertEqual(r_forb_1.status, 403)
                r_forb_2 = await client.get("/api/admin/kpis/csv")
                self.assertEqual(r_forb_2.status, 403)

        web_server._LOGIN_FAILS.clear()
        web_server._ACTIVE_SESSIONS.clear()


if __name__ == "__main__":
    unittest.main()
