"""Testes automatizados da Blindagem Operacional:
- Caso real '1001' (ID do cadastro no topo, Observação; com troca de ONT, Forma de pagamento: Débito)
- Políticas declarativas sem código (onu_antiga_ausente nos 3 modos, Revisão Assistida, intenção composta)
- Resolução prioritária por ID do cliente ('1001') vs homônimos e fallback por O.S./nome
- Resolução segura de ONU antiga (1 fibra inferida IXC vs 2+ fibras REQUER_ESCOLHA vs override operador)
- Detecção de inversão de MAC ('ANTIGA_JA_CADASTRADA')
- Fluxo de Revisão Assistida na Fila sem travar o técnico + contingência 'corrigir_solicitacao'
- Endpoints REST (/api/sistema/politicas e /api/solicitacoes/{id}/corrigir) com CSRF/Basic e auditoria SHA-256
"""
from __future__ import annotations

import base64
from datetime import date
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from config import settings
from database import connection, panel
from handlers import onu_handler
from services import learning as learning_svc
from services import planner, provisioning, resolver, rules
from services.ixc_api import IXCClient
from services.templates import parse_servico
from web.server import create_app


MSG_REAL_1001 = """1001
Maria Aparecida Oliveira

Mudança de endereço 

Observação; será necessário trocar o equipamento devido o antigo aparelho está piscando Los 

CTO: 7
PORTA: 14
Mac: D9.08
Forma de pagamento: Débito"""


def _auth_headers(user: str = "admin", password: str = "segredo123") -> dict:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _make_tg_msg(*, chat_id: int, chat_type: str, user_id: int, text: str, message_id: int = 900):
    return SimpleNamespace(
        chat=SimpleNamespace(id=chat_id, type=chat_type),
        from_user=SimpleNamespace(
            id=user_id,
            full_name="Tecnico Campo",
            username="tec_campo",
            mention_html=lambda: "<b>Tecnico Campo</b>",
        ),
        message_id=message_id,
        text=text,
        caption=None,
        photo=None,
        location=None,
        reply=AsyncMock(),
    )


class FakeIXCBlindagem:
    """Fake IXC Client cobrindo busca por ID, O.S. por ID, homônimos, múltiplas fibras e gravações."""

    def __init__(self):
        self.clientes: List[Dict[str, Any]] = []
        self.contratos: Dict[str, Dict[str, Any]] = {}
        self.logins: Dict[str, Dict[str, Any]] = {}
        self.fibras: Dict[str, Dict[str, Any]] = {}
        self.onus_nao_autorizadas: List[Dict[str, Any]] = []
        self.transmissores: List[Dict[str, Any]] = []
        self.caixas_ftth: List[Dict[str, Any]] = []
        self.os_por_cliente: Dict[str, List[Dict[str, Any]]] = {}
        self.os_por_id: Dict[str, Dict[str, Any]] = {}
        self.chamadas_id_cliente: List[str] = []
        self.chamadas_nome_cliente: List[str] = []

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

    async def buscar_cliente_por_id(self, id_cliente: str) -> Optional[Dict[str, Any]]:
        self.chamadas_id_cliente.append(str(id_cliente))
        for c in self.clientes:
            if str(c.get("id")) == str(id_cliente):
                return dict(c)
        return None

    async def buscar_os_por_id(self, id_os: str) -> Optional[Dict[str, Any]]:
        item = self.os_por_id.get(str(id_os))
        return dict(item) if item else None

    async def buscar_clientes_por_nome(self, nome: str) -> List[Dict[str, Any]]:
        self.chamadas_nome_cliente.append(str(nome))
        n_low = str(nome or "").lower()
        if not n_low:
            return []
        return [dict(c) for c in self.clientes if n_low in str(c.get("razao", "")).lower()]

    async def contratos_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return [dict(c) for c in self.contratos.values() if str(c.get("id_cliente")) == str(id_cliente)]

    async def buscar_contrato(self, id_contrato: str) -> Optional[Dict[str, Any]]:
        c = self.contratos.get(str(id_contrato))
        return dict(c) if c else None

    async def logins_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return [dict(l) for l in self.logins.values() if str(l.get("id_cliente")) == str(id_cliente)]

    async def os_abertas_do_cliente(self, id_cliente: str) -> List[Dict[str, Any]]:
        return [dict(o) for o in self.os_por_cliente.get(str(id_cliente), [])]

    async def logins_da_caixa_porta(self, id_caixa_ftth: str, porta: str) -> List[Dict[str, Any]]:
        return [
            dict(l) for l in self.logins.values()
            if str(l.get("id_caixa_ftth")) == str(id_caixa_ftth)
            and IXCClient._porta_equivale(l.get("ftth_porta"), porta)
        ]


