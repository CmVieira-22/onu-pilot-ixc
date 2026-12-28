"""Testes unitários e de integração para Planner, Executor, Resolver, Provisioning e Guardrails IXC."""
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional
import unittest

from config import settings
from database import connection, panel
from services import executor, planner, provisioning, resolver
from services.ixc_api import IXCClient


class FakeIXCClient:
    """Simulador em memória da API IXC para testes determinísticos de ponta a ponta."""

    def __init__(self):
        self.clientes: List[Dict[str, Any]] = []
        self.contratos: Dict[str, Dict[str, Any]] = {}
        self.logins: Dict[str, Dict[str, Any]] = {}
        self.fibras: Dict[str, Dict[str, Any]] = {}
        self.onus_nao_autorizadas: List[Dict[str, Any]] = []
        self.transmissores: List[Dict[str, Any]] = []
        self.caixas_ftth: List[Dict[str, Any]] = []
        self.writes: List[Dict[str, Any]] = []

        # Injeção de falhas transitórias controladas
        self.fail_duplicate_desc_once: bool = False
        self.olt_busy_failures_remaining: int = 0
        self.power_indefinido_remaining: int = 0
        self.fail_on_step: Optional[str] = None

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
        return list(self.caixas_ftth)

    async def buscar_clientes_por_nome(self, nome: str) -> List[Dict[str, Any]]:
        n_low = nome.lower()
        return [c for c in self.clientes if n_low in str(c.get("razao", "")).lower()]

    async def contratos_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return [c for c in self.contratos.values() if str(c.get("id_cliente")) == str(id_cliente)]

    async def buscar_contrato(self, id_contrato: str) -> Optional[Dict[str, Any]]:
        return self.contratos.get(str(id_contrato))

    async def logins_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return [l for l in self.logins.values() if str(l.get("id_cliente")) == str(id_cliente)]

    async def logins_da_caixa_porta(self, id_caixa_ftth: str, porta: str) -> List[Dict[str, Any]]:
        out = []
        for l in self.logins.values():
            if str(l.get("id_caixa_ftth")) == str(id_caixa_ftth) and IXCClient._porta_equivale(
                l.get("ftth_porta"), porta
            ):
                out.append(l)
        return out

    async def fibras_da_caixa_porta(self, id_caixa_ftth: str, porta: str) -> List[Dict[str, Any]]:
        out = []
        for f in self.fibras.values():
            if str(f.get("id_caixa_ftth")) == str(id_caixa_ftth) and (
                IXCClient._porta_equivale(f.get("porta_ftth"), porta)
                or IXCClient._porta_equivale(f.get("ftth_porta"), porta)
            ):
                out.append(f)
        return out

    async def ativar_contrato(self, id_contrato: str) -> Dict[str, Any]:
        self.writes.append({"op": "ativar_contrato", "id_contrato": str(id_contrato)})
        ctr = self.contratos.get(str(id_contrato), {"id": str(id_contrato), "status": "P"})
        antes = dict(ctr)
        ctr["status"] = "A"
        self.contratos[str(id_contrato)] = ctr
        return {"type": "success", "antes": antes, "depois": dict(ctr)}

    async def atualizar_fibra(self, id_fibra: str, campos: Dict[str, Any]) -> Dict[str, Any]:
        self.writes.append({"op": "atualizar_fibra", "id_fibra": str(id_fibra), "campos": dict(campos)})
        if self.fail_duplicate_desc_once:
            self.fail_duplicate_desc_once = False
            return {"type": "error", "message": "Já existe outro elemento com a mesma descrição!"}
        atual = dict(self.fibras.get(str(id_fibra), {"id": str(id_fibra)}))
        novo = {**atual, **{k: str(v) for k, v in campos.items()}}
        if "porta_ftth" in campos or "ftth_porta" in campos:
            val_p = str(campos.get("porta_ftth") or campos.get("ftth_porta"))
            novo["porta_ftth"] = val_p
            if "ftth_porta" in atual:
                novo["ftth_porta"] = val_p
        self.fibras[str(id_fibra)] = novo
        return {"type": "success", "antes": atual, "depois": dict(novo)}

    async def atualizar_login(self, id_login: str, campos: Dict[str, Any]) -> Dict[str, Any]:
        self.writes.append({"op": "atualizar_login", "id_login": str(id_login), "campos": dict(campos)})
        if self.fail_on_step == "ATUALIZAR_LOGIN":
            return {"type": "error", "message": "Erro simulado ao atualizar login"}
        atual = dict(self.logins.get(str(id_login), {"id": str(id_login)}))
        novo = {**atual, **{k: str(v) for k, v in campos.items()}}
        self.logins[str(id_login)] = novo
        return {"type": "success", "antes": atual, "depois": dict(novo)}

    async def limpar_caixa_porta_login(self, id_login: str) -> Dict[str, Any]:
        self.writes.append({"op": "limpar_caixa_porta_login", "id_login": str(id_login)})
        return await self.atualizar_login(id_login, {"id_caixa_ftth": "0", "ftth_porta": "0"})

    async def executar_autorizar_onu(self, id_onu_nao_autorizada: str) -> Dict[str, Any]:
        self.writes.append({"op": "executar_autorizar_onu", "id_onu": str(id_onu_nao_autorizada)})
        if self.olt_busy_failures_remaining > 0:
            self.olt_busy_failures_remaining -= 1
            return {"type": "error", "message": "System is busy, please try later"}
        return {"type": "success", "id_fibra": str(id_onu_nao_autorizada)}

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
            return {"type": "error", "message": "Falha temporária de comunicação com a OLT"}
        if self.olt_busy_failures_remaining > 0:
            self.olt_busy_failures_remaining -= 1
            return {"type": "error", "message": "Não há número de ONU disponível / System is busy"}
        return {
            "type": "success",
            "antes": {"id_fibra": str(id_fibra), "gravado_olt": False},
            "depois": {"id_fibra": str(id_fibra), "gravado_olt": True},
        }

    async def consultar_potencia_onu(self, id_fibra: str) -> Dict[str, Any]:
        if self.power_indefinido_remaining > 0:
            self.power_indefinido_remaining -= 1
            return {"type": "success", "rotulo": "Indefinido", "message": "Sinal Indefinido"}
        return {"type": "success", "rotulo": "Adequado", "sinal_rx": "-18.90 dBm", "message": "Adequado (-18.90 dBm)"}


