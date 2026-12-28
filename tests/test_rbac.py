"""RBAC/PoLP: papéis operador < supervisor < admin, usuários com hash, deny-by-default."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from config import settings
from database import connection, panel
from services import rbac
from web import server as web_server
from web.server import create_app


def _h(u, p):
    return {"Authorization": "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()}


class TestRbacUnit(unittest.TestCase):
    def test_hash_e_politica(self):
        h = rbac.hash_senha("SenhaForte123")
        self.assertTrue(h.startswith("scrypt$"))
        self.assertTrue(rbac.verificar_hash("SenhaForte123", h))
        self.assertFalse(rbac.verificar_hash("outra", h))
        self.assertIsNotNone(rbac.validar_nova_senha("curta1A"))
        self.assertIsNone(rbac.validar_nova_senha("SenhaForte123"))

    def test_matriz_rotas(self):
        casos = [
            ("POST", "/api/sistema/reiniciar", {"admin"}),
            ("POST", "/api/sistema/modo", {"admin"}),
            ("POST", "/api/sistema/politicas", {"admin"}),
            ("POST", "/api/templates/x", {"admin"}),
            ("POST", "/api/aprendizado/aprender", {"admin"}),
            ("GET", "/api/admin/usuarios", {"admin"}),
            ("POST", "/api/colaboradores/1/permissao", {"admin", "supervisor"}),
            ("GET", "/api/colaboradores", {"admin", "supervisor"}),
            ("GET", "/api/adm/agenda-do-dia", {"admin", "supervisor"}),
            ("GET", "/api/solicitacoes", {"admin", "supervisor"}),
            ("GET", "/api/auditoria", {"admin", "supervisor"}),
            ("GET", "/api/auditoria/csv", {"admin", "supervisor"}),
            ("GET", "/api/templates", {"admin"}),
            ("POST", "/api/solicitacoes/1/rejeitar", {"admin", "supervisor"}),
            ("POST", "/api/solicitacoes/1/aprovar", {"admin", "supervisor", "operador"}),
            ("GET", "/api/state", {"admin", "supervisor", "operador"}),
            ("POST", "/api/rota/nova/nao/mapeada", {"admin"}),
        ]
        for metodo, path, permitidos in casos:
            perm = rbac.permissao_exigida(metodo, path)
            for papel in rbac.PAPEIS:
                ok = perm is None or rbac.papel_tem(papel, perm)
                self.assertEqual(ok, papel in permitidos, f"{metodo} {path} papel={papel}")

    def test_toda_rota_de_escrita_registrada_tem_regra(self):
        app = create_app(None)
        for r in app.router.routes():
            if r.method in ("POST", "PUT", "PATCH", "DELETE"):
                p = r.resource.canonical
                if not p.startswith("/api/") or p in ("/api/auth/login", "/api/auth/logout", "/api/v1/kml/sync"):
                    continue
                self.assertIsNotNone(rbac.permissao_exigida(r.method, p), p)

    def test_rate_limit_buckets_e_janela(self):
        rbac.limpar_rate_limits()
        self.assertEqual(rbac.bucket_rate_limit("POST", "/api/solicitacoes/12/aprovar"), "aprovar")
        self.assertEqual(rbac.bucket_rate_limit("POST", "/api/solicitacoes/12/retomar"), "aprovar")
        self.assertEqual(rbac.bucket_rate_limit("POST", "/api/adm/autorizar"), "aprovar")
        self.assertEqual(rbac.bucket_rate_limit("POST", "/api/sistema/upgrade"), "upgrade")
        self.assertEqual(rbac.bucket_rate_limit("POST", "/api/sistema/git-enviar"), "git")
        self.assertEqual(rbac.bucket_rate_limit("POST", "/api/sistema/git-receber"), "git")
        self.assertIsNone(rbac.bucket_rate_limit("GET", "/api/state"))

        for i in range(3):
            ok, retry = rbac.checar_rate_limit("admin", "upgrade", now=1000.0 + i)
            self.assertTrue(ok)
            self.assertEqual(retry, 0)
        ok, retry = rbac.checar_rate_limit("admin", "upgrade", now=1010.0)
        self.assertFalse(ok)
        self.assertGreater(retry, 0)
        # outro usuário tem cota isolada
        ok_outro, _ = rbac.checar_rate_limit("admin2", "upgrade", now=1010.0)
        self.assertTrue(ok_outro)
        # após janela de 300s volta a permitir
        ok_depois, _ = rbac.checar_rate_limit("admin", "upgrade", now=1301.0)
        self.assertTrue(ok_depois)
        rbac.limpar_rate_limits()


class TestRbacHttp(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._o = (settings.DATABASE_PATH, settings.DASHBOARD_USER, settings.DASHBOARD_PASSWORD,
                   settings.DASHBOARD_ADMIN_USERS, settings.DASHBOARD_OPERATORS, settings.IXC_DRY_RUN)
        settings.DATABASE_PATH = str(Path(self._tmp.name) / "rbac.db")
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "segredo_admin_123"
        settings.DASHBOARD_ADMIN_USERS = ""
        settings.DASHBOARD_OPERATORS = ""
        settings.IXC_DRY_RUN = True
        web_server._LOGIN_FAILS.clear()
        web_server._ACTIVE_SESSIONS.clear()
        web_server._cancelar_timer_modo_real()
        web_server._MODO_REAL_EXPIRA_EM = None
        web_server._MODO_REAL_MOTIVO = ""
        web_server._MODO_REAL_ATIVADO_POR = ""
        rbac.limpar_rate_limits()
        await connection.init_db()
        self.client = TestClient(TestServer(create_app(None)))
        await self.client.start_server()
        self.adm = _h("admin", "segredo_admin_123")

    async def asyncTearDown(self):
        web_server._cancelar_timer_modo_real()
        web_server._MODO_REAL_EXPIRA_EM = None
        web_server._MODO_REAL_MOTIVO = ""
        web_server._MODO_REAL_ATIVADO_POR = ""
        rbac.limpar_rate_limits()
        await self.client.close()
        (settings.DATABASE_PATH, settings.DASHBOARD_USER, settings.DASHBOARD_PASSWORD,
         settings.DASHBOARD_ADMIN_USERS, settings.DASHBOARD_OPERATORS, settings.IXC_DRY_RUN) = self._o
        web_server._ACTIVE_SESSIONS.clear()
        self._tmp.cleanup()

    async def test_criar_usuarios_e_papeis(self):
        r = await self.client.post("/api/admin/usuarios", headers=self.adm,
                                   json={"usuario": "sup1", "senha": "SenhaForte123", "papel": "supervisor"})
        self.assertEqual(r.status, 200, await r.text())
        await self.client.post("/api/admin/usuarios", headers=self.adm,
                               json={"usuario": "op1", "senha": "SenhaForte123", "papel": "operador"})
        # senha fraca rejeitada
        r = await self.client.post("/api/admin/usuarios", headers=self.adm,
                                   json={"usuario": "x1", "senha": "123", "papel": "operador"})
        self.assertEqual(r.status, 400)

        sup, op = _h("sup1", "SenhaForte123"), _h("op1", "SenhaForte123")
        # senha errada não entra
        self.assertEqual((await self.client.get("/api/auth/me", headers=_h("sup1", "errada"))).status, 401)
        # /me: papel e permissões — Basic só vale para contas .env, então use login por sessão
        for headers_user, esperado in ((("sup1", "SenhaForte123"), "supervisor"), (("op1", "SenhaForte123"), "operador")):
            lg = await self.client.post("/api/auth/login", json={"usuario": headers_user[0], "senha": headers_user[1]})
            self.assertEqual(lg.status, 200)
            dados = await lg.json()
            self.assertEqual(dados["papel"], esperado)
            csrf = dados["csrf_token"]
            # operador: 403 em rejeitar, supervisor: passa da checagem de permissão (404/400 de negócio)
            r = await self.client.post("/api/solicitacoes/999/rejeitar", json={}, headers={"X-CSRF-Token": csrf})
            if esperado == "operador":
                self.assertEqual(r.status, 403)
            else:
                self.assertNotEqual(r.status, 403)
            r = await self.client.post("/api/sistema/reiniciar", json={}, headers={"X-CSRF-Token": csrf})
            self.assertEqual(r.status, 403)
            r = await self.client.get("/api/admin/usuarios")
            self.assertEqual(r.status, 403)
            await self.client.post("/api/auth/logout", json={}, headers={"X-CSRF-Token": csrf})

    async def test_desativar_derruba_sessao(self):
        await self.client.post("/api/admin/usuarios", headers=self.adm,
                               json={"usuario": "op2", "senha": "SenhaForte123", "papel": "operador"})
        lg = await self.client.post("/api/auth/login", json={"usuario": "op2", "senha": "SenhaForte123"})
        self.assertEqual(lg.status, 200)
        ck = lg.cookies[web_server.SESSION_COOKIE].value
        self.client.session.cookie_jar.clear()
        r = await self.client.post("/api/admin/usuarios/op2/ativo", headers=self.adm, json={"ativo": False})
        self.assertEqual(r.status, 200)
        me = await self.client.get("/api/auth/me", headers={"Cookie": f"{web_server.SESSION_COOKIE}={ck}"})
        self.assertEqual(me.status, 401)
        lg = await self.client.post("/api/auth/login", json={"usuario": "op2", "senha": "SenhaForte123"})
        self.assertEqual(lg.status, 401)

    async def test_modo_real_reconfirmacao_e_reversao_auto(self):
        with patch.object(web_server, "_persistir_ixc_dry_run_env"):
            # Sem motivo -> 400
            r = await self.client.post(
                "/api/sistema/modo", headers=self.adm, json={"modo": "real", "senha": "segredo_admin_123"}
            )
            self.assertEqual(r.status, 400)
            # Senha incorreta -> 403
            r = await self.client.post(
                "/api/sistema/modo",
                headers=self.adm,
                json={"modo": "real", "motivo": "Operação turno manhã", "senha": "errada"},
            )
            self.assertEqual(r.status, 403)
            self.assertTrue(settings.IXC_DRY_RUN)
            # Senha correta + motivo + reversão em horas -> 200
            r = await self.client.post(
                "/api/sistema/modo",
                headers=self.adm,
                json={"modo": "real", "motivo": "Operação turno manhã", "senha": "segredo_admin_123", "reverter_em_horas": 2},
            )
            self.assertEqual(r.status, 200, await r.text())
            dados = await r.json()
            self.assertEqual(dados["modo"], "real")
            self.assertFalse(settings.IXC_DRY_RUN)
            self.assertIsNotNone(dados["expira_em"])
            # Simula expiração -> api_state reverte automaticamente para simulação
            web_server._MODO_REAL_EXPIRA_EM = time.time() - 1.0
            st = await self.client.get("/api/state", headers=self.adm)
            self.assertEqual(st.status, 200)
            st_json = await st.json()
            self.assertEqual(st_json["modo"], "simulacao")
            self.assertIsNone(st_json["modo_real_expira_em"])
            self.assertTrue(settings.IXC_DRY_RUN)
            # Auditoria registrou reversão automática
            aud = await panel.list_auditoria(20)
            self.assertTrue(any(a.get("evento") == "MODO_REAL_REVERSAO_AUTO" for a in aud))
            # Voltar para simulação manualmente não exige senha/motivo
            r_sim = await self.client.post("/api/sistema/modo", headers=self.adm, json={"modo": "simulacao"})
            self.assertEqual(r_sim.status, 200)

    async def test_fila_destrutivo_bloqueia_operador_em_aprovar(self):
        await self.client.post(
            "/api/admin/usuarios",
            headers=self.adm,
            json={"usuario": "op_dest", "senha": "SenhaForte123", "papel": "operador"},
        )
        # Cria solicitação pendente com plano contendo passo destrutivo
        sid = await panel.criar_solicitacao(
            chat_id=1, message_id=10, telegram_id=1, tecnico_nome="Tec",
            dados={"tipo": "INSTALACAO", "nome": "Cliente Destrutivo", "cto": "CTO-1", "porta": "1", "mac4": "ABCD"},
        )
        resolucao = json.dumps({
            "plano": {
                "passos": [
                    {"codigo": "liberar_porta_ocupante", "destrutivo": True, "status": "PENDENTE"},
                ]
            }
        })
        async with connection.get_db() as db:
            await db.execute("UPDATE solicitacoes SET resolucao=? WHERE id=?", (resolucao, sid))
            await db.commit()

        lg = await self.client.post("/api/auth/login", json={"usuario": "op_dest", "senha": "SenhaForte123"})
        self.assertEqual(lg.status, 200)
        csrf = (await lg.json())["csrf_token"]
        r = await self.client.post(
            f"/api/solicitacoes/{sid}/aprovar",
            json={"confirmar_destrutivos": True},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(r.status, 403)
        dados = await r.json()
        self.assertEqual(dados.get("permissao"), "fila.destrutivo")

    async def test_rate_limit_http_upgrade_429(self):
        for _ in range(3):
            r = await self.client.post("/api/sistema/upgrade", headers=self.adm, json={})
            self.assertNotEqual(r.status, 429)
        r4 = await self.client.post("/api/sistema/upgrade", headers=self.adm, json={})
        self.assertEqual(r4.status, 429)
        self.assertIn("Retry-After", r4.headers)
        aud = await panel.list_auditoria(10)
        self.assertTrue(any(a.get("evento") == "RATE_LIMIT_EXCEDIDO" for a in aud))

    async def test_fase4_escopo_expiracao_e_permissoes_ociosas(self):
        from database import models
        from services import kpi_service

        await models.upsert_colaboradores_ixc([
            {"id": 501, "funcionario": "Tec Escopo", "cpf": "11122233344", "_ativo_ixc": True},
            {"id": 502, "funcionario": "Tec Ativo Recente", "cpf": "22233344455", "_ativo_ixc": True},
        ])
        await models.vincular_telegram_colaborador(501, 900501, "tec501", "Tec Escopo", "admin")
        await models.set_permissao_colaborador(501, True, "admin")
        await models.vincular_telegram_colaborador(502, 900502, "tec502", "Tec Ativo Recente", "admin")
        await models.set_permissao_colaborador(502, True, "admin")

        # Operador não pode alterar escopo (403); admin pode (200)
        await self.client.post(
            "/api/admin/usuarios",
            headers=self.adm,
            json={"usuario": "op_esc", "senha": "SenhaForte123", "papel": "operador"},
        )
        lg = await self.client.post("/api/auth/login", json={"usuario": "op_esc", "senha": "SenhaForte123"})
        csrf = (await lg.json())["csrf_token"]
        r_op = await self.client.post(
            "/api/colaboradores/501/escopo",
            json={"escopo_servicos": ["instalacao"]},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(r_op.status, 403)
        await self.client.post("/api/auth/logout", json={}, headers={"X-CSRF-Token": csrf})

        r_adm = await self.client.post(
            "/api/colaboradores/501/escopo",
            headers=self.adm,
            json={
                "escopo_servicos": ["instalacao"],
                "escopo_pops": ["POP-CENTRO"],
                "permissao_expira_em": "2099-12-31",
            },
        )
        self.assertEqual(r_adm.status, 200, await r_adm.text())
        tec = await models.get_tecnico_by_telegram_id(900501)
        self.assertTrue(tec["ativo"])
        ok1, _ = models.verificar_escopo_colaborador(tec, "instalacao", cto="POP-CENTRO-CTO-10")
        self.assertTrue(ok1)
        ok2, motivo2 = models.verificar_escopo_colaborador(tec, "troca_equipamento", cto="POP-CENTRO-CTO-10")
        self.assertFalse(ok2)
        self.assertIn("troca_equipamento", motivo2)
        ok3, motivo3 = models.verificar_escopo_colaborador(tec, "instalacao", cto="POP-SUL-CTO-02")
        self.assertFalse(ok3)
        self.assertIn("POP-SUL", motivo3)

        # Expiração vencida desativa automaticamente o técnico
        await models.set_escopo_colaborador(501, ["instalacao"], ["POP-CENTRO"], "2020-01-01", "admin")
        tec_exp = await models.get_tecnico_by_telegram_id(900501)
        self.assertTrue(tec_exp["permissao_expirada"])
        self.assertFalse(tec_exp["ativo"])

        # Técnico 502 com solicitação recente não entra em permissões ociosas; 501 (sem uso / expirado) entra
        await panel.criar_solicitacao(
            chat_id=1, message_id=99, telegram_id=900502, tecnico_nome="Tec Ativo Recente",
            dados={"tipo": "instalacao", "nome": "Cliente Recente", "cto": "CTO-1", "porta": "1", "mac4": "ABCD"},
        )
        kpis = await kpi_service.calcular_dashboard_kpis(periodo="30d")
        ids_ociosos = [o["ixc_id"] for o in kpis.get("permissoes_ociosas", [])]
        self.assertIn(501, ids_ociosos)
        self.assertNotIn(502, ids_ociosos)


if __name__ == "__main__":
    unittest.main()