def _seed_cenario_1001(fake: FakeIXCBlindagem, *, segunda_fibra: bool = False):
    hoje = date.today().isoformat()
    fake.transmissores = [{"id": "4", "descricao": "Huawei - OLT 01 - POP 01"}]
    fake.caixas_ftth = [
        {"id": "70", "descricao": "P01-07-2/13-07", "capacidade": "16"},
        {"id": "55", "descricao": "P01-55-2/13-55", "capacidade": "16"},
    ]
    # Duas homônimas! Cliente 100 e Cliente 1001
    fake.clientes = [
        {"id": "100", "razao": "MARIA APARECIDA OLIVEIRA"},
        {"id": "1001", "razao": "MARIA APARECIDA OLIVEIRA"},
    ]
    fake.contratos["200"] = {"id": "200", "id_cliente": "100", "status": "A"}
    fake.contratos["10010"] = {"id": "10010", "id_cliente": "1001", "status": "A"}

    fake.logins["300"] = {
        "id": "300",
        "id_cliente": "100",
        "id_contrato": "200",
        "login": "2/13/54504C470000AAAA",
        "autenticacao": "D",
        "online": "S",
        "id_caixa_ftth": "55",
        "ftth_porta": "2",
    }
    fake.logins["10011"] = {
        "id": "10011",
        "id_cliente": "1001",
        "id_contrato": "10010",
        "login": "2/13/54504C4700001111",
        "autenticacao": "D",
        "online": "N",
        "id_caixa_ftth": "55",
        "ftth_porta": "4",
    }
    fake.fibras["801"] = {
        "id": "801",
        "id_cliente": "1001",
        "id_contrato": "10010",
        "id_login": "10011",
        "id_transmissor": "4",
        "mac": "54504C4700001111",
        "ponid": "0/2/13",
        "slotno": "2",
        "ponno": "13",
        "onu_tipo": "HG8145V5",
        "id_caixa_ftth": "55",
        "porta_ftth": "4",
        "nome": "MARIA.APARECIDA.OLIVEIRA",
    }
    if segunda_fibra:
        fake.fibras["802"] = {
            "id": "802",
            "id_cliente": "1001",
            "id_contrato": "10010",
            "id_login": "10011",
            "id_transmissor": "4",
            "mac": "54504C4700002222",
            "ponid": "0/2/13",
            "slotno": "2",
            "ponno": "13",
            "onu_tipo": "HG8145V5",
            "id_caixa_ftth": "55",
            "porta_ftth": "5",
            "nome": "MARIA.APARECIDA.OLIVEIRA.2",
        }

    fake.onus_nao_autorizadas = [
        {
            "id": "TOK_NOVA_D908",
            "mac": "54504C47C30ED908",
            "id_transmissor": "4",
            "ponid": "0/2/13",
            "slot": "2",
            "porta_pon": "13",
            "modelo": "HG8145V5",
            "ponto_transmissao": "7",
        }
    ]
    fake.os_por_cliente["1001"] = [
        {
            "id": "9901",
            "id_cliente": "1001",
            "status": "EX",
            "status_label": "Execução",
            "id_tecnico": "42",
            "data_agenda": f"{hoje} 09:30:00",
        }
    ]
    fake.os_por_cliente["100"] = [
        {
            "id": "9900",
            "id_cliente": "100",
            "status": "AG",
            "status_label": "Agendada",
            "id_tecnico": "42",
            "data_agenda": f"{hoje} 14:00:00",
        }
    ]


