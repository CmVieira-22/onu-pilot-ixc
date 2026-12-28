"""Testes abrangentes para Troca de Equipamento, Mudança de Endereço, Caixa/Porta pelo Operador, Checagens Finais e Diagnóstico Final."""
from datetime import date
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional
import unittest

from config import settings
from database import connection, panel
from services import executor, planner, provisioning, resolver
from services.ixc_api import IXCClient


class FakeIXCServicos:
    """Simulador completo da API IXC para fluxos reais de Instalação, Troca de Equipamento e Mudança de Endereço."""

    def __init__(self):
        self.clientes: List[Dict[str, Any]] = []
        self.contratos: Dict[str, Dict[str, Any]] = {}
        self.logins: Dict[str, Dict[str, Any]] = {}
        self.fibras: Dict[str, Dict[str, Any]] = {}
        self.onus_nao_autorizadas: List[Dict[str, Any]] = []
        self.transmissores: List[Dict[str, Any]] = []
        self.caixas_ftth: List[Dict[str, Any]] = []
        self.os_por_cliente: Dict[str, List[Dict[str, Any]]] = {}
        self.writes: List[Dict[str, Any]] = []

        self.potencia_resposta: Dict[str, Any] = {
            "type": "success",
            "rotulo": "Adequado",
            "sinal_rx": "-19.45",
            "sinal_tx": "2.10",
            "message": (
                "Sinal Rx: -19.45 Sinal Tx: 2.10 F/s/p: 0/10/14 Onu id: 7 "
                "Run state: online Ont distance(m): 320 Last dying gasp time: - "
                "Mac router: AA:BB:CC:DD:EE:FF Tx olt: 2.10 Rx olt: -20.15"
            ),
        }
        self.fail_on_step: Optional[str] = None

    async def realizar_nova_consulta_onus(self, id_transmissor=None, forcar=False):
        return {"type": "success"}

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

    async def listar_caixas_ftth(self, termo: Optional[str] = None, limit: int = 0) -> List[Dict[str, Any]]:
        t = str(termo or "").strip().lower()
        if not t:
            return list(self.caixas_ftth[:limit]) if limit else list(self.caixas_ftth)
        res = [
            c for c in self.caixas_ftth
            if t in str(c.get("descricao") or "").lower() or str(c.get("id") or "") == t
        ]
        return res[:limit] if limit else res

    async def buscar_caixa_ftth(self, id_caixa: str) -> Optional[Dict[str, Any]]:
        for c in self.caixas_ftth:
            if str(c.get("id") or "") == str(id_caixa):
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
        return [l for l in self.logins.values() if str(l.get("id_cliente")) == str(id_cliente)]

    async def os_abertas_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return list(self.os_por_cliente.get(str(id_cliente), []))

    async def logins_da_caixa_porta(self, id_caixa_ftth: str, porta: str) -> List[Dict[str, Any]]:
        return [
            l for l in self.logins.values()
            if str(l.get("id_caixa_ftth")) == str(id_caixa_ftth)
            and IXCClient._porta_equivale(l.get("ftth_porta"), porta)
        ]

    async def listar(self, tabela: str, qtype: str, query: str, oper: str = "=", page: int = 1, rp: int = 20):
        if tabela == "radusuarios" and qtype == "id":
            reg = self.logins.get(str(query))
            return [dict(reg)] if reg else []
        if tabela == "radpop_radio_cliente_fibra" and qtype == "id":
            reg = self.fibras.get(str(query))
            return [dict(reg)] if reg else []
        return []

    async def ativar_contrato(self, id_contrato: str) -> Dict[str, Any]:
        self.writes.append({"op": "ativar_contrato", "id_contrato": str(id_contrato)})
        ctr = self.contratos.get(str(id_contrato), {"id": str(id_contrato), "status": "P"})
        antes = dict(ctr)
        ctr["status"] = "A"
        self.contratos[str(id_contrato)] = ctr
        return {"type": "success", "antes": antes, "depois": dict(ctr)}

    async def atualizar_fibra(self, id_fibra: str, campos: Dict[str, Any]) -> Dict[str, Any]:
        self.writes.append({"op": "atualizar_fibra", "id_fibra": str(id_fibra), "campos": dict(campos)})
        # Simula materialização de token base64 em ID numérico
        fid = str(id_fibra)
        if not fid.isdigit():
            fid = "9001"
        atual = dict(self.fibras.get(fid, {"id": fid}))
        novo = {**atual, **{k: str(v) for k, v in campos.items()}}
        self.fibras[fid] = novo
        return {"type": "success", "id_fibra": fid, "antes": atual, "depois": dict(novo)}

    async def atualizar_login(self, id_login: str, campos: Dict[str, Any]) -> Dict[str, Any]:
        self.writes.append({"op": "atualizar_login", "id_login": str(id_login), "campos": dict(campos)})
        atual = dict(self.logins.get(str(id_login), {"id": str(id_login)}))
        novo = {**atual, **{k: str(v) for k, v in campos.items()}}
        self.logins[str(id_login)] = novo
        return {"type": "success", "antes": atual, "depois": dict(novo)}

    async def limpar_caixa_porta_login(self, id_login: str) -> Dict[str, Any]:
        self.writes.append({"op": "limpar_caixa_porta_login", "id_login": str(id_login)})
        return await self.atualizar_login(id_login, {"id_caixa_ftth": "0", "ftth_porta": "0"})

    async def executar_autorizar_onu(self, id_onu_nao_autorizada: str) -> Dict[str, Any]:
        self.writes.append({"op": "executar_autorizar_onu", "id_onu": str(id_onu_nao_autorizada)})
        return {"type": "success", "id_fibra": "9001"}

    async def desautorizar_onu(self, id_fibra: str) -> Dict[str, Any]:
        self.writes.append({"op": "desautorizar_onu", "id_fibra": str(id_fibra)})
        antes = dict(self.fibras.get(str(id_fibra), {"id": str(id_fibra)}))
        return {"type": "success", "antes": antes, "depois": {"id": str(id_fibra), "autorizada_olt": False}}

    async def deletar_fibra(self, id_fibra: str) -> Dict[str, Any]:
        self.writes.append({"op": "deletar_fibra", "id_fibra": str(id_fibra)})
        antes = self.fibras.pop(str(id_fibra), {"id": str(id_fibra)})
        return {"type": "success", "antes": antes, "depois": None}

    async def gravar_dispositivo_olt(self, id_fibra: str) -> Dict[str, Any]:
        self.writes.append({"op": "gravar_dispositivo_olt", "id_fibra": str(id_fibra)})
        if self.fail_on_step == "GRAVAR_OLT":
            return {"type": "error", "message": "Falha simulada OLT"}
        return {
            "type": "success",
            "message": "ONU autorizada com sucesso!",
            "antes": {"id_fibra": str(id_fibra), "gravado_olt": False},
            "depois": {"id_fibra": str(id_fibra), "gravado_olt": True},
        }

    async def consultar_potencia_onu(self, id_fibra: str) -> Dict[str, Any]:
        return dict(self.potencia_resposta)


