import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from services.templates import ServicoData, parse_servico
from handlers import onu_handler


class TestInstalacaoTemplates(unittest.TestCase):
    def test_instalacao_padrao_com_serial_completo(self):
        msg = """Instalação
        Nome do titular: JOAO CARLOS DA SILVA
        CTO: CTO-01
        Porta: 5
        GPON: 485754430000ACE0
        Taxa: Isento
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertIsInstance(res, ServicoData)
        self.assertEqual(res.tipo, "instalacao")
        self.assertEqual(res.rotulo, "Instalação")
        self.assertTrue(res.habilitado)
        self.assertEqual(res.nome, "JOAO CARLOS DA SILVA")
        self.assertEqual(res.cto, "CTO-01")
        self.assertEqual(res.porta, "05")
        self.assertEqual(res.mac4, "ACE0")
        self.assertEqual(res.taxa, "Isento")
        self.assertEqual(res.extras.get("serial"), "485754430000ACE0")
        self.assertEqual(res.faltando, [])

    def test_instalacao_varios_formatos_cto_porta_gpon(self):
        msg = """Serviço: Instalação
        Maria Fernanda Souza
        Caixa FTTH: CTO-12 Porta 08
        MAC ONU: AA:BB:CC:DD:1A:2B
        Patrimônio: 998877
        Endereço: Rua das Flores, 123
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.tipo, "instalacao")
        self.assertEqual(res.nome, "Maria Fernanda Souza")
        self.assertEqual(res.cto, "CTO-12")
        self.assertEqual(res.porta, "08")
        self.assertEqual(res.mac4, "1A2B")
        self.assertEqual(res.extras.get("serial"), "AABBCCDD1A2B")
        self.assertEqual(res.extras.get("patrimonio"), "998877")
        self.assertEqual(res.extras.get("endereco"), "Rua das Flores, 123")
        self.assertEqual(res.faltando, [])

    def test_instalacao_serial_alfanumerico_vendor(self):
        msg = """Instalação
        Cliente: Pedro Henrique Lima
        Número da CTO: 105
        Porta da CTO: 12
        Serial: FHTT12349F0A
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.tipo, "instalacao")
        self.assertEqual(res.nome, "Pedro Henrique Lima")
        self.assertEqual(res.cto, "105")
        self.assertEqual(res.porta, "12")
        self.assertEqual(res.mac4, "9F0A")
        self.assertEqual(res.extras.get("serial"), "FHTT12349F0A")
        self.assertEqual(res.faltando, [])


class TestTrocaEquipamentoTemplates(unittest.TestCase):
    def test_troca_equipamento_instalado_retirado_serial_completo(self):
        msg = """Troca de equipamento
        Titular: Roberto Alves
        CTO: 44
        Porta: 03
        Instalado: 485754430000ACE0
        Retirado: 54504C4711223344
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.tipo, "troca_equipamento")
        self.assertEqual(res.nome, "Roberto Alves")
        self.assertEqual(res.cto, "44")
        self.assertEqual(res.porta, "03")
        self.assertEqual(res.mac4, "ACE0")
        self.assertEqual(res.extras.get("mac4_novo"), "ACE0")
        self.assertEqual(res.extras.get("serial_novo"), "485754430000ACE0")
        self.assertEqual(res.extras.get("serial"), "485754430000ACE0")
        self.assertEqual(res.extras.get("mac4_antigo"), "3344")
        self.assertEqual(res.extras.get("serial_antigo"), "54504C4711223344")
        self.assertEqual(res.faltando, [])

    def test_troca_equipamento_linha_compacta(self):
        msg = """Troca de ONU
        Ana Paula Ribeiro
        Instalado 485754430000ACE0 / Retirado 54504C4711223344
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.tipo, "troca_equipamento")
        self.assertEqual(res.nome, "Ana Paula Ribeiro")
        self.assertEqual(res.mac4, "ACE0")
        self.assertEqual(res.extras.get("mac4_novo"), "ACE0")
        self.assertEqual(res.extras.get("serial_novo"), "485754430000ACE0")
        self.assertEqual(res.extras.get("mac4_antigo"), "3344")
        self.assertEqual(res.extras.get("serial_antigo"), "54504C4711223344")
        self.assertEqual(res.faltando, [])

    def test_troca_equipamento_apenas_4_digitos(self):
        msg = """Troca de equipamento
        Nome: Lucas Martins
        Instalado: ACE0
        Retirado: 3344
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.tipo, "troca_equipamento")
        self.assertEqual(res.nome, "Lucas Martins")
        self.assertEqual(res.mac4, "ACE0")
        self.assertEqual(res.extras.get("mac4_novo"), "ACE0")
        self.assertEqual(res.extras.get("mac4_antigo"), "3344")
        self.assertNotIn("serial_novo", res.extras)
        self.assertNotIn("serial_antigo", res.extras)
        self.assertEqual(res.faltando, [])

    def test_troca_equipamento_variacoes_rotulos(self):
        pares = [
            ("ONU nova: 54504C47C30EBEEF", "ONU antiga: 54504C471122CAFE"),
            ("MAC novo: 54504C47C30EBEEF", "MAC antigo: 54504C471122CAFE"),
            ("GPON novo: 54504C47C30EBEEF", "GPON antigo: 54504C471122CAFE"),
        ]
        for linha_novo, linha_antigo in pares:
            with self.subTest(linha_novo=linha_novo):
                msg = f"""Serviço: Troca de equipamento
                Cliente: Tecnico Demo
                {linha_novo}
                {linha_antigo}
                """
                res = parse_servico(msg)
                self.assertIsNotNone(res)
                self.assertEqual(res.tipo, "troca_equipamento")
                self.assertEqual(res.mac4, "BEEF")
                self.assertEqual(res.extras.get("mac4_novo"), "BEEF")
                self.assertEqual(res.extras.get("serial_novo"), "54504C47C30EBEEF")
                self.assertEqual(res.extras.get("mac4_antigo"), "CAFE")
                self.assertEqual(res.extras.get("serial_antigo"), "54504C471122CAFE")


