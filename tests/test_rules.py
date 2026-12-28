"""Testes unitários exaustivos para o motor de regras declarativas (services/rules.py)."""
import unittest

from services.rules import (
    extrair_pop_olt,
    extrair_slot_pon,
    formatar_login_ativacao,
    formatar_login_troca,
    load_rules,
    normalizar_autenticacao,
    normalizar_pop_olt,
    potencia_aceita,
    resolver_vlan_perfil,
    selecionar_onu_ponto_preferido,
    validar_cto_por_pon_id,
)


def test_load_rules_structure():
    cfg = load_rules()
    assert "vlans" in cfg
    assert "perfis_por_pop" in cfg
    assert "aliases_transmissor" in cfg
    assert cfg["ponto_transmissao_preferido"] == "7"
    assert cfg["potencia_rotulos_aceitos"] == ["Regular", "Adequado"]
    assert cfg["portas_acesso_remoto"]["instalacao"] == {"porta": 8443, "habilitado": False}
    assert cfg["portas_acesso_remoto"]["troca_equipamento"] == {"porta": 8444, "habilitado": False}
    assert cfg["endpoints_acao"]["autorizar_onu"] == "fh_onu_nao_autorizadas_22396"
    assert cfg["endpoints_acao"]["gravar_dispositivo"] == "botao_gravar_dispositivo_22408"
    assert cfg["endpoints_acao"]["potencia_resumo"] == "botao_rel_22991"
    assert cfg["endpoints_acao"]["ativar_contrato"] == "cliente_contrato_ativar_cliente"
    assert cfg["endpoints_acao"]["anexar_arquivo_os"] == "su_oss_chamado_arquivos"


def test_normalizar_pop_olt():
    casos = [
        ("POP 01", "OLT-01", "POP1", "OLT 1"),
        ("POP02", "OLT 02", "POP2", "OLT 2"),
        ("pop1", "OLT1", "POP1", "OLT 1"),
        ("POP-03", "olt 01", "POP3", "OLT 1"),
        ("POP 04", "OLT-1", "POP4", "OLT 1"),
        ("POP5", "*", "POP5", "*"),
        (None, None, None, None),
        ("", "  ", None, None),
    ]
    for pop_raw, olt_raw, expected_pop, expected_olt in casos:
        assert normalizar_pop_olt(pop_raw, olt_raw) == (expected_pop, expected_olt)


def test_extrair_pop_olt():
    casos = [
        ("OLT-HUAWEI-DEMO-01", "POP1", "OLT 1"),
        ("Huawei - OLT 01 - POP 01", "POP1", "OLT 1"),
        ("OLT 1 POP3", "POP3", "OLT 1"),
        ("POP04 OLT-01", "POP4", "OLT 1"),
        ("OLT2 POP1", "POP1", "OLT 2"),
        ("Fiberhome - POP 02 - OLT 02", "POP2", "OLT 2"),
        ("POP 05 - OLT 01", "POP5", "OLT 1"),
        (None, None, None),
        ("", None, None),
    ]
    for nome_transmissor, expected_pop, expected_olt in casos:
        assert extrair_pop_olt(nome_transmissor) == (expected_pop, expected_olt)


def test_normalizar_autenticacao():
    casos = [
        ("IPoE", "IPoE"),
        ("IPOE", "IPoE"),
        ("I", "IPoE"),
        ("ipoe", "IPoE"),
        (" i ", "IPoE"),
        ("PPPoE", "PPPoE"),
        ("PPPOE", "PPPoE"),
        ("P", "PPPoE"),
        ("pppoe", "PPPoE"),
        ("Hotspot", "HOTSPOT"),
        ("VLAN", "VLAN"),
        (None, "DESCONHECIDO"),
        ("", "DESCONHECIDO"),
    ]
    for auth_raw, expected in casos:
        assert normalizar_autenticacao(auth_raw) == expected