def _seed_instalacao_cenario(
    fake: FakeIXCClient,
    *,
    autenticacao: str = "IPoE",
    status_contrato: str = "P",
    ocupante_ativo: Optional[bool] = False,
    tx_nome: str = "Huawei - OLT 01 - POP 03",
) -> None:
    fake.transmissores = [{"id": "10", "descricao": tx_nome}]
    fake.caixas_ftth = [
        {"id": "55", "descricao": "CTO-44-2/13-54"},
        {"id": "56", "descricao": "CTO-44-1/01-54"},
    ]
    fake.clientes = [{"id": "100", "razao": "JOAO DA SILVA TESTE"}]
    fake.contratos["200"] = {"id": "200", "id_cliente": "100", "status": status_contrato, "status_internet": "A"}
    fake.logins["300"] = {
        "id": "300",
        "id_cliente": "100",
        "id_contrato": "200",
        "login": "200_ANTIGO",
        "autenticacao": autenticacao,
        "vlan": "999",
        "id_caixa_ftth": "0",
        "ftth_porta": "0",
        "latitude": "-23.000000",
        "longitude": "-46.000000",
    }
    fake.fibras["400"] = {
        "id": "400",
        "id_cliente": "100",
        "id_contrato": "200",
        "id_login": "300",
        "id_transmissor": "10",
        "mac": "485754430000ACE0",
        "ponid": "0/2/13",
        "ponto_transmissao": "7",
        "id_caixa_ftth": "0",
        "porta_ftth": "0",
        "ftth_porta": "0",
    }

    if ocupante_ativo is not None:
        fake.contratos["299"] = {
            "id": "299",
            "id_cliente": "999",
            "status": "A" if ocupante_ativo else "P",
        }
        fake.logins["399"] = {
            "id": "399",
            "id_cliente": "999",
            "id_contrato": "299",
            "login": "OCUPANTE_399",
            "autenticacao": "IPoE",
            "id_caixa_ftth": "55",
            "ftth_porta": "4",
        }