class TestCoordenadasELocalizacao(unittest.TestCase):
    def test_coordenadas_texto_direto(self):
        msg = """Instalação
        Cliente: Juliana Costa
        CTO: 18
        Porta: 04
        GPON: 4455
        Localização: -23.550521, -46.633308
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.extras.get("latitude"), "-23.550521")
        self.assertEqual(res.extras.get("longitude"), "-46.633308")

    def test_coordenadas_google_maps_arroba(self):
        msg = """Instalação
        Juliana Costa
        CTO 18
        Porta 4
        MAC 4455
        https://www.google.com/maps/place/SaoPaulo/@-23.550521,-46.633308,17z/data=!3m1!4b1
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.extras.get("latitude"), "-23.550521")
        self.assertEqual(res.extras.get("longitude"), "-46.633308")

    def test_coordenadas_google_maps_query_param(self):
        msg = """Instalação
        Juliana Costa
        CTO 18
        Porta 4
        MAC 4455
        https://maps.google.com/?q=-23.550521,-46.633308
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.extras.get("latitude"), "-23.550521")
        self.assertEqual(res.extras.get("longitude"), "-46.633308")


class TestCamposFaltandoERuido(unittest.TestCase):
    def test_instalacao_campos_obrigatorios_faltando(self):
        msg = """Instalação
        CTO: 22
        GPON: ACE0
        """
        res = parse_servico(msg)
        self.assertIsNotNone(res)
        self.assertEqual(res.tipo, "instalacao")
        self.assertIn("nome", res.faltando)
        self.assertIn("porta", res.faltando)
        self.assertNotIn("mac4", res.faltando)

    def test_rejeicao_ruido_conversa(self):
        self.assertIsNone(parse_servico(""))
        self.assertIsNone(parse_servico("Bom dia pessoal, alguém pode verificar a OLT 1?"))
        self.assertIsNone(parse_servico("Instalação finalizada com sucesso, obrigado!"))


class TestOnuHandlerCorrelation(unittest.IsolatedAsyncioTestCase):
    async def test_correlacao_pino_e_foto_com_texto_em_10_minutos(self):
        onu_handler._anexos_recentes_por_tecnico.clear()
        tid = 777123
        chat = SimpleNamespace(id=-100999, type="supergroup")
        user = SimpleNamespace(
            id=tid,
            full_name="Técnico Caio",
            username="caio_tec",
            mention_html=lambda: "@caio_tec",
        )

        msg_loc = SimpleNamespace(
            chat=chat,
            message_id=101,
            from_user=user,
            location=SimpleNamespace(latitude=-23.550521, longitude=-46.633308),
        )
        msg_photo = SimpleNamespace(
            chat=chat,
            message_id=102,
            from_user=user,
            photo=[SimpleNamespace(file_id="small_id"), SimpleNamespace(file_id="foto_cto_hd_123")],
            caption=None,
        )
        msg_text = SimpleNamespace(
            chat=chat,
            message_id=103,
            from_user=user,
            text="Instalação\nCliente: Fernanda Lima\nCTO: 15\nPorta: 02\nGPON: 485754430000ACE0",
            reply=AsyncMock(),
        )

        with (
            patch.object(onu_handler.settings, "TELEGRAM_GROUP_ID", "-100999"),
            patch.object(onu_handler.panel, "add_mensagem", new=AsyncMock()),
            patch.object(onu_handler.panel, "add_auditoria", new=AsyncMock()),
            patch.object(onu_handler.panel, "criar_solicitacao", new=AsyncMock(return_value=42)) as mock_criar,
            patch.object(
                onu_handler,
                "get_tecnico_by_telegram_id",
                new=AsyncMock(return_value={"nome": "Tecnico Demo", "ativo": True, "ixc_id": 10, "permissao": True}),
            ),
            patch.object(onu_handler.provisioning, "preparar", new=AsyncMock()),
        ):
            await onu_handler.handle_onu_location(msg_loc)
            await onu_handler.handle_onu_photo(msg_photo)

            self.assertIn(tid, onu_handler._anexos_recentes_por_tecnico)
            cache = onu_handler._anexos_recentes_por_tecnico[tid]
            self.assertEqual(cache["latitude"], "-23.550521")
            self.assertEqual(cache["longitude"], "-46.633308")
            self.assertEqual(cache["foto_file_id"], "foto_cto_hd_123")

            await onu_handler.handle_onu_message(msg_text)

            self.assertEqual(mock_criar.await_count, 1)
            dados_enviados = mock_criar.call_args.args[4]
            self.assertEqual(dados_enviados.extras["latitude"], "-23.550521")
            self.assertEqual(dados_enviados.extras["longitude"], "-46.633308")
            self.assertEqual(dados_enviados.extras["foto_file_id"], "foto_cto_hd_123")

    async def test_foto_com_caption_aciona_solicitacao_direto(self):
        onu_handler._anexos_recentes_por_tecnico.clear()
        tid = 888456
        chat = SimpleNamespace(id=-100999, type="supergroup")
        user = SimpleNamespace(
            id=tid,
            full_name="Técnico João",
            username="joao_tec",
            mention_html=lambda: "@joao_tec",
        )

        onu_handler._salvar_anexo_recente(tid, latitude="-23.950000", longitude="-46.440000")

        msg_photo_caption = SimpleNamespace(
            chat=chat,
            message_id=201,
            from_user=user,
            photo=[SimpleNamespace(file_id="foto_serial_999")],
            caption="Troca de equipamento\nCliente: Marcos Silva\nInstalado: 485754430000ACE0\nRetirado: 54504C4711223344",
            reply=AsyncMock(),
        )

        with (
            patch.object(onu_handler.settings, "TELEGRAM_GROUP_ID", "-100999"),
            patch.object(onu_handler.panel, "add_mensagem", new=AsyncMock()),
            patch.object(onu_handler.panel, "add_auditoria", new=AsyncMock()),
            patch.object(onu_handler.panel, "criar_solicitacao", new=AsyncMock(return_value=99)) as mock_criar,
            patch.object(
                onu_handler,
                "get_tecnico_by_telegram_id",
                new=AsyncMock(return_value={"nome": "João", "ativo": True, "ixc_id": 11, "permissao": True}),
            ),
            patch.object(onu_handler.provisioning, "preparar", new=AsyncMock()),
        ):
            await onu_handler.handle_onu_photo(msg_photo_caption)

            self.assertEqual(mock_criar.await_count, 1)
            dados_enviados = mock_criar.call_args.args[4]
            self.assertEqual(dados_enviados.tipo, "troca_equipamento")
            self.assertEqual(dados_enviados.mac4, "ACE0")
            self.assertEqual(dados_enviados.extras["mac4_antigo"], "3344")
            self.assertEqual(dados_enviados.extras["foto_file_id"], "foto_serial_999")
            self.assertEqual(dados_enviados.extras["latitude"], "-23.950000")
            self.assertEqual(dados_enviados.extras["longitude"], "-46.440000")

    def test_anexo_expirado_apos_10_minutos_nao_eh_anexado(self):
        onu_handler._anexos_recentes_por_tecnico.clear()
        tid = 999000
        t0 = time.time() - 605  # > 600s
        onu_handler._salvar_anexo_recente(
            tid, latitude="-23.550521", longitude="-46.633308", foto_file_id="old_foto", now=t0
        )
        dados = parse_servico("Instalação\nCliente: Teste\nCTO: 10\nPorta: 1\nGPON: ACE0")
        self.assertIsNotNone(dados)
        onu_handler._mesclar_anexos_recentes(tid, dados)
        self.assertNotIn("latitude", dados.extras)
        self.assertNotIn("foto_file_id", dados.extras)


if __name__ == "__main__":
    unittest.main()
