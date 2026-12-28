"""Suíte completa de validação do Geo-CTO Integrado (Criptografia em Trânsito + Repouso, Telegram e Admin API)."""
from __future__ import annotations

import asyncio
import base64
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from config import settings
from database import panel
from database.connection import init_db
from database.geo_connection import get_geo_db_path
from handlers import geo_cto_handler, onu_handler
from services import geo_crypto, geo_cto, provisioning, rules
from web.server import create_app


SAMPLE_KML = b"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <Folder>
      <name>Rede POP1</name>
      <Placemark>
        <name>CTO-SECRETA-012-01/03</name>
        <description><![CDATA[Esquina Rua Alfa<br/>PON 01/03]]></description>
        <Point><coordinates>-46.633309,-23.550520,0</coordinates></Point>
      </Placemark>
      <Placemark>
        <name>CTO-SECRETA-015-01/04</name>
        <description>Praca Central PON 01/04</description>
        <Point><coordinates>-46.633800,-23.550800,0</coordinates></Point>
      </Placemark>
      <Placemark>
        <name>CTO-DISTANTE-099-02/01</name>
        <description>Bairro Distante 420m</description>
        <Point><coordinates>-46.637200,-23.550520,0</coordinates></Point>
      </Placemark>
    </Folder>
  </Document>
