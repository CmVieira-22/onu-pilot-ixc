"""Testes do mapeamento de erros seguros para o Telegram e do HMAC_SECRET sem padrão fixo."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config
from services import error_mapper, rules


class ErrorMapperTest(unittest.TestCase):
    def test_nao_vaza_detalhes_tecnicos(self):
        erro = (
            "ConnectTimeout: https://ixc.interno.local/webservice/v1 10.0.0.5 "
            "service-port 12 vlan 1101 gemport 1 line-profile 10"
        )
        msg = error_mapper.mensagem_telegram(42, erro)
        for trecho in ("ixc.interno.local", "10.0.0.5", "1101", "gemport", "webservice"):
            self.assertNotIn(trecho, msg)
        self.assertIn("#42", msg)
        self.assertIn("TIMEOUT_CONEXAO", msg)

    def test_categorias(self):
        casos = {
            "HTTP 401 Unauthorized": "AUTENTICACAO_API",
            "Porta 3 da CTO já está ocupada": "PORTA_OCUPADA",
            "ONU serial HWTC0000 não encontrada na OLT": "ONU_NAO_ENCONTRADA",
            "VLAN inválida para o perfil": "PARAMETRO_REDE",
            "Ordem de serviço fechada": "ORDEM_SERVICO",
            "KeyError: 'id_contrato'": "ERRO_INTERNO",
            None: "ERRO_INTERNO",
        }
        for erro, esperado in casos.items():
            with self.subTest(erro=erro):
                self.assertEqual(error_mapper.classificar(erro).codigo, esperado)

    def test_html_escapado(self):
        msg = error_mapper.mensagem_telegram("<b>1</b>", "x", titulo="<script>")
        self.assertNotIn("<script>", msg)
        self.assertNotIn("<b>1</b>", msg)

    def test_resumo_operador(self):
        r = error_mapper.resumo_operador("timeout")
        self.assertEqual(r["categoria"], "TIMEOUT_CONEXAO")
        self.assertTrue(r["acao_sugerida"])


class HmacSecretTest(unittest.TestCase):
    def test_usa_variavel_de_ambiente(self):
        with mock.patch.dict(os.environ, {"HMAC_SECRET": "segredo-do-ambiente-123456"}):
            self.assertEqual(config.resolve_hmac_secret(), "segredo-do-ambiente-123456")

    def test_gera_e_persiste_quando_ausente(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "data" / ".hmac_secret"
            env = {k: v for k, v in os.environ.items() if k != "HMAC_SECRET"}
            with mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch.object(config, "_SECRET_FILE", arquivo):
                s1 = config.resolve_hmac_secret()
                s2 = config.resolve_hmac_secret()
            self.assertEqual(s1, s2)
            self.assertEqual(len(s1), 64)
            self.assertTrue(arquivo.is_file())
            self.assertNotEqual(s1, "c6f4a28b19e73d40e5a8f2c1b9d4e7a0")


class RulesBootstrapTest(unittest.TestCase):
    def test_cria_rules_config_a_partir_do_exemplo(self):
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "rules_config.json"
            self.assertFalse(destino.exists())
            with mock.patch.object(rules, "RULES_PATH", destino):
                dados = rules.load_rules()
            self.assertTrue(destino.is_file())
            self.assertIn("vlans", dados)


if __name__ == "__main__":
    unittest.main()
