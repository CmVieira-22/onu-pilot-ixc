"""Testes automatizados de controles OWASP Top 10 (A02, A03, A05, A07, A10) e Presets FTTH."""
from __future__ import annotations

import json
import pathlib
import unittest
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase

from config import settings
from database.connection import init_db
from services import inconformidades_service, ixc_api, kb_llm
from web import server
from web.server import _sanitize_csv_cell, create_app

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent


class TestOwaspUnitControls(unittest.TestCase):
    def test_a02_ixc_verify_ssl_enabled_by_default(self):
        client_default = ixc_api.IXCClient(base_url="https://ixc.exemplo.com.br/webservice/v1", token="1:abc")
        self.assertTrue(client_default.verify_ssl)
        client_lan = ixc_api.IXCClient(
            base_url="https://192.168.10.5/webservice/v1",
            token="1:abc",
            verify_ssl=False,
        )
        self.assertFalse(client_lan.verify_ssl)

    def test_a10_ssrf_guard_on_kb_llm_url(self):
        # Loopback permitido por padrão
        self.assertEqual(kb_llm.validar_url_kb_llm("http://127.0.0.1:11434/"), "http://127.0.0.1:11434")
        self.assertEqual(kb_llm.validar_url_kb_llm("http://localhost:8000"), "http://localhost:8000")

        # Cloud metadata / link-local sempre bloqueado
        for bad_url in (
            "http://169.254.169.254/latest/meta-data",
            "file:///etc/passwd",
            "ftp://127.0.0.1:21",
            "http://user:pass@127.0.0.1:11434",
        ):
            with self.assertRaises(ValueError):
                kb_llm.validar_url_kb_llm(bad_url)

        # Host remoto bloqueado sem allowlist e liberado apenas quando listado
        with patch.object(settings, "KB_LLM_ALLOW_REMOTE_HOSTS", ""):
            with self.assertRaises(ValueError):
                kb_llm.validar_url_kb_llm("https://llm-interno.isp.net.br")

        with patch.object(settings, "KB_LLM_ALLOW_REMOTE_HOSTS", "llm-interno.isp.net.br"):
            self.assertEqual(
                kb_llm.validar_url_kb_llm("https://llm-interno.isp.net.br/"),
                "https://llm-interno.isp.net.br",
            )

    def test_a03_csv_formula_injection_neutralization(self):
        # Fórmulas perigosas recebem prefixo "'"
        self.assertEqual(_sanitize_csv_cell("=CMD|' /C calc'!A0"), "'=CMD|' /C calc'!A0")
        self.assertEqual(_sanitize_csv_cell("+HYPERLINK(\"http://evil\")"), "'+HYPERLINK(\"http://evil\")")
        self.assertEqual(_sanitize_csv_cell("@SUM(1+1)"), "'@SUM(1+1)")
        self.assertEqual(_sanitize_csv_cell("-2+3+cmd"), "'-2+3+cmd")

        # Leituras ópticas negativas legítimas permanecem intactas
        self.assertEqual(_sanitize_csv_cell("-18.45 dBm"), "-18.45 dBm")
        self.assertEqual(_sanitize_csv_cell("-21.0"), "-21.0")

        csv_inc = inconformidades_service.gerar_csv_inconformidades({
            "evidencias": [{
                "regra": "R2",
                "regra_nome": "Fechamento raso",
                "severidade": "ALTA",
                "tipo_entidade": "Ticket",
                "entidade_id": "100",
                "cliente": "=IMPORTXML(\"http://evil\",\"//a\")",
                "setor": "NOC",
                "assunto": "Fibra",
                "operador": "@admin",
                "data_abertura": "2026-12-01",
                "data_evento": "2026-12-01",
                "relacionado": "",
                "evidencia": "+calc",
            }]
        })
        self.assertIn("'=IMPORTXML", csv_inc)
        self.assertIn("'@admin", csv_inc)
        self.assertIn("'+calc", csv_inc)

    def test_telecom_presets_valid_json_schema(self):
        presets_dir = ROOT_DIR / "presets"
        arquivos = list(presets_dir.glob("*.json"))
        self.assertGreaterEqual(len(arquivos), 3)
        for arq in arquivos:
            dados = json.loads(arq.read_text(encoding="utf-8"))
            for chave in ("vlans", "perfis_por_pop", "aliases_transmissor", "endpoints_acao", "politicas_operacionais"):
                self.assertIn(chave, dados, f"Chave '{chave}' ausente no preset {arq.name}")


class TestOwaspHttpHardening(AioHTTPTestCase):
    async def get_application(self):
        await init_db()
        settings.DASHBOARD_USER = "admin"
        settings.DASHBOARD_PASSWORD = "AdminStrongPassword123"
        settings.TRUSTED_PROXY_IPS = ""
        server._LOGIN_FAILS.clear()
        server._LOGIN_USER_FAILS.clear()
        return create_app(bot=None)

    async def test_a05_security_headers_and_untrusted_x_forwarded_proto(self):
        # Spoofed X-Forwarded-Proto de IP não listado em TRUSTED_PROXY_IPS NÃO deve marcar cookie Secure nem HSTS
        resp = await self.client.post(
            "/api/auth/login",
            json={"usuario": "admin", "senha": "AdminStrongPassword123"},
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9"},
        )
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers.get("Cross-Origin-Opener-Policy"), "same-origin")
        self.assertEqual(resp.headers.get("Cross-Origin-Resource-Policy"), "same-origin")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("object-src 'none'", resp.headers.get("Content-Security-Policy", ""))
        self.assertNotIn("Strict-Transport-Security", resp.headers)
        set_cookie = resp.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", set_cookie)
        self.assertNotIn("Secure", set_cookie)

    async def test_a07_per_account_lockout_across_spoofed_ips(self):
        # Mesmo quando um proxy confiável encaminha IPs diferentes (ataque distribuído na mesma conta),
        # o limite por usuário (_MAX_USER_LOGIN_FAILS) bloqueia com 429.
        settings.TRUSTED_PROXY_IPS = "127.0.0.1"
        try:
            statuses = []
            for i in range(server._MAX_USER_LOGIN_FAILS + 1):
                r = await self.client.post(
                    "/api/auth/login",
                    json={"usuario": "admin", "senha": "wrong-password"},
                    headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
                )
                statuses.append(r.status)
            self.assertEqual(statuses[-1], 429)
        finally:
            settings.TRUSTED_PROXY_IPS = ""
            server._LOGIN_FAILS.clear()
            server._LOGIN_USER_FAILS.clear()