def _seed_base(fake: FakeIXCServicos, *, tx_nome="Huawei - OLT 02 - POP 01", auth="D", ip="100.64.10.22", ip_aviso=""):
    hoje = date.today().isoformat()
    fake.transmissores = [{"id": "4", "descricao": tx_nome}]
    fake.caixas_ftth = [
        {"id": "55", "descricao": "P01-54-10/14-54", "capacidade": "16"},
        {"id": "88", "descricao": "P01-88-10/14-88", "capacidade": "16"},
        {"id": "99", "descricao": "CTO-NOVA-99", "capacidade": "8"},
    ]
    fake.clientes = [{"id": "100", "razao": "CARLOS EDUARDO TESTE"}]
    fake.contratos["200"] = {"id": "200", "id_cliente": "100", "status": "A", "status_internet": "A"}
    fake.logins["300"] = {
        "id": "300",
        "id_cliente": "100",
        "id_contrato": "200",
        "login": "10/14/54504C4700001111",
        "autenticacao": auth,
        "online": "S",
        "ip": ip,
        "ip_aviso": ip_aviso,
        "id_caixa_ftth": "55",
        "ftth_porta": "4",
    }
    fake.fibras["400"] = {
        "id": "400",
        "id_cliente": "100",
        "id_contrato": "200",
        "id_login": "300",
        "id_transmissor": "4",
        "mac": "54504C4700001111",
        "ponid": "0/10/14",
        "slotno": "10",
        "ponno": "14",
        "onu_tipo": "TPLG-XC220-G3",
        "id_caixa_ftth": "55",
        "porta_ftth": "4",
        "nome": "CARLOS.EDUARDO.TESTE",
    }
    fake.onus_nao_autorizadas = [
        {
            "id": "TOKEN_B64_NOVA_ONU",
            "mac": "54504C47C30EBEEF",
            "id_transmissor": "4",
            "ponid": "0/10/14",
            "slot": "10",
            "porta_pon": "14",
            "modelo": "TPLG-XC220-G3",
            "ponto_transmissao": "7",
        }
    ]
    fake.os_por_cliente["100"] = [
        {
            "id": "7701",
            "status": "EX",
            "status_label": "Execução",
            "id_tecnico": "42",
            "data_agenda": f"{hoje} 10:00:00",
        }
    ]