def test_resolver_vlan_perfil_tabela_completa():
    casos = [
        # POP1
        ("POP1", "OLT 1", "IPoE", "1101", "10", False, "AUTOMATICO"),
        ("POP 01", "OLT-01", "PPPoE", "1100", "10", False, "MANUAL"),
        ("POP1", "OLT 2", "IPoE", "1103", "10", False, "AUTOMATICO"),
        ("POP1", "OLT 2", "PPPoE", "1102", "10", False, "MANUAL"),
        # POP2
        ("POP2", "OLT 1", "IPoE", "1201", "20", False, "AUTOMATICO"),
        ("POP2", "OLT 1", "PPPoE", "1200", "20", False, "MANUAL"),
        ("POP2", "OLT 2", "IPoE", "1203", "20", False, "AUTOMATICO"),
        ("POP2", "OLT 2", "PPPoE", "1202", "20", False, "MANUAL"),
        # POP3 (retirar_vlan_login=True)
        ("POP3", "OLT 1", "IPoE", "1301", "20", True, "AUTOMATICO"),
        ("POP3", "OLT 1", "PPPoE", "1300", "20", True, "MANUAL"),
        # POP4
        ("POP4", "OLT 1", "IPoE", "1401", "20", False, "AUTOMATICO"),
        ("POP4", "OLT 1", "PPPoE", "1400", "20", False, "MANUAL"),
        # POP5 (OLT 1 e fallback *)
        ("POP5", "OLT 1", "IPoE", "1501", "20", False, "AUTOMATICO"),
        ("POP5", "OLT 1", "PPPoE", "1500", "20", False, "MANUAL"),
        ("POP5", "OLT 9", "IPoE", "1501", "20", False, "AUTOMATICO"),
        ("POP5", None, "PPPoE", "1500", "20", False, "MANUAL"),
    ]
    for pop, olt, auth, exp_vlan, exp_perfil, exp_retirar, exp_modo in casos:
        res = resolver_vlan_perfil(pop, olt, auth)
        assert res["vlan"] == exp_vlan, f"Falha VLAN para {pop}/{olt}/{auth}: {res}"
        assert res["perfil"] == exp_perfil, f"Falha Perfil para {pop}/{olt}/{auth}: {res}"
        assert res["retirar_vlan_login"] is exp_retirar
        assert res["modo_execucao"] == exp_modo
        if exp_modo == "AUTOMATICO":
            assert res["motivo"] is None
        else:
            assert res["motivo"] is not None


def test_resolver_vlan_perfil_rn_p_modos():
    # PPPOE-ASSISTIDO: Qualquer autenticação diferente de IPoE vai para MANUAL, mas preserva vlan/perfil se POP/OLT bater
    for auth in ("PPPoE", "P", "Hotspot", "VLAN", None):
        res = resolver_vlan_perfil("POP1", "OLT 1", auth)
        assert res["modo_execucao"] == "MANUAL"
        assert res["perfil"] == "10"
        assert res["vlan"] == "1100"

    # PPPOE-ASSISTIDO: IPoE sem POP/OLT mapeado fica BLOQUEADO
    bloqueado_pop = resolver_vlan_perfil("POP99", "OLT 1", "IPoE")
    assert bloqueado_pop["modo_execucao"] == "BLOQUEADO"
    assert bloqueado_pop["vlan"] is None

    bloqueado_olt = resolver_vlan_perfil("POP1", "OLT 9", "IPoE")
    assert bloqueado_olt["modo_execucao"] == "BLOQUEADO"
    assert bloqueado_olt["vlan"] is None


def test_extrair_slot_pon():
    casos = [
        ("0/2/13", "2/13"),
        ("0/0/5", "0/5"),
        ("2/13", "2/13"),
        ("0/02/09", "2/9"),
        ("GPON 0/1/8", "1/8"),
        (None, None),
        ("", None),
        ("invalido", None),
    ]
    for pon_id, expected in casos:
        assert extrair_slot_pon(pon_id) == expected


def test_formatar_login_ativacao():
    assert (
        formatar_login_ativacao("0/2/13", "485754430000ACE0")
        == "2/13/485754430000ACE0"
    )
    assert (
        formatar_login_ativacao("0/0/5", "48:57:54:43:00:00:ac:e0")
        == "0/5/485754430000ACE0"
    )
    assert formatar_login_ativacao(None, "485754430000ACE0") is None
    assert formatar_login_ativacao("0/2/13", "") is None


