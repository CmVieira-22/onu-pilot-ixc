import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from database.connection import init_db
from database.models import (
    classificar_elegibilidade_sbd,
    get_colaborador_by_ixc_id,
    set_permissao_colaborador,
    upsert_colaboradores_ixc,
    verificar_escopo_colaborador,
)
from services import alerts_service, geo_map, kpi_service
from web.server import create_app


class TestSbDAndRoadmap(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = os.environ.get("DATABASE_PATH")
        self._old_geo = os.environ.get("GEO_DATABASE_PATH")
        os.environ["DATABASE_PATH"] = os.path.join(self._tmp.name, "test.db")
        os.environ["GEO_DATABASE_PATH"] = os.path.join(self._tmp.name, "geo.db")
        from config import settings
        self._orig_db_path = settings.DATABASE_PATH
        self._orig_geo_path = getattr(settings, "GEO_DATABASE_PATH", "")
        self._orig_dash_user = settings.DASHBOARD_USER
        self._orig_dash_pass = settings.DASHBOARD_PASSWORD
        settings.DATABASE_PATH = os.environ["DATABASE_PATH"]
        settings.GEO_DATABASE_PATH = os.environ["GEO_DATABASE_PATH"]
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "admin"
        await init_db()

    async def asyncTearDown(self):
        from config import settings
        settings.DATABASE_PATH = self._orig_db_path
        settings.GEO_DATABASE_PATH = self._orig_geo_path
        settings.DASHBOARD_USER = self._orig_dash_user
        settings.DASHBOARD_PASSWORD = self._orig_dash_pass
        if self._old_db is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = self._old_db
        if self._old_geo is None:
            os.environ.pop("GEO_DATABASE_PATH", None)
        else:
            os.environ["GEO_DATABASE_PATH"] = self._old_geo
        self._tmp.cleanup()

    async def test_1_sbd_classificacao_cpf_cnpj_e_drift(self):
        ok_vt, _ = classificar_elegibilidade_sbd({
            "funcionario": "Abraão - Técnico",
            "_ativo_ixc": True,
            "_ixc_grupo_id": "4",
            "_ixc_usuario_status": "A",
            "_ixc_setores": [],
            "_inmap_ativo": True,
        })
        self.assertTrue(ok_vt)

        nok_fat, _ = classificar_elegibilidade_sbd({
            "funcionario": "Geovanna - AUXILIAR DE FATURAMENTO",
            "_ativo_ixc": True,
            "_ixc_grupo_id": "17",
            "_ixc_usuario_status": "A",
            "_ixc_setores": [{"id": "5", "nome": "Manutenções"}],
            "_inmap_ativo": False,
        })
        self.assertFalse(nok_fat)

        res1 = await upsert_colaboradores_ixc([
            {
                "id": 901,
                "funcionario": "Técnico Campo",
                "cpf_cnpj": "123.456.789-01",
                "_ativo_ixc": True,
                "_ixc_grupo_id": "4",
                "_ixc_usuario_status": "A",
                "_ixc_setores": [],
                "_inmap_ativo": True,
            }
        ])
        self.assertEqual(res1["ativos"], 1)
        c1 = await get_colaborador_by_ixc_id(901)
        self.assertTrue(c1["cpf_valido"])
        self.assertTrue(c1["elegivel_operacional"])

        await set_permissao_colaborador(901, True, "admin")
        # Drift: mudou para setor/grupo não operacional
        res2 = await upsert_colaboradores_ixc([
            {
                "id": 901,
                "funcionario": "Técnico Campo",
                "cpf_cnpj": "123.456.789-01",
                "_ativo_ixc": True,
                "_ixc_grupo_id": "17",
                "_ixc_usuario_status": "A",
                "_ixc_setores": [],
                "_inmap_ativo": False,
            }
        ])
        self.assertEqual(len(res2["revogados_drift"]), 1)
        c2 = await get_colaborador_by_ixc_id(901)
        self.assertFalse(bool(c2["permissao"]))

    async def test_2_escopo_janela_e_titularidade_os(self):
        colab = {
            "ixc_id": 55,
            "escopo_servicos": [],
            "escopo_pops": [],
            "janela_inicio": "08:00",
            "janela_fim": "18:00",
            "exigir_titularidade_os": True,
            "coringa_os": False,
        }
        ok_in, _ = verificar_escopo_colaborador(
            colab, "instalacao", agora=datetime(2026, 12, 11, 10, 30), os_tecnico_id="55"
        )
        self.assertTrue(ok_in)

        nok_hora, msg_h = verificar_escopo_colaborador(
            colab, "instalacao", agora=datetime(2026, 12, 11, 21, 0), os_tecnico_id="55"
        )
        self.assertFalse(nok_hora)
        self.assertIn("janela", msg_h.lower())

        nok_os, msg_os = verificar_escopo_colaborador(
            colab, "instalacao", agora=datetime(2026, 12, 11, 10, 30), os_tecnico_id="99"
        )
        self.assertFalse(nok_os)
        self.assertIn("outro técnico", msg_os.lower())

    async def test_3_telegram_homologacao_sbd_e_tile_fallback(self):
        reg = await alerts_service.registrar_destino_pendente("-100999888", "Gestão NOC", "supergroup", "op")
        self.assertEqual(reg["status"], "PENDENTE")
        self.assertEqual(await alerts_service.obter_destinos_aprovados("alertas_cto_sla"), [])

        aprov = await alerts_service.aprovar_destino_telegram("-100999888", ["alertas_cto_sla"], "admin")
        self.assertEqual(aprov["status"], "APROVADO")
        self.assertEqual(len(await alerts_service.obter_destinos_aprovados("alertas_cto_sla")), 1)

        png_fb = geo_map.gerar_tile_contingencia_png(15, 10, 10)
        self.assertTrue(png_fb.startswith(b"\x89PNG"))

    async def test_4_endpoints_sbd_dryrun_e_pdf_relatorio(self):
        await upsert_colaboradores_ixc([
            {
                "id": 777,
                "funcionario": "Call Center Teste",
                "cpf_cnpj": "",
                "_ativo_ixc": True,
                "_ixc_grupo_id": "8",
                "_ixc_usuario_status": "A",
                "_ixc_setores": [],
                "_inmap_ativo": False,
            }
        ])
        app = create_app(None)
        async with TestClient(TestServer(app)) as client:
            r_login = await client.post(
                "/api/auth/login",
                json={"usuario": "admin", "senha": "admin"},
            )
            self.assertEqual(r_login.status, 200)
            me = await (await client.get("/api/auth/me")).json()
            hdr = {"X-CSRF-Token": me["csrf_token"], "X-Requested-With": "fetch"}

            # Bloqueio SbD 403
            r_403 = await client.post("/api/colaboradores/777/permissao", json={"permissao": True}, headers=hdr)
            self.assertEqual(r_403.status, 403)

            # Simulador Dry-Run
            r_sim = await client.post("/api/aprendizado/simular-decisao", json={"texto": "Cliente Joao\nCTO: 7\nPorta: 2\nMAC: A1B2"}, headers=hdr)
            self.assertEqual(r_sim.status, 200)
            d_sim = await r_sim.json()
            self.assertTrue(d_sim["ok"])
            self.assertIn("etapas", d_sim)

            # Relatório Executivo HTML/PDF
            r_pdf = await client.get("/api/admin/kpis/relatorio?periodo=30d")
            self.assertEqual(r_pdf.status, 200)
            txt_pdf = await r_pdf.text()
            self.assertIn("Relatório Executivo", txt_pdf)

            # Tile fallback endpoint
            with patch("services.geo_map.obter_tile_osm_bytes", return_value=(geo_map.gerar_tile_contingencia_png(15, 0, 0), True)):
                r_tile = await client.get("/api/geo/tiles/15/0/0.png")
                self.assertEqual(r_tile.status, 200)
                self.assertEqual(r_tile.headers.get("X-Tile-Fallback"), "1")