class TestPlannerExecutor(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = settings.DATABASE_PATH
        settings.DATABASE_PATH = str(Path(self._tmpdir.name) / "test_planner_exec.db")
        await connection.init_db()

    async def asyncTearDown(self):
        settings.DATABASE_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    async def test_instalacao_happy_path_ipoe_pre_contrato_ocupante_e_retry_descricao(self):
        """
        Testa caminho feliz de Instalação IPoE:
        - POP3 / OLT 1 -> VLAN 1001, Perfil 52, remove VLAN do login
        - Liberação de porta ocupada por pré-contrato (com confirmação)
        - Ativação de pré-contrato ('P' -> 'A')
        - Retry automático (RETRY-DESCRICAO) quando IXC retorna 'Já existe outro elemento com a mesma descrição!'
        - Atualização de coordenadas (GEO-ATUALIZA)
        """
        fake = FakeIXCClient()
        _seed_instalacao_cenario(fake, autenticacao="IPoE", status_contrato="P", ocupante_ativo=False)
        fake.fail_duplicate_desc_once = True

        sol_dados = {
            "tipo": "instalacao",
            "nome": "JOAO DA SILVA TESTE",
            "cto": "44",
            "porta": "04",
            "mac4": "ACE0",
            "taxa": "Isento",
            "extras": {"latitude": "-23.550520", "longitude": "-46.633308"},
        }
        sid = await panel.criar_solicitacao("-1001", 101, 777, "Tecnico1", sol_dados)
        sol = await panel.get_solicitacao(sid)

        res = await resolver.resolver(sol, client=fake)
        await panel.set_resolucao(sid, res)
        plano = res["plano"]

        self.assertEqual(plano["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")
        self.assertEqual(plano["vlan"], "1301")
        self.assertEqual(plano["perfil"], "20")
        self.assertTrue(plano["retirar_vlan_login"])
        self.assertEqual(plano["cola_manual"]["login_sugerido"], "2/13/485754430000ACE0")

        codigos = [p["codigo"] for p in plano["passos"]]
        for esperado in (
            "LIBERAR_PORTA_OCUPANTE",
            "ATIVAR_CONTRATO",
            "PREENCHER_CLIENTE_FIBRA",
            "FORMATAR_LOGIN_SLOT_PON_MAC",
            "ATUALIZAR_LOCALIZACAO",
            "AUTORIZAR_ONU_OLT",
            "VALIDAR_POTENCIA",
        ):
            self.assertIn(esperado, codigos)

        # Sem confirmação dos passos destrutivos deve recusar sem executar escritas
        sem_conf = await provisioning.aprovar(None, sid, "admin", escolha={}, client=fake)
        self.assertFalse(sem_conf["ok"])
        self.assertEqual(sem_conf["status"], "CONFIRMACAO_PENDENTE")
        self.assertEqual(len(fake.writes), 0)

        # Com confirmação dos passos destrutivos executa tudo até o fim
        aprov = await provisioning.aprovar(
            None,
            sid,
            "admin",
            escolha={"confirmacoes": ["LIBERAR_PORTA_OCUPANTE", "ATIVAR_CONTRATO"]},
            client=fake,
        )
        self.assertTrue(aprov["ok"])
        self.assertEqual(aprov["status"], "SUCESSO")

        # Verifica estado final no FakeIXCClient
        self.assertEqual(fake.logins["399"]["id_caixa_ftth"], "0")
        self.assertEqual(fake.logins["399"]["ftth_porta"], "0")
        self.assertEqual(fake.contratos["200"]["status"], "A")
        self.assertEqual(fake.fibras["400"]["id_caixa_ftth"], "55")
        self.assertEqual(fake.fibras["400"]["porta_ftth"], "4")
        self.assertEqual(fake.fibras["400"]["ftth_porta"], "4")
        self.assertEqual(fake.fibras["400"]["id_perfil"], "20")
        self.assertEqual(fake.fibras["400"]["vlan"], "1301")
        self.assertEqual(fake.logins["300"]["login"], "2/13/485754430000ACE0")
        self.assertEqual(fake.logins["300"]["vlan"], "")
        self.assertEqual(fake.logins["300"]["latitude"], "-23.550520")
        self.assertEqual(fake.logins["300"]["longitude"], "-46.633308")

    async def test_porta_ocupada_por_contrato_ativo_bloqueia_plano(self):
        """Porta ocupada por contrato ATIVO de outro cliente deve classificar como BLOQUEADO e impedir execução."""
        fake = FakeIXCClient()
        _seed_instalacao_cenario(fake, autenticacao="IPoE", status_contrato="A", ocupante_ativo=True)

        sol_dados = {
            "tipo": "instalacao",
            "nome": "JOAO DA SILVA TESTE",
            "cto": "44",
            "porta": "04",
            "mac4": "ACE0",
            "taxa": None,
            "extras": {},
        }
        sid = await panel.criar_solicitacao("-1001", 102, 777, "Tecnico1", sol_dados)
        sol = await panel.get_solicitacao(sid)

        res = await resolver.resolver(sol, client=fake)
        await panel.set_resolucao(sid, res)
        plano = res["plano"]

        self.assertEqual(plano["classificacao"], "BLOQUEADO")
        self.assertTrue(any("ATIVO" in m.upper() for m in plano["motivos_bloqueio"]))

        tentativa = await provisioning.aprovar(
            None, sid, "admin", escolha={"confirmar_destrutivos": True}, client=fake
        )
        self.assertFalse(tentativa["ok"])
        self.assertEqual(tentativa["status"], "BLOQUEADO")
        self.assertEqual(len(fake.writes), 0)

    async def test_login_pppoe_ou_hotspot_classifica_manual_sem_escritas_e_popula_cola(self):
        """
        PPPOE-ASSISTIDO: Logins PPPoE, Hotspot ou qualquer autenticação != IPoE devem:
        - Ser classificados como MANUAL
        - Jamais realizar escritas automáticas no IXC
        - Preencher cola_manual completa com VLAN, Perfil, Login sugerido, CTO, Porta e Coordenadas
        - Permitir conclusão via marcar_manual com zero escritas no IXC
        """
        for idx, (auth_tipo, vlan_esperada) in enumerate([("PPPoE", "1100"), ("Hotspot", "1100")]):
            fake = FakeIXCClient()
            _seed_instalacao_cenario(
                fake,
                autenticacao=auth_tipo,
                status_contrato="A",
                ocupante_ativo=None,
                tx_nome="Huawei - OLT 01 - POP 01",
            )

            sol_dados = {
                "tipo": "instalacao",
                "nome": "JOAO DA SILVA TESTE",
                "cto": "44",
                "porta": "04",
                "mac4": "ACE0",
                "taxa": None,
                "extras": {"latitude": "-23.950000", "longitude": "-46.450000"},
            }
            sid = await panel.criar_solicitacao("-1001", 103 + idx, 777, "Tecnico1", sol_dados)
            sol = await panel.get_solicitacao(sid)

            res = await resolver.resolver(sol, client=fake)
            await panel.set_resolucao(sid, res)
            plano = res["plano"]

            self.assertEqual(plano["classificacao"], "MANUAL")
            cola = plano["cola_manual"]
            self.assertEqual(cola["cliente"], "JOAO DA SILVA TESTE")
            self.assertEqual(cola["contrato"], "200")
            self.assertEqual(cola["vlan"], vlan_esperada)
            self.assertEqual(cola["perfil"], "10")  # POP1 -> Perfil 10
            if auth_tipo == "PPPoE":
                self.assertEqual(cola["login_sugerido"], "200_ANTIGO")
            else:
                self.assertEqual(cola["login_sugerido"], "2/13/485754430000ACE0")
            self.assertEqual(cola["cto"], "CTO-44-2/13-54")
            self.assertEqual(cola["porta"], "4")
            self.assertEqual(cola["mac_serial"], "485754430000ACE0")
            self.assertEqual(cola["latitude"], "-23.950000")
            self.assertEqual(cola["longitude"], "-46.450000")

            # Tentar aprovar no automático deve ser recusado com zero escritas
            recusa = await provisioning.aprovar(
                None, sid, "admin", escolha={"confirmar_destrutivos": True}, client=fake
            )
            self.assertFalse(recusa["ok"])
            self.assertEqual(recusa["status"], "MANUAL")
            self.assertEqual(len(fake.writes), 0)

            # Marcar como concluído manualmente deve finalizar com sucesso e zero escritas no IXC
            manual_ok = await provisioning.marcar_manual(None, sid, "admin", "Feito manualmente no IXC")
            self.assertTrue(manual_ok["ok"])
            self.assertEqual(manual_ok["modo"], "MANUAL")
            self.assertEqual(len(fake.writes), 0)
            sol_fim = await panel.get_solicitacao(sid)
            self.assertEqual(sol_fim["status"], "SUCESSO")

    async def test_troca_equipamento_ponto7_login_offline_prefixo_retries_e_workaround_rollback(self):
        """
        Testa Troca de Equipamento:
        - Seleção de login OFFLINE quando cliente possui 2 logins
        - Preferência pelo ponto de transmissão 7 quando há duas ONUs com mesmo MAC4
        - Preservação do prefixo do login ('2464/OLDMAC' -> '2464/54504C47C30EBEEF') sem duplicar
        - Retry quando OLT está ocupada ('System is busy') e potência 'Indefinido'
        - Restauração garantida da caixa original em caso de falha durante WORKAROUND_CAIXA_TEMPORARIA
        """
        fake = FakeIXCClient()
        fake.transmissores = [{"id": "20", "descricao": "OLT 02 - POP 02"}]
        fake.caixas_ftth = [{"id": "77", "descricao": "CTO-12-3/05"}]
        fake.clientes = [{"id": "500", "razao": "MARIA TROCA EQUIPAMENTO"}]
        fake.contratos["600"] = {"id": "600", "id_cliente": "500", "status": "A"}

        # Dois logins: um online e o alvo offline
        fake.logins["701"] = {
            "id": "701",
            "id_cliente": "500",
            "id_contrato": "600",
            "login": "9999/LOGIN_ONLINE",
            "online": "S",
            "autenticacao": "IPoE",
            "id_caixa_ftth": "88",
            "ftth_porta": "1",
        }
        fake.logins["702"] = {
            "id": "702",
            "id_cliente": "500",
            "id_contrato": "600",
            "login": "2464/54504C4700001111",
            "online": "N",
            "autenticacao": "IPoE",
            "id_caixa_ftth": "77",
            "ftth_porta": "8",
        }

        # ONU antiga do cliente + 2 ONUs novas (ponto 3 vs ponto 7)
        fake.fibras["800"] = {
            "id": "800",
            "id_cliente": "500",
            "id_contrato": "600",
            "id_login": "702",
            "id_transmissor": "20",
            "mac": "54504C4700001111",
            "ponid": "0/3/5",
            "id_caixa_ftth": "77",
            "porta_ftth": "8",
            "nome": "MARIA_CASA",
        }
        fake.fibras["801"] = {
            "id": "801",
            "id_cliente": "0",
            "id_transmissor": "20",
            "mac": "54504C47C30EBEEF",
            "ponid": "0/3/5",
            "ponto_transmissao": "3",
        }
        fake.fibras["802"] = {
            "id": "802",
            "id_cliente": "999",  # Vínculo anterior que deve ser limpo!
            "id_contrato": "999",
            "id_transmissor": "20",
            "mac": "54504C47C30EBEEF",
            "ponid": "0/3/5",
            "ponto_transmissao": "7",
        }
        fake.onus_nao_autorizadas = [
            dict(fake.fibras["801"]),
            dict(fake.fibras["802"]),
        ]

        sol_dados = {
            "tipo": "troca_equipamento",
            "nome": "MARIA TROCA EQUIPAMENTO",
            "cto": "12",
            "porta": "08",
            "mac4": "BEEF",
            "taxa": None,
            "extras": {"mac4_antigo": "1111", "mac4_novo": "BEEF"},
        }
        sid = await panel.criar_solicitacao("-1001", 201, 777, "Tecnico2", sol_dados)
        sol = await panel.get_solicitacao(sid)

        res = await resolver.resolver(sol, client=fake)
        # Habilita porta_travada para testar o WORKAROUND_CAIXA_TEMPORARIA
        res["plano"] = planner.gerar_plano(
            sol,
            {
                "candidatos": res["candidatos"],
                "onus_candidatas": res["onus_final"],
                "ctos_candidatas": fake.caixas_ftth,
                "transmissor": fake.transmissores[0],
                "pon_id": "0/3/5",
                "porta_travada": True,
            },
        )
        await panel.set_resolucao(sid, res)
        plano = res["plano"]

        # Deve ter selecionado a ONU 802 (ponto 7) e o login 702 (offline)
        self.assertEqual(len(res["onus_final"]), 1)
        self.assertEqual(res["onus_final"][0]["id"], "802")
        self.assertEqual(plano["cola_manual"]["login_atual"], "2464/54504C4700001111")
        self.assertEqual(plano["cola_manual"]["login_sugerido"], "2464/54504C47C30EBEEF")
        self.assertEqual(plano["vlan"], "1203")  # POP2 / OLT 2 IPoE -> 1203
        self.assertEqual(plano["perfil"], "20")  # POP2 -> Perfil 52

        # 1) Simula falha no meio do WORKAROUND_CAIXA_TEMPORARIA e verifica rollback garantido da caixa original ("77")
        res_falha_wk = await executor.executar_plano(
            sid,
            sol,
            plano,
            escolha={
                "confirmar_destrutivos": True,
                "id_caixa_temporaria": "999",
                "porta_temporaria": "1",
                "simular_falha_workaround": True,
            },
            operador="admin",
            client=fake,
        )
        self.assertFalse(res_falha_wk["ok"])
        self.assertEqual(res_falha_wk["status"], "FALHA_PARCIAL")
        self.assertEqual(res_falha_wk["passo_falhou"], "WORKAROUND_CAIXA_TEMPORARIA")
        # Mesmo com a falha no meio do workaround, o bloco try/finally restaurou id_caixa_ftth="77" e ftth_porta="8"!
        self.assertEqual(fake.logins["702"]["id_caixa_ftth"], "77")
        self.assertEqual(fake.logins["702"]["ftth_porta"], "8")

        # 2) Agora retoma a execução com retries de OLT busy e potência Indefinido
        fake.olt_busy_failures_remaining = 2
        fake.power_indefinido_remaining = 2
        retomada = await provisioning.retomar(
            None,
            sid,
            "admin",
            escolha={"id_caixa_temporaria": "999", "porta_temporaria": "1"},
            client=fake,
        )
        self.assertTrue(retomada["ok"])
        self.assertEqual(retomada["status"], "SUCESSO")
        self.assertEqual(fake.logins["702"]["login"], "2464/54504C47C30EBEEF")
        self.assertEqual(fake.fibras["802"]["id_cliente"], "500")
        self.assertEqual(fake.fibras["802"]["id_perfil"], "20")
        self.assertEqual(fake.fibras["802"]["vlan"], "1203")
        self.assertEqual(fake.fibras["802"]["nome"], "MARIA_CASA")

    async def test_falha_parcial_e_retomada_idempotente_pula_passos_concluidos(self):
        """
        Verifica que uma falha no passo AUTORIZAR_ONU_OLT coloca a solicitação em FALHA_PARCIAL,
        e ao chamar `provisioning.retomar`, os passos anteriores já CONCLUIDOS não são reexecutados.
        """
        fake = FakeIXCClient()
        _seed_instalacao_cenario(fake, autenticacao="IPoE", status_contrato="A", ocupante_ativo=None)
        fake.fail_on_step = "GRAVAR_OLT"

        sol_dados = {
            "tipo": "instalacao",
            "nome": "JOAO DA SILVA TESTE",
            "cto": "44",
            "porta": "04",
            "mac4": "ACE0",
            "taxa": None,
            "extras": {},
        }
        sid = await panel.criar_solicitacao("-1001", 301, 777, "Tecnico1", sol_dados)
        sol = await panel.get_solicitacao(sid)
        res = await resolver.resolver(sol, client=fake)
        await panel.set_resolucao(sid, res)

        r1 = await provisioning.aprovar(None, sid, "admin", escolha={"confirmar_destrutivos": True}, client=fake)
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["status"], "FALHA_PARCIAL")
        self.assertEqual(r1["passo_falhou"], "AUTORIZAR_ONU_OLT")
        self.assertIn("PREENCHER_CLIENTE_FIBRA", r1["passos_concluidos"])
        self.assertIn("FORMATAR_LOGIN_SLOT_PON_MAC", r1["passos_concluidos"])

        sol_parcial = await panel.get_solicitacao(sid)
        self.assertEqual(sol_parcial["status"], "FALHA_PARCIAL")

        # Limpa log de escritas do FakeIXCClient e corrige a falha na OLT para validar que a retomada pula passos concluídos
        fake.writes.clear()
        fake.fail_on_step = None

        r2 = await provisioning.retomar(None, sid, "admin", escolha={}, client=fake)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["status"], "SUCESSO")

        ops_retomada = [w["op"] for w in fake.writes]
        self.assertNotIn("atualizar_fibra", ops_retomada)
        self.assertNotIn("atualizar_login", ops_retomada)
        self.assertIn("gravar_dispositivo_olt", ops_retomada)

        sol_final = await panel.get_solicitacao(sid)
        self.assertEqual(sol_final["status"], "SUCESSO")

    async def test_guardrail_rn_a13_bloqueia_fechamento_de_os(self):
        """OS-NAO-FECHA: Qualquer chamada a su_oss_chamado_fechar deve disparar PermissionError imediatamente."""
        client = IXCClient(base_url="https://ixc.teste.local/webservice/v1", token="1:token")

        with self.assertRaises(PermissionError) as ctx_post:
            await client._post("su_oss_chamado_fechar", {"id_chamado": "123"})
        self.assertIn("OS-NAO-FECHA", str(ctx_post.exception))

        with self.assertRaises(PermissionError) as ctx_put:
            await client._put("/su_oss_chamado_fechar/123", {"id_chamado": "123"})
        self.assertIn("OS-NAO-FECHA", str(ctx_put.exception))


if __name__ == "__main__":
    unittest.main()