def test_formatar_login_troca():
    casos = [
        ("2/13/OLDMAC", "NEWMAC", None, "2/13/NEWMAC"),
        ("2464/OLDMAC", "NEWMAC", None, "2464/NEWMAC"),
        ("2464", "NEWMAC", None, "2464/NEWMAC"),
        (
            "2/13/54504C4711223344",
            "485754430000ACE0",
            "54504C4711223344",
            "2/13/485754430000ACE0",
        ),
        (
            "2464/54504C4711223344",
            "485754430000ACE0",
            "3344",
            "2464/485754430000ACE0",
        ),
        # Não duplica se já terminar com o novo MAC
        ("2/13/NEWMAC", "NEWMAC", None, "2/13/NEWMAC"),
        ("2464/NEWMAC", "NEWMAC", "OLDMAC", "2464/NEWMAC"),
        # Caso prefixo slot/pon sem MAC prévio
        ("2/13", "485754430000ACE0", None, "2/13/485754430000ACE0"),
    ]
    for login_atual, novo_mac, mac_antigo, expected in casos:
        assert formatar_login_troca(login_atual, novo_mac, mac_antigo) == expected


def test_validar_cto_por_pon_id():
    caixas = [
        {"id": "101", "descricao": "CTO-01-2/13-54"},
        {"id": "102", "descricao": "CTO-01-2/14-54"},
        {"id": "103", "descricao": "CTO-01-2/13-55"},
        {"id": "104", "descricao": "P01-10-0/5-08"},
    ]

    # Deve retornar apenas a CTO 54 da PON 2/13
    res = validar_cto_por_pon_id(caixas, "54", "0/2/13")
    assert [c["id"] for c in res] == ["101"]

    # Aceita prefixo "CTO 54" ou "08" com zero à esquerda
    res_cto = validar_cto_por_pon_id(caixas, "CTO 54", "2/13")
    assert [c["id"] for c in res_cto] == ["101"]

    res_p01 = validar_cto_por_pon_id(caixas, "08", "0/0/5")
    assert [c["id"] for c in res_p01] == ["104"]

    # Garante que '13' do PON '2/13' não gere falso positivo ao buscar CTO 13
    assert validar_cto_por_pon_id(caixas, "13", "0/2/13") == []


def test_selecionar_onu_ponto_preferido():
    onus = [
        {"id": "1", "mac": "485754430000ACE0", "ponto_transmissao": "3"},
        {"id": "2", "mac": "485754430000ACE0", "ponto_transmissao": "7"},
        {"id": "3", "mac": "4857544300009999", "ponto_transmissao": "7"},
    ]

    # Filtra por final ACE0 e prefere o ponto 7
    escolhidas = selecionar_onu_ponto_preferido(onus, "ACE0")
    assert len(escolhidas) == 1
    assert escolhidas[0]["id"] == "2"

    # Se nenhuma das candidatas tiver ponto 7, retorna todas as que batem com MAC4
    onus_sem_7 = [
        {"id": "10", "mac": "485754430000ACE0", "id_ponto_transmissao": "1"},
        {"id": "11", "mac": "485754430000ACE0", "id_ponto_transmissao": "2"},
    ]
    escolhidas_sem_7 = selecionar_onu_ponto_preferido(onus_sem_7, "ACE0")
    assert [o["id"] for o in escolhidas_sem_7] == ["10", "11"]


def test_potencia_aceita():
    assert potencia_aceita("Sinal Regular (-21.4 dBm)") is True
    assert potencia_aceita("Adequado") is True
    assert potencia_aceita("Indefinido") is False
    assert potencia_aceita("Crítico") is False
    assert potencia_aceita(None) is False


class TestRules(unittest.TestCase):
    def test_01_load_rules_structure(self):
        test_load_rules_structure()

    def test_02_normalizar_pop_olt(self):
        test_normalizar_pop_olt()

    def test_03_extrair_pop_olt(self):
        test_extrair_pop_olt()

    def test_04_normalizar_autenticacao(self):
        test_normalizar_autenticacao()

    def test_05_resolver_vlan_perfil_tabela_completa(self):
        test_resolver_vlan_perfil_tabela_completa()

    def test_06_resolver_vlan_perfil_rn_p_modos(self):
        test_resolver_vlan_perfil_rn_p_modos()

    def test_07_extrair_slot_pon(self):
        test_extrair_slot_pon()

    def test_08_formatar_login_ativacao(self):
        test_formatar_login_ativacao()

    def test_09_formatar_login_troca(self):
        test_formatar_login_troca()

    def test_10_validar_cto_por_pon_id(self):
        test_validar_cto_por_pon_id()

    def test_11_selecionar_onu_ponto_preferido(self):
        test_selecionar_onu_ponto_preferido()

    def test_12_potencia_aceita(self):
        test_potencia_aceita()


if __name__ == "__main__":
    unittest.main()
