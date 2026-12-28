import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from config import settings
from database import connection as db_conn
from database import learning as learning_db
from services import learning as learning_svc
from services.templates import parse_servico, load_config
from web.server import create_app


def _auth_headers(user: str = "admin", password: str = "segredo123") -> dict:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


class TestLearningFuzzy(unittest.TestCase):
    def test_fuzzy_corrige_erros_escrita_sem_alterar_valores_criticos(self):
        msg = (
            "Intalacao\n\n"
            "João Pedro Ferreira\n\n"
            "Ct0: 54\n"
            "Potra: 14\n"
            "Gpom: E6C0\n"
            "Taxa: isemto"
        )
        res = parse_servico(msg, learned_override=learning_svc.DEFAULT_LEARNED_RULES)
        self.assertIsNotNone(res)
        self.assertEqual(res.tipo, "instalacao")
        self.assertEqual(res.nome, "João Pedro Ferreira")
        self.assertEqual(res.cto, "54")
        self.assertEqual(res.porta, "14")
        self.assertEqual(res.mac4, "E6C0")
        self.assertEqual(res.taxa, "isento")
        self.assertEqual(res.faltando, [])
        self.assertTrue(len(res.correcoes) >= 3)
        self.assertLess(res.confianca, 1.0)

    def test_detectar_sugestao_para_servico_desconhecido(self):
        msg = "Subir fibra nova\n\nMaria Souza\nCxa: 22\nPorta: 08\nMac: AB12"
        sug = learning_svc.detectar_sugestao_aprendizado(msg, None, load_config())
        self.assertIsNotNone(sug)
        self.assertEqual(sug["motivo"], "servico_nao_reconhecido")
        self.assertEqual(sug["sugestao"]["tipo_regra"], "sinonimo_servico")
        self.assertEqual(sug["sugestao"]["origem"], "subir fibra nova")

    def test_regressao_aprova_regra_segura_e_bloqueia_conflitante(self):
        ok_res = learning_svc.executar_teste_regressao("sinonimo_rotulo", "cxa", "cto")
        self.assertTrue(ok_res["aprovado"])
        self.assertGreaterEqual(ok_res["total_casos"], 4)

        bad_res = learning_svc.executar_teste_regressao("sinonimo_servico", "bom dia pessoal", "instalacao")
        # Frase de ruído no corpus não tem campos estruturados, então não vira solicitação,
        # mas ignorar "instalacao" quebraria o caso #1 do corpus de ouro!
        bad_res2 = learning_svc.executar_teste_regressao("ignorar_ruido", "instalacao", "ruido")
        self.assertFalse(bad_res2["aprovado"])
        self.assertTrue(len(bad_res2["falhas"]) >= 1)


class TestLearningDBAndAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = settings.DATABASE_PATH
        self._orig_user = settings.DASHBOARD_USER
        self._orig_pass = settings.DASHBOARD_PASSWORD
        self._orig_rules_path = learning_svc.LEARNED_RULES_PATH

        settings.DATABASE_PATH = str(Path(self._tmp.name) / "test_learn.db")
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "segredo123"
        learning_svc.LEARNED_RULES_PATH = Path(self._tmp.name) / "learned_rules.json"
        learning_svc._learned_cache["mtime"] = None
        learning_svc._learned_cache["data"] = None
        await db_conn.init_db()

    async def asyncTearDown(self):
        settings.DATABASE_PATH = self._orig_db
        settings.DASHBOARD_USER = self._orig_user
        settings.DASHBOARD_PASSWORD = self._orig_pass
        learning_svc.LEARNED_RULES_PATH = self._orig_rules_path
        learning_svc._learned_cache["mtime"] = None
        learning_svc._learned_cache["data"] = None
        self._tmp.cleanup()

    async def test_fluxo_completo_inbox_aprender_e_reconhecer_no_parser(self):
        texto_novo = "Subir fibra nova\n\nCarlos Alberto\nCxa: 77\nPorta: 03\nMac: F1A2\nTaxa: sem taxa"
        # Antes de aprender, não é reconhecido
        self.assertIsNone(parse_servico(texto_novo))

        # Registra duas vezes na inbox -> deduplica e incrementa ocorrencias=2
        id1 = await learning_db.registrar_amostra(
            texto_novo, "Tecnico Joao", "servico_nao_reconhecido", "Subir fibra nova",
            {"tipo_regra": "sinonimo_servico", "origem": "subir fibra nova", "destino": "instalacao"},
        )
        id2 = await learning_db.registrar_amostra(
            texto_novo, "Tecnico Joao", "servico_nao_reconhecido", "Subir fibra nova",
        )
        self.assertEqual(id1, id2)

        app = create_app(bot=None)
        async with TestClient(TestServer(app)) as client:
            r_list = await client.get("/api/aprendizado", headers=_auth_headers())
            self.assertEqual(r_list.status, 200)
            d_list = await r_list.json()
            self.assertEqual(len(d_list["amostras"]), 1)
            self.assertEqual(d_list["amostras"][0]["ocorrencias"], 2)

            # Ensina serviço, rótulo 'cxa' e alias de taxa 'sem taxa'
            for payload in (
                {"amostra_id": id1, "tipo_regra": "sinonimo_servico", "origem": "subir fibra nova", "destino": "instalacao"},
                {"tipo_regra": "sinonimo_rotulo", "origem": "cxa", "destino": "cto"},
                {"tipo_regra": "alias_taxa", "origem": "sem taxa", "destino": "isento"},
            ):
                r_ap = await client.post("/api/aprendizado/aprender", json=payload, headers=_auth_headers())
                self.assertEqual(r_ap.status, 200)
                self.assertTrue((await r_ap.json())["ok"])

            # Agora o parser reconhece 100% da mensagem!
            parsed = parse_servico(texto_novo)
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed.tipo, "instalacao")
            self.assertEqual(parsed.cto, "77")
            self.assertEqual(parsed.porta, "03")
            self.assertEqual(parsed.mac4, "F1A2")
            self.assertEqual(parsed.taxa, "isento")
            self.assertEqual(parsed.faltando, [])

            # Regra que quebraria o corpus de ouro é bloqueada com 409
            r_bad = await client.post(
                "/api/aprendizado/aprender",
                json={"tipo_regra": "ignorar_ruido", "origem": "instalacao", "destino": "ruido"},
                headers=_auth_headers(),
            )
            self.assertEqual(r_bad.status, 409)

            # Pausar regra desativa imediatamente
            regras = await learning_db.listar_regras()
            regra_srv = next(r for r in regras if r["tipo_regra"] == "sinonimo_servico")
            r_tog = await client.post(
                f"/api/aprendizado/regras/{regra_srv['id']}/toggle",
                json={"ativa": False},
                headers=_auth_headers(),
            )
            self.assertEqual(r_tog.status, 200)
            self.assertIsNone(parse_servico(texto_novo))


class TestConfiancaSemaforoParser(unittest.TestCase):
    def test_mensagem_limpa_confiavel_100(self):
        msg = "Instalação\nCliente: Joao Silva\nCTO: CTO-PON01-12\nPorta: 4\nMAC: A1B2\nTaxa: Isento"
        r = parse_servico(msg)
        self.assertIsNotNone(r)
        self.assertEqual(r.nivel_confianca, "confiavel")
        self.assertEqual(r.confianca, 1.0)
        self.assertEqual(r.alertas, [])

    def test_intencao_composta_1001_exige_revisao_e_nao_100(self):
        msg = (
            "1001\nCliente Teste Blindagem\n\nMudança de endereço\n\n"
            "Observação; será necessário trocar o equipamento devido o antigo aparelho está piscando Los\n\n"
            "CTO: 7\nPorta: 14\nMAC: D908\nTaxa: Débito"
        )
        r = parse_servico(msg)
        self.assertIsNotNone(r)
        self.assertEqual(r.nivel_confianca, "revisao")
        self.assertLessEqual(r.confianca, 0.70)
        self.assertGreaterEqual(len(r.alertas), 2)

    def test_mac_novo_igual_antigo_marca_incompleto(self):
        msg = (
            "Troca de equipamento\nCliente: Maria Souza\n"
            "CTO: CTO-09\nPorta: 2\nMAC novo: D908\nMAC antigo: D908"
        )
        r = parse_servico(msg)
        self.assertIsNotNone(r)
        self.assertEqual(r.nivel_confianca, "incompleto")
        self.assertLessEqual(r.confianca, 0.40)
        self.assertTrue(any("idênticos" in a for a in r.alertas))

    def test_porta_fora_da_faixa_gera_alerta(self):
        msg = "Instalação\nCliente: Joao Silva\nCTO: CTO-09\nPorta: 99\nMAC: A1B2\nTaxa: Isento"
        r = parse_servico(msg)
        self.assertIsNotNone(r)
        self.assertEqual(r.nivel_confianca, "revisao")
        self.assertLessEqual(r.confianca, 0.60)
        self.assertTrue(any("faixa" in a for a in r.alertas))


if __name__ == "__main__":
    unittest.main()