class TestBlindagemOperacional(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp_dir = Path(self._tmp.name)

        self._orig_db = settings.DATABASE_PATH
        self._orig_kb_db = getattr(settings, "KB_DATABASE_PATH", None)
        self._orig_dry = settings.IXC_DRY_RUN
        self._orig_user = settings.DASHBOARD_USER
        self._orig_pass = settings.DASHBOARD_PASSWORD
        self._orig_grp = settings.TELEGRAM_GROUP_ID
        self._orig_rules_path = rules.RULES_PATH
        self._orig_learned_path = learning_svc.LEARNED_RULES_PATH

        settings.DATABASE_PATH = str(tmp_dir / "bot_test.db")
        if hasattr(settings, "KB_DATABASE_PATH"):
            settings.KB_DATABASE_PATH = str(tmp_dir / "kb_test.db")
        settings.IXC_DRY_RUN = True
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "segredo123"
        settings.TELEGRAM_GROUP_ID = "-100777000"

        tmp_rules = tmp_dir / "rules_config.json"
        shutil.copy2(self._orig_rules_path, tmp_rules)
        rules.RULES_PATH = tmp_rules
        rules._cache["mtime"] = None
        rules._cache["data"] = None

        learning_svc.LEARNED_RULES_PATH = tmp_dir / "learned_rules.json"
        learning_svc._learned_cache["mtime"] = None
        learning_svc._learned_cache["data"] = None

        await connection.init_db()

    async def asyncTearDown(self):
        settings.DATABASE_PATH = self._orig_db
        if self._orig_kb_db is not None:
            settings.KB_DATABASE_PATH = self._orig_kb_db
        settings.IXC_DRY_RUN = self._orig_dry
        settings.DASHBOARD_USER = self._orig_user
        settings.DASHBOARD_PASSWORD = self._orig_pass
        settings.TELEGRAM_GROUP_ID = self._orig_grp

        rules.RULES_PATH = self._orig_rules_path
        rules._cache["mtime"] = None
        rules._cache["data"] = None

        learning_svc.LEARNED_RULES_PATH = self._orig_learned_path
        learning_svc._learned_cache["mtime"] = None
        learning_svc._learned_cache["data"] = None

        self._tmp.cleanup()

    def test_1_parser_mensagem_real_1001_id_topo_observacao_ponto_virgula_intencao_composta(self):
        """Valida parsing exato da mensagem real '1001' com Observação; e troca de ONT implícita."""
        res = parse_servico(MSG_REAL_1001)
        self.assertIsNotNone(res)
        self.assertEqual(res.tipo, "mudanca_endereco")
        self.assertEqual(res.nome, "Maria Aparecida Oliveira")
        self.assertEqual(res.extras.get("id_cliente_msg"), "1001")
        self.assertIn("piscando Los", res.extras.get("observacao", ""))
        self.assertEqual(res.extras.get("troca_ont_solicitada"), "1")
        self.assertTrue(bool(res.extras.get("motivo_troca_ont")))
        self.assertEqual(res.cto, "7")
        self.assertEqual(res.porta, "14")
        self.assertEqual(res.mac4, "D908")
        self.assertIn((res.taxa or "").lower(), ("debito", "débito"))
        self.assertEqual(res.faltando, [])

        # Separadores flexíveis (; e =) também funcionam em CTO/Porta/Mac
        msg_sep = "1001\nJoao Teste\nInstalação\nCTO; 12\nPorta = 05\nMac = A1.B2\nTaxa = Isento"
        r2 = parse_servico(msg_sep)
        self.assertIsNotNone(r2)
        self.assertEqual(r2.tipo, "instalacao")
        self.assertEqual(r2.extras.get("id_cliente_msg"), "1001")
        self.assertEqual(r2.cto, "12")
        self.assertEqual(r2.porta, "05")
        self.assertEqual(r2.mac4, "A1B2")

    def test_2_politicas_operacionais_3_modos_e_exigir_no_telegram(self):
        """Testa leitura/gravação de politicas_operacionais e o modo exigir_no_telegram no parser."""
        pol = rules.get_politicas_operacionais()
        self.assertEqual(pol["onu_antiga_ausente"], "inferir_ixc_confirmar")
        self.assertTrue(pol["incompleta_para_fila_assistida"])
        self.assertTrue(pol["detectar_intencao_composta"])
        self.assertTrue(pol["usar_id_cliente_topo"])

        # Enum inválido deve lançar ValueError
        with self.assertRaises(ValueError):
            rules.save_politicas_operacionais({"onu_antiga_ausente": "modo_inexistente"})

        # Alterna para exigir_no_telegram -> sem mac4_antigo passa a constar em faltando!
        salvas = rules.save_politicas_operacionais({"onu_antiga_ausente": "exigir_no_telegram"})
        self.assertEqual(salvas["onu_antiga_ausente"], "exigir_no_telegram")

        res = parse_servico(MSG_REAL_1001)
        self.assertIsNotNone(res)
        self.assertIn("mac4_antigo", res.faltando)

    async def test_3_resolucao_id_cliente_topo_1001_prioridade_e_fallbacks(self):
        """Prioridade #1 pelo ID do cliente ('1001') resolve homônimos sem ambiguidade, com fallback O.S. e nome."""
        fake = FakeIXCBlindagem()
        _seed_cenario_1001(fake, segunda_fibra=False)

        parsed = parse_servico(MSG_REAL_1001)
        sid = await panel.criar_solicitacao("-100777000", 101, 42, "Tec42", {
            "tipo": parsed.tipo,
            "nome": "Maria",  # Nome abreviado que bateriam nas 2 homônimas!
            "cto": parsed.cto,
            "porta": parsed.porta,
            "mac4": parsed.mac4,
            "taxa": parsed.taxa,
            "extras": parsed.extras,
        })
        sol = await panel.get_solicitacao(sid)
        sol["tecnico_ixc_id"] = "42"

        res = await resolver.resolver(sol, client=fake)
        self.assertIn("1001", fake.chamadas_id_cliente)
        self.assertEqual(len(res["candidatos"]), 1)
        self.assertEqual(str(res["candidatos"][0]["id_cliente"]), "1001")
        self.assertEqual(res.get("cliente_origem"), "id_cadastro_msg")

        # Fallback: ID no topo é na verdade ID de uma O.S. (ex.: 9901 -> id_cliente 1001)
        fake.os_por_id["9901"] = {"id": "9901", "id_cliente": "1001"}
        sid_os = await panel.criar_solicitacao("-100777000", 102, 42, "Tec42", {
            "tipo": "mudanca_endereco",
            "nome": "Maria",
            "cto": "7",
            "porta": "14",
            "mac4": "D908",
            "extras": {"id_cliente_msg": "9901"},
        })
        sol_os = await panel.get_solicitacao(sid_os)
        sol_os["tecnico_ixc_id"] = "42"
        res_os = await resolver.resolver(sol_os, client=fake)
        self.assertEqual(len(res_os["candidatos"]), 1)
        self.assertEqual(str(res_os["candidatos"][0]["id_cliente"]), "1001")

    async def test_4_onu_antiga_1_fibra_vs_multiplas_fibras_vs_exigir_escolha_operador(self):
        """Testa resolução transparente de ONU antiga: 1 fibra inferida IXC, 2+ fibras REQUER_ESCOLHA e modo exigir_escolha_operador."""
        # Caso A: 1 fibra + inferir_ixc_confirmar -> inferida_ixc com item ONU_ANTIGA em checagens_finais e confirmação destrutiva
        fake1 = FakeIXCBlindagem()
        _seed_cenario_1001(fake1, segunda_fibra=False)
        parsed = parse_servico(MSG_REAL_1001)
        sid1 = await panel.criar_solicitacao("-100777000", 201, 42, "Tec42", {
            "tipo": parsed.tipo,
            "nome": parsed.nome,
            "cto": parsed.cto,
            "porta": parsed.porta,
            "mac4": parsed.mac4,
            "extras": parsed.extras,
        })
        sol1 = await panel.get_solicitacao(sid1)
        sol1["tecnico_ixc_id"] = "42"
        res1 = await resolver.resolver(sol1, client=fake1)
        plano1 = res1["plano"]

        self.assertEqual(plano1["onu_antiga_origem"], "inferida_ixc")
        self.assertTrue(plano1["troca_ont_solicitada"])
        self.assertIn("piscando Los", plano1["observacao"])
        codigos_passos = [p["codigo"] for p in plano1["passos"]]
        self.assertIn("DESAUTORIZAR_ONU_ANTIGA", codigos_passos)
        self.assertIn("LEMBRETE_COMODATO", codigos_passos)
        chk_antiga = [c for c in plano1["checagens_finais"] if c.get("codigo") == "ONU_ANTIGA"]
        self.assertEqual(len(chk_antiga), 1)
        self.assertEqual(chk_antiga[0]["status"], "atencao")

        # Caso B: 2+ fibras no cliente -> NUNCA escolhe [0] silenciosamente! Exige escolha explícita
        fake2 = FakeIXCBlindagem()
        _seed_cenario_1001(fake2, segunda_fibra=True)
        res2 = await resolver.resolver(sol1, client=fake2)
        plano2 = res2["plano"]
        self.assertEqual(plano2["onu_antiga_origem"], "multiplas_pendente")
        self.assertEqual(plano2["classificacao"], "REQUER_ESCOLHA")
        self.assertGreaterEqual(len(plano2["fibras_antigas_disponiveis"]), 2)

        # Caso C: Política exigir_escolha_operador mesmo com 1 fibra -> exige confirmação/seleção manual
        rules.save_politicas_operacionais({"onu_antiga_ausente": "exigir_escolha_operador"})
        res3 = await resolver.resolver(sol1, client=fake1)
        plano3 = res3["plano"]
        self.assertEqual(plano3["onu_antiga_origem"], "escolha_obrigatoria")
        self.assertEqual(plano3["classificacao"], "REQUER_ESCOLHA")

    async def test_5_inversao_papel_mac_antiga_ja_cadastrada(self):
        """Quando o técnico envia o MAC da ONU antiga ('1111') em troca/mudança com troca, detecta ANTIGA_JA_CADASTRADA."""
        fake = FakeIXCBlindagem()
        _seed_cenario_1001(fake, segunda_fibra=False)

        sid = await panel.criar_solicitacao("-100777000", 301, 42, "Tec42", {
            "tipo": "troca_equipamento",
            "nome": "Maria Aparecida Oliveira",
            "cto": "7",
            "porta": "14",
            "mac4": "1111",  # MAC da fibra antiga 801!
            "extras": {"id_cliente_msg": "1001"},
        })
        sol = await panel.get_solicitacao(sid)
        sol["tecnico_ixc_id"] = "42"

        res = await resolver.resolver(sol, client=fake)
        plano = res["plano"]
        self.assertEqual(plano.get("papel_mac"), "ANTIGA_JA_CADASTRADA")
        self.assertIn(plano["classificacao"], ("REQUER_ESCOLHA", "BLOQUEADO"))
        self.assertTrue(any("inversão" in a.lower() or "antiga" in a.lower() for a in res.get("alertas", [])))
        ctx = res.get("contexto_plano") or {}
        self.assertGreaterEqual(len(ctx.get("onus_nao_aut_disponiveis") or []), 1)

    async def test_6_revisao_assistida_handler_bloqueio_aprovar_e_corrigir_solicitacao(self):
        """Mensagem incompleta (sem Porta e sem MAC) entra em REVISÃO ASSISTIDA na Fila, bloqueia aprovar prematuro e destrava após corrigir_solicitacao."""
        fake = FakeIXCBlindagem()
        _seed_cenario_1001(fake, segunda_fibra=False)

        msg_incompleta = _make_tg_msg(
            chat_id=-100777000,
            chat_type="supergroup",
            user_id=9001,
            text="1001\nMaria Aparecida Oliveira\nMudança de endereço\nCTO: 7",
            message_id=601,
        )
        with patch.object(onu_handler, "get_tecnico_by_telegram_id", AsyncMock(return_value={"id_ixc": "42", "nome": "Tec42"})), \
             patch.object(onu_handler.provisioning, "preparar", AsyncMock(return_value={})):
            await onu_handler.handle_onu_message(msg_incompleta)

        pendentes = await panel.list_solicitacoes("PENDENTE")
        self.assertEqual(len(pendentes), 1)
        sol = pendentes[0]
        sid = sol["id"]
        self.assertEqual(sol["extras"].get("revisao_assistida"), "1")
        self.assertIn("porta", sol["extras"].get("campos_faltando_msg", ""))
        msg_incompleta.reply.assert_awaited_once()
        texto_reply = msg_incompleta.reply.await_args.args[0]
        self.assertTrue("Revisão Assistida" in texto_reply or "revisão" in texto_reply.lower())

        # Prepara com o fake IXC -> continua em revisão assistida e bloqueia aprovar prematuro
        await provisioning.preparar(sid, client=fake)
        tentativa = await provisioning.aprovar(None, sid, "admin", {"confirmar_destrutivos": True}, client=fake)
        self.assertFalse(tentativa["ok"])

        # Operador corrige no card preenchendo Porta 14, GPON Novo D908 e observação com gatilho novo
        cor_res = await provisioning.corrigir_solicitacao(
            None,
            sid,
            "admin",
            {
                "porta": "14",
                "mac4": "D9.08",
                "id_cliente_msg": "1001",
                "observacao": "aparelho antigo piscando los, trocado em campo",
                "id_fibra_antiga_operador": "801",
            },
            client=fake,
        )
        self.assertTrue(cor_res["ok"])
        self.assertEqual(cor_res["classificacao"], "AUTOMATICO_COM_CONFIRMACAO")
        self.assertIsInstance(cor_res.get("propostas_conhecimento"), list)

        sol_pos = await panel.get_solicitacao(sid)
        self.assertEqual(sol_pos["porta"], "14")
        self.assertEqual(sol_pos["mac4"], "D908")
        self.assertNotEqual(sol_pos["extras"].get("revisao_assistida"), "1")

        aud = await panel.list_auditoria(50)
        self.assertTrue(any(a["evento"] == "CORRIGIR_DADOS_SOLICITACAO" for a in aud))
        integ = await panel.verificar_integridade_auditoria()
        self.assertTrue(integ["integro"])

    async def test_7_endpoints_rest_politicas_e_corrigir(self):
        """Valida GET/POST /api/sistema/politicas e POST /api/solicitacoes/{id}/corrigir."""
        fake = FakeIXCBlindagem()
        _seed_cenario_1001(fake, segunda_fibra=False)

        sid = await panel.criar_solicitacao("-100777000", 701, 42, "Tec42", {
            "tipo": "mudanca_endereco",
            "nome": "Maria Aparecida Oliveira",
            "cto": "7",
            "porta": "14",
            "mac4": "",
            "extras": {"id_cliente_msg": "1001", "revisao_assistida": "1", "campos_faltando_msg": "mac4"},
        })

        app = create_app(bot=None)
        async with TestClient(TestServer(app)) as client:
            # Sem auth -> 401
            r_unauth = await client.get("/api/sistema/politicas")
            self.assertEqual(r_unauth.status, 401)

            # GET politicas
            r_get = await client.get("/api/sistema/politicas", headers=_auth_headers())
            self.assertEqual(r_get.status, 200)
            d_get = await r_get.json()
            self.assertTrue(d_get["ok"])
            self.assertEqual(d_get["politicas"]["onu_antiga_ausente"], "inferir_ixc_confirmar")

            # POST politicas
            r_post = await client.post(
                "/api/sistema/politicas",
                json={"onu_antiga_ausente": "exigir_escolha_operador", "limiar_ocorrencias_proposta": 3},
                headers=_auth_headers(),
            )
            self.assertEqual(r_post.status, 200)
            d_post = await r_post.json()
            self.assertTrue(d_post["ok"])
            self.assertEqual(d_post["politicas"]["onu_antiga_ausente"], "exigir_escolha_operador")
            self.assertEqual(d_post["politicas"]["limiar_ocorrencias_proposta"], 3)

            # POST corrigir solicitação via REST
            with patch.object(resolver, "ixc", fake), patch.object(provisioning, "ixc_client", fake):
                r_cor = await client.post(
                    f"/api/solicitacoes/{sid}/corrigir",
                    json={
                        "mac4": "D908",
                        "id_fibra_antiga_operador": "801",
                    },
                    headers=_auth_headers(),
                )
                self.assertEqual(r_cor.status, 200)
                d_cor = await r_cor.json()
                self.assertTrue(d_cor["ok"])
                self.assertEqual(d_cor["solicitacao_id"], sid)

        aud = await panel.list_auditoria(50)
        eventos = {a["evento"] for a in aud}
        self.assertIn("ALTERAR_POLITICAS", eventos)
        self.assertIn("CORRIGIR_DADOS_SOLICITACAO", eventos)


if __name__ == "__main__":
    unittest.main()
