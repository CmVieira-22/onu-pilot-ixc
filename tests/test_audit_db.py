import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from config import settings
from database.connection import init_db, get_db
from database import panel


class TestAuditDB(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = settings.DATABASE_PATH
        self.db_file = Path(self._tmpdir.name) / "test_onu_bot.db"
        settings.DATABASE_PATH = str(self.db_file)
        await init_db()

    async def asyncTearDown(self):
        settings.DATABASE_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_mascarar_dados_sensiveis(self):
        # CPF formatado e não formatado em string
        texto = "Cliente CPF 123.456.789-99 e técnico 98765432100 com token=segredo123"
        mascarado = panel.mascarar_dados_sensiveis(texto)
        self.assertIn("123.***.***-99", mascarado)
        self.assertIn("987.***.***-00", mascarado)
        self.assertNotIn("456.789", mascarado)
        self.assertNotIn("654321", mascarado)
        self.assertNotIn("segredo123", mascarado)

        # Dict com chaves sensíveis e CPF
        payload = {
            "cliente": "JOAO DA SILVA",
            "cpf": "11122233344",
            "cnpj_cpf": "555.666.777-88",
            "token": "abc-secret-token",
            "senha": "my-password",
            "password": "pw2",
            "Authorization": "Basic dXNlcjpwYXNz",
            "nested": {
                "api_key": "key123",
                "observacao": "CPF do titular: 12345678901",
                "mac": "485754430000ACE0",
            },
        }
        res = panel.mascarar_dados_sensiveis(payload)
        self.assertEqual(res["cpf"], "111.***.***-44")
        self.assertEqual(res["cnpj_cpf"], "555.***.***-88")
        self.assertEqual(res["token"], "***")
        self.assertEqual(res["senha"], "***")
        self.assertEqual(res["password"], "***")
        self.assertEqual(res["Authorization"], "***")
        self.assertEqual(res["nested"]["api_key"], "***")
        self.assertIn("123.***.***-01", res["nested"]["observacao"])
        # Serial de 16 caracteres hex não deve ser mascarado como CPF
        self.assertEqual(res["nested"]["mac"], "485754430000ACE0")

    async def test_auditoria_imutabilidade_triggers(self):
        row_id = await panel.add_auditoria(
            evento="TESTE_EVENTO",
            solicitacao_id=1,
            ator="operador1",
            detalhe="Detalhe inicial",
            antes={"porta": "1"},
            depois={"porta": "2"},
            modo="SIMULADO",
            correlation_id="corr-001",
        )
        self.assertGreaterEqual(row_id, 1)

        async with get_db() as conn:
            with self.assertRaises((sqlite3.IntegrityError, sqlite3.OperationalError)):
                await conn.execute(
                    "UPDATE auditoria SET detalhe = 'adulterado' WHERE id = ?",
                    (row_id,),
                )

            with self.assertRaises((sqlite3.IntegrityError, sqlite3.OperationalError)):
                await conn.execute("DELETE FROM auditoria WHERE id = ?", (row_id,))

    async def test_auditoria_cadeia_hashes_e_mascaramento(self):
        id1 = await panel.add_auditoria(
            evento="PASSO_1",
            solicitacao_id=10,
            ator="admin",
            detalhe="CPF 123.456.789-01 autorizado",
            antes={"cpf": "12345678901", "token": "tok_secreto"},
            depois={"status": "A", "senha": "123"},
            modo="SIMULADO",
            correlation_id="c-10",
        )
        id2 = await panel.add_auditoria(
            evento="PASSO_2",
            solicitacao_id=10,
            ator="admin",
            detalhe="Login formatado",
            antes={"login": "antigo"},
            depois={"login": "2/13/485754430000ACE0"},
            modo="REAL",
            correlation_id="c-10",
        )
        self.assertGreater(id2, id1)

        logs = await panel.list_auditoria(10)
        self.assertEqual(len(logs), 2)
        # Ordem DESC no list_auditoria
        log2, log1 = logs[0], logs[1]
        self.assertEqual(log1["hash_anterior"], "GENESIS")
        self.assertEqual(log2["hash_anterior"], log1["hash_atual"])
        self.assertIn("123.***.***-01", log1["detalhe"])
        self.assertNotIn("tok_secreto", log1["antes_json"] or "")
        self.assertIn("***", log1["antes_json"] or "")

        verif = await panel.verificar_integridade_auditoria()
        self.assertEqual(
            verif, {"integro": True, "total_verificados": 2, "falha_id": None}
        )

        # Simula quebra de integridade inserindo registro com hash inválido
        async with get_db() as conn:
            await conn.execute(
                """INSERT INTO auditoria
                   (evento, solicitacao_id, ator, detalhe, hash_anterior, hash_atual)
                   VALUES ('ADULTERADO', 10, 'hacker', 'x', ?, 'hash_invalido')""",
                (log2["hash_atual"],),
            )
            await conn.commit()

        verif_falha = await panel.verificar_integridade_auditoria()
        self.assertFalse(verif_falha["integro"])
        self.assertEqual(verif_falha["total_verificados"], 2)
        self.assertIsNotNone(verif_falha["falha_id"])

    async def test_criar_solicitacao_idempotente(self):
        dados = SimpleNamespace(
            tipo="instalacao",
            nome="MARIA TESTE",
            cto="CTO-01",
            porta="3",
            mac4="ACE0",
            taxa="Grátis",
            extras={"latitude": -23.96},
        )
        sid1 = await panel.criar_solicitacao("-10012345", 777, 999, "Tecnico 1", dados)
        sid2 = await panel.criar_solicitacao(-10012345, "777", 999, "Tecnico 1", dados)

        self.assertEqual(sid1, sid2)
        todas = await panel.list_solicitacoes()
        self.assertEqual(len(todas), 1)

    async def test_solicitacao_passos_crud_e_claim(self):
        dados = SimpleNamespace(
            tipo="instalacao",
            nome="CARLOS TESTE",
            cto="P01-01",
            porta="1",
            mac4="1234",
            taxa=None,
            extras={},
        )
        sid = await panel.criar_solicitacao("-1001", 101, 50, "Tec", dados)

        passos_iniciais = [
            {
                "ordem": 1,
                "codigo": "ATIVAR_CONTRATO",
                "titulo": "Ativar pré-contrato",
                "modo": "CONFIRMAR",
                "destrutivo": True,
                "status": "PENDENTE",
            },
            {
                "ordem": 2,
                "codigo": "PREENCHER_CLIENTE_FIBRA",
                "titulo": "Preencher dados de fibra",
                "modo": "AUTO",
                "destrutivo": False,
                "status": "PENDENTE",
            },
        ]
        await panel.salvar_passos_solicitacao(sid, passos_iniciais)

        passos = await panel.listar_passos_solicitacao(sid)
        self.assertEqual(len(passos), 2)
        self.assertEqual(passos[0]["codigo"], "ATIVAR_CONTRATO")
        self.assertTrue(passos[0]["destrutivo"])
        self.assertEqual(passos[0]["status"], "PENDENTE")
        self.assertEqual(passos[1]["codigo"], "PREENCHER_CLIENTE_FIBRA")
        self.assertFalse(passos[1]["destrutivo"])

        await panel.atualizar_passo_solicitacao(
            sid,
            codigo="ATIVAR_CONTRATO",
            status="CONCLUIDO",
            antes={"status": "P", "cpf": "12345678901"},
            depois={"status": "A", "cpf": "12345678901"},
            detalhe="Ativado com sucesso",
        )

        passos_atualizados = await panel.listar_passos_solicitacao(sid)
        p1 = passos_atualizados[0]
        self.assertEqual(p1["status"], "CONCLUIDO")
        self.assertEqual(p1["antes"]["status"], "P")
        self.assertEqual(p1["antes"]["cpf"], "123.***.***-01")
        self.assertEqual(p1["depois"]["status"], "A")
        self.assertEqual(p1["detalhe"], "Ativado com sucesso")

        # Testa transições atômicas de claim_solicitacao
        ok1 = await panel.claim_solicitacao(
            sid, ("PENDENTE", "PLANEJADA"), "PROCESSANDO", "op1"
        )
        self.assertTrue(ok1)

        # Segunda tentativa de claim quando já está PROCESSANDO deve falhar
        ok2 = await panel.claim_solicitacao(
            sid, ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"), "PROCESSANDO", "op2"
        )
        self.assertFalse(ok2)

        # Transiciona para FALHA_PARCIAL e retoma via claim_solicitacao
        await panel.finalizar_solicitacao(sid, "FALHA_PARCIAL", "Erro no passo 2")
        ok3 = await panel.claim_solicitacao(
            sid, ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"), "PROCESSANDO", "op1"
        )
        self.assertTrue(ok3)


if __name__ == "__main__":
    unittest.main()
