import unittest
from datetime import date
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, patch

from services import resolver as resolver_svc
from services import executor as executor_svc


class FakeIXCTravaOS:
    def __init__(
        self,
        clientes: List[Dict[str, Any]],
        os_por_cliente: Dict[str, List[Dict[str, Any]]],
        onus_nao_aut: List[Dict[str, Any]],
        contratos_por_cliente: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        logins_por_cliente: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    ):
        self._clientes = clientes
        self._os = os_por_cliente
        self._onus_nao_aut = onus_nao_aut
        self._contratos = contratos_por_cliente or {}
        self._logins = logins_por_cliente or {}

    async def todas_onus(self):
        return []

    async def listar_onus_nao_autorizadas(self):
        return list(self._onus_nao_aut)

    async def listar_transmissores(self):
        return [{"id": "3", "descricao": "Huawei - OLT 01 - POP 01"}]

    async def buscar_clientes_por_nome(self, nome: str):
        return list(self._clientes)

    async def contratos_do_cliente(self, id_cliente: str):
        return list(self._contratos.get(str(id_cliente), [{"id": f"C{id_cliente}", "status": "P"}]))

    async def logins_do_cliente(self, id_cliente: str):
        return list(self._logins.get(str(id_cliente), [{"id": f"L{id_cliente}", "id_contrato": f"C{id_cliente}", "autenticacao": "IPoE", "login": "cli"}]))

    async def os_abertas_do_cliente(self, id_cliente: str):
        return list(self._os.get(str(id_cliente), []))

    async def listar_caixas_ftth(self, termo: str):
        return [{"id": "118", "descricao": f"CTO-01-2/13-{termo}"}]

    async def logins_da_caixa_porta(self, id_caixa: str, porta: str):
        return []


