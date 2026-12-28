"""Testes unitários da Visão ADM: Equipamentos a Subir, Agenda do Dia, Potência Óptica e Recibo SHA-256."""
import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from config import settings
from database import connection, panel
from services import adm_service
from web.server import create_app


def _auth_headers():
    creds = base64.b64encode(f"{settings.DASHBOARD_USER}:{settings.DASHBOARD_PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {creds}"}


class _FakeIXCAdm:
    def __init__(self, onus=None, transmissores=None):
        self._onus = onus or []
        self._txs = transmissores or []

    async def listar_onus_nao_autorizadas(self, id_olt=None):
        return list(self._onus)

    async def listar_transmissores(self):
        return list(self._txs)


class TestVisaoAdm(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._orig_db = settings.DATABASE_PATH
        self._orig_user = settings.DASHBOARD_USER
        self._orig_pass = settings.DASHBOARD_PASSWORD
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "secret"
        self._tmp = tempfile.TemporaryDirectory()
        settings.DATABASE_PATH = str(Path(self._tmp.name) / "adm_test.db")
        await connection.init_db()

    async def asyncTearDown(self):
        settings.DATABASE_PATH = self._orig_db
        settings.DASHBOARD_USER = self._orig_user
        settings.DASHBOARD_PASSWORD = self._orig_pass
        self._tmp.cleanup()

    def test_classificar_potencia_optica(self):
        self.assertEqual(adm_service.classificar_potencia_optica(-19.4)["status"], "Normal")
        self.assertEqual(adm_service.classificar_potencia_optica("-23.00 dBm")["status"], "Normal")
        self.assertEqual(adm_service.classificar_potencia_optica(-25.8)["status"], "Alerta")
        self.assertEqual(adm_service.classificar_potencia_optica(-28.5)["status"], "Crítico")
        self.assertEqual(adm_service.classificar_potencia_optica(None)["status"], "Sem leitura")

    async def test_cruzamento_equipamentos_a_subir_tres_estados(self):
        # Solicitação 1: tem match na OLT (32E0) -> PRONTA_PARA_SUBIR
        sid1 = await panel.criar_solicitacao(
            "-1001", 10, 111, "Tecnico Alpha",
            {"tipo": "instalacao", "nome": "Cliente Demo A", "cto": "CTO-A1-0/5-03", "porta": "03", "mac4": "32E0"},
        )
        # Solicitação 2: sem ONU na OLT (AAAA) -> AGUARDANDO_SINAL
        sid2 = await panel.criar_solicitacao(
            "-1001", 11, 111, "Tecnico Alpha",
            {"tipo": "instalacao", "nome": "Cliente Sem Sinal", "cto": "54", "porta": "02", "mac4": "AAAA"},
        )
        fake_ixc = _FakeIXCAdm(
            onus=[
                {"id": "901", "mac": "48575443000032E0", "ponid": "0/0/5", "id_transmissor": "3", "ponto_transmissao": "7"},
                {"id": "902", "mac": "48575443000099A1", "ponid": "0/2/1", "id_transmissor": "15", "ponto_transmissao": "7"},
            ],
            transmissores=[
                {"id": "3", "descricao": "Huawei - OLT 01 - POP 01"},
                {"id": "15", "descricao": "Huawei - OLT 01 - POP 02"},
            ],
        )
        res = await adm_service.listar_equipamentos_a_subir(client=fake_ixc)
        self.assertEqual(res["resumo"]["prontas"], 1)
        self.assertEqual(res["resumo"]["aguardando_sinal"], 1)
        self.assertEqual(res["resumo"]["hardware_sem_os"], 1)

        by_estado = {i["estado"]: i for i in res["itens"]}
        self.assertEqual(by_estado["PRONTA_PARA_SUBIR"]["solicitacao_id"], sid1)
        self.assertEqual(by_estado["PRONTA_PARA_SUBIR"]["vlan_ipoe"], "1101")
        self.assertEqual(by_estado["PRONTA_PARA_SUBIR"]["vlan_pppoe"], "1100")
        self.assertEqual(by_estado["PRONTA_PARA_SUBIR"]["perfil"], "10")
        self.assertEqual(by_estado["AGUARDANDO_SINAL"]["solicitacao_id"], sid2)
        self.assertEqual(by_estado["HARDWARE_IDENTIFICADO"]["mac4"], "99A1")
        self.assertEqual(by_estado["HARDWARE_IDENTIFICADO"]["perfil"], "20")

    async def test_endpoints_adm_agenda_integridade_e_recibo(self):
        sid = await panel.criar_solicitacao(
            "-1001", 20, 222, "Tecnico Beta",
            {"tipo": "instalacao", "nome": "Comercio Demo B", "cto": "CTO-A3-0/1-02", "porta": "01", "mac4": "1234"},
        )
        await panel.claim_solicitacao(sid, ("PENDENTE",), "PROCESSANDO", "operador_demo")
        await panel.finalizar_solicitacao(sid, "SUCESSO", "Autorizado com RX: -18.2 dBm / TX: +2.4 dBm")
        await panel.add_auditoria(
            "EXECUTADA", sid, "operador_demo", "Autorizada com potência RX: -18.2 dBm, TX: 2.4 dBm",
            antes={"status": "PENDENTE"}, depois={"status": "SUCESSO", "rx": -18.2, "tx": 2.4}, modo="SIMULADO",
        )

        app = create_app(bot=None)
        with patch.object(adm_service, "IXCClient", return_value=_FakeIXCAdm()):
            async with TestClient(TestServer(app)) as client:
                r_eq = await client.get("/api/adm/equipamentos-a-subir", headers=_auth_headers())
                self.assertEqual(r_eq.status, 200)

                r_ag = await client.get("/api/adm/agenda-do-dia", headers=_auth_headers())
                self.assertEqual(r_ag.status, 200)
                d_ag = await r_ag.json()
                self.assertTrue(d_ag["integridade"]["integro"])
                self.assertEqual(d_ag["total"], 1)
                reg = d_ag["registros"][0]
                self.assertEqual(reg["cliente"], "Comercio Demo B")
                self.assertEqual(reg["potencia_rx"], -18.2)
                self.assertEqual(reg["potencia_status"], "Normal")
                self.assertTrue(reg["hash_valido"])

                r_chk = await client.get("/api/adm/auditoria/verificar-integridade", headers=_auth_headers())
                self.assertEqual(r_chk.status, 200)
                self.assertTrue((await r_chk.json())["integro"])

                r_rec = await client.get(f"/api/adm/auditoria/recibo/{sid}", headers=_auth_headers())
                self.assertEqual(r_rec.status, 200)
                rec = (await r_rec.json())["recibo"]
                self.assertEqual(rec["solicitacao_id"], sid)
                self.assertTrue(rec["rastreabilidade_sha256"]["cadeia_integra"])
                self.assertIsNotNone(rec["rastreabilidade_sha256"]["hash_atual"])


if __name__ == "__main__":
    unittest.main()