class TestServicosTrocaMudanca(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = settings.DATABASE_PATH
        self._orig_dry_run = settings.IXC_DRY_RUN
        settings.DATABASE_PATH = str(Path(self._tmpdir.name) / "test_servicos_v25.db")
        settings.IXC_DRY_RUN = False
        await connection.init_db()

    async def asyncTearDown(self):
        settings.DATABASE_PATH = self._orig_db_path
        settings.IXC_DRY_RUN = self._orig_dry_run
        self._tmpdir.cleanup()

    async def test_1_troca_equipamento_padrao_huawei_mesmo_contrato_e_diagnostico(self):
        """Troca de Equipamento usa padrão real Huawei (id_projeto=7, slotno/ponno 2 dígitos, auth='D', CHECKUP, diagnóstico)."""
        fake = FakeIXCServicos()
        _seed_base(fake, tx_nome="Huawei - OLT 02 - POP 01", auth="D")

        sol_dados = {
            "tipo": "troca_equipamento",
            "nome": "CARLOS EDUARDO TESTE",
            "cto": "54",
            "porta": "04",
            "mac4": "BEEF",
            "taxa": None,
            "extras": {"mac4_antigo": "1111", "mac4_novo": "BEEF"},
        }
        sid = await panel.criar_solicitacao("-1001", 501, 42, "Tecnico42", sol_dados)
        sol = await panel.get_solicitacao(sid)
        sol["tecnico_ixc_id"] = "42"

        res = await resolver.resolver(sol, client=fake)
        await panel.set_resolucao(sid, res)
        plano = res["plano"]

        self.assertEqual(plano["tipo"], "troca_equipamento")
        self.assertTrue(plano["mantem_mesmo_contrato"])
        self.assertEqual(plano["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")
        self.assertEqual(plano["vlan"], "1103")  # POP1 / OLT 2 IPoE
        self.assertEqual(plano["perfil"], "10")  # POP1
        self.assertTrue(plano["pronto_aprovacao_final"])

        codigos = [p["codigo"] for p in plano["passos"]]
        self.assertNotIn("ATIVAR_CONTRATO", codigos)
        self.assertIn("DESAUTORIZAR_ONU_ANTIGA", codigos)
        self.assertIn("CONFIGURAR_NOVA_ONU_FIBRA", codigos)
        self.assertIn("ATUALIZAR_LOGIN_TROCA", codigos)
        self.assertIn("CHECKUP_E_SALVAR_FIBRA", codigos)
        self.assertIn("AUTORIZAR_NOVA_ONU_OLT", codigos)
        self.assertIn("VALIDAR_POTENCIA", codigos)
        self.assertIn("LEMBRETE_COMODATO", codigos)
        self.assertLess(codigos.index("CHECKUP_E_SALVAR_FIBRA"), codigos.index("AUTORIZAR_NOVA_ONU_OLT"))

        # Valida campos reais Huawei em CONFIGURAR_NOVA_ONU_FIBRA
        p_fib = next(p for p in plano["passos"] if p["codigo"] == "CONFIGURAR_NOVA_ONU_FIBRA")
        cf = p_fib["parametros"]["campos"]
        self.assertEqual(cf["id_projeto"], "7")
        self.assertEqual(cf["id_transmissor"], "4")
        self.assertEqual(cf["id_contrato"], "200")
        self.assertEqual(cf["id_login"], "300")
        self.assertEqual(cf["ponid"], "0/10/14")
        self.assertEqual(cf["slotno"], "10")
        self.assertEqual(cf["ponno"], "14")
        self.assertEqual(cf["id_perfil"], "10")
        self.assertEqual(cf["vlan"], "1103")
        self.assertNotIn("vlan_uplink", cf)

        # Valida ATUALIZAR_LOGIN_TROCA com autenticacao='D' e prefixo preservado
        p_log = next(p for p in plano["passos"] if p["codigo"] == "ATUALIZAR_LOGIN_TROCA")
        cl = p_log["parametros"]["campos"]
        self.assertEqual(cl["autenticacao"], "D")
        self.assertEqual(cl["senha"], "")
        self.assertEqual(cl["agent_circuit_id"], "vlan")
        self.assertEqual(cl["login"], "10/14/54504C47C30EBEEF")

        # Checagens finais estruturadas
        chk_map = {c["codigo"]: c for c in plano["checagens_finais"]}
        self.assertEqual(chk_map["OS_AGENDA"]["status"], "ok")
        self.assertEqual(chk_map["CONTRATO"]["label"], "Mesmo Contrato")
        self.assertEqual(chk_map["CONTRATO"]["status"], "ok")
        self.assertEqual(chk_map["AUTH_VLAN_PERFIL"]["status"], "ok")
        self.assertIn("COMODATO", chk_map)
        self.assertEqual(chk_map["RN_A13_OS_ABERTA"]["status"], "ok")

        # Sem confirmar DESAUTORIZAR_ONU_ANTIGA deve bloquear
        sem_conf = await provisioning.aprovar(None, sid, "admin", escolha={}, client=fake)
        self.assertFalse(sem_conf["ok"])
        self.assertEqual(sem_conf["status"], "CONFIRMACAO_PENDENTE")
        self.assertEqual(len(fake.writes), 0)

        # Com confirmação executa tudo e retorna Diagnóstico Final completo
        aprov = await provisioning.aprovar(
            None,
            sid,
            "admin",
            escolha={"confirmacoes": ["DESAUTORIZAR_ONU_ANTIGA"]},
            client=fake,
        )
        self.assertTrue(aprov["ok"])
        self.assertEqual(aprov["status"], "SUCESSO")

        diag = aprov["diagnostico"]
        self.assertEqual(diag["veredito"], "OK")
        self.assertIn("APROVADO", diag["titulo_veredito"])
        self.assertEqual(diag["run_state"], "online")
        self.assertEqual(diag["sinal_rx"], "-19.45")
        self.assertEqual(diag["ip_recebido"], "100.64.10.22")
        self.assertFalse(diag["ip_bloqueio"])
        self.assertEqual(diag["contrato_id"], "200")
        self.assertEqual(diag["tipo_servico"], "troca_equipamento")
        self.assertIn("Comodato", diag["texto_copiar_tecnico"])
        self.assertIn("OS-NAO-FECHA", diag["texto_copiar_tecnico"])
        self.assertTrue(any(i["codigo"] == "COMODATO" for i in diag["itens_checagem_final"]))
        self.assertTrue(any(i["codigo"] == "RN_A13" for i in diag["itens_checagem_final"]))

        # Verifica persistência do diagnóstico em resolucao
        sol_fim = await panel.get_solicitacao(sid)
        self.assertEqual(sol_fim["resolucao"]["diagnostico"]["veredito"], "OK")
        self.assertEqual(fake.logins["300"]["autenticacao"], "D")
        self.assertEqual(fake.logins["300"]["login"], "10/14/54504C47C30EBEEF")

    async def test_2_troca_equipamento_pop3_olt1_e_override_cto_porta_com_ocupante(self):
        """Flag retirar_vlan_login remove VLAN/agent_circuit_id do login; override de CTO/Porta re-verifica ocupante."""
        fake = FakeIXCServicos()
        _seed_base(fake, tx_nome="Huawei - OLT 01 - POP 03", auth="D")
        # Porta 6 da caixa 88 ocupada por pré-contrato de outro cliente
        fake.contratos["299"] = {"id": "299", "id_cliente": "999", "status": "P"}
        fake.logins["399"] = {
            "id": "399",
            "id_cliente": "999",
            "id_contrato": "299",
            "login": "OCUP_PRE",
            "id_caixa_ftth": "88",
            "ftth_porta": "6",
        }
        # Porta 7 da caixa 88 ocupada por contrato ATIVO de outro cliente
        fake.contratos["298"] = {"id": "298", "id_cliente": "998", "status": "A"}
        fake.logins["398"] = {
            "id": "398",
            "id_cliente": "998",
            "id_contrato": "298",
            "login": "OCUP_ATIVO",
            "id_caixa_ftth": "88",
            "ftth_porta": "7",
        }

        sol_dados = {
            "tipo": "troca_equipamento",
            "nome": "CARLOS EDUARDO TESTE",
            "cto": "54",
            "porta": "04",
            "mac4": "BEEF",
            "taxa": None,
            "extras": {"mac4_antigo": "1111"},
        }
        sid = await panel.criar_solicitacao("-1001", 502, 42, "Tecnico42", sol_dados)
        sol = await panel.get_solicitacao(sid)
        sol["tecnico_ixc_id"] = "42"
        res = await resolver.resolver(sol, client=fake)
        await panel.set_resolucao(sid, res)

        # 1) Operador aponta para caixa 88 / porta 7 (ocupada por contrato ATIVO) -> BLOQUEADO
        r_bloq = await provisioning.definir_caixa_porta(
            None, sid, "admin", id_caixa_ftth="88", cto_descricao="P01-88-10/14-88", porta="7", client=fake
        )
        self.assertTrue(r_bloq["ok"])
        self.assertTrue(r_bloq["ocupante"]["ocupada"])
        self.assertTrue(r_bloq["ocupante"]["contrato_ativo"])
        self.assertEqual(r_bloq["classificacao"], "BLOQUEADO")

        tent_bloq = await provisioning.aprovar(None, sid, "admin", escolha={"confirmar_destrutivos": True}, client=fake)
        self.assertFalse(tent_bloq["ok"])
        self.assertEqual(tent_bloq["status"], "BLOQUEADO")
        self.assertEqual(len(fake.writes), 0)

        # 2) Operador aponta para caixa 88 / porta 6 (ocupada por pré-contrato) -> adiciona LIBERAR_PORTA_OCUPANTE
        r_pre = await provisioning.definir_caixa_porta(
            None, sid, "admin", id_caixa_ftth="88", cto_descricao="P01-88-10/14-88", porta="06", client=fake
        )
        self.assertTrue(r_pre["ok"])
        self.assertEqual(r_pre["porta"], "6")
        self.assertEqual(r_pre["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")
        plano = r_pre["plano"]
        self.assertTrue(plano["cto_alterada"])
        self.assertTrue(plano["retirar_vlan_login"])
        self.assertIn("LIBERAR_PORTA_OCUPANTE", [p["codigo"] for p in plano["passos"]])

        p_log = next(p for p in plano["passos"] if p["codigo"] == "ATUALIZAR_LOGIN_TROCA")
        self.assertEqual(p_log["parametros"]["campos"]["agent_circuit_id"], "")
        self.assertEqual(p_log["parametros"]["campos"]["vlan"], "")
        self.assertEqual(p_log["parametros"]["campos"]["id_vlan"], "0")

        # Confirma passos destrutivos e executa
        ok_res = await provisioning.aprovar(
            None,
            sid,
            "admin",
            escolha={"confirmacoes": ["LIBERAR_PORTA_OCUPANTE", "DESAUTORIZAR_ONU_ANTIGA"]},
            client=fake,
        )
        self.assertTrue(ok_res["ok"])
        self.assertEqual(fake.logins["399"]["id_caixa_ftth"], "0")
        self.assertEqual(fake.logins["300"]["id_caixa_ftth"], "88")
        self.assertEqual(fake.logins["300"]["ftth_porta"], "6")

    async def test_3_mudanca_endereco_sem_cto_bloqueia_ate_operador_definir_caixa_porta(self):
        """Mudança de Endereço sem CTO exige preenchimento pelo operador, bloqueia execução vazia e libera após definir_caixa_porta."""
        fake = FakeIXCServicos()
        _seed_base(fake, tx_nome="Huawei - OLT 02 - POP 01", auth="D")
        # Mesmo equipamento remanejado para nova CTO/Porta na mesma PON (sem troca de MAC)
        fake.onus_nao_autorizadas = []

        sol_dados = {
            "tipo": "mudanca_endereco",
            "nome": "CARLOS EDUARDO TESTE",
            "cto": "",
            "porta": "09",
            "mac4": "1111",
            "taxa": None,
            "extras": {"latitude": "-23.912345", "longitude": "-46.398765"},
        }
        sid = await panel.criar_solicitacao("-1001", 503, 42, "Tecnico42", sol_dados)
        sol = await panel.get_solicitacao(sid)
        sol["tecnico_ixc_id"] = "42"

        res = await resolver.resolver(sol, client=fake)
        await panel.set_resolucao(sid, res)
        plano = res["plano"]

        # Remanejamento da mesma ONT do cliente deve passar na trava de O.S. (mac_na_olt=True)
        self.assertTrue(res["validacao_os"]["aprovada"])
        self.assertTrue(res["validacao_os"]["mac_na_olt"])

        # Sem CTO -> REQUER_ESCOLHA com pendência clara de Caixa de Atendimento
        self.assertEqual(plano["tipo"], "mudanca_endereco")
        self.assertTrue(plano["mantem_mesmo_contrato"])
        self.assertEqual(plano["classificacao"], "REQUER_ESCOLHA")
        self.assertFalse(plano["pronto_aprovacao_final"])
        self.assertTrue(any("Caixa de Atendimento (CTO)" in p for p in plano["pendencias_escolha"]))
        chk_cto = next(c for c in plano["checagens_finais"] if c["codigo"] == "CAIXA_PORTA")
        self.assertEqual(chk_cto["status"], "pendente")

        # Tentar aprovar SEM definir Caixa de Atendimento deve recusar com 0 escritas no IXC!
        recusa = await provisioning.aprovar(None, sid, "admin", escolha={}, client=fake)
        self.assertFalse(recusa["ok"])
        self.assertEqual(recusa["status"], "REQUER_ESCOLHA")
        self.assertEqual(len(fake.writes), 0)

        # Operador preenche Caixa de Atendimento (CTO #88) e Porta 9 no painel
        r_cx = await provisioning.definir_caixa_porta(
            None, sid, "admin", id_caixa_ftth="88", cto_descricao="P01-88-10/14-88", porta="9", client=fake
        )
        self.assertTrue(r_cx["ok"])
        self.assertEqual(r_cx["id_caixa_ftth"], "88")
        self.assertEqual(r_cx["porta"], "9")
        self.assertEqual(r_cx["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")
        self.assertEqual(r_cx["nivel"], "pronto")

        plano_atual = r_cx["plano"]
        self.assertTrue(plano_atual["pronto_aprovacao_final"])
        self.assertTrue(plano_atual["cto_alterada"])
        codigos = [p["codigo"] for p in plano_atual["passos"]]
        self.assertNotIn("ATIVAR_CONTRATO", codigos)
        self.assertNotIn("DESAUTORIZAR_ONU_ANTIGA", codigos)  # mesma ONU, mesma PON/OLT
        self.assertIn("PREENCHER_CLIENTE_FIBRA", codigos)
        self.assertIn("FORMATAR_LOGIN_SLOT_PON_MAC", codigos)
        self.assertIn("ATUALIZAR_LOCALIZACAO", codigos)
        self.assertIn("CHECKUP_E_SALVAR_FIBRA", codigos)
        self.assertIn("AUTORIZAR_ONU_OLT", codigos)
        self.assertIn("VALIDAR_POTENCIA", codigos)

        # Audita DEFINIR_CAIXA_PORTA
        auds = await panel.list_auditoria(20)
        self.assertTrue(any(a["evento"] == "DEFINIR_CAIXA_PORTA" for a in auds))

        # Aprova e executa mudança de endereço
        aprov = await provisioning.aprovar(None, sid, "admin", escolha={}, client=fake)
        self.assertTrue(aprov["ok"])
        self.assertEqual(aprov["status"], "SUCESSO")
        self.assertEqual(fake.fibras["400"]["id_caixa_ftth"], "88")
        self.assertEqual(fake.fibras["400"]["porta_ftth"], "9")
        self.assertEqual(fake.logins["300"]["id_caixa_ftth"], "88")
        self.assertEqual(fake.logins["300"]["ftth_porta"], "9")
        self.assertEqual(fake.logins["300"]["autenticacao"], "D")
        self.assertEqual(fake.logins["300"]["latitude"], "-23.912345")
        self.assertEqual(fake.logins["300"]["longitude"], "-46.398765")
        self.assertEqual(aprov["diagnostico"]["veredito"], "OK")
        self.assertEqual(aprov["diagnostico"]["cto_label"], "P01-88-10/14-88")
        self.assertEqual(aprov["diagnostico"]["porta"], "9")

    async def test_4_mudanca_endereco_com_troca_de_ont_desautoriza_antiga_e_cobra_comodato(self):
        """Mudança de Endereço com troca de ONT/nova PON desautoriza ONU antiga (destrutivo) e inclui lembrete de Comodato."""
        fake = FakeIXCServicos()
        _seed_base(fake, tx_nome="Huawei - OLT 02 - POP 01", auth="D")
        # ONU antiga em outra PON (0/2/13) e nova ONU em 0/10/14 (MAC BEEF)
        fake.fibras["400"]["ponid"] = "0/2/13"
        fake.fibras["400"]["slotno"] = "2"
        fake.fibras["400"]["ponno"] = "13"

        sol_dados = {
            "tipo": "mudanca_endereco",
            "nome": "CARLOS EDUARDO TESTE",
            "cto": "88",
            "porta": "11",
            "mac4": "BEEF",
            "taxa": None,
            "extras": {},
        }
        sid = await panel.criar_solicitacao("-1001", 504, 42, "Tecnico42", sol_dados)
        sol = await panel.get_solicitacao(sid)
        sol["tecnico_ixc_id"] = "42"

        res = await resolver.resolver(sol, client=fake)
        await panel.set_resolucao(sid, res)
        plano = res["plano"]

        self.assertEqual(plano["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")
        codigos = [p["codigo"] for p in plano["passos"]]
        self.assertIn("DESAUTORIZAR_ONU_ANTIGA", codigos)
        self.assertIn("CONFIGURAR_NOVA_ONU_FIBRA", codigos)
        self.assertIn("CHECKUP_E_SALVAR_FIBRA", codigos)
        self.assertIn("LEMBRETE_COMODATO", codigos)
        self.assertTrue(any(c["codigo"] == "COMODATO" for c in plano["checagens_finais"]))

        # Sem confirmar DESAUTORIZAR_ONU_ANTIGA -> CONFIRMACAO_PENDENTE
        r_pend = await provisioning.aprovar(None, sid, "admin", escolha={}, client=fake)
        self.assertFalse(r_pend["ok"])
        self.assertEqual(r_pend["status"], "CONFIRMACAO_PENDENTE")
        self.assertIn("DESAUTORIZAR_ONU_ANTIGA", r_pend["faltando_confirmar"])
        self.assertEqual(len(fake.writes), 0)

        # Com confirmação -> executa e desautoriza fibra antiga "400"
        r_ok = await provisioning.aprovar(
            None, sid, "admin", escolha={"confirmacoes": ["DESAUTORIZAR_ONU_ANTIGA"]}, client=fake
        )
        self.assertTrue(r_ok["ok"])
        self.assertTrue(any(w["op"] == "desautorizar_onu" and w["id_fibra"] == "400" for w in fake.writes))
        self.assertEqual(fake.logins["300"]["login"], "10/14/54504C47C30EBEEF")
        self.assertIn("Comodato", r_ok["diagnostico"]["texto_copiar_tecnico"])

    async def test_5_definir_caixa_por_nova_descricao_nao_reutiliza_id_antigo(self):
        """Alterar apenas cto_descricao para outra caixa deve resolver o novo ID no IXC sem reaproveitar o ID antigo."""
        fake = FakeIXCServicos()
        _seed_base(fake, tx_nome="Huawei - OLT 02 - POP 01", auth="D")

        sol_dados = {
            "tipo": "mudanca_endereco",
            "nome": "CARLOS EDUARDO TESTE",
            "cto": "54",
            "porta": "04",
            "mac4": "BEEF",
            "taxa": None,
            "extras": {},
        }
        sid = await panel.criar_solicitacao("-1001", 505, 42, "Tecnico42", sol_dados)
        sol = await panel.get_solicitacao(sid)
        sol["tecnico_ixc_id"] = "42"
        res = await resolver.resolver(sol, client=fake)
        await panel.set_resolucao(sid, res)

        # Caixa inicial é "55" (P01-54-10/14-54). Operador informa somente nova descrição "CTO-NOVA-99"
        r_nova = await provisioning.definir_caixa_porta(
            None, sid, "admin", id_caixa_ftth="", cto_descricao="CTO-NOVA-99", porta="3", client=fake
        )
        self.assertTrue(r_nova["ok"])
        self.assertEqual(r_nova["id_caixa_ftth"], "99")
        self.assertEqual(r_nova["cto_descricao"], "CTO-NOVA-99")
        self.assertEqual(r_nova["porta"], "3")

    async def test_6_pppoe_em_troca_e_mudanca_respeita_rn_p_zero_escritas(self):
        """PPPOE-ASSISTIDO: PPPoE em Troca de Equipamento e Mudança de Endereço gera MANUAL com Cola Rápida e 0 escritas."""
        for idx, tipo in enumerate(("troca_equipamento", "mudanca_endereco")):
            fake = FakeIXCServicos()
            _seed_base(fake, tx_nome="Huawei - OLT 02 - POP 01", auth="L")  # 'L' = PPPoE no IXC
            fake.logins["300"]["login"] = "carlos.pppoe"

            sol_dados = {
                "tipo": tipo,
                "nome": "CARLOS EDUARDO TESTE",
                "cto": "88",
                "porta": "5",
                "mac4": "BEEF",
                "taxa": None,
                "extras": {},
            }
            sid = await panel.criar_solicitacao("-1001", 510 + idx, 42, "Tecnico42", sol_dados)
            sol = await panel.get_solicitacao(sid)
            sol["tecnico_ixc_id"] = "42"

            res = await resolver.resolver(sol, client=fake)
            await panel.set_resolucao(sid, res)
            plano = res["plano"]

            self.assertEqual(plano["classificacao"], "MANUAL")
            self.assertEqual(plano["vlan"], "1102")  # POP1 / OLT 2 PPPoE
            self.assertEqual(plano["cola_manual"]["login_sugerido"], "carlos.pppoe")
            chk_auth = next(c for c in plano["checagens_finais"] if c["codigo"] == "AUTH_VLAN_PERFIL")
            self.assertEqual(chk_auth["status"], "atencao")
            self.assertFalse(chk_auth["automatico"])

            recusa = await provisioning.aprovar(
                None, sid, "admin", escolha={"confirmar_destrutivos": True}, client=fake
            )
            self.assertFalse(recusa["ok"])
            self.assertEqual(recusa["status"], "MANUAL")
            self.assertEqual(len(fake.writes), 0)

    def test_7_diagnostico_final_vereditos_ok_atencao_e_erro(self):
        """Valida vereditos OK, ATENCAO (IP bloqueio / sinal Alerta) e ERRO (falha ou offline) no Diagnóstico Final."""
        sol_base = {"id": 90, "tipo": "mudanca_endereco", "nome_cliente": "ANA PAULA", "cto": "88", "porta": "5", "mac4": "BEEF", "extras": {}}
        plano_base = {
            "tipo": "mudanca_endereco",
            "id_contrato_selecionado": "200",
            "contratos_disponiveis": [{"id": "200", "status": "A", "status_label": "Ativo"}],
            "cola_manual": {"cliente": "ANA PAULA", "contrato": "200", "cto": "CTO-88", "id_caixa_ftth": "88", "porta": "5", "mac_serial": "54504C47C30EBEEF", "pon_id": "0/10/14"},
        }

        # 1) OK
        passos_ok = [{
            "codigo": "VALIDAR_POTENCIA",
            "status": "CONCLUIDO",
            "depois": {"run_state": "online", "sinal_rx": "-18.50", "tx_olt": "2.00", "nivel_sinal": "Normal", "ip": "100.64.0.5", "ip_bloqueio": False, "online": "S"},
        }]
        d_ok = executor.montar_diagnostico_final(sol_base, plano_base, passos_ok, ok=True)
        self.assertEqual(d_ok["veredito"], "OK")
        self.assertIn("APROVADO", d_ok["titulo_veredito"])
        self.assertEqual(d_ok["ip_recebido"], "100.64.0.5")
        self.assertIn("OS-NAO-FECHA", d_ok["texto_copiar_tecnico"])

        # 2) ATENCAO (IP de bloqueio/aviso + sinal Alerta)
        passos_warn = [{
            "codigo": "VALIDAR_POTENCIA",
            "status": "CONCLUIDO",
            "depois": {"run_state": "online", "sinal_rx": "-26.10", "tx_olt": "1.70", "nivel_sinal": "Alerta", "ip": "192.0.2.214", "ip_bloqueio": True, "online": "S"},
        }]
        d_warn = executor.montar_diagnostico_final(sol_base, plano_base, passos_warn, ok=True)
        self.assertEqual(d_warn["veredito"], "ATENCAO")
        self.assertIn("IP de bloqueio/aviso", d_warn["titulo_veredito"])
        self.assertTrue(d_warn["ip_bloqueio"])
        self.assertIn("IP de bloqueio/aviso", d_warn["texto_copiar_tecnico"])

        # 3) ERRO (execução falhou)
        d_err = executor.montar_diagnostico_final(sol_base, plano_base, [], ok=False, erro="OLT não respondeu")
        self.assertEqual(d_err["veredito"], "ERRO")
        self.assertIn("REQUER VERIFICAÇÃO", d_err["titulo_veredito"])
        self.assertEqual(d_err["erro"], "OLT não respondeu")

        # 4) ERRO (ONT offline)
        passos_off = [{
            "codigo": "VALIDAR_POTENCIA",
            "status": "CONCLUIDO",
            "depois": {"run_state": "offline", "sinal_rx": "-35.00", "nivel_sinal": "Crítico"},
        }]
        d_off = executor.montar_diagnostico_final(sol_base, plano_base, passos_off, ok=True)
        self.assertEqual(d_off["veredito"], "ERRO")


if __name__ == "__main__":
    unittest.main()
