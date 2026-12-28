"""Testes de atualização automática de latitude/longitude no Login, Contrato e Cliente (Instalação e Mudança)."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from config import settings
from database import connection, panel
from services import executor, planner


class FakeIXCLoc:
    def __init__(self):
        self.chamadas = []

    async def atualizar_login(self, id_login, campos):
        self.chamadas.append(("login", str(id_login), dict(campos)))
        return {"type": "success", "antes": {"id": id_login}, "depois": {"id": id_login, **campos}}

    async def atualizar_contrato(self, id_contrato, campos):
        self.chamadas.append(("contrato", str(id_contrato), dict(campos)))
        return {"type": "success", "antes": {"id": id_contrato}, "depois": {"id": id_contrato, **campos}}

    async def atualizar_cliente(self, id_cliente, campos):
        self.chamadas.append(("cliente", str(id_cliente), dict(campos)))
        return {"type": "success", "antes": {"id": id_cliente}, "depois": {"id": id_cliente, **campos}}

    async def atualizar_fibra(self, id_fibra, campos):
        self.chamadas.append(("fibra", str(id_fibra), dict(campos)))
        return {"type": "success", "antes": {"id": id_fibra}, "depois": {"id": id_fibra, **campos}}

    async def gravar_dispositivo_olt(self, id_fibra):
        self.chamadas.append(("autorizar", str(id_fibra), {}))
        return {"type": "success", "antes": {"id": id_fibra}, "depois": {"id": id_fibra}}

    async def autorizar_onu(self, id_fibra):
        self.chamadas.append(("autorizar", str(id_fibra), {}))
        return {"type": "success", "antes": {"id": id_fibra}, "depois": {"id": id_fibra}}

    async def consultar_potencia_onu(self, id_fibra):
        return {
            "type": "success",
            "ok": True,
            "rx": "-18.5",
            "tx": "2.1",
            "rx_dbm": -18.5,
            "tx_dbm": 2.1,
            "run_state": "online",
            "message": "Sinal RX: -18.5 dBm | TX: 2.1 dBm",
        }

    async def consultar_sinal_potencia(self, id_fibra):
        return {"ok": True, "rx_dbm": -18.5, "tx_dbm": 2.1, "status": "OK"}

    async def buscar_login_por_id(self, id_login):
        return {"id": str(id_login), "online": "S", "ip": "100.64.1.10"}

    async def listar(self, ep, qtype, query, **kw):
        return [{"id": str(query), "online": "S", "ip": "100.64.1.10"}]


def _ctx(tipo: str, *, contratos: list, lat="-23.550520", lng="-46.633308"):
    sol = {
        "id": 1,
        "tipo": tipo,
        "nome_cliente": "Cliente GPS",
        "cto": "CTO-10",
        "porta": "4",
        "mac4": "ABCD",
        "taxa": "isento",
        "extras": {"latitude": lat, "longitude": lng},
    }
    ctx = {
        "cliente": {"id": "700", "razao": "Cliente GPS", "latitude": "", "longitude": ""},
        "contratos": contratos,
        "contrato": contratos[0],
        "login": {
            "id": "801",
            "id_contrato": contratos[0]["id"],
            "login": "cliente_gps",
            "autenticacao": "D",
            "latitude": "",
            "longitude": "",
        },
        "onu": {
            "id": "901",
            "mac": "48575443AAAAABCD",
            "id_transmissor": "4",
            "slotno": "1",
            "ponno": "2",
            "vlan": "1200",
        },
        "caixa": {"id": "55", "descricao": "CTO-10"},
        "os": {"id": "300", "id_contrato": contratos[0]["id"], "status": "EN"},
        "olt_perfil": {"id_perfil": "10", "nome_perfil": "HUAWEI-1G", "vlan": "1200"},
    }
    return sol, ctx


class TestLocalizacaoClienteContrato(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = settings.DATABASE_PATH
        settings.DATABASE_PATH = str(Path(self._tmp.name) / "loc.db")
        await connection.init_db()

    async def asyncTearDown(self):
        settings.DATABASE_PATH = self._orig_db
        self._tmp.cleanup()

    def test_instalacao_1_contrato_atualiza_login_contrato_e_cliente(self):
        sol, ctx = _ctx("instalacao", contratos=[{"id": "101", "status": "A"}])
        plano = planner.gerar_plano(sol, ctx)
        codigos = [p["codigo"] for p in plano["passos"]]
        self.assertIn("ATUALIZAR_LOCALIZACAO", codigos)
        self.assertIn("ATUALIZAR_LOCALIZACAO_CONTRATO", codigos)
        self.assertIn("ATUALIZAR_LOCALIZACAO_CLIENTE", codigos)

    def test_mudanca_1_contrato_atualiza_login_contrato_e_cliente(self):
        sol, ctx = _ctx("mudanca_endereco", contratos=[{"id": "101", "status": "A"}])
        plano = planner.gerar_plano(sol, ctx)
        codigos = [p["codigo"] for p in plano["passos"]]
        self.assertIn("ATUALIZAR_LOCALIZACAO", codigos)
        self.assertIn("ATUALIZAR_LOCALIZACAO_CONTRATO", codigos)
        self.assertIn("ATUALIZAR_LOCALIZACAO_CLIENTE", codigos)

    def test_multiplos_contratos_atualiza_apenas_contrato_e_login_da_os(self):
        contratos = [{"id": "101", "status": "A"}, {"id": "102", "status": "A"}]
        for tipo in ("instalacao", "mudanca_endereco"):
            sol, ctx = _ctx(tipo, contratos=contratos)
            plano = planner.gerar_plano(sol, ctx)
            codigos = [p["codigo"] for p in plano["passos"]]
            self.assertIn("ATUALIZAR_LOCALIZACAO", codigos, tipo)
            self.assertIn("ATUALIZAR_LOCALIZACAO_CONTRATO", codigos, tipo)
            self.assertNotIn("ATUALIZAR_LOCALIZACAO_CLIENTE", codigos, tipo)

    async def test_executor_grava_login_contrato_e_cliente_em_1_contrato(self):
        sol_dict, ctx = _ctx("instalacao", contratos=[{"id": "101", "status": "A"}])
        sid = await panel.criar_solicitacao(
            chat_id=1, message_id=1, telegram_id=1, tecnico_nome="Tec",
            dados={"tipo": "instalacao", "nome": "Cliente GPS", "cto": "CTO-10", "porta": "4", "mac4": "ABCD"},
        )
        sol_db = await panel.get_solicitacao(sid)
        plano = planner.gerar_plano(sol_dict, ctx)
        plano["classificacao"] = "AUTO"
        plano["bloqueios"] = []
        fake = FakeIXCLoc()
        res = await executor.executar_plano(sid, sol_db, plano, {}, "admin", client=fake)
        self.assertTrue(res["ok"], res)
        alvos = [(a, i) for a, i, _ in fake.chamadas]
        self.assertIn(("login", "801"), alvos)
        self.assertIn(("contrato", "101"), alvos)
        self.assertIn(("cliente", "700"), alvos)


if __name__ == "__main__":
    unittest.main()
