"""Testes unitários do Modo Validação (chat privado whitelist e grupo fechado de validação)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from config import settings
from database import connection, panel
from handlers import onu_handler


def _make_message(*, chat_id: int, chat_type: str, user_id: int, text: str, message_id: int = 1):
    msg = SimpleNamespace(
        chat=SimpleNamespace(id=chat_id, type=chat_type),
        from_user=SimpleNamespace(
            id=user_id,
            full_name="Validador QA",
            username="validador_qa",
            mention_html=lambda: "<b>Validador</b>",
        ),
        message_id=message_id,
        text=text,
        reply=AsyncMock(),
    )
    return msg


class TestValidationMode(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._orig_db = settings.DATABASE_PATH
        self._orig_grp = settings.TELEGRAM_GROUP_ID
        self._orig_val_grp = settings.TELEGRAM_VALIDATION_GROUP_ID
        self._orig_val_users = settings.TELEGRAM_VALIDATION_USERS
        self._tmp = tempfile.TemporaryDirectory()
        settings.DATABASE_PATH = str(Path(self._tmp.name) / "val_test.db")
        settings.TELEGRAM_GROUP_ID = "-100999999"
        settings.TELEGRAM_VALIDATION_GROUP_ID = "-100888888"
        settings.TELEGRAM_VALIDATION_USERS = "555111"
        await connection.init_db()

    async def asyncTearDown(self):
        settings.DATABASE_PATH = self._orig_db
        settings.TELEGRAM_GROUP_ID = self._orig_grp
        settings.TELEGRAM_VALIDATION_GROUP_ID = self._orig_val_grp
        settings.TELEGRAM_VALIDATION_USERS = self._orig_val_users
        self._tmp.cleanup()

    async def test_privado_usuario_autorizado_cria_solicitacao_validacao(self):
        msg = _make_message(
            chat_id=555111,
            chat_type="private",
            user_id=555111,
            text="Instalação\n\nCliente Demo A\n\nCTO: 54\nPorta: 14\nMac: E6C0\nTaxa: isento",
            message_id=401,
        )
        with patch.object(onu_handler, "get_tecnico_by_telegram_id", AsyncMock(return_value=None)), \
             patch.object(onu_handler.provisioning, "preparar", AsyncMock(return_value={})):
            await onu_handler.handle_onu_message(msg)

        sols = await panel.list_solicitacoes("PENDENTE")
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0]["chat_id"], "555111")
        self.assertEqual(sols[0]["extras"].get("validacao"), "1")
        self.assertEqual(sols[0]["extras"].get("canal_validacao"), "privado_validacao")
        msg.reply.assert_awaited_once()
        self.assertIn("MODO VALIDAÇÃO", msg.reply.await_args.args[0])

    async def test_privado_usuario_nao_autorizado_ignorado(self):
        msg = _make_message(
            chat_id=999888,
            chat_type="private",
            user_id=999888,
            text="Instalação\n\nCliente Qualquer\nCTO: 10\nPorta: 1\nMac: ABCD",
            message_id=402,
        )
        await onu_handler.handle_onu_message(msg)
        sols = await panel.list_solicitacoes("PENDENTE")
        self.assertEqual(len(sols), 0)
        msg.reply.assert_not_awaited()

    async def test_grupo_validacao_cria_solicitacao_marcada(self):
        msg = _make_message(
            chat_id=-100888888,
            chat_type="supergroup",
            user_id=555111,
            text="Instalação\n\nCliente Demo Bancada\nCTO: 54\nPorta: 02\nMac: ACE0",
            message_id=403,
        )
        with patch.object(onu_handler, "get_tecnico_by_telegram_id", AsyncMock(return_value=None)), \
             patch.object(onu_handler.provisioning, "preparar", AsyncMock(return_value={})):
            await onu_handler.handle_onu_message(msg)

        sols = await panel.list_solicitacoes("PENDENTE")
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0]["chat_id"], "-100888888")
        self.assertEqual(sols[0]["extras"].get("validacao"), "1")
        self.assertEqual(sols[0]["extras"].get("canal_validacao"), "grupo_validacao")

    async def test_ping_responde_pong_em_ms_sem_poluir_fila_ou_feed(self):
        sent_mock = SimpleNamespace(edit_text=AsyncMock())
        for variante in ("ping", "PING", "/ping", "/ping@CopBot"):
            msg = _make_message(
                chat_id=-100999999,
                chat_type="supergroup",
                user_id=777001,
                text=variante,
                message_id=501,
            )
            msg.reply = AsyncMock(return_value=sent_mock)
            await onu_handler.handle_onu_message(msg)
            msg.reply.assert_awaited_once()
            txt_resp = msg.reply.await_args.args[0]
            self.assertIn("pong!", txt_resp)
            self.assertIn("ms", txt_resp)

        # Não deve criar solicitação nem sujar o feed de mensagens nem amostras de aprendizado
        sols = await panel.list_solicitacoes("PENDENTE")
        msgs = await panel.list_mensagens()
        self.assertEqual(len(sols), 0)
        self.assertEqual(len(msgs), 0)
        self.assertGreaterEqual(sent_mock.edit_text.await_count, 1)
        self.assertIn("Telegram API:", sent_mock.edit_text.await_args.args[0])

    async def test_ping_privado_usuario_desconhecido_ignorado(self):
        msg = _make_message(
            chat_id=999888,
            chat_type="private",
            user_id=999888,
            text="ping",
            message_id=502,
        )
        with patch.object(onu_handler, "get_tecnico_by_telegram_id", AsyncMock(return_value=None)):
            await onu_handler.handle_onu_message(msg)
        msg.reply.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