</kml>
"""


class FakeIXCGeo:
    async def listar_caixas_ftth(self, termo=None, limit=0):
        return [
            {"id": "1312", "descricao": "CTO-SECRETA-012-01/03", "capacidade": "16"},
            {"id": "1315", "descricao": "CTO-SECRETA-015-01/04", "capacidade": "16"},
            {"id": "1399", "descricao": "CTO-DISTANTE-099-02/01", "capacidade": "8"},
        ]


class TestGeoCryptoEngine(unittest.TestCase):
    def test_1_nist_sp800_38d_aes256_gcm_official_vector_and_tamper_rejection(self):
        """Valida conformidade bit-a-bit da implementação pura AES-256-GCM contra vetor oficial NIST SP 800-38D (Test Case 16)."""
        key = bytes.fromhex("feffe9928665731c6d6a8f9467308308feffe9928665731c6d6a8f9467308308")
        nonce = bytes.fromhex("cafebabefacedbaddecaf888")
        pt = bytes.fromhex(
            "d9313225f88406e5a55909c5aff5269a"
            "86a7a9531534f7da2e4c303d8a318a72"
            "1c3c0c95956809532fcf0e2449a6b525"
            "b16aedf5aa0de657ba637b39"
        )
        aad = bytes.fromhex("feedfacedeadbeeffeedfacedeadbeefabaddad2")
        expected_ct = bytes.fromhex(
            "522dc1f099567d07f47f37a32a84427d"
            "643a8cdcbfe5c0c97598a2bd2555d1aa"
            "8cb08e48590dbb3da7b08b1056828838"
            "c5f61e6393ba7a0abcc9f662"
        )
        expected_tag = bytes.fromhex("76fc6ece0f4e1768cddf8853bb2d551b")

        ct_and_tag = geo_crypto.aes256_gcm_encrypt_pure(key, nonce, pt, aad)
        self.assertEqual(ct_and_tag[:-16], expected_ct)
        self.assertEqual(ct_and_tag[-16:], expected_tag)

        recovered = geo_crypto.aes256_gcm_decrypt_pure(key, nonce, ct_and_tag, aad)
        self.assertEqual(recovered, pt)

        # Adulteração de 1 bit no ciphertext ou no AAD deve falhar imediatamente
        tampered = bytearray(ct_and_tag)
        tampered[5] ^= 0x01
        with self.assertRaises(geo_crypto.GeoCryptoError):
            geo_crypto.aes256_gcm_decrypt_pure(key, nonce, bytes(tampered), aad)
        with self.assertRaises(geo_crypto.GeoCryptoError):
            geo_crypto.aes256_gcm_decrypt_pure(key, nonce, ct_and_tag, aad + b"x")

    def test_2_transit_envelope_ephemeral_ticket_and_anti_replay(self):
        """Garante sigilo em trânsito, chave efêmera de uso único e bloqueio de replay."""
        geo_crypto._SEEN_NONCES.clear()
        geo_crypto._EPHEMERAL_TICKETS.clear()

        # 1) Envelope Bridge (chave derivada HKDF) + bloqueio de replay
        env = geo_crypto.encrypt_transit_envelope(SAMPLE_KML, context="geo-bridge", now_ts=1_800_000_000)
        dec = geo_crypto.decrypt_transit_envelope(env, expected_context="geo-bridge", now_ts=1_800_000_010)
        self.assertEqual(dec, SAMPLE_KML)

        # Reenvio do mesmo pacote (mesmo nonce) deve disparar GeoCryptoReplayError
        with self.assertRaises(geo_crypto.GeoCryptoReplayError):
            geo_crypto.decrypt_transit_envelope(env, expected_context="geo-bridge", now_ts=1_800_000_015)

        # Pacote fora da janela temporal (anti-replay por timestamp)
        env_old = geo_crypto.encrypt_transit_envelope(b"teste", context="geo-bridge", now_ts=1_700_000_000)
        with self.assertRaises(geo_crypto.GeoCryptoReplayError):
            geo_crypto.decrypt_transit_envelope(env_old, expected_context="geo-bridge", now_ts=1_700_005_000)

        # 2) Chave efêmera (compatível com WebCrypto `crypto.subtle`)
        ticket = geo_crypto.issue_ephemeral_transit_ticket("admin")
        eph_key = base64.b64decode(ticket["key_b64"])
        env_web = geo_crypto.encrypt_transit_envelope(
            b"<kml>webcrypto</kml>",
            context="kml-upload",
            custom_key=eph_key,
            ticket_id=ticket["ticket_id"],
        )
        out_web = geo_crypto.decrypt_transit_envelope(
            env_web,
            expected_context="kml-upload",
            operador="admin",
        )
        self.assertEqual(out_web, b"<kml>webcrypto</kml>")


class TestGeoCTOEncryptedFlowAndAdminApi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.orig_db = settings.DATABASE_PATH
        self.orig_kb = settings.KB_DATABASE_PATH
        self.orig_geo = settings.GEO_DATABASE_PATH
        self.orig_master = settings.GEO_MASTER_KEY
        self.orig_bridge = settings.GEO_BRIDGE_API_KEY
        self.orig_pass = settings.DASHBOARD_PASSWORD
        self.orig_ops = settings.DASHBOARD_OPERATORS
        self.orig_val_users = settings.TELEGRAM_VALIDATION_USERS

        settings.DATABASE_PATH = str(Path(self.tmpdir.name) / "bot_database.db")
        settings.KB_DATABASE_PATH = str(Path(self.tmpdir.name) / "knowledge_base.db")
        settings.GEO_DATABASE_PATH = str(Path(self.tmpdir.name) / "geo_cto.db")
        settings.GEO_MASTER_KEY = "chave-mestra-exclusiva-de-teste-geo-cto-2026"
        settings.GEO_BRIDGE_API_KEY = "bridge-secret-key-2026"
        settings.DASHBOARD_PASSWORD = "admin-strong-pass"
        settings.DASHBOARD_OPERATORS = "operador1:op-pass-123"
        settings.TELEGRAM_VALIDATION_USERS = "777001,888002"

        geo_cto.invalidar_cache_espacial()
        onu_handler._anexos_recentes_por_tecnico.clear()
        onu_handler._pedidos_mapa_pendentes.clear()
        await init_db()

    async def asyncTearDown(self):
        await asyncio.sleep(0.05)
        settings.DATABASE_PATH = self.orig_db
        settings.KB_DATABASE_PATH = self.orig_kb
        settings.GEO_DATABASE_PATH = self.orig_geo
        settings.GEO_MASTER_KEY = self.orig_master
        settings.GEO_BRIDGE_API_KEY = self.orig_bridge
        settings.DASHBOARD_PASSWORD = self.orig_pass
        settings.DASHBOARD_OPERATORS = self.orig_ops
        settings.TELEGRAM_VALIDATION_USERS = self.orig_val_users
        geo_cto.invalidar_cache_espacial()
        self.tmpdir.cleanup()

    async def test_3_at_rest_encryption_zero_plaintext_in_sqlite_and_kmz_soft_delete(self):
        """Confirma que `geo_cto.db` em disco NÃO contém coordenadas nem nomes de CTO em texto claro e suporta KMZ."""
        # Empacota SAMPLE_KML em um arquivo .kmz (ZIP real)
        kmz_buf = io.BytesIO()
        with zipfile.ZipFile(kmz_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("doc.kml", SAMPLE_KML)

        res = await geo_cto.sincronizar_kml(kmz_buf.getvalue(), ixc_client=FakeIXCGeo())
        self.assertTrue(res["ok"])
        self.assertEqual(res["processadas"], 3)
        self.assertEqual(res["vinculadas_ixc"], 3)

        # Registra também uma sessão e uma auditoria com GPS do técnico
        sess = await geo_cto.criar_ou_atualizar_sessao_telegram(
            solicitacao_id=101,
            os_externa_id="OS-9901",
            telegram_user_id=777001,
            chat_id=-100123,
            lat_tecnico=-23.550500,
            lon_tecnico=-46.633300,
            precisao_gps_metros=8.5,
            pon_id_olt="01/03",
        )
        self.assertEqual(len(sess["opcoes"]), 2)
        self.assertTrue(sess["opcoes"][0]["label"].startswith("1️⃣"))
        self.assertIn("⭐", sess["opcoes"][0]["label"])
        self.assertLess(len(sess["opcoes"][0]["callback_data"].encode("utf-8")), 64)

        conf = await geo_cto.confirmar_selecao_telegram(
            sess["opcoes"][0]["callback_data"],
            clicking_user_id=777001,
            tecnico_nome="Tecnico Campo",
        )
        self.assertTrue(conf["ok"])
        self.assertEqual(conf["nivel_alerta"], "VERDE")

        # INSPEÇÃO FORENSE DO ARQUIVO BRUTO `geo_cto.db` NO DISCO:
        raw_db_bytes = get_geo_db_path().read_bytes()
        for segredo in (
            b"CTO-SECRETA-012",
            b"CTO-SECRETA-015",
            b"CTO-DISTANTE-099",
            b"Esquina Rua Alfa",
            b"-23.55052",
            b"-46.63330",
            b"-23.5505",
        ):
            self.assertNotIn(
                segredo,
                raw_db_bytes,
                f"Vazamento em texto claro detectado no disco para {segredo!r}!",
            )

        # Soft-delete ao sincronizar novo KML contendo apenas 1 caixa
        kml_reduzido = SAMPLE_KML.replace(b"CTO-SECRETA-015-01/04", b"").split(b"<Placemark>")[0] + (
            b"<Placemark><name>CTO-SECRETA-012-01/03</name>"
            b"<Point><coordinates>-46.633309,-23.550520,0</coordinates></Point></Placemark></Folder></Document></kml>"
        )
        res2 = await geo_cto.sincronizar_kml(kml_reduzido, ixc_client=FakeIXCGeo())
        self.assertEqual(res2["processadas"], 1)
        self.assertEqual(res2["inativadas"], 2)

    async def test_4_radius_auto_expansion_and_telegram_end_to_end_with_impersonation_guard(self):
        """Testa fluxo nativo no Telegram: pedido sem CTO -> envio de localização -> bloqueio de terceiro -> destrava solicitação."""
        await geo_cto.sincronizar_kml(SAMPLE_KML, ixc_client=FakeIXCGeo())

        # Teste de expansão automática de raio (técnico a ~390m da CTO-SECRETA-012, mas a ~30m da CTO-DISTANTE-099;
        # e num ponto a ~420m da mais próxima -> expande de 250m para 600m!)
        busca_exp = await geo_cto.buscar_caixas_proximas(-23.554100, -46.633309)
        self.assertTrue(busca_exp["raio_expandido"])
        self.assertGreaterEqual(len(busca_exp["caixas"]), 1)

        replies_msg = []
        edits_cb = []
        answers_cb = []

        async def fake_reply(txt, **kwargs):
            replies_msg.append((txt, kwargs))

        msg_texto = SimpleNamespace(
            chat=SimpleNamespace(id=777001, type="private"),
            message_id=501,
            from_user=SimpleNamespace(
                id=777001,
                full_name="Tecnico Campo",
                username="tec_campo",
                mention_html=lambda: "@tec_campo",
            ),
            text="Instalação\nCliente: Maria Geo Teste\nCTO: SN\nPorta: 04\nMac: E6C0\nTaxa: Isento",
            bot=None,
            reply=fake_reply,
        )

        with patch.object(provisioning, "preparar", new=AsyncMock(return_value={})):
            await onu_handler.handle_onu_message(msg_texto)

        self.assertEqual(len(replies_msg), 1)
        self.assertIn("Localização atual", replies_msg[0][0])

        # Agora o técnico envia a localização no chat (recebendo o Mapa PNG + Botões numerados 1..5!)
        photos_loc = []
        replies_loc = []
        msg_loc = SimpleNamespace(
            chat=SimpleNamespace(id=777001, type="private"),
            message_id=502,
            text=None,
            from_user=SimpleNamespace(id=777001, full_name="Tecnico Campo", username="tec_campo"),
            location=SimpleNamespace(latitude=-23.550515, longitude=-46.633305, horizontal_accuracy=6.0),
            reply_photo=AsyncMock(side_effect=lambda **kw: photos_loc.append(kw)),
            reply=AsyncMock(side_effect=lambda t, **kw: replies_loc.append((t, kw))),
        )
        with patch("services.geo_map._baixar_tile_osm", new=AsyncMock(return_value=None)):
            await onu_handler.handle_onu_location(msg_loc)
        self.assertEqual(len(photos_loc), 1)
        png_enviado = photos_loc[0]["photo"].data
        self.assertTrue(png_enviado.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png_enviado), 4000)
        markup = photos_loc[0]["reply_markup"]
        self.assertIsNotNone(markup)
        self.assertIn("1️⃣", markup.inline_keyboard[0][0].text)
        cb_data = markup.inline_keyboard[0][0].callback_data

        # Tentativa de clique por OUTRO usuário no grupo (ID 888002 != 777001) -> bloqueado!
        cb_intruso = SimpleNamespace(
            data=cb_data,
            from_user=SimpleNamespace(id=888002, full_name="Outro Tecnico", username="outro"),
            message=SimpleNamespace(edit_text=AsyncMock()),
            bot=None,
            answer=AsyncMock(side_effect=lambda t="", **kw: answers_cb.append((t, kw))),
        )
        await geo_cto_handler.handle_geo_cto_callback(cb_intruso)
        self.assertIn("Apenas o técnico responsável", answers_cb[-1][0])

        # Clique legítimo pelo técnico dono da solicitação (777001)
        cb_dono = SimpleNamespace(
            data=cb_data,
            from_user=SimpleNamespace(id=777001, full_name="Tecnico Campo", username="tec_campo"),
            message=SimpleNamespace(edit_text=AsyncMock(side_effect=lambda t, **kw: edits_cb.append((t, kw)))),
            bot=None,
            answer=AsyncMock(),
        )
        with patch.object(provisioning, "resolver", new=AsyncMock(return_value={"nivel": "pronto", "plano": {"classificacao": "AUTOMATICO_COM_CONFIRMACAO", "passos": []}})):
            await geo_cto_handler.handle_geo_cto_callback(cb_dono)

        self.assertEqual(len(edits_cb), 1)
        self.assertIn("CTO-SECRETA-012-01/03", edits_cb[0][0])

        # Verifica que a solicitação recebeu o `id_caixa_operador = 1312` e saiu da Revisão Assistida!
        sol = await panel.get_solicitacao(1)
        self.assertIsNotNone(sol)
        self.assertEqual(sol["cto"], "CTO-SECRETA-012-01/03")
        self.assertEqual(sol["extras"].get("id_caixa_operador"), "1312")
        self.assertNotIn("revisao_assistida", sol["extras"])

    async def test_5_admin_geo_routes_rbac_encrypted_upload_bridge_and_csp(self):
        """Valida RBAC 403 p/ operador, upload WebCrypto AEAD, Bridge API, aprovação em lote Verde e CSP."""
        app = create_app(bot=None)
        app["ixc_override"] = FakeIXCGeo()

        with patch.object(provisioning, "ixc_client", FakeIXCGeo()):
            async with TestClient(TestServer(app)) as client:
                # 1. Operador comum recebe 403 nas rotas /api/admin/geo/*
                r_op_login = await client.post(
                    "/api/auth/login",
                    json={"usuario": "operador1", "senha": "op-pass-123"},
                    headers={"X-Requested-With": "fetch"},
                )
                self.assertEqual(r_op_login.status, 200)
                op_csrf = (await r_op_login.json())["csrf_token"]

                r_op_geo = await client.get("/api/admin/geo/status", headers={"X-Requested-With": "fetch"})
                self.assertEqual(r_op_geo.status, 403)
                r_op_sync = await client.post(
                    "/api/admin/geo/kml/sync",
                    json={},
                    headers={"X-Requested-With": "fetch", "X-CSRF-Token": op_csrf},
                )
                self.assertEqual(r_op_sync.status, 403)

                # 2. Bridge externo sem chave -> 401; com chave + Envelope AEAD -> 200
                r_br_unauth = await client.post("/api/v1/kml/sync", json={"v": 1})
                self.assertEqual(r_br_unauth.status, 401)

                env_bridge = geo_crypto.encrypt_transit_envelope(SAMPLE_KML, context="geo-bridge")
                r_br_ok = await client.post(
                    "/api/v1/kml/sync",
                    json={"filename": "rede.kml", "envelope": env_bridge},
                    headers={"X-Api-Key": "bridge-secret-key-2026"},
                )
                self.assertEqual(r_br_ok.status, 200)
                br_data = await r_br_ok.json()
                self.assertEqual(br_data["modo_transito"], "AES-256-GCM")
                self.assertEqual(br_data["processadas"], 3)

                # 3. Admin autenticado: emite chave efêmera e sobe KML cifrado + aprova lote verde
                r_adm_login = await client.post(
                    "/api/auth/login",
                    json={"usuario": "admin", "senha": "admin-strong-pass"},
                    headers={"X-Requested-With": "fetch"},
                )
                self.assertEqual(r_adm_login.status, 200)
                adm_csrf = (await r_adm_login.json())["csrf_token"]
                adm_headers = {"X-Requested-With": "fetch", "X-CSRF-Token": adm_csrf}

                r_tk = await client.post("/api/admin/geo/transit-key", json={}, headers=adm_headers)
                self.assertEqual(r_tk.status, 200)
                tk = await r_tk.json()
                eph_key = base64.b64decode(tk["key_b64"])
                env_adm = geo_crypto.encrypt_transit_envelope(
                    SAMPLE_KML,
                    context="kml-upload",
                    custom_key=eph_key,
                    ticket_id=tk["ticket_id"],
                )
                r_sync_adm = await client.post(
                    "/api/admin/geo/kml/sync",
                    json={"filename": "painel.kml", "envelope": env_adm},
                    headers=adm_headers,
                )
                self.assertEqual(r_sync_adm.status, 200)
                self.assertEqual((await r_sync_adm.json())["modo_transito"], "AES-256-GCM")

                # 3b. Upload KML grande (> 2 MB bruto / > 3 MB envelope Base64) não pode dar HTTP 413
                big_chunks = [b'<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>']
                extra_meta = " ".join(["AtributoEngenhariaFTTH=ProvedorDemoFTTH"] * 8)
                for idx_big in range(4200):
                    big_chunks.append(
                        f"<Placemark><name>MPC - 2/12-{idx_big:04d}</name>"
                        f"<description>Caixa completa {idx_big:04d} {extra_meta}</description>"
                        f"<Point><coordinates>-46.33{idx_big % 9000:04d},-23.93{idx_big % 9000:04d},0</coordinates></Point></Placemark>".encode("utf-8")
                    )
                big_chunks.append(b"</Document></kml>")
                big_kml = b"".join(big_chunks)
                self.assertGreater(len(big_kml), 2_000_000)

                r_tk_big = await client.post("/api/admin/geo/transit-key", json={}, headers=adm_headers)
                tk_big = await r_tk_big.json()
                env_big = geo_crypto.encrypt_transit_envelope(
                    big_kml,
                    context="kml-upload",
                    custom_key=base64.b64decode(tk_big["key_b64"]),
                    ticket_id=tk_big["ticket_id"],
                )
                r_sync_big = await client.post(
                    "/api/admin/geo/kml/sync",
                    json={"filename": "Exportacao-KML-Completa.kml", "envelope": env_big},
                    headers=adm_headers,
                )
                self.assertEqual(r_sync_big.status, 200)
                big_data = await r_sync_big.json()
                self.assertEqual(big_data["processadas"], 4200)

                # Restaura as 3 caixas base do teste para o passo de auditoria abaixo
                r_tk_restore = await client.post("/api/admin/geo/transit-key", json={}, headers=adm_headers)
                tk_restore = await r_tk_restore.json()
                env_restore = geo_crypto.encrypt_transit_envelope(
                    SAMPLE_KML,
                    context="kml-upload",
                    custom_key=base64.b64decode(tk_restore["key_b64"]),
                    ticket_id=tk_restore["ticket_id"],
                )
                await client.post(
                    "/api/admin/geo/kml/sync",
                    json={"filename": "painel.kml", "envelope": env_restore},
                    headers=adm_headers,
                )

                # Registra 1 auditoria VERDE (25m) e 1 VERMELHA (390m)
                caixas_ram = await geo_cto._carregar_cache_espacial()
                cx0 = caixas_ram[0]
                await geo_cto.registrar_auditoria_gps(
                    solicitacao_id=1,
                    os_externa_id="OS-1",
                    telegram_user_id=777001,
                    tecnico_nome="Tecnico",
                    caixa=cx0,
                    lat_tecnico=cx0["latitude"] + 0.0001,
                    lon_tecnico=cx0["longitude"],
                )
                await geo_cto.registrar_auditoria_gps(
                    solicitacao_id=2,
                    os_externa_id="OS-2",
                    telegram_user_id=777001,
                    tecnico_nome="Tecnico",
                    caixa=cx0,
                    lat_tecnico=cx0["latitude"] + 0.0035,
                    lon_tecnico=cx0["longitude"],
                )

                r_lote = await client.post("/api/admin/geo/auditoria/aprovar-lote", json={}, headers=adm_headers)
                self.assertEqual(r_lote.status, 200)
                self.assertEqual((await r_lote.json())["aprovados_em_lote"], 1)

                r_kpis = await client.get("/api/admin/kpis?periodo=30d", headers={"X-Requested-With": "fetch"})
                self.assertEqual(r_kpis.status, 200)
                kpis_json = await r_kpis.json()
                self.assertEqual(kpis_json["auditoria_geo"]["verde"], 1)
                self.assertEqual(kpis_json["auditoria_geo"]["vermelho"], 1)
                self.assertEqual(kpis_json["auditoria_geo"]["pendentes_verde"], 0)
                self.assertEqual(kpis_json["auditoria_geo"]["pendentes_validacao"], 1)

        # 4. Conformidade estrita CSP nos arquivos HTML estáticos
        static_dir = Path(__file__).resolve().parent.parent / "web" / "static"
        for html_file in static_dir.glob("*.html"):
            txt = html_file.read_text(encoding="utf-8")
            self.assertNotIn("onclick=", txt.lower(), f"Atributo inline proibido em {html_file.name}")
            self.assertNotIn("onchange=", txt.lower(), f"Atributo inline proibido em {html_file.name}")

    def test_6_trigger_words_mapa_cto_deteccao_e_anti_ruido(self):
        """Valida trigger words de Mapa de CTOs e rejeição de falsos positivos (residência, foto, template)."""
        pol_on = {"mapa_cto_avulso_habilitado": True, "gatilhos_mapa_cto": rules.DEFAULT_POLITICAS_OPERACIONAIS["gatilhos_mapa_cto"]}
        self.assertTrue(rules.detectar_pedido_mapa_cto("mapa das CTOs, por gentileza", pol_on))
        self.assertTrue(rules.detectar_pedido_mapa_cto("Poderia me encaminhar um mapa por gentileza?", pol_on))
        self.assertTrue(rules.detectar_pedido_mapa_cto("/mapa", pol_on))
        self.assertTrue(rules.detectar_pedido_mapa_cto("Manda o mapa das caixas aí", pol_on))

        # Exclusões anti-ruído
        self.assertFalse(rules.detectar_pedido_mapa_cto("Segue foto do mapa do drop", pol_on))
        self.assertFalse(rules.detectar_pedido_mapa_cto("Poderia mandar o mapa com localização da residência?", pol_on))
        self.assertFalse(rules.detectar_pedido_mapa_cto("Verificar última baixa e mapa", pol_on))
        self.assertFalse(rules.detectar_pedido_mapa_cto("Instalação\nCliente: João\nCTO: 10\nPorta: 1\nMac: ABCD\nTaxa: isento", pol_on))

        pol_off = {"mapa_cto_avulso_habilitado": False, "gatilhos_mapa_cto": ["mapa das ctos"]}
        self.assertFalse(rules.detectar_pedido_mapa_cto("mapa das CTOs, por gentileza", pol_off))

    async def test_7_fluxo_telegram_mapa_avulso_texto_depois_gps_com_auto_exclusao(self):
        """Texto-gatilho -> pede localização -> recebe GPS -> envia PNG sem botões e apaga o aviso."""
        await geo_cto.sincronizar_kml(SAMPLE_KML, ixc_client=FakeIXCGeo())
        fake_bot = SimpleNamespace(delete_message=AsyncMock())
        prompts = []

        async def fake_reply_prompt(txt, **kwargs):
            prompts.append((txt, kwargs))
            return SimpleNamespace(chat=SimpleNamespace(id=777001), message_id=910)

        msg_trig = SimpleNamespace(
            chat=SimpleNamespace(id=777001, type="private"),
            message_id=901,
            from_user=SimpleNamespace(id=777001, full_name="Tecnico Campo", username="tec_campo"),
            text="mapa das CTOs, por gentileza",
            reply_to_message=None,
            bot=fake_bot,
            reply=fake_reply_prompt,
        )
        await onu_handler.handle_onu_message(msg_trig)
        self.assertEqual(len(prompts), 1)
        self.assertIn("Localização atual", prompts[0][0])

        photos = []
        msg_loc = SimpleNamespace(
            chat=SimpleNamespace(id=777001, type="private"),
            message_id=902,
            text=None,
            from_user=SimpleNamespace(id=777001, full_name="Tecnico Campo", username="tec_campo"),
            location=SimpleNamespace(latitude=-23.550515, longitude=-46.633305, horizontal_accuracy=7.0),
            bot=fake_bot,
            reply_photo=AsyncMock(side_effect=lambda **kw: photos.append(kw)),
            reply=AsyncMock(),
        )
        with patch("services.geo_map._baixar_tile_osm", new=AsyncMock(return_value=None)):
            await onu_handler.handle_onu_location(msg_loc)

        self.assertEqual(len(photos), 1)
        self.assertTrue(photos[0]["photo"].data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIsNone(photos[0]["reply_markup"])
        fake_bot.delete_message.assert_awaited_once_with(777001, 910)

    async def test_8_fluxo_telegram_mapa_avulso_ordem_inversa_e_reply(self):
        """Localização enviada antes do texto-gatilho ou via reply gera PNG imediato sem aviso intermediário."""
        await geo_cto.sincronizar_kml(SAMPLE_KML, ixc_client=FakeIXCGeo())
        fake_bot = SimpleNamespace(delete_message=AsyncMock())

        # 1) Ordem inversa: GPS recente primeiro (no canal de validação), depois frase-gatilho
        msg_loc = SimpleNamespace(
            chat=SimpleNamespace(id=777001, type="private"),
            message_id=920,
            text=None,
            from_user=SimpleNamespace(id=777001, full_name="Tecnico Campo", username="tec_campo"),
            location=SimpleNamespace(latitude=-23.550515, longitude=-46.633305, horizontal_accuracy=5.0),
            bot=fake_bot,
            reply_photo=AsyncMock(),
            reply=AsyncMock(),
        )
        await onu_handler.handle_onu_location(msg_loc)

        photos_inv = []
        msg_trig = SimpleNamespace(
            chat=SimpleNamespace(id=777001, type="private"),
            message_id=921,
            from_user=SimpleNamespace(id=777001, full_name="Tecnico Campo", username="tec_campo"),
            text="mapa das CTOs, por gentileza",
            reply_to_message=None,
            bot=fake_bot,
            reply_photo=AsyncMock(side_effect=lambda **kw: photos_inv.append(kw)),
            reply=AsyncMock(),
        )
        with patch("services.geo_map._baixar_tile_osm", new=AsyncMock(return_value=None)):
            await onu_handler.handle_onu_message(msg_trig)
        self.assertEqual(len(photos_inv), 1)
        self.assertIsNone(photos_inv[0]["reply_markup"])
        self.assertIn('https://www.google.com/maps?q=-23.5505', photos_inv[0]["caption"])
        self.assertIn('<a href="https://www.google.com/maps?q=', photos_inv[0]["caption"])
        link_helper = await geo_cto.buscar_link_maps_cto_html("CTO-SECRETA-012-01/03")
        self.assertIn('<a href="https://www.google.com/maps?q=-23.550520,-46.633309">CTO-SECRETA-012-01/03</a>', link_helper)

        # 2) Reply direto em mensagem com localização (mesmo sem anexo recente em cache)
        onu_handler._anexos_recentes_por_tecnico.clear()
        photos_rep = []
        msg_rep = SimpleNamespace(
            chat=SimpleNamespace(id=777001, type="private"),
            message_id=922,
            from_user=SimpleNamespace(id=777001, full_name="Tecnico Campo", username="tec_campo"),
            text="/mapa",
            reply_to_message=SimpleNamespace(
                location=SimpleNamespace(latitude=-23.550515, longitude=-46.633305, horizontal_accuracy=9.0)
            ),
            bot=fake_bot,
            reply_photo=AsyncMock(side_effect=lambda **kw: photos_rep.append(kw)),
            reply=AsyncMock(),
        )
        with patch("services.geo_map._baixar_tile_osm", new=AsyncMock(return_value=None)):
            await onu_handler.handle_onu_message(msg_rep)
        self.assertEqual(len(photos_rep), 1)
        self.assertTrue(photos_rep[0]["photo"].data.startswith(b"\x89PNG\r\n\x1a\n"))

    async def test_9_preview_mapa_web_rbac_contexto_e_politicas(self):
        """Valida camada de contexto no PNG, rotas de preview na Fila/Auditoria Geo e hot-reload de gatilhos."""
        await geo_cto.sincronizar_kml(SAMPLE_KML, ixc_client=FakeIXCGeo())

        # Com limite=1, a busca retorna 1 principal e as demais em caixas_contexto
        busca_ctx = await geo_cto.buscar_caixas_proximas(-23.550515, -46.633305, limite=1, incluir_contexto=True)
        self.assertEqual(len(busca_ctx["caixas"]), 1)
        self.assertGreaterEqual(len(busca_ctx["caixas_contexto"]), 1)

        from services.templates import ServicoData
        dados_sol = ServicoData(
            tipo="instalacao",
            rotulo="Instalação",
            habilitado=True,
            nome="Cliente Preview Mapa",
            cto="CTO-SECRETA-012-01/03",
            porta="04",
            mac4="E6C0",
            extras={"latitude": "-23.550515", "longitude": "-46.633305", "precisao_gps_metros": "8.0"},
        )
        sid = await panel.criar_solicitacao(-1001, 700, 777001, "Caio", dados_sol)

        caixas_ram = await geo_cto._carregar_cache_espacial()
        aud_res = await geo_cto.registrar_auditoria_gps(
            solicitacao_id=sid,
            os_externa_id="OS-PREV-1",
            telegram_user_id=777001,
            tecnico_nome="Tecnico",
            caixa=caixas_ram[0],
            lat_tecnico=-23.550515,
            lon_tecnico=-46.633305,
        )
        aud_id = aud_res["auditoria_id"]

        app = create_app(bot=None)
        app["ixc_override"] = FakeIXCGeo()
        with patch("services.geo_map._baixar_tile_osm", new=AsyncMock(return_value=None)):
            async with TestClient(TestServer(app)) as client:
                # Operador: pode ver mapa da solicitação na Fila (200), mas recebe 403 na auditoria admin
                r_op = await client.post(
                    "/api/auth/login",
                    json={"usuario": "operador1", "senha": "op-pass-123"},
                    headers={"X-Requested-With": "fetch"},
                )
                self.assertEqual(r_op.status, 200)

                r_sol_op = await client.get(f"/api/solicitacoes/{sid}/mapa.png")
                self.assertEqual(r_sol_op.status, 200)
                self.assertEqual(r_sol_op.content_type, "image/png")
                self.assertTrue((await r_sol_op.read()).startswith(b"\x89PNG\r\n\x1a\n"))

                r_aud_op = await client.get(f"/api/admin/geo/auditoria/{aud_id}/mapa.png")
                self.assertEqual(r_aud_op.status, 403)

                # Admin: acessa mapa da auditoria (200) e salva gatilhos de mapa em /api/sistema/politicas
                r_adm = await client.post(
                    "/api/auth/login",
                    json={"usuario": "admin", "senha": "admin-strong-pass"},
                    headers={"X-Requested-With": "fetch"},
                )
                self.assertEqual(r_adm.status, 200)
                adm_csrf = (await r_adm.json())["csrf_token"]
                adm_headers = {"X-Requested-With": "fetch", "X-CSRF-Token": adm_csrf}

                r_aud_adm = await client.get(f"/api/admin/geo/auditoria/{aud_id}/mapa.png")
                self.assertEqual(r_aud_adm.status, 200)
                self.assertEqual(r_aud_adm.content_type, "image/png")
                self.assertTrue((await r_aud_adm.read()).startswith(b"\x89PNG\r\n\x1a\n"))

                orig_rules_txt = rules.RULES_PATH.read_text(encoding="utf-8")
                try:
                    r_pol = await client.post(
                        "/api/sistema/politicas",
                        json={
                            "mapa_cto_avulso_habilitado": True,
                            "gatilhos_mapa_cto": ["mapa das ctos", "ver caixas"],
                        },
                        headers=adm_headers,
                    )
                    self.assertEqual(r_pol.status, 200)
                    pol_json = await r_pol.json()
                    self.assertIn("ver caixas", pol_json["politicas"]["gatilhos_mapa_cto"])
                    self.assertTrue(rules.detectar_pedido_mapa_cto("preciso ver caixas aqui"))
                finally:
                    rules.RULES_PATH.write_text(orig_rules_txt, encoding="utf-8")
                    rules._cache["mtime"] = None
                    rules._cache["data"] = None

    async def test_10_osrm_street_routing_and_tight_zoom_framing(self):
        """Valida rota pelas ruas via OSRM mockado e enquadramento ampliado (zoom 19 + crop_scale)."""
        from services import geo_map
        caixas = [
            {"id": 1, "codigo_erp": "CTO-1", "latitude": -23.55035, "longitude": -46.63315, "distancia_metros": 22.0, "compativel_pon": False},
            {"id": 2, "codigo_erp": "CTO-2", "latitude": -23.55080, "longitude": -46.63375, "distancia_metros": 65.0, "compativel_pon": False},
        ]
        zoom, _, _, crop_scale = geo_map._escolher_zoom_e_centro(-23.55052, -46.63331, caixas)
        self.assertEqual(zoom, 18)
        self.assertEqual(crop_scale, 1.0)

        fake_resp = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "routes": [{
                    "distance": 48.5,
                    "geometry": {"coordinates": [[-46.63331, -23.55052], [-46.63315, -23.55052], [-46.63315, -23.55035]]},
                }]
            },
        )
        fake_client = SimpleNamespace(get=AsyncMock(return_value=fake_resp))
        pts, dist_rua = await geo_map._buscar_rota_rua_osrm(
            fake_client, asyncio.Semaphore(2), -23.55052, -46.63331, -23.55035, -46.63315
        )
        self.assertEqual(dist_rua, 48.5)
        self.assertGreaterEqual(len(pts), 4)

        with patch("services.geo_map._baixar_tile_osm", new=AsyncMock(return_value=None)), \
             patch("services.geo_map._buscar_rota_rua_osrm", new=AsyncMock(return_value=(pts, dist_rua))):
            png = await geo_map.gerar_mapa_ctos_png(
                lat_tecnico=-23.55052,
                lon_tecnico=-46.63331,
                caixas=caixas,
                modo_interativo=False,
                permitir_rede=True,
            )
        self.assertIsNotNone(png)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