class TestTravaOS(unittest.IsolatedAsyncioTestCase):
    def _sol_base(self, nome="Maria Souza", mac4="ACE0", tecnico_ixc_id="42"):
        return {
            "id": 10,
            "tipo": "instalacao",
            "nome_cliente": nome,
            "cto": "54",
            "porta": "02",
            "mac4": mac4,
            "telegram_id": 999111,
            "tecnico_ixc_id": tecnico_ixc_id,
            "extras": {},
        }

    async def test_1_os_de_outro_tecnico_aciona_trava_e_avisa(self):
        hoje = date.today().isoformat()
        fake = FakeIXCTravaOS(
            clientes=[{"id": "100", "razao": "Maria Souza"}],
            os_por_cliente={
                "100": [{"id": "8801", "status": "EX", "status_label": "Execução", "id_tecnico": "99", "data_agenda": f"{hoje} 09:00:00"}]
            },
            onus_nao_aut=[{"id": "500", "mac": "485754430000ACE0", "id_transmissor": "3", "ponid": "0/2/13", "id_projeto": "7"}],
        )
        res = await resolver_svc.resolver(self._sol_base(tecnico_ixc_id="42"), client=fake)
        v = res["validacao_os"]
        self.assertEqual(v["status"], "OS_OUTRO_TECNICO")
        self.assertFalse(v["aprovada"])
        self.assertIn("não pertence à sua agenda", v["mensagem_tecnico"])
        self.assertEqual(res["classificacao"], "REQUER_ESCOLHA")
        codigos = [p["codigo"] for p in res["plano"]["passos"]]
        self.assertIn("VALIDAR_TRAVA_OS", codigos)

    async def test_2_sem_os_aberta_aciona_trava_e_exige_validacao_dashboard(self):
        fake = FakeIXCTravaOS(
            clientes=[{"id": "100", "razao": "Cliente Existente Sem OS"}],
            os_por_cliente={"100": []},
            onus_nao_aut=[{"id": "500", "mac": "485754430000ACE0", "id_transmissor": "3", "ponid": "0/2/13", "id_projeto": "7"}],
        )
        res = await resolver_svc.resolver(self._sol_base(nome="Cliente Existente Sem OS"), client=fake)
        v = res["validacao_os"]
        self.assertEqual(v["status"], "SEM_OS_ABERTA")
        self.assertFalse(v["aprovada"])
        self.assertIn("dashboard", v["mensagem_tecnico"].lower())
        self.assertEqual(res["nivel"], "validar")
        # Executor deve bloquear se operador não confirmar VALIDAR_TRAVA_OS
        exec_res = await executor_svc.executar_plano(10, self._sol_base(), res["plano"], {}, "admin", client=fake)
        self.assertFalse(exec_res["ok"])
        self.assertEqual(exec_res["status"], "CONFIRMACAO_PENDENTE")
        self.assertIn("VALIDAR_TRAVA_OS", exec_res["faltando_confirmar"])

    async def test_3_varias_marias_desambigua_pela_agenda_de_hoje_e_tecnico(self):
        hoje = date.today().isoformat()
        fake = FakeIXCTravaOS(
            clientes=[
                {"id": "101", "razao": "Maria da Silva (Antiga)"},
                {"id": "102", "razao": "Maria da Silva (Agenda Hoje)"},
                {"id": "103", "razao": "Maria da Silva (Outro Dia)"},
            ],
            os_por_cliente={
                "101": [],
                "102": [{"id": "9002", "status": "AG", "status_label": "Agendada", "id_tecnico": "42", "data_agenda": f"{hoje} 14:00:00"}],
                "103": [{"id": "9003", "status": "AG", "status_label": "Agendada", "id_tecnico": "77", "data_agenda": "2026-12-30 10:00:00"}],
            },
            onus_nao_aut=[{"id": "500", "mac": "485754430000ACE0", "id_transmissor": "3", "ponid": "0/2/13", "id_projeto": "7"}],
        )
        res = await resolver_svc.resolver(self._sol_base(nome="Maria da Silva", tecnico_ixc_id="42"), client=fake)
        v = res["validacao_os"]
        self.assertEqual(v["status"], "OK")
        self.assertTrue(v["aprovada"])
        self.assertTrue(v["os_na_agenda_hoje"])
        self.assertTrue(v["mac_na_olt"])
        self.assertEqual(len(res["candidatos"]), 1)
        self.assertEqual(res["candidatos"][0]["id_cliente"], "102")
        self.assertEqual(res["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")

    async def test_4_mac_nao_aparece_na_olt_aciona_trava(self):
        hoje = date.today().isoformat()
        fake = FakeIXCTravaOS(
            clientes=[{"id": "100", "razao": "Cliente Demo"}],
            os_por_cliente={
                "100": [{"id": "9100", "status": "DS", "status_label": "Deslocamento", "id_tecnico": "42", "data_agenda": f"{hoje} 10:00:00"}]
            },
            onus_nao_aut=[],  # MAC não está na OLT!
        )
        res = await resolver_svc.resolver(self._sol_base(nome="Cliente Demo", mac4="FFFF", tecnico_ixc_id="42"), client=fake)
        v = res["validacao_os"]
        self.assertEqual(v["status"], "MAC_NAO_LOCALIZADO")
        self.assertFalse(v["aprovada"])
        self.assertFalse(v["mac_na_olt"])
        self.assertIn("FFFF", v["mensagem_tecnico"])

    async def test_5_nova_consulta_antes_de_consultar_mac_e_rejeita_mac_so_em_clientes_fibra(self):
        hoje = date.today().isoformat()
        ordem_chamadas: List[str] = []

        class FakeIXCOrdemAutorizar(FakeIXCTravaOS):
            async def realizar_nova_consulta_onus(self, id_transmissor=None, forcar=False):
                ordem_chamadas.append("nova_consulta")
                return {"type": "success"}

            async def listar_onus_nao_autorizadas(self, id_olt=None):
                ordem_chamadas.append("listar_nao_autorizadas")
                return list(self._onus_nao_aut)

            async def todas_onus(self):
                # MAC E6C0 só existe em Clientes Fibra (já provisionado), NÃO em Autorizar ONUs
                return [{"id": "700", "mac": "54504C47C30EE6C0", "id_cliente": "999", "id_transmissor": "3"}]

        fake = FakeIXCOrdemAutorizar(
            clientes=[{"id": "100", "razao": "Cliente Demo"}],
            os_por_cliente={
                "100": [{"id": "9200", "status": "EX", "status_label": "Execução", "id_tecnico": "42", "data_agenda": f"{hoje} 11:00:00"}]
            },
            onus_nao_aut=[],
        )
        res = await resolver_svc.resolver(self._sol_base(nome="Cliente Demo", mac4="E6C0", tecnico_ixc_id="42"), client=fake)
        # 1) Garante que 'nova_consulta' aconteceu ANTES de 'listar_nao_autorizadas'
        self.assertEqual(ordem_chamadas[:2], ["nova_consulta", "listar_nao_autorizadas"])
        # 2) Garante que MAC que só existe em Clientes Fibra NÃO passa como ONU para provisionamento
        self.assertFalse(res["validacao_os"]["mac_na_olt"])
        self.assertEqual(res["validacao_os"]["status"], "MAC_NAO_LOCALIZADO")
        self.assertTrue(any("Clientes Fibra" in a for a in res["alertas"]))

    async def test_6_multiplos_contratos_exige_validacao_e_libera_apos_escolha(self):
        import base64
        from aiohttp.test_utils import TestClient, TestServer
        from config import settings
        from database import panel
        from web.server import create_app

        hoje = date.today().isoformat()
        fake = FakeIXCTravaOS(
            clientes=[{"id": "100", "razao": "Empresa Multi Contrato"}],
            os_por_cliente={
                "100": [{"id": "9300", "status": "EX", "status_label": "Execução", "id_tecnico": "42", "data_agenda": f"{hoje} 14:00:00"}]
            },
            onus_nao_aut=[{"id": "500", "mac": "485754430000ACE0", "id_transmissor": "3", "ponid": "0/2/13", "id_projeto": "7"}],
            contratos_por_cliente={
                "100": [
                    {"id": "2001", "status": "A", "status_label": "Ativo"},
                    {"id": "2002", "status": "P", "status_label": "Pré-contrato"},
                ]
            },
            logins_por_cliente={
                "100": [
                    {"id": "L1", "id_contrato": "2001", "autenticacao": "IPoE", "login": "emp.1"},
                    {"id": "L2", "id_contrato": "2002", "autenticacao": "IPoE", "login": "emp.2"},
                ]
            },
        )
        sol = self._sol_base(nome="Empresa Multi Contrato", mac4="ACE0", tecnico_ixc_id="42")
        res = await resolver_svc.resolver(sol, client=fake)
        plano = res["plano"]

        # Sem escolha do operador: exige validação na aba de configuração
        self.assertTrue(plano["multiplos_contratos"])
        self.assertFalse(plano["contrato_validado"])
        self.assertEqual(plano["classificacao"], "REQUER_ESCOLHA")
        self.assertIn("CONFIRMAR_CONTRATO", [p["codigo"] for p in plano["passos"]])

        # Simula escolha do contrato #2002 via endpoint POST /api/solicitacoes/10/contrato
        sol_state = {**sol, "status": "PENDENTE", "resolucao": res}

        async def fake_atualizar_extras(sid, novos):
            sol_state["extras"] = {**(sol_state.get("extras") or {}), **novos}
            return sol_state["extras"]

        async def fake_set_resolucao(sid, nova):
            sol_state["resolucao"] = nova

        orig_u, orig_p = settings.DASHBOARD_USER, settings.DASHBOARD_PASSWORD
        settings.DASHBOARD_USER, settings.DASHBOARD_PASSWORD = "admin", "segredo123"
        try:
            token = base64.b64encode(b"admin:segredo123").decode("ascii")
            with patch.object(panel, "get_solicitacao", AsyncMock(return_value=sol_state)), \
                 patch.object(panel, "atualizar_extras_solicitacao", side_effect=fake_atualizar_extras), \
                 patch.object(panel, "set_resolucao", side_effect=fake_set_resolucao), \
                 patch.object(panel, "add_auditoria", AsyncMock(return_value=1)):
                app = create_app(bot=None)
                async with TestClient(TestServer(app)) as client:
                    r = await client.post(
                        "/api/solicitacoes/10/contrato",
                        json={"id_contrato": "2002"},
                        headers={"Authorization": f"Basic {token}"},
                    )
                    self.assertEqual(r.status, 200)
                    d = await r.json()
                    self.assertTrue(d["ok"])
                    self.assertEqual(d["id_contrato"], "2002")
                    self.assertTrue(d["contrato_validado"])
                    self.assertEqual(d["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")
                    # Plano recalculado deve apontar para o contrato #2002 e sem CONFIRMAR_CONTRATO pendente
                    novo_plano = sol_state["resolucao"]["plano"]
                    self.assertEqual(novo_plano["id_contrato_selecionado"], "2002")
                    self.assertNotIn("CONFIRMAR_CONTRATO", [p["codigo"] for p in novo_plano["passos"]])
        finally:
            settings.DASHBOARD_USER, settings.DASHBOARD_PASSWORD = orig_u, orig_p

    def test_7_normalizacao_jqgrid_fh_onu_nao_autorizadas(self):
        from services.ixc_api import IXCClient

        raw_rows = [
            {
                "id": "YTo5OntzOjI6IklEIjtzOjE6IjQiO3M6NjoiQ0hBU1NJIjtzOjE6IjAiO3M6MzoiTUFDIjtzOjE2OiI0ODU3NTQ0MzAwMDAzOTc4IjtzOjU6IkZSQU1FIjtzOjE6IjAiO3M6NDoiU0xPVCI7czoyOiIxMCI7czozOiJQT04iO3M6MjoiMTQiO3M6NToiUE9OSUQiO3M6NzoiMC8xMC8xNCI7czo0OiJFUUlEIjtzOjg6IlhDMjIwLUczIjtzOjY6Ik1PREVMTyI7czoxMzoiVFBMRy1YQzIyMC1HMyI7fQ==",
                "cell": [
                    "Huawei - OLT 02 - POP 01",
                    "1",
                    "0",
                    "10",
                    "14",
                    "TPLG-XC220-G3",
                    "4857544300003978",
                ],
            }
        ]
        parsed = IXCClient._normalizar_jqgrid_rows("fh_onu_nao_autorizadas", raw_rows)
        self.assertEqual(len(parsed), 1)
        o = parsed[0]
        self.assertEqual(o["id_transmissor"], "4")
        self.assertEqual(o["olt_nome"], "Huawei - OLT 02 - POP 01")
        self.assertEqual(o["ponto_transmissao"], "1")
        self.assertEqual(o["slot"], "10")
        self.assertEqual(o["porta_pon"], "14")
        self.assertEqual(o["ponid"], "0/10/14")
        self.assertEqual(o["modelo"], "TPLG-XC220-G3")
        self.assertEqual(o["mac"], "4857544300003978")
        self.assertTrue(o["nao_autorizada"])

    async def test_8_atualizar_fibra_com_token_base64_em_dry_run_funciona(self):
        from config import settings
        from services.ixc_api import IXCClient

        orig_dry = settings.IXC_DRY_RUN
        settings.IXC_DRY_RUN = True
        try:
            cli = IXCClient(base_url="https://ixc.local/webservice/v1", token="1:abc")
            token_b64 = "YTo5OntzOjI6IklEIjtzOjE6IjQiO3M6NjoiQ0hBU1NJIjtzOjE6IjAiO3M6MzoiTUFDIjtzOjE2OiI0ODU3NTQ0MzAwMDAzOTc4IjtzOjU6IkZSQU1FIjtzOjE6IjAiO3M6NDoiU0xPVCI7czoyOiIxMCI7czozOiJQT04iO3M6MjoiMTQiO3M6NToiUE9OSUQiO3M6NzoiMC8xMC8xNCI7czo0OiJFUUlEIjtzOjg6IlhDMjIwLUczIjtzOjY6Ik1PREVMTyI7czoxMzoiVFBMRy1YQzIyMC1HMyI7fQ=="
            with patch.object(cli, "listar", AsyncMock(return_value=[])):
                res = await cli.atualizar_fibra(token_b64, {"id_caixa_ftth": "54", "porta_ftth": "14"})
            self.assertEqual(res["type"], "success")
            self.assertTrue(res["dry_run"])
            self.assertEqual(res["depois"]["mac"], "4857544300003978")
            self.assertEqual(res["depois"]["id_caixa_ftth"], "54")
        finally:
            settings.IXC_DRY_RUN = orig_dry

    async def test_9_atualizar_fibra_preenche_comandos_do_perfil_quando_vazio(self):
        from config import settings
        from services.ixc_api import IXCClient

        orig_dry = settings.IXC_DRY_RUN
        settings.IXC_DRY_RUN = False
        try:
            cli = IXCClient(base_url="https://ixc.local/webservice/v1", token="1:abc")
            cli._perfil_cache.clear()
            put_payloads = []

            async def fake_listar(tabela, qtype, query, oper="=", page=1, rp=20):
                if tabela == "radpop_radio_cliente_fibra":
                    return [{"id": "43480", "id_perfil": "36", "comandos": "", "mac": "4857544300003978"}]
                if tabela == "radpop_radio_cliente_fibra_perfil":
                    return [{"id": "36", "comando": "idle-timeout 255; ont add #pon# sn-auth #onu_mac#;"}]
                return []

            async def fake_put(endpoint, payload):
                put_payloads.append(payload)
                return {"type": "success"}

            with patch.object(cli, "listar", side_effect=fake_listar), \
                 patch.object(cli, "_put", side_effect=fake_put):
                res = await cli.atualizar_fibra("43480", {"id_perfil": "36", "vlan": "2003"})

            self.assertEqual(res["type"], "success")
            self.assertTrue(len(put_payloads) == 1)
            self.assertIn("idle-timeout 255", put_payloads[0]["comandos"])
        finally:
            settings.IXC_DRY_RUN = orig_dry

    def test_10_planner_extrai_slotno_e_ponno_com_dois_digitos(self):
        from services import planner

        sol = {"id": 18, "tipo": "instalacao", "nome_cliente": "Isabela Oliveira", "cto": "1371", "porta": "5", "mac4": "3978", "extras": {}}
        ctx = {
            "candidatos": [{
                "id_cliente": "100",
                "razao": "Isabela Oliveira",
                "contratos": [{"id": "13952", "status": "A"}],
                "logins": [{"id": "20973", "id_contrato": "13952", "autenticacao": "D", "login": "isabela"}],
                "fibras": [],
            }],
            "onu": {"id": "43480", "mac": "4857544300003978", "id_transmissor": "4", "ponid": "0/10/14", "slot": "10", "porta_pon": "14"},
            "cto": {"id": "1371", "descricao": "OLT 3 pop1 - CDOI RACK"},
            "transmissor": {"id": "4", "descricao": "Huawei - OLT 02 - POP 01"},
            "pon_id": "0/10/14",
        }
        plano = planner.gerar_plano(sol, ctx)
        passo_fib = next(p for p in plano["passos"] if p["codigo"] == "PREENCHER_CLIENTE_FIBRA")
        campos = passo_fib["parametros"]["campos"]
        self.assertEqual(campos["ponid"], "0/10/14")
        self.assertEqual(campos["slotno"], "10")
        self.assertEqual(campos["ponno"], "14")

    def test_11_potencia_huawei_real_com_last_dying_gasp_vazio_nao_da_falso_positivo(self):
        from services.executor import _potencia_valida, _extrair_diagnostico_olt

        raw_huawei = {
            "type": "success",
            "sinal_rx": "-26.02",
            "sinal_tx": "-26.94",
            "message": (
                '(async () => await VanGrogh.chain("IXCHTML_FRAME"))(); '
                "Pot&#xEA;ncia de ONU Causa da &#xFA;ltima queda: - "
                "Sinal Rx: -26.02 Temperatura: 48 Voltagem: 3.240 Sinal Tx: -26.94 "
                "Status pot&#xEA;ncia: Irregular "
                "F/s/p: 0/10/14 Onu id: 3 Control flag: active Run state: online "
                "Config state: normal Ont distance(m): 51 "
                "Last dying gasp time: - Mac router: 50:91:E3:7A:39:7A "
                "Tx olt: 1.72 Rx olt: -26.94"
            ),
        }
        diag = _extrair_diagnostico_olt(raw_huawei)
        self.assertEqual(diag["run_state"], "online")
        self.assertEqual(diag["onu_id"], "3")
        self.assertEqual(diag["sinal_rx"], "-26.02")
        self.assertEqual(diag["tx_olt"], "1.72")
        self.assertEqual(diag["distancia_m"], "51")
        self.assertEqual(diag["mac_router"], "50:91:E3:7A:39:7A")
        self.assertEqual(diag["nivel_sinal"], "Alerta")

        aceita, indefinida, resumo = _potencia_valida(raw_huawei)
        self.assertTrue(aceita)
        self.assertFalse(indefinida)
        self.assertIn("-26.02", resumo)
        self.assertIn("online", resumo)

        # Caso real de ONU offline/LOS continua rejeitando corretamente
        aceita_off, _, _ = _potencia_valida({
            "type": "success",
            "message": "Run state: offline Causa da última queda: LOS Sinal Rx: 0.00",
        })
        self.assertFalse(aceita_off)

    async def test_12_primeira_consulta_onu_varre_olts_ao_vivo_via_grid_param(self):
        """
        Reproduz o cenário real de campo:
        - A tabela global `fh_onu_nao_autorizadas` (sem `grid_param`) ainda está desatualizada (não contém `3978`),
          e até mesmo o cooldown global estava ativo.
        - `consultar_mac_para_provisionamento('3978')` deve detectar o cache miss na 1ª tentativa e disparar
          automaticamente a consulta ao vivo nas OLTs ativas via `grid_param` (`[{"TB": "id_olt", ...}]`),
          encontrando `4857544300003978` sem precisar abrir o ERP em 'Clientes Fibra > Consultar ONUs'.
        """
        import json as _json
        import time as _time
        from services.ixc_api import IXCClient

        cli = IXCClient(base_url="https://ixc.local/webservice/v1", token="1:abc")
        IXCClient._transmissores_cache = {"ts": 0.0, "data": []}
        IXCClient._onus_vivas_cache = {"ts": 0.0, "data": []}
        # Simula cooldown ativo (ex.: Visão ADM rodou há 5s, antes de o técnico plugar a ONU!)
        IXCClient._ultima_nova_consulta_ts = _time.monotonic()

        chamadas_grid_olt: List[str] = []
        tabela_atualizada = False

        row_3978 = {
            "id": "YTo5OntzOjI6IklEIjtzOjE6IjQiO3M6NjoiQ0hBU1NJIjtzOjE6IjAiO3M6MzoiTUFDIjtzOjE2OiI0ODU3NTQ0MzAwMDAzOTc4IjtzOjU6IkZSQU1FIjtzOjE6IjAiO3M6NDoiU0xPVCI7czoyOiIxMCI7czozOiJQT04iO3M6MjoiMTQiO3M6NToiUE9OSUQiO3M6NzoiMC8xMC8xNCI7czo0OiJFUUlEIjtzOjg6IlhDMjIwLUczIjtzOjY6Ik1PREVMTyI7czoxMzoiVFBMRy1YQzIyMC1HMyI7fQ==",
            "cell": ["Huawei - OLT 02 - POP 01", "7", "0", "10", "14", "TPLG-XC220-G3", "4857544300003978"],
        }
        row_antiga = {
            "id": "YTo5OntzOjI6IklEIjtzOjE6IjMiO3M6NjoiQ0hBU1NJIjtzOjE6IjAiO3M6MzoiTUFDIjtzOjE2OiI1MzQ4NEM0RTNDNDcwQUJBIjtzOjU6IkZSQU1FIjtzOjE6IjAiO3M6NDoiU0xPVCI7czoxOiIxIjtzOjM6IlBPTiI7czoyOiIxMiI7czo1OiJQT05JRCI7czo2OiIwLzEvMTIiO3M6NDoiRVFJRCI7czo5OiJTSC0xMDMwV0YiO3M6NjoiTU9ERUxPIjtzOjE0OiJTSExOLVNILTEwMzBXRiI7fQ==",
            "cell": ["Huawei - OLT 01 - POP 01", "7", "0", "1", "12", "SHLN-SH-1030WF", "53484C4E3C470ABA"],
        }

        async def fake_post(endpoint: str, payload: Dict[str, Any], is_list: bool = False):
            nonlocal tabela_atualizada
            if endpoint == "radpop_radio":
                return {
                    "total": 2,
                    "registros": [
                        {"id": "3", "descricao": "Huawei - OLT 01 - POP 01", "ativo": "S"},
                        {"id": "4", "descricao": "Huawei - OLT 02 - POP 01", "ativo": "S"},
                    ],
                }
            if endpoint == "fh_onu_nao_autorizadas":
                if "grid_param" in payload:
                    gp_parsed = _json.loads(payload["grid_param"])
                    oid = gp_parsed[0]["P"]
                    chamadas_grid_olt.append(oid)
                    if oid == "4":
                        tabela_atualizada = True
                        return {"page": 1, "total": 1, "rows": [row_3978]}
                    return {"page": 1, "total": 1, "rows": [row_antiga]}
                # Sem grid_param: retorna apenas cache antigo antes da varredura nas OLTs!
                rows_atuais = [row_antiga, row_3978] if tabela_atualizada else [row_antiga]
                return {"page": 1, "total": len(rows_atuais), "rows": rows_atuais}
            return {"type": "error", "message": f"Endpoint inesperado: {endpoint}"}

        with patch.object(cli, "_post", side_effect=fake_post):
            achadas = await cli.consultar_mac_para_provisionamento("3978", atualizar_antes=True)

        self.assertEqual(len(achadas), 1)
        self.assertEqual(achadas[0]["mac"], "4857544300003978")
        self.assertEqual(achadas[0]["id_transmissor"], "4")
        self.assertEqual(sorted(chamadas_grid_olt), ["3", "4"])


if __name__ == "__main__":
    unittest.main()
