"""Geração determinística de plano de execução RPA para Instalação, Troca de Equipamento e Mudança de Endereço."""
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from services import rules

STATUS_CONTRATO_LABELS = {
    "P": "Pré-contrato",
    "A": "Ativo",
    "I": "Inativo",
    "N": "Negativado",
    "D": "Desistiu",
}

_DEFAULT_POLITICAS_OPERACIONAIS: Dict[str, Any] = {
    "onu_antiga_ausente": "inferir_ixc_confirmar",
    "incompleta_para_fila_assistida": True,
    "detectar_intencao_composta": True,
    "usar_id_cliente_topo": True,
    "limiar_ocorrencias_proposta": 2,
    "gatilhos_troca_ont_observacao": [],
}


def _obter_politicas() -> Dict[str, Any]:
    try:
        pol = getattr(rules, "get_politicas_operacionais", lambda: dict(_DEFAULT_POLITICAS_OPERACIONAIS))()
        if isinstance(pol, dict):
            return {**_DEFAULT_POLITICAS_OPERACIONAIS, **pol}
    except Exception:
        pass
    return dict(_DEFAULT_POLITICAS_OPERACIONAIS)


def _mac_clean(val: Any) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(val or "")).upper()


def _formatar_nome_fibra(nome_bruto: str) -> str:
    return re.sub(
        r"[^A-Za-z0-9.]+",
        ".",
        unicodedata.normalize("NFKD", str(nome_bruto or ""))
        .encode("ascii", "ignore")
        .decode("ascii")
        .strip(),
    ).strip(".")


def _extrair_pon_id(onu: Dict[str, Any]) -> Optional[str]:
    for k in ("ponid", "pon_id", "pon", "slot_pon"):
        if onu.get(k):
            return str(onu[k]).strip()
    slot = str(onu.get("slot") or onu.get("slotno") or onu.get("slot_olt") or "").strip()
    pon = str(onu.get("porta_pon") or onu.get("ponno") or onu.get("pon_olt") or "").strip()
    if slot and pon:
        return f"{slot}/{pon}"
    return None


def _extrair_slotno_ponno(pon_id: Optional[str], onu: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    slot_pon = rules.extrair_slot_pon(pon_id)
    parts = slot_pon.split("/") if isinstance(slot_pon, str) and "/" in slot_pon else []
    if len(parts) == 2:
        return parts[0], parts[1]
    if isinstance(onu, dict):
        slot_val = str(onu.get("slot") or onu.get("slotno") or "").strip()
        pon_val = str(onu.get("porta_pon") or onu.get("ponno") or "").strip()
        return slot_val, pon_val
    return "", ""


def _montar_campos_fibra(
    *,
    onu: Optional[Dict[str, Any]],
    onu_antiga: Optional[Dict[str, Any]],
    transmissor: Optional[Dict[str, Any]],
    id_cli_atual: str,
    id_contrato_str: Optional[str],
    id_login_str: str,
    id_caixa_str: str,
    porta_str: str,
    nome_fibra: str,
    mac_serial: str,
    perfil_resolvido: Optional[str],
    pon_id: Optional[str],
    vlan_resolvida: Optional[str],
) -> Dict[str, Any]:
    """Monta o payload alinhado aos campos reais validados em OLT Huawei no IXC (sem campos inválidos duplicados)."""
    slot_val, pon_val = _extrair_slotno_ponno(pon_id, onu)
    id_projeto_padrao = str(rules.load_rules().get("ponto_transmissao_preferido") or "7")
    id_transmissor = (
        str(onu.get("id_transmissor") or "").strip()
        if isinstance(onu, dict) and onu.get("id_transmissor")
        else ""
    )
    if not id_transmissor and isinstance(transmissor, dict) and transmissor.get("id"):
        id_transmissor = str(transmissor["id"]).strip()
    if not id_transmissor and isinstance(onu_antiga, dict) and onu_antiga.get("id_transmissor"):
        id_transmissor = str(onu_antiga["id_transmissor"]).strip()

    onu_tipo = ""
    if isinstance(onu, dict):
        onu_tipo = str(onu.get("modelo") or onu.get("onu_tipo") or "").strip()
    if not onu_tipo and isinstance(onu_antiga, dict):
        onu_tipo = str(onu_antiga.get("onu_tipo") or onu_antiga.get("modelo") or "").strip()

    return {
        "id_transmissor": id_transmissor,
        "id_projeto": id_projeto_padrao,
        "id_cliente": id_cli_atual,
        "id_contrato": id_contrato_str or "",
        "id_login": id_login_str,
        "id_caixa_ftth": id_caixa_str,
        "porta_ftth": porta_str,
        "nome": nome_fibra,
        "mac": mac_serial,
        "onu_tipo": onu_tipo,
        "id_perfil": perfil_resolvido or "",
        "ponid": pon_id or "",
        "slotno": slot_val,
        "ponno": pon_val,
        "vlan": vlan_resolvida or "",
    }


def _selecionar_login(logins: List[Dict[str, Any]], id_contrato: Optional[str], tipo: str) -> Optional[Dict[str, Any]]:
    if not logins:
        return None
    candidatos = [
        l for l in logins
        if not id_contrato or str(l.get("id_contrato") or "") == str(id_contrato)
    ] or list(logins)
    if len(candidatos) == 1:
        return candidatos[0]
    if tipo in ("troca_equipamento", "mudanca_endereco"):
        # Na troca/mudança, quando há 2+ logins, prioriza o que está OFFLINE (online != 'S')
        offline = [l for l in candidatos if str(l.get("online") or "").upper() not in ("S", "1", "TRUE", "ONLINE")]
        if offline:
            return offline[0]
    return candidatos[0]


def _construir_checagens_finais(
    *,
    tipo: str,
    validacao_os: Any,
    contrato: Optional[Dict[str, Any]],
    contratos: List[Dict[str, Any]],
    multiplos_contratos: bool,
    contrato_validado: bool,
    onu: Optional[Dict[str, Any]],
    onus_candidatas: List[Dict[str, Any]],
    onu_antiga: Optional[Dict[str, Any]],
    onu_antiga_origem: str = "",
    papel_mac: str = "",
    deve_desautorizar_antiga: bool,
    tem_vinculo_anterior: bool,
    mac_serial: str,
    mac_antigo_str: str,
    pop: Optional[str],
    olt: Optional[str],
    pon_id: Optional[str],
    cto_label: str,
    id_caixa_str: str,
    ctos_candidatas: List[Dict[str, Any]],
    porta_str: str,
    ocupante: Dict[str, Any],
    mesmo_cliente_ocupante: bool,
    caixa_definida_operador: bool,
    autenticacao_norm: str,
    vlan_resolvida: Optional[str],
    perfil_resolvido: Optional[str],
    retirar_vlan_login: bool,
    exige_comodato: bool,
) -> List[Dict[str, Any]]:
    """Sintetiza o painel de Validação Final do Operador (checagens automáticas vs revisão humana)."""
    itens: List[Dict[str, Any]] = []

    # 1. O.S. / Agenda
    if isinstance(validacao_os, dict):
        if validacao_os.get("aprovada") is False:
            itens.append({
                "codigo": "OS_AGENDA",
                "label": "O.S. / Agenda",
                "status": "atencao",
                "valor": str(validacao_os.get("status") or "Validação pendente"),
                "automatico": False,
                "detalhe": "; ".join(validacao_os.get("motivos") or ["Confirme a O.S. na agenda do técnico."]),
            })
        elif validacao_os.get("os_encontrada"):
            os_enc = validacao_os["os_encontrada"]
            hoje_tag = " • Hoje" if validacao_os.get("os_na_agenda_hoje") else ""
            itens.append({
                "codigo": "OS_AGENDA",
                "label": "O.S. / Agenda",
                "status": "ok",
                "valor": f"O.S. #{os_enc.get('id')} ({os_enc.get('status_label') or os_enc.get('status')}{hoje_tag})",
                "automatico": True,
                "detalhe": "O.S. aberta conferida na agenda (OS-NAO-FECHA: não será fechada automaticamente).",
            })
        else:
            itens.append({
                "codigo": "OS_AGENDA",
                "label": "O.S. / Agenda",
                "status": "ok",
                "valor": "Consulta não exigida",
                "automatico": True,
                "detalhe": "Sem restrição de trava de O.S. neste contexto.",
            })
    else:
        itens.append({
            "codigo": "OS_AGENDA",
            "label": "O.S. / Agenda",
            "status": "ok",
            "valor": "Sem trava ativa",
            "automatico": True,
            "detalhe": "OS-NAO-FECHA garantida: O.S. permanece aberta para o técnico baixar.",
        })

    # 2. Contrato / Mesmo Contrato
    label_ctr = "Mesmo Contrato" if tipo in ("troca_equipamento", "mudanca_endereco") else "Contrato"
    if not contrato:
        itens.append({
            "codigo": "CONTRATO",
            "label": label_ctr,
            "status": "erro",
            "valor": "Não encontrado",
            "automatico": False,
            "detalhe": "Cliente não possui contrato válido localizado no IXC.",
        })
    else:
        st_ctr = str(contrato.get("status") or "").upper()
        st_lbl = contrato.get("status_label") or STATUS_CONTRATO_LABELS.get(st_ctr, st_ctr or "—")
        cid = str(contrato.get("id") or "")
        if st_ctr not in ("A", "P"):
            itens.append({
                "codigo": "CONTRATO",
                "label": label_ctr,
                "status": "erro",
                "valor": f"#{cid} ({st_lbl})",
                "automatico": False,
                "detalhe": f"Status '{st_lbl}' não está liberado para provisionamento.",
            })
        elif multiplos_contratos and not contrato_validado:
            itens.append({
                "codigo": "CONTRATO",
                "label": label_ctr,
                "status": "pendente",
                "valor": f"{len(contratos)} contratos (atual #{cid})",
                "automatico": False,
                "detalhe": "Selecione e valide qual contrato configurar antes de executar.",
            })
        elif tipo == "instalacao" and st_ctr == "P":
            itens.append({
                "codigo": "CONTRATO",
                "label": label_ctr,
                "status": "atencao",
                "valor": f"#{cid} (Pré-contrato → Ativar)",
                "automatico": True,
                "detalhe": "Pré-contrato será ativado mediante confirmação do operador.",
            })
        else:
            det_ctr = (
                "Permanece no mesmo contrato do cliente (sem criar/ativar contrato novo)."
                if tipo in ("troca_equipamento", "mudanca_endereco")
                else "Contrato validado e pronto para provisionamento."
            )
            itens.append({
                "codigo": "CONTRATO",
                "label": label_ctr,
                "status": "ok",
                "valor": f"#{cid} ({st_lbl})",
                "automatico": True,
                "detalhe": det_ctr,
            })

    # 3. ONU / OLT
    if papel_mac == "ANTIGA_JA_CADASTRADA" and not onu:
        itens.append({
            "codigo": "ONU_OLT",
            "label": "ONU / OLT",
            "status": "pendente",
            "valor": "Inversão GPON (ONU antiga)",
            "automatico": False,
            "detalhe": "O GPON informado pertence à ONU antiga já cadastrada — selecione a ONU nova na OLT ou corrija o GPON no painel.",
        })
    elif not onu:
        itens.append({
            "codigo": "ONU_OLT",
            "label": "ONU / OLT",
            "status": "erro",
            "valor": "Não localizada",
            "automatico": False,
            "detalhe": "Nenhuma ONU compatível encontrada na OLT/IXC.",
        })
    elif tipo == "troca_equipamento" and not onu_antiga and onu_antiga_origem != "nenhuma":
        itens.append({
            "codigo": "ONU_OLT",
            "label": "ONU / OLT",
            "status": "erro",
            "valor": "ONU antiga ausente",
            "automatico": False,
            "detalhe": "ONU antiga do cliente não localizada para realizar a troca.",
        })
    elif len(onus_candidatas) > 1:
        itens.append({
            "codigo": "ONU_OLT",
            "label": "ONU / OLT",
            "status": "pendente",
            "valor": f"{len(onus_candidatas)} ONUs candidatas",
            "automatico": False,
            "detalhe": "Múltiplas ONUs compatíveis após filtro do ponto 7 — confirme a ONU correta.",
        })
    else:
        mac_curto = mac_serial[-4:] if len(mac_serial) >= 4 else (mac_serial or "—")
        local_olt = " / ".join(x for x in (pop, olt) if x)
        pon_txt = f" ({pon_id})" if pon_id else ""
        val_onu = f"GPON …{mac_curto}" + (f" • {local_olt}" if local_olt else "") + pon_txt
        if deve_desautorizar_antiga:
            ant_curto = mac_antigo_str[-4:] if len(mac_antigo_str) >= 4 else (mac_antigo_str or "antiga")
            det_onu = f"Desautoriza ONT antiga (…{ant_curto}) com confirmação e provisiona nova (…{mac_curto})."
            st_onu = "atencao" if tem_vinculo_anterior else "ok"
        elif tem_vinculo_anterior:
            det_onu = "Nova ONU possui vínculo anterior de outro cliente — será limpo com confirmação."
            st_onu = "atencao"
        else:
            det_onu = "ONU localizada e pronta para gravação/autorização na OLT."
            st_onu = "ok"
        itens.append({
            "codigo": "ONU_OLT",
            "label": "ONU / OLT",
            "status": st_onu,
            "valor": val_onu,
            "automatico": not (deve_desautorizar_antiga or tem_vinculo_anterior),
            "detalhe": det_onu,
        })

    # 3.5 ONU Antiga (quando inferida do IXC ou pendente de seleção explícita)
    if onu_antiga_origem == "inferida_ixc" and isinstance(onu_antiga, dict):
        itens.append({
            "codigo": "ONU_ANTIGA",
            "label": "ONU Antiga",
            "status": "atencao",
            "valor": f"#{onu_antiga.get('id')} ({_mac_clean(onu_antiga.get('mac'))[-4:]})",
            "automatico": True,
            "detalhe": "Inferida automaticamente do contrato no IXC — confirme o passo de desautorização.",
        })
    elif onu_antiga_origem in ("multiplas_pendente", "escolha_obrigatoria", "exigida_telegram"):
        itens.append({
            "codigo": "ONU_ANTIGA",
            "label": "ONU Antiga",
            "status": "pendente",
            "valor": "Seleção obrigatória no painel",
            "automatico": False,
            "detalhe": "Confirme ou selecione no painel qual ONU antiga será substituída/desautorizada.",
        })

    # 4. Caixa de Atendimento (CTO) / Porta
    if ocupante.get("ocupada") and ocupante.get("contrato_ativo") and not mesmo_cliente_ocupante:
        itens.append({
            "codigo": "CAIXA_PORTA",
            "label": "Caixa / Porta",
            "status": "erro",
            "valor": f"{cto_label or id_caixa_str or 'CTO'} / P{porta_str or '?'} (Ocupada)",
            "automatico": False,
            "detalhe": f"Porta ocupada por contrato ATIVO (contrato #{ocupante.get('id_contrato') or ocupante.get('id_login')}).",
        })
    elif not id_caixa_str:
        itens.append({
            "codigo": "CAIXA_PORTA",
            "label": "Caixa / Porta",
            "status": "pendente",
            "valor": f"CTO pendente / Porta {porta_str or '—'}",
            "automatico": False,
            "detalhe": "Informe ou selecione a Caixa de Atendimento (CTO) no painel antes de executar.",
        })
    elif len(ctos_candidatas) > 1 and not caixa_definida_operador:
        itens.append({
            "codigo": "CAIXA_PORTA",
            "label": "Caixa / Porta",
            "status": "pendente",
            "valor": f"{len(ctos_candidatas)} CTOs encontradas",
            "automatico": False,
            "detalhe": "Múltiplas caixas FTTH compatíveis — selecione a CTO correta no painel.",
        })
    elif not porta_str:
        itens.append({
            "codigo": "CAIXA_PORTA",
            "label": "Caixa / Porta",
            "status": "pendente",
            "valor": f"{cto_label or id_caixa_str} / Porta pendente",
            "automatico": False,
            "detalhe": "Informe a porta da Caixa de Atendimento (CTO) no painel.",
        })
    elif ocupante.get("ocupada") and not ocupante.get("contrato_ativo") and not mesmo_cliente_ocupante:
        itens.append({
            "codigo": "CAIXA_PORTA",
            "label": "Caixa / Porta",
            "status": "atencao",
            "valor": f"{cto_label or id_caixa_str} / P{porta_str} (Pré-contrato)",
            "automatico": False,
            "detalhe": f"Porta ocupada por pré-contrato/inativo (login #{ocupante.get('id_login')}) — confirmar liberação.",
        })
    else:
        det_cx = (
            "Caixa de Atendimento e porta definidas pelo operador e livres para uso."
            if caixa_definida_operador
            else "Caixa de Atendimento (CTO) e porta conferidas e livres."
        )
        itens.append({
            "codigo": "CAIXA_PORTA",
            "label": "Caixa / Porta",
            "status": "ok",
            "valor": f"{cto_label or id_caixa_str} / Porta {porta_str}",
            "automatico": True,
            "detalhe": det_cx,
        })

    # 5. Autenticação / VLAN / Perfil
    if autenticacao_norm != "IPoE":
        itens.append({
            "codigo": "AUTH_VLAN_PERFIL",
            "label": "Auth / VLAN / Perfil",
            "status": "atencao",
            "valor": f"{autenticacao_norm} • VLAN {vlan_resolvida or '—'} • Perfil {perfil_resolvido or '—'}",
            "automatico": False,
            "detalhe": "PPPOE-ASSISTIDO: Autenticação não-IPoE exige execução manual com a Cola Rápida (zero escritas no IXC).",
        })
    elif not vlan_resolvida or not perfil_resolvido:
        itens.append({
            "codigo": "AUTH_VLAN_PERFIL",
            "label": "Auth / VLAN / Perfil",
            "status": "erro",
            "valor": f"IPoE • VLAN/Perfil indefinidos",
            "automatico": False,
            "detalhe": f"Não foi possível mapear VLAN/Perfil para {pop or '?'} / {olt or '?'}.",
        })
    else:
        det_auth = (
            "IPoE (IXC='D'), senha vazia; flag retirar_vlan_login ativa (remove VLAN e Agent Circuit ID do login)."
            if retirar_vlan_login
            else "IPoE (IXC='D'), senha vazia e Agent Circuit ID = 'vlan'."
        )
        itens.append({
            "codigo": "AUTH_VLAN_PERFIL",
            "label": "Auth / VLAN / Perfil",
            "status": "ok",
            "valor": f"IPoE • VLAN {vlan_resolvida} • Perfil {perfil_resolvido}",
            "automatico": True,
            "detalhe": det_auth,
        })

    # 6. Comodato (quando há troca de equipamento ou troca de ONT na mudança)
    if exige_comodato:
        itens.append({
            "codigo": "COMODATO",
            "label": "Comodato",
            "status": "atencao",
            "valor": "Conferência final do operador",
            "automatico": False,
            "detalhe": "Conferir atualização do patrimônio/comodato da ONU retirada e instalada no contrato.",
        })

    # 7. OS-NAO-FECHA (Baixa de O.S.)
    itens.append({
        "codigo": "RN_A13_OS_ABERTA",
        "label": "Baixa de O.S. (OS-NAO-FECHA)",
        "status": "ok",
        "valor": "O.S. permanece aberta",
        "automatico": True,
        "detalhe": "A ferramenta nunca fecha a O.S.; a baixa continua exclusiva do técnico em campo.",
    })

    return itens


def gerar_plano(sol: Dict[str, Any], contexto: Dict[str, Any]) -> Dict[str, Any]:
    """
    Gera o plano de execução para uma solicitação com base no contexto resolvido no IXC.
    Suporta os fluxos:
      - instalacao
      - troca_equipamento
      - mudanca_endereco
    """
    tipo = sol.get("tipo") or "instalacao"
    extras = sol.get("extras") or {}
    if not isinstance(extras, dict):
        extras = {}

    motivos_bloqueio: List[str] = []
    pendencias_escolha: List[str] = []
    alertas_plano: List[str] = []

    # 1. Resolução de cliente
    candidatos = contexto.get("candidatos") or []
    cliente = contexto.get("cliente")
    if not cliente:
        if len(candidatos) == 1:
            cliente = candidatos[0]
        elif len(candidatos) > 1:
            pendencias_escolha.append("Múltiplos clientes encontrados — selecione o cliente correto.")
            cliente = candidatos[0]
        else:
            motivos_bloqueio.append("Nenhum cliente encontrado no IXC.")

    id_cli_atual = str(cliente.get("id_cliente") or cliente.get("id") or "") if isinstance(cliente, dict) else ""

    # 2. Resolução de contrato (exige validação explícita na aba de configuração se houver >1 contrato)
    contratos = (
        contexto.get("contratos")
        or (cliente.get("contratos") if isinstance(cliente, dict) else [])
        or []
    )
    id_contrato_operador = str(
        contexto.get("id_contrato_operador")
        or extras.get("id_contrato_operador")
        or ""
    ).strip() or None
    contrato = contexto.get("contrato")
    multiplos_contratos = len(contratos) > 1
    contrato_validado = not multiplos_contratos

    if not contrato and contratos:
        if id_contrato_operador:
            match_op = [c for c in contratos if str(c.get("id")) == id_contrato_operador]
            if match_op:
                contrato = match_op[0]
                contrato_validado = True
        if not contrato:
            liberados = [c for c in contratos if str(c.get("status") or "").upper() in ("P", "A")]
            lista_ctr = liberados or contratos
            if len(lista_ctr) == 1 and not multiplos_contratos:
                contrato = lista_ctr[0]
                contrato_validado = True
            else:
                multiplos_contratos = True
                contrato_validado = False
                pendencias_escolha.append(
                    f"Cliente possui {len(contratos)} contratos — selecione e valide qual contrato configurar."
                )
                contrato = lista_ctr[0]
    if not contrato and cliente:
        motivos_bloqueio.append("Cliente não possui contrato válido no IXC.")
    elif contrato and str(contrato.get("status") or "").upper() not in ("P", "A"):
        motivos_bloqueio.append(
            f"Contrato {contrato.get('id')} com status '{contrato.get('status')}' não liberado para provisionamento."
        )

    # 3. Resolução de login
    logins = (
        contexto.get("logins")
        or (cliente.get("logins") if isinstance(cliente, dict) else [])
        or []
    )
    id_contrato_str = str(contrato.get("id")) if isinstance(contrato, dict) and contrato.get("id") else None
    login = contexto.get("login") or _selecionar_login(logins, id_contrato_str, tipo)
    if not login and cliente:
        motivos_bloqueio.append("Nenhum login (radusuarios) encontrado para o cliente/contrato.")

    # 4. Resolução de ONU e Papel do MAC
    politicas = _obter_politicas()
    troca_ont_solicitada_bool = str(extras.get("troca_ont_solicitada") or "") in ("1", "true", "True")
    revisao_assistida_bool = str(extras.get("revisao_assistida") or "") in ("1", "true", "True")

    onus_candidatas = contexto.get("onus_candidatas") or contexto.get("onus_final") or []
    onu = contexto.get("onu")
    papel_mac = str(contexto.get("papel_mac") or "").strip()
    if not papel_mac:
        if not sol.get("mac4") and not onu:
            papel_mac = "SEM_MAC"
        elif isinstance(onu, dict) and onu.get("nao_autorizada"):
            papel_mac = "NOVA_NA_OLT"
        elif onu:
            papel_mac = "JA_CADASTRADA_CLIENTE"
        else:
            papel_mac = "NAO_ENCONTRADO"

    if not onu:
        if len(onus_candidatas) == 1:
            onu = onus_candidatas[0]
        elif len(onus_candidatas) > 1:
            pendencias_escolha.append("Múltiplas ONUs compatíveis após filtro do ponto 7 — selecione a ONU correta.")
            onu = onus_candidatas[0]
        elif papel_mac == "ANTIGA_JA_CADASTRADA":
            pendencias_escolha.append(
                "Possível inversão de GPON: o MAC informado pertence à ONU antiga já cadastrada — selecione a ONU nova na OLT ou corrija o GPON no painel."
            )
        else:
            motivos_bloqueio.append("Nenhuma ONU compatível encontrada no IXC.")
    elif papel_mac == "ANTIGA_JA_CADASTRADA":
        pendencias_escolha.append(
            "Possível inversão de GPON: o MAC informado pertence à ONU antiga já cadastrada — selecione a ONU nova na OLT ou corrija o GPON no painel."
        )

    # Fibras cadastradas no cliente (expostas sempre em fibras_antigas_disponiveis)
    fibras_cli = (cliente.get("fibras") if isinstance(cliente, dict) else []) or []
    fibras_antigas_disponiveis: List[Dict[str, Any]] = [
        {
            "id": str(f.get("id") or ""),
            "mac": str(f.get("mac") or ""),
            "ponid": str(_extrair_pon_id(f) or ""),
            "id_contrato": str(f.get("id_contrato") or ""),
            "id_login": str(f.get("id_login") or ""),
            "id_caixa_ftth": str(f.get("id_caixa_ftth") or ""),
            "porta_ftth": str(f.get("porta_ftth") or f.get("ftth_porta") or ""),
            "nome": str(f.get("nome") or ""),
        }
        for f in fibras_cli
    ]

    # Resolução Transparente e Segura de onu_antiga
    onu_antiga = contexto.get("onu_antiga")
    onu_antiga_origem = str(contexto.get("onu_antiga_origem") or "")
    nenhuma_antiga_op = str(
        contexto.get("nenhuma_onu_antiga_operador")
        or extras.get("nenhuma_onu_antiga_operador")
        or ""
    ).strip().lower() in ("1", "true", "sim", "s")
    id_fibra_antiga_op = str(
        contexto.get("id_fibra_antiga_operador")
        or extras.get("id_fibra_antiga_operador")
        or ""
    ).strip()

    if nenhuma_antiga_op:
        onu_antiga = None
        onu_antiga_origem = "nenhuma"
    elif id_fibra_antiga_op:
        matches_op = [f for f in fibras_cli if str(f.get("id") or "") == id_fibra_antiga_op]
        onu_antiga = matches_op[0] if matches_op else {"id": id_fibra_antiga_op, "mac": ""}
        onu_antiga_origem = "operador"
    elif onu_antiga and not onu_antiga_origem:
        onu_antiga_origem = "contexto"
    elif tipo in ("troca_equipamento", "mudanca_endereco") and not onu_antiga:
        mac4_antigo = _mac_clean(extras.get("mac4_antigo") or extras.get("serial_antigo"))[-4:]
        if mac4_antigo:
            matches_ant = [f for f in fibras_cli if _mac_clean(f.get("mac")).endswith(mac4_antigo)]
            if matches_ant:
                onu_antiga = matches_ant[0]
                onu_antiga_origem = "explicita_msg"
            else:
                alertas_plano.append(
                    f"GPON antigo informado ({mac4_antigo}) não confere com as ONUs cadastradas no cliente."
                )

        if not onu_antiga:
            by_login = [
                f for f in fibras_cli
                if login and str(f.get("id_login") or "") == str(login.get("id") or "")
            ]
            by_ctr = [
                f for f in fibras_cli
                if id_contrato_str and str(f.get("id_contrato") or "") == id_contrato_str
            ]
            candidatas_fibra = by_login or by_ctr or list(fibras_cli)
            pol_onu_antiga = str(politicas.get("onu_antiga_ausente") or "inferir_ixc_confirmar")

            if len(candidatas_fibra) >= 2:
                # NUNCA chuta [0] silenciosamente: mantém apenas como prévia e exige escolha no painel!
                onu_antiga = candidatas_fibra[0]
                onu_antiga_origem = "multiplas_pendente"
                pendencias_escolha.append(
                    "Cliente possui múltiplas ONUs cadastradas — selecione no painel qual ONU antiga desautorizar."
                )
            elif len(candidatas_fibra) == 1:
                f_cand = candidatas_fibra[0]
                eh_mesma_ont_remanejada = bool(
                    tipo == "mudanca_endereco"
                    and not troca_ont_solicitada_bool
                    and isinstance(onu, dict)
                    and not onu.get("nao_autorizada")
                    and str(onu.get("id") or "") == str(f_cand.get("id") or "")
                )
                if pol_onu_antiga == "exigir_escolha_operador" and not eh_mesma_ont_remanejada:
                    onu_antiga = f_cand
                    onu_antiga_origem = "escolha_obrigatoria"
                    pendencias_escolha.append(
                        "Confirme/selecione no painel qual ONU antiga será substituída."
                    )
                elif pol_onu_antiga == "exigir_no_telegram" and (
                    tipo == "troca_equipamento" or troca_ont_solicitada_bool
                ):
                    onu_antiga = f_cand
                    onu_antiga_origem = "exigida_telegram"
                    pendencias_escolha.append(
                        "Política ativa exige o GPON da ONU antiga — informe no painel ou solicite ao técnico no Telegram."
                    )
                else:
                    onu_antiga = f_cand
                    onu_antiga_origem = "mesma_ont" if eh_mesma_ont_remanejada else "inferida_ixc"

        if tipo == "troca_equipamento" and not onu_antiga and onu_antiga_origem != "nenhuma":
            motivos_bloqueio.append("ONU antiga do cliente não encontrada para realizar a troca.")

    # 5. Resolução de CTO / Caixa FTTH e Porta (suporta override explícito do operador)
    id_caixa_operador = str(
        contexto.get("id_caixa_operador") or extras.get("id_caixa_operador") or ""
    ).strip()
    cto_operador = str(
        contexto.get("cto_operador") or extras.get("cto_operador") or ""
    ).strip()
    porta_operador = str(
        contexto.get("porta_operador") or extras.get("porta_operador") or ""
    ).strip()
    caixa_definida_operador = bool(id_caixa_operador)

    ctos_candidatas = contexto.get("ctos_candidatas") or []
    cto_ctx = contexto.get("cto")
    cto = None
    if id_caixa_operador:
        desc_ctx = (
            str(cto_ctx.get("descricao") or "").strip()
            if isinstance(cto_ctx, dict) and str(cto_ctx.get("id") or "") == id_caixa_operador
            else ""
        )
        cto = {"id": id_caixa_operador, "descricao": cto_operador or desc_ctx or id_caixa_operador}
    elif isinstance(cto_ctx, dict) and cto_ctx.get("id"):
        cto = cto_ctx
    elif len(ctos_candidatas) == 1:
        cto = ctos_candidatas[0]
    elif len(ctos_candidatas) > 1:
        pendencias_escolha.append("Múltiplas caixas FTTH (CTOs) encontradas — selecione a caixa correta.")
        cto = ctos_candidatas[0]
    elif tipo == "troca_equipamento" and isinstance(onu_antiga, dict) and onu_antiga.get("id_caixa_ftth"):
        cto = {
            "id": str(onu_antiga.get("id_caixa_ftth")),
            "descricao": str(onu_antiga.get("caixa_descricao") or cto_operador or sol.get("cto") or onu_antiga.get("id_caixa_ftth")),
        }
    elif sol.get("id_caixa_ftth"):
        cto = {"id": str(sol["id_caixa_ftth"]), "descricao": str(cto_operador or sol.get("cto") or sol["id_caixa_ftth"])}
    elif tipo == "mudanca_endereco":
        pendencias_escolha.append("Caixa de Atendimento (CTO) pendente — informe/selecione no painel")

    if tipo == "mudanca_endereco":
        porta_raw = porta_operador or sol.get("porta")
    else:
        porta_raw = (
            porta_operador
            or sol.get("porta")
            or (onu_antiga.get("porta_ftth") if isinstance(onu_antiga, dict) else None)
            or (onu_antiga.get("ftth_porta") if isinstance(onu_antiga, dict) else None)
            or (login.get("ftth_porta") if isinstance(login, dict) else None)
        )
    porta_str = str(int(porta_raw)) if str(porta_raw or "").strip().isdigit() else str(porta_raw or "").strip()
    if tipo == "mudanca_endereco" and not porta_str:
        pendencias_escolha.append("Porta da Caixa de Atendimento (CTO) pendente — informe no painel")

    # 6. Verificação de ocupante da porta
    ocupante = contexto.get("ocupante") or {}
    id_cli_ocup = str(ocupante.get("id_cliente") or "")
    mesmo_cliente_ocupante = bool(id_cli_atual and id_cli_ocup and id_cli_atual == id_cli_ocup)
    if ocupante.get("ocupada") and not mesmo_cliente_ocupante:
        if ocupante.get("contrato_ativo"):
            motivos_bloqueio.append(
                ocupante.get("motivo")
                or f"Porta {porta_str} da CTO ocupada por contrato ATIVO (cliente/contrato {ocupante.get('id_contrato') or ocupante.get('id_login')})."
            )
        else:
            alertas_plano.append(
                f"Porta {porta_str} ocupada por pré-contrato/inativo (login {ocupante.get('id_login')}) — requer confirmação para liberar."
            )

    # 7. POP, OLT, Autenticação, VLAN e Perfil via services.rules
    pop = contexto.get("pop")
    olt = contexto.get("olt")
    transmissor = contexto.get("transmissor") or {}
    if (not pop or not olt) and transmissor:
        nome_tx = transmissor.get("descricao") or transmissor.get("nome") or ""
        pop_tx, olt_tx = rules.extrair_pop_olt(nome_tx)
        pop = pop or pop_tx
        olt = olt or olt_tx
    if (not pop or not olt) and isinstance(onu, dict):
        pop_onu, olt_onu = rules.extrair_pop_olt(
            onu.get("transmissor_nome") or onu.get("olt_nome") or onu.get("pop_olt") or ""
        )
        pop = pop or pop_onu or onu.get("pop")
        olt = olt or olt_onu or onu.get("olt")

    auth_raw = (
        contexto.get("autenticacao")
        or (login.get("autenticacao") if isinstance(login, dict) else None)
        or (login.get("tipo_autenticacao") if isinstance(login, dict) else None)
        or (login.get("tipo_conexao") if isinstance(login, dict) else None)
        or "IPoE"
    )
    regra_rede = rules.resolver_vlan_perfil(pop, olt, auth_raw)
    autenticacao_norm = regra_rede["autenticacao"]
    vlan_resolvida = regra_rede.get("vlan")
    perfil_resolvido = regra_rede.get("perfil")
    retirar_vlan_login = bool(regra_rede.get("retirar_vlan_login"))

    if regra_rede["modo_execucao"] == "BLOQUEADO":
        if papel_mac == "ANTIGA_JA_CADASTRADA" and not onu:
            alertas_plano.append("VLAN/Perfil serão calculados assim que a ONU nova na OLT for selecionada.")
        else:
            motivos_bloqueio.append(regra_rede.get("motivo") or f"Não foi possível resolver VLAN/Perfil para {pop} / {olt}.")

    # 8. Formatação do login sugerido, MAC/Serial e detecção de troca/remanejamento de ONU
    mac_serial = _mac_clean(
        (onu.get("mac") or onu.get("serial") or onu.get("pon_mac")) if isinstance(onu, dict) else (
            extras.get("serial_novo") or extras.get("serial") or sol.get("mac4") or ""
        )
    )
    pon_id = (
        contexto.get("pon_id")
        or (_extrair_pon_id(onu) if isinstance(onu, dict) else None)
        or (_extrair_pon_id(onu_antiga) if isinstance(onu_antiga, dict) else None)
    )
    login_atual_str = str(login.get("login") or "") if isinstance(login, dict) else ""
    mac_antigo_str = _mac_clean(
        (onu_antiga.get("mac") or onu_antiga.get("serial")) if isinstance(onu_antiga, dict) else extras.get("serial_antigo")
    )

    id_login_str = str(login.get("id") or "") if isinstance(login, dict) else ""
    id_fibra_str = str(onu.get("id") or "") if isinstance(onu, dict) else ""
    id_fibra_antiga = str(onu_antiga.get("id") or "") if isinstance(onu_antiga, dict) else ""

    pon_antigo = _extrair_pon_id(onu_antiga) if isinstance(onu_antiga, dict) else None
    tx_antigo = str(onu_antiga.get("id_transmissor") or "") if isinstance(onu_antiga, dict) else ""
    tx_novo = str(
        (onu.get("id_transmissor") if isinstance(onu, dict) else "")
        or (transmissor.get("id") if isinstance(transmissor, dict) else "")
    )
    slot_pon_ant = rules.extrair_slot_pon(pon_antigo)
    slot_pon_nov = rules.extrair_slot_pon(pon_id)
    mac_diferente = bool(mac_antigo_str and mac_serial and mac_antigo_str != mac_serial)
    pon_diferente = bool(slot_pon_ant and slot_pon_nov and slot_pon_ant != slot_pon_nov)
    olt_diferente = bool(tx_antigo and tx_novo and tx_antigo != tx_novo)
    onu_nova_nao_aut = bool(isinstance(onu, dict) and onu.get("nao_autorizada"))
    fibra_id_diferente = bool(id_fibra_antiga and id_fibra_str and id_fibra_antiga != id_fibra_str)

    if onu_antiga_origem == "nenhuma":
        deve_desautorizar_antiga = False
    elif tipo == "troca_equipamento":
        deve_desautorizar_antiga = bool(isinstance(onu_antiga, dict) and id_fibra_antiga)
    elif tipo == "mudanca_endereco":
        deve_desautorizar_antiga = bool(
            isinstance(onu_antiga, dict)
            and id_fibra_antiga
            and (
                troca_ont_solicitada_bool
                or mac_diferente
                or pon_diferente
                or olt_diferente
                or (onu_nova_nao_aut and fibra_id_diferente)
            )
        )
    else:
        deve_desautorizar_antiga = False

    if troca_ont_solicitada_bool:
        obs_txt = str(extras.get("observacao") or "").strip()
        motivo_ont = str(extras.get("motivo_troca_ont") or "").strip()
        aviso_composto = (
            f"🔁 Troca de ONT solicitada na observação ({motivo_ont or 'intenção composta'}): {obs_txt}"
            if obs_txt
            else "🔁 Troca de ONT solicitada na observação do técnico (intenção composta)."
        )
        if aviso_composto not in alertas_plano:
            alertas_plano.append(aviso_composto)

    onu_id_cli = str(onu.get("id_cliente") or "0") if isinstance(onu, dict) else "0"
    onu_id_ctr = str(onu.get("id_contrato") or "0") if isinstance(onu, dict) else "0"
    tem_vinculo_anterior = bool(
        tipo in ("troca_equipamento", "mudanca_endereco")
        and isinstance(onu, dict)
        and (
            (onu_id_cli not in ("", "0", "None") and onu_id_cli != id_cli_atual)
            or (onu_id_ctr not in ("", "0", "None") and onu_id_ctr != (id_contrato_str or ""))
            or onu.get("vinculo_anterior")
        )
    )

    if autenticacao_norm == "PPPoE":
        # Em PPPoE o login do cliente (usuário + senha) é preservado; não vira SLOT/PON/MAC
        login_sugerido = login_atual_str
    elif tipo == "troca_equipamento":
        login_sugerido = rules.formatar_login_troca(login_atual_str, mac_serial, mac_antigo_str or None) or login_atual_str
    else:
        # Instalação e Mudança de Endereço usam novo <SLOT>/<PON>/<MAC>
        login_sugerido = rules.formatar_login_ativacao(pon_id, mac_serial) or (
            f"{pon_id}/{mac_serial}" if pon_id and mac_serial else login_atual_str
        )

    lat = extras.get("latitude")
    lng = extras.get("longitude")
    id_caixa_str = str(cto.get("id") or "") if isinstance(cto, dict) else ""
    cto_label = (
        str(cto.get("descricao") or cto_operador or sol.get("cto") or id_caixa_str)
        if isinstance(cto, dict)
        else str(cto_operador or sol.get("cto") or "")
    )

    # 9. Cola Manual (sempre preenchida, essencial para PPPOE-ASSISTIDO PPPoE / Manual)
    cola_manual = {
        "cliente": (cliente.get("razao") or cliente.get("nome") or sol.get("nome_cliente")) if isinstance(cliente, dict) else sol.get("nome_cliente"),
        "id_cliente": id_cli_atual,
        "contrato": id_contrato_str or "",
        "autenticacao": autenticacao_norm,
        "pop": regra_rede.get("pop") or pop or "",
        "olt": regra_rede.get("olt") or olt or "",
        "login_atual": login_atual_str,
        "login_sugerido": login_sugerido or "",
        "vlan": vlan_resolvida or "",
        "perfil": perfil_resolvido or "",
        "retirar_vlan_login": retirar_vlan_login,
        "cto": cto_label,
        "id_caixa_ftth": id_caixa_str,
        "porta": porta_str,
        "mac_serial": mac_serial,
        "pon_id": pon_id or "",
        "latitude": str(lat) if lat is not None else "",
        "longitude": str(lng) if lng is not None else "",
    }

    # 9.5 Trava de segurança por Ordem de Serviço (su_oss_chamado)
    validacao_os = contexto.get("validacao_os")
    trava_os_ativa = isinstance(validacao_os, dict) and validacao_os.get("aprovada") is False
    if trava_os_ativa:
        for m_os in (validacao_os.get("motivos") or []):
            if m_os not in alertas_plano:
                alertas_plano.append(m_os)
        pendencias_escolha.append("Validação manual da Trava de O.S. pelo operador no dashboard.")

    # 9.6 Revisão Assistida (mensagens incompletas encaminhadas à Fila)
    if revisao_assistida_bool:
        campos_falt_str = str(extras.get("campos_faltando_msg") or "").strip()
        if not sol.get("mac4") and not onu:
            if "GPON/MAC obrigatório pendente em Revisão Assistida." not in motivos_bloqueio:
                motivos_bloqueio.append("GPON/MAC obrigatório pendente em Revisão Assistida.")
        pendencias_escolha.append(
            f"Solicitação em Revisão Assistida ({campos_falt_str or 'dados incompletos'}) — complete e reprocesse no card."
        )
        aviso_rev = (
            f"🛡️ Revisão Assistida ativa: confira/complete ({campos_falt_str}) antes de aprovar."
            if campos_falt_str
            else "🛡️ Revisão Assistida ativa: confira e salve os dados da solicitação antes de aprovar."
        )
        if aviso_rev not in alertas_plano:
            alertas_plano.append(aviso_rev)

    # 10. Classificação final
    if motivos_bloqueio and not (
        regra_rede["modo_execucao"] == "MANUAL"
        and len(motivos_bloqueio) == 1
        and "VLAN/Perfil" in motivos_bloqueio[0]
    ):
        classificacao = "BLOQUEADO"
    elif regra_rede["modo_execucao"] == "MANUAL" or autenticacao_norm != "IPoE":
        classificacao = "MANUAL"
        alertas_plano.append(
            f"PPPOE-ASSISTIDO: Login com autenticação '{autenticacao_norm}' (não-IPoE). Execução automática bloqueada — utilize a Cola Rápida para conclusão manual."
        )
    elif pendencias_escolha or revisao_assistida_bool or papel_mac == "ANTIGA_JA_CADASTRADA":
        classificacao = "REQUER_ESCOLHA"
    else:
        classificacao = "AUTOMATICO_COM_CONFIRMACAO"

    status_passo_padrao = (
        "BLOQUEADO" if classificacao == "BLOQUEADO"
        else ("MANUAL" if classificacao == "MANUAL" else "PENDENTE")
    )

    # 11. Construção dos passos ordenados
    passos: List[Dict[str, Any]] = []
    ordem = 0

    def _add_passo(
        codigo: str,
        titulo: str,
        modo: str = "AUTO",
        destrutivo: bool = False,
        antes: Any = None,
        depois: Any = None,
        detalhe: str = "",
        parametros: Optional[Dict[str, Any]] = None,
    ) -> None:
        nonlocal ordem
        ordem += 1
        passos.append({
            "ordem": ordem,
            "codigo": codigo,
            "titulo": titulo,
            "modo": "MANUAL" if classificacao == "MANUAL" else modo,
            "destrutivo": bool(destrutivo),
            "status": status_passo_padrao,
            "antes": antes or {},
            "depois": depois or {},
            "detalhe": detalhe,
            "parametros": parametros or {},
        })

    if trava_os_ativa:
        motivo_resumo = "; ".join(validacao_os.get("motivos") or ["O.S. não validada na agenda do técnico."])
        _add_passo(
            codigo="VALIDAR_TRAVA_OS",
            titulo="Confirmar Trava de O.S. (cliente/agenda/técnico conferidos pelo operador)",
            modo="AUTO",
            destrutivo=True,
            detalhe=motivo_resumo,
            parametros={"status_trava": validacao_os.get("status")},
        )

    if multiplos_contratos and not contrato_validado:
        _add_passo(
            codigo="CONFIRMAR_CONTRATO",
            titulo=f"Validar contrato selecionado ({len(contratos)} contratos encontrados para este cliente)",
            modo="AUTO",
            destrutivo=True,
            detalhe="Selecione acima o contrato correto na aba de configuração ou confirme este passo antes de executar.",
            parametros={"id_contrato": id_contrato_str, "total_contratos": len(contratos)},
        )

    # Liberação de porta ocupada por pré-contrato / inativo (aplica-se a Instalação, Troca com nova CTO/porta e Mudança)
    if ocupante.get("ocupada") and not ocupante.get("contrato_ativo") and not mesmo_cliente_ocupante:
        _add_passo(
            codigo="LIBERAR_PORTA_OCUPANTE",
            titulo=f"Liberar porta {porta_str} da CTO (ocupante pré-contrato/inativo)",
            modo="CONFIRMAR",
            destrutivo=True,
            antes={"id_login": ocupante.get("id_login"), "id_caixa_ftth": id_caixa_str, "ftth_porta": porta_str},
            depois={"id_login": ocupante.get("id_login"), "id_caixa_ftth": "0", "ftth_porta": "0"},
            detalhe=f"Remove caixa/porta do login ocupante #{ocupante.get('id_login')} (contrato não ativo).",
            parametros={
                "id_login_ocupante": str(ocupante.get("id_login") or ""),
                "id_fibra_ocupante": str(ocupante.get("id_fibra") or ""),
            },
        )

    nome_bruto = str(
        (cliente.get("razao") or cliente.get("nome") or sol.get("nome_cliente") or "")
        if isinstance(cliente, dict)
        else (sol.get("nome_cliente") or "")
    )
    nome_padrao_fibra = _formatar_nome_fibra(nome_bruto)
    hostname_antigo = str(
        (onu_antiga.get("nome") or onu_antiga.get("hostname") or onu_antiga.get("descricao") or "")
        if isinstance(onu_antiga, dict)
        else ""
    ).strip()

    eh_nao_autorizada = bool(isinstance(onu, dict) and onu.get("nao_autorizada"))
    exige_comodato = tipo == "troca_equipamento" or (
        tipo == "mudanca_endereco" and (mac_diferente or troca_ont_solicitada_bool)
    )

    if tipo == "instalacao":
        # Passo (condicional): Ativar contrato se estiver em Pré-contrato ('P')
        status_ctr = str(contrato.get("status") or "").upper() if isinstance(contrato, dict) else ""
        if status_ctr == "P":
            _add_passo(
                codigo="ATIVAR_CONTRATO",
                titulo=f"Ativar pré-contrato #{id_contrato_str}",
                modo="CONFIRMAR",
                destrutivo=True,
                antes={"id_contrato": id_contrato_str, "status": "P"},
                depois={"id_contrato": id_contrato_str, "status": "A"},
                detalhe="Ativa o contrato para permitir vínculo na fibra.",
                parametros={"id_contrato": id_contrato_str},
            )

        campos_fibra = _montar_campos_fibra(
            onu=onu,
            onu_antiga=None,
            transmissor=transmissor,
            id_cli_atual=id_cli_atual,
            id_contrato_str=id_contrato_str,
            id_login_str=id_login_str,
            id_caixa_str=id_caixa_str,
            porta_str=porta_str,
            nome_fibra=nome_padrao_fibra,
            mac_serial=mac_serial,
            perfil_resolvido=perfil_resolvido,
            pon_id=pon_id,
            vlan_resolvida=vlan_resolvida,
        )
        _add_passo(
            codigo="PREENCHER_CLIENTE_FIBRA",
            titulo="Salvar Cliente Fibra (garantir Contrato, Login, CTO, Porta, Perfil e VLAN)",
            modo="AUTO",
            destrutivo=False,
            antes={
                "id_fibra": id_fibra_str,
                "id_caixa_ftth": onu.get("id_caixa_ftth") if isinstance(onu, dict) else None,
                "porta_ftth": (onu.get("porta_ftth") or onu.get("ftth_porta")) if isinstance(onu, dict) else None,
                "id_perfil": onu.get("id_perfil") if isinstance(onu, dict) else None,
                "vlan": (onu.get("vlan") or onu.get("vlan_uplink")) if isinstance(onu, dict) else None,
            },
            depois={"id_fibra": id_fibra_str, **campos_fibra},
            detalhe=f"Contrato #{id_contrato_str} / Login #{id_login_str} / CTO {cto_label} / Porta {porta_str} / Perfil {perfil_resolvido} / VLAN {vlan_resolvida}",
            parametros={"id_fibra": id_fibra_str, "campos": campos_fibra},
        )

        campos_login: Dict[str, Any] = {
            "login": login_sugerido,
            "id_caixa_ftth": id_caixa_str,
            "ftth_porta": porta_str,
        }
        if autenticacao_norm == "IPoE":
            campos_login["autenticacao"] = "D"
            campos_login["senha"] = ""
            campos_login["agent_circuit_id"] = "" if retirar_vlan_login else "vlan"
        if retirar_vlan_login:
            campos_login["vlan"] = ""
            campos_login["id_vlan"] = "0"
        _add_passo(
            codigo="FORMATAR_LOGIN_SLOT_PON_MAC",
            titulo=(
                f"Manter login PPPoE ({login_atual_str or 'do cliente'}) — processo manual"
                if autenticacao_norm == "PPPoE"
                else (
                    f"Configurar e salvar login IPoE ({login_sugerido})"
                    + (" e retirar VLAN do login (retirar_vlan_login)" if retirar_vlan_login else " (DHCP/IPoE, senha vazia, Agent Circuit ID = vlan)")
                )
            ),
            modo="AUTO",
            destrutivo=False,
            antes={
                "id_login": id_login_str,
                "login": login_atual_str,
                "autenticacao": login.get("autenticacao") if isinstance(login, dict) else None,
                "vlan": login.get("vlan") if isinstance(login, dict) else None,
            },
            depois={"id_login": id_login_str, **campos_login},
            detalhe=f"Login #{id_login_str}: {login_atual_str} -> {login_sugerido} | Auth: {autenticacao_norm} (IXC='D')",
            parametros={"id_login": id_login_str, "campos": campos_login},
        )

        if lat is not None and lng is not None and str(lat).strip() and str(lng).strip():
            campos_loc = {"latitude": str(lat).strip(), "longitude": str(lng).strip()}
            _add_passo(
                codigo="ATUALIZAR_LOCALIZACAO",
                titulo="Atualizar coordenadas de localização no login",
                modo="AUTO",
                destrutivo=False,
                antes={
                    "id_login": id_login_str,
                    "latitude": login.get("latitude") if isinstance(login, dict) else None,
                    "longitude": login.get("longitude") if isinstance(login, dict) else None,
                },
                depois={"id_login": id_login_str, **campos_loc},
                detalhe=f"Lat/Lng: {campos_loc['latitude']}, {campos_loc['longitude']} (GEO-ATUALIZA)",
                parametros={"id_login": id_login_str, "campos": campos_loc},
            )
            if id_contrato_str:
                nota_multi = (
                    " (cliente com múltiplos contratos: cadastro geral do cliente preservado)"
                    if multiplos_contratos
                    else ""
                )
                _add_passo(
                    codigo="ATUALIZAR_LOCALIZACAO_CONTRATO",
                    titulo="Atualizar coordenadas de localização no contrato da O.S.",
                    modo="AUTO",
                    destrutivo=False,
                    antes={
                        "id_contrato": id_contrato_str,
                        "latitude": contrato.get("latitude") if isinstance(contrato, dict) else None,
                        "longitude": contrato.get("longitude") if isinstance(contrato, dict) else None,
                    },
                    depois={"id_contrato": id_contrato_str, **campos_loc},
                    detalhe=f"Contrato #{id_contrato_str} Lat/Lng: {campos_loc['latitude']}, {campos_loc['longitude']}{nota_multi}",
                    parametros={"id_contrato": id_contrato_str, "campos": campos_loc},
                )
            if id_cli_atual and not multiplos_contratos:
                _add_passo(
                    codigo="ATUALIZAR_LOCALIZACAO_CLIENTE",
                    titulo="Atualizar coordenadas de localização no cadastro do cliente",
                    modo="AUTO",
                    destrutivo=False,
                    antes={
                        "id_cliente": id_cli_atual,
                        "latitude": cliente.get("latitude") if isinstance(cliente, dict) else None,
                        "longitude": cliente.get("longitude") if isinstance(cliente, dict) else None,
                    },
                    depois={"id_cliente": id_cli_atual, **campos_loc},
                    detalhe=f"Cliente #{id_cli_atual} Lat/Lng: {campos_loc['latitude']}, {campos_loc['longitude']}",
                    parametros={"id_cliente": id_cli_atual, "campos": campos_loc},
                )

        _add_passo(
            codigo="CHECKUP_E_SALVAR_FIBRA",
            titulo="Retornar à Fibra: checkup geral (Contrato, Login, CTO, Porta, VLAN) e salvar",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "verificacao": "pendente"},
            depois={"id_fibra": id_fibra_str, "id_contrato": id_contrato_str, "id_login": id_login_str, "vlan": vlan_resolvida},
            detalhe="Re-valida todos os campos obrigatórios na fibra e salva antes de clicar em Autorizar.",
            parametros={"id_fibra": id_fibra_str, "campos": campos_fibra},
        )

        _add_passo(
            codigo="AUTORIZAR_ONU_OLT",
            titulo="Autorizar ONU e gravar dispositivo na OLT",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "autorizada_olt": not eh_nao_autorizada},
            depois={"id_fibra": id_fibra_str, "autorizada_olt": True, "gravado_olt": True},
            detalhe="Executa autorização (se pendente) e gravação do dispositivo na OLT.",
            parametros={
                "id_fibra": id_fibra_str,
                "id_onu_nao_autorizada": str(onu.get("id_onu_nao_autorizada") or id_fibra_str) if eh_nao_autorizada else None,
                "nao_autorizada": eh_nao_autorizada,
            },
        )

        _add_passo(
            codigo="VALIDAR_POTENCIA",
            titulo="Validar potência óptica (Regular / Adequado)",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "potencia": "Pendente"},
            depois={"id_fibra": id_fibra_str, "potencia": "Regular / Adequado"},
            detalhe="Verifica nível de sinal RX/TX na OLT e IP no login.",
            parametros={"id_fibra": id_fibra_str, "id_login": id_login_str},
        )

    elif tipo == "mudanca_endereco":
        # Fluxo dedicado: Mudança de Endereço (mesmo contrato, nova CTO/Porta, troca ou remanejamento de ONT)
        if deve_desautorizar_antiga:
            motivo_desaut = (
                "MAC diferente (troca de ONT na mudança)"
                if mac_diferente
                else ("nova PON/OLT no endereço de destino" if (pon_diferente or olt_diferente) else "remanejamento de ONT na OLT")
            )
            _add_passo(
                codigo="DESAUTORIZAR_ONU_ANTIGA",
                titulo=f"Desautorizar ONU antiga ({mac_antigo_str or id_fibra_antiga}) — {motivo_desaut}",
                modo="CONFIRMAR",
                destrutivo=True,
                antes={"id_fibra_antiga": id_fibra_antiga, "mac": mac_antigo_str, "ponid": pon_antigo or "", "status": "Autorizada"},
                depois={"id_fibra_antiga": id_fibra_antiga, "status": "Removida"},
                detalhe=f"Remove autorização anterior na OLT antes de provisionar no novo endereço ({motivo_desaut}).",
                parametros={"id_fibra_antiga": id_fibra_antiga},
            )

        if tem_vinculo_anterior:
            _add_passo(
                codigo="LIMPAR_VINCULO_ANTERIOR_NOVA_ONU",
                titulo="Limpar vínculo de cliente anterior na nova ONU",
                modo="CONFIRMAR",
                destrutivo=True,
                antes={"id_fibra": id_fibra_str, "id_cliente": onu_id_cli, "id_contrato": onu_id_ctr},
                depois={
                    "id_fibra": id_fibra_str,
                    "id_cliente": "0",
                    "id_contrato": "0",
                    "id_login": "0",
                    "id_caixa_ftth": "0",
                    "porta_ftth": "0",
                },
                detalhe="Zera dados residuais de cliente anterior antes de vincular ao cliente atual.",
                parametros={"id_fibra": id_fibra_str},
            )

        if contexto.get("porta_travada"):
            _add_passo(
                codigo="WORKAROUND_CAIXA_TEMPORARIA",
                titulo="Aplicar workaround de caixa temporária para destravar porta no login",
                modo="AUTO",
                destrutivo=False,
                antes={"id_login": id_login_str, "id_caixa_ftth": id_caixa_str, "ftth_porta": porta_str},
                depois={"id_login": id_login_str, "id_caixa_ftth": id_caixa_str, "ftth_porta": porta_str},
                detalhe="Move login para caixa temporária e restaura para a nova caixa com rollback garantido.",
                parametros={
                    "id_login": id_login_str,
                    "id_caixa_original": id_caixa_str,
                    "porta_original": porta_str,
                },
            )

        campos_fibra_mud = _montar_campos_fibra(
            onu=onu,
            onu_antiga=onu_antiga,
            transmissor=transmissor,
            id_cli_atual=id_cli_atual,
            id_contrato_str=id_contrato_str,
            id_login_str=id_login_str,
            id_caixa_str=id_caixa_str,
            porta_str=porta_str,
            nome_fibra=hostname_antigo or nome_padrao_fibra,
            mac_serial=mac_serial,
            perfil_resolvido=perfil_resolvido,
            pon_id=pon_id,
            vlan_resolvida=vlan_resolvida,
        )
        codigo_fibra_mud = "CONFIGURAR_NOVA_ONU_FIBRA" if deve_desautorizar_antiga else "PREENCHER_CLIENTE_FIBRA"
        _add_passo(
            codigo=codigo_fibra_mud,
            titulo="Salvar Cliente Fibra no novo endereço (mesmo Contrato, nova CTO/Porta, PON, Perfil e VLAN)",
            modo="AUTO",
            destrutivo=False,
            antes={
                "id_fibra": id_fibra_str,
                "id_caixa_ftth": (onu_antiga.get("id_caixa_ftth") if isinstance(onu_antiga, dict) else None),
                "porta_ftth": ((onu_antiga.get("porta_ftth") or onu_antiga.get("ftth_porta")) if isinstance(onu_antiga, dict) else None),
                "ponid": pon_antigo,
            },
            depois={"id_fibra": id_fibra_str, **campos_fibra_mud},
            detalhe=f"Mesmo Contrato #{id_contrato_str} / Nova CTO {cto_label} / Porta {porta_str} / PON {pon_id or '—'} / Perfil {perfil_resolvido} / VLAN {vlan_resolvida}",
            parametros={"id_fibra": id_fibra_str, "campos": campos_fibra_mud},
        )

        campos_login_mud: Dict[str, Any] = {
            "login": login_sugerido,
            "id_caixa_ftth": id_caixa_str,
            "ftth_porta": porta_str,
        }
        if autenticacao_norm == "IPoE":
            campos_login_mud["autenticacao"] = "D"
            campos_login_mud["senha"] = ""
            campos_login_mud["agent_circuit_id"] = "" if retirar_vlan_login else "vlan"
        if retirar_vlan_login:
            campos_login_mud["vlan"] = ""
            campos_login_mud["id_vlan"] = "0"
        _add_passo(
            codigo="FORMATAR_LOGIN_SLOT_PON_MAC",
            titulo=(
                f"Manter login PPPoE ({login_atual_str or 'do cliente'}) — processo manual"
                if autenticacao_norm == "PPPoE"
                else (
                    f"Atualizar login IPoE para novo endereço ({login_sugerido})"
                    + (" e retirar VLAN do login (retirar_vlan_login)" if retirar_vlan_login else " (DHCP/IPoE, nova CTO/Porta)")
                )
            ),
            modo="AUTO",
            destrutivo=False,
            antes={
                "id_login": id_login_str,
                "login": login_atual_str,
                "id_caixa_ftth": login.get("id_caixa_ftth") if isinstance(login, dict) else None,
                "ftth_porta": login.get("ftth_porta") if isinstance(login, dict) else None,
                "autenticacao": login.get("autenticacao") if isinstance(login, dict) else None,
            },
            depois={"id_login": id_login_str, **campos_login_mud},
            detalhe=f"Login #{id_login_str}: {login_atual_str} -> {login_sugerido} | CTO {cto_label}/P{porta_str} | Auth: {autenticacao_norm} (IXC='D')",
            parametros={"id_login": id_login_str, "campos": campos_login_mud},
        )

        if lat is not None and lng is not None and str(lat).strip() and str(lng).strip():
            campos_loc = {"latitude": str(lat).strip(), "longitude": str(lng).strip()}
            _add_passo(
                codigo="ATUALIZAR_LOCALIZACAO",
                titulo="Atualizar coordenadas GPS do novo endereço no login",
                modo="AUTO",
                destrutivo=False,
                antes={
                    "id_login": id_login_str,
                    "latitude": login.get("latitude") if isinstance(login, dict) else None,
                    "longitude": login.get("longitude") if isinstance(login, dict) else None,
                },
                depois={"id_login": id_login_str, **campos_loc},
                detalhe=f"Novo endereço Lat/Lng: {campos_loc['latitude']}, {campos_loc['longitude']} (GEO-ATUALIZA)",
                parametros={"id_login": id_login_str, "campos": campos_loc},
            )
            if id_contrato_str:
                nota_multi = (
                    " (cliente com múltiplos contratos: cadastro geral do cliente preservado)"
                    if multiplos_contratos
                    else ""
                )
                _add_passo(
                    codigo="ATUALIZAR_LOCALIZACAO_CONTRATO",
                    titulo="Atualizar coordenadas GPS do novo endereço no contrato da O.S.",
                    modo="AUTO",
                    destrutivo=False,
                    antes={
                        "id_contrato": id_contrato_str,
                        "latitude": contrato.get("latitude") if isinstance(contrato, dict) else None,
                        "longitude": contrato.get("longitude") if isinstance(contrato, dict) else None,
                    },
                    depois={"id_contrato": id_contrato_str, **campos_loc},
                    detalhe=f"Contrato #{id_contrato_str} novo endereço Lat/Lng: {campos_loc['latitude']}, {campos_loc['longitude']}{nota_multi}",
                    parametros={"id_contrato": id_contrato_str, "campos": campos_loc},
                )
            if id_cli_atual and not multiplos_contratos:
                _add_passo(
                    codigo="ATUALIZAR_LOCALIZACAO_CLIENTE",
                    titulo="Atualizar coordenadas GPS do novo endereço no cadastro do cliente",
                    modo="AUTO",
                    destrutivo=False,
                    antes={
                        "id_cliente": id_cli_atual,
                        "latitude": cliente.get("latitude") if isinstance(cliente, dict) else None,
                        "longitude": cliente.get("longitude") if isinstance(cliente, dict) else None,
                    },
                    depois={"id_cliente": id_cli_atual, **campos_loc},
                    detalhe=f"Cliente #{id_cli_atual} novo endereço Lat/Lng: {campos_loc['latitude']}, {campos_loc['longitude']}",
                    parametros={"id_cliente": id_cli_atual, "campos": campos_loc},
                )

        _add_passo(
            codigo="CHECKUP_E_SALVAR_FIBRA",
            titulo="Checkup geral da Fibra no novo endereço (CTO, Porta, Perfil, Comandos e VLAN) e salvar",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "verificacao": "pendente"},
            depois={"id_fibra": id_fibra_str, "id_contrato": id_contrato_str, "id_login": id_login_str, "id_caixa_ftth": id_caixa_str, "porta_ftth": porta_str, "vlan": vlan_resolvida},
            detalhe="Garante todos os campos obrigatórios e comandos do perfil salvos antes de autorizar na OLT.",
            parametros={"id_fibra": id_fibra_str, "campos": campos_fibra_mud},
        )

        _add_passo(
            codigo="AUTORIZAR_ONU_OLT",
            titulo="Autorizar e gravar ONU na OLT do novo endereço",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "autorizada_olt": not eh_nao_autorizada},
            depois={"id_fibra": id_fibra_str, "autorizada_olt": True, "gravado_olt": True},
            detalhe="Autoriza e grava dispositivo na OLT com retry automático se OLT ocupada.",
            parametros={
                "id_fibra": id_fibra_str,
                "id_onu_nao_autorizada": str(onu.get("id_onu_nao_autorizada") or id_fibra_str) if eh_nao_autorizada else None,
                "nao_autorizada": eh_nao_autorizada,
            },
        )

        _add_passo(
            codigo="VALIDAR_POTENCIA",
            titulo="Validar potência óptica e conectividade no novo endereço",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "potencia": "Pendente"},
            depois={"id_fibra": id_fibra_str, "potencia": "Regular / Adequado"},
            detalhe="Monitora sinal RX/TX na OLT e IP no login até estabilizar.",
            parametros={"id_fibra": id_fibra_str, "id_login": id_login_str},
        )

        if mac_diferente or troca_ont_solicitada_bool:
            _add_passo(
                codigo="LEMBRETE_COMODATO",
                titulo="Lembrete operacional: conferir equipamento em Comodato no contrato (troca de ONT na mudança)",
                modo="INFO",
                destrutivo=False,
                antes={"comodato": "Conferência pendente"},
                depois={"comodato": "Lembrete exibido ao operador"},
                detalhe="ONT alterada durante a mudança de endereço — conferir atualização do Comodato no contrato.",
                parametros={"id_contrato": id_contrato_str},
            )

    else:
        # Fluxo: Troca de Equipamento (troca_equipamento) — permanece no mesmo contrato
        if deve_desautorizar_antiga:
            _add_passo(
                codigo="DESAUTORIZAR_ONU_ANTIGA",
                titulo=f"Desautorizar e remover ONU antiga ({mac_antigo_str or id_fibra_antiga})",
                modo="CONFIRMAR",
                destrutivo=True,
                antes={"id_fibra_antiga": id_fibra_antiga, "mac": mac_antigo_str, "status": "Autorizada"},
                depois={"id_fibra_antiga": id_fibra_antiga, "status": "Removida"},
                detalhe="Executa exclusão do dispositivo antigo na OLT para liberar a porta.",
                parametros={"id_fibra_antiga": id_fibra_antiga},
            )

        if tem_vinculo_anterior:
            _add_passo(
                codigo="LIMPAR_VINCULO_ANTERIOR_NOVA_ONU",
                titulo="Limpar vínculo de cliente anterior na nova ONU",
                modo="CONFIRMAR",
                destrutivo=True,
                antes={
                    "id_fibra": id_fibra_str,
                    "id_cliente": onu_id_cli,
                    "id_contrato": onu_id_ctr,
                },
                depois={
                    "id_fibra": id_fibra_str,
                    "id_cliente": "0",
                    "id_contrato": "0",
                    "id_login": "0",
                    "id_caixa_ftth": "0",
                    "porta_ftth": "0",
                },
                detalhe="Zera dados residuais de cliente anterior antes de vincular ao cliente atual.",
                parametros={"id_fibra": id_fibra_str},
            )

        if contexto.get("porta_travada"):
            _add_passo(
                codigo="WORKAROUND_CAIXA_TEMPORARIA",
                titulo="Aplicar workaround de caixa temporária para destravar porta no login",
                modo="AUTO",
                destrutivo=False,
                antes={"id_login": id_login_str, "id_caixa_ftth": id_caixa_str, "ftth_porta": porta_str},
                depois={"id_login": id_login_str, "id_caixa_ftth": id_caixa_str, "ftth_porta": porta_str},
                detalhe="Move login para caixa temporária e restaura para a caixa original com rollback garantido.",
                parametros={
                    "id_login": id_login_str,
                    "id_caixa_original": id_caixa_str,
                    "porta_original": porta_str,
                },
            )

        campos_nova_fibra = _montar_campos_fibra(
            onu=onu,
            onu_antiga=onu_antiga,
            transmissor=transmissor,
            id_cli_atual=id_cli_atual,
            id_contrato_str=id_contrato_str,
            id_login_str=id_login_str,
            id_caixa_str=id_caixa_str,
            porta_str=porta_str,
            nome_fibra=hostname_antigo or nome_padrao_fibra,
            mac_serial=mac_serial,
            perfil_resolvido=perfil_resolvido,
            pon_id=pon_id,
            vlan_resolvida=vlan_resolvida,
        )
        _add_passo(
            codigo="CONFIGURAR_NOVA_ONU_FIBRA",
            titulo="Configurar nova ONU em Cliente Fibra (mesmo Contrato, Projeto 7, PON, Perfil e VLAN)",
            modo="AUTO",
            destrutivo=False,
            antes={
                "id_fibra": id_fibra_str,
                "id_caixa_ftth": onu.get("id_caixa_ftth") if isinstance(onu, dict) else None,
                "porta_ftth": (onu.get("porta_ftth") or onu.get("ftth_porta")) if isinstance(onu, dict) else None,
            },
            depois={"id_fibra": id_fibra_str, **campos_nova_fibra},
            detalhe=f"Contrato #{id_contrato_str} / CTO {cto_label} / Porta {porta_str} / PON {pon_id or '—'} / Perfil {perfil_resolvido} / VLAN {vlan_resolvida}",
            parametros={"id_fibra": id_fibra_str, "campos": campos_nova_fibra},
        )

        # Atualizar login preservando prefixo (em IPoE) e aplicando regras reais do IXC (autenticacao='D')
        campos_login_troca: Dict[str, Any] = {
            "login": login_sugerido,
            "id_caixa_ftth": id_caixa_str,
            "ftth_porta": porta_str,
        }
        if autenticacao_norm == "IPoE":
            campos_login_troca["autenticacao"] = "D"
            campos_login_troca["senha"] = ""
            campos_login_troca["agent_circuit_id"] = "" if retirar_vlan_login else "vlan"
        if retirar_vlan_login:
            campos_login_troca["vlan"] = ""
            campos_login_troca["id_vlan"] = "0"
        if lat is not None and lng is not None and str(lat).strip() and str(lng).strip():
            campos_login_troca["latitude"] = str(lat).strip()
            campos_login_troca["longitude"] = str(lng).strip()
        _add_passo(
            codigo="ATUALIZAR_LOGIN_TROCA",
            titulo=(
                f"Manter login PPPoE ({login_atual_str or 'do cliente'}) — processo manual"
                if autenticacao_norm == "PPPoE"
                else f"Atualizar login IPoE com novo serial ({login_sugerido})"
            ),
            modo="AUTO",
            destrutivo=False,
            antes={"id_login": id_login_str, "login": login_atual_str, "autenticacao": login.get("autenticacao") if isinstance(login, dict) else None},
            depois={"id_login": id_login_str, **campos_login_troca},
            detalhe=f"Preserva prefixo: {login_atual_str} -> {login_sugerido} | Auth: {autenticacao_norm} (IXC='D')",
            parametros={"id_login": id_login_str, "campos": campos_login_troca},
        )

        # Checkup geral e salvamento da fibra (garante script 'comandos' do perfil antes de autorizar na OLT)
        _add_passo(
            codigo="CHECKUP_E_SALVAR_FIBRA",
            titulo="Checkup geral da nova Fibra (Contrato, Login, CTO, Porta, Comandos e VLAN) e salvar",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "verificacao": "pendente"},
            depois={"id_fibra": id_fibra_str, "id_contrato": id_contrato_str, "id_login": id_login_str, "vlan": vlan_resolvida},
            detalhe="Garante campos obrigatórios e comandos do perfil salvos antes de gravar/autorizar na OLT.",
            parametros={"id_fibra": id_fibra_str, "campos": campos_nova_fibra},
        )

        _add_passo(
            codigo="AUTORIZAR_NOVA_ONU_OLT",
            titulo="Autorizar e gravar nova ONU na OLT",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "gravado_olt": False},
            depois={"id_fibra": id_fibra_str, "gravado_olt": True},
            detalhe="Autoriza e grava nova ONU na OLT com retry automático se OLT ocupada.",
            parametros={
                "id_fibra": id_fibra_str,
                "id_onu_nao_autorizada": str(onu.get("id_onu_nao_autorizada") or id_fibra_str) if eh_nao_autorizada else None,
                "nao_autorizada": eh_nao_autorizada,
            },
        )

        _add_passo(
            codigo="VALIDAR_POTENCIA",
            titulo="Validar potência óptica (aguardar sincronização se Indefinido)",
            modo="AUTO",
            destrutivo=False,
            antes={"id_fibra": id_fibra_str, "potencia": "Indefinido"},
            depois={"id_fibra": id_fibra_str, "potencia": "Regular / Adequado"},
            detalhe="Consulta potência RX/TX na OLT e IP no login até estabilizar.",
            parametros={"id_fibra": id_fibra_str, "id_login": id_login_str},
        )

        _add_passo(
            codigo="LEMBRETE_COMODATO",
            titulo="Lembrete operacional: conferir equipamento em Comodato no contrato",
            modo="INFO",
            destrutivo=False,
            antes={"comodato": "Conferência pendente"},
            depois={"comodato": "Lembrete exibido ao operador"},
            detalhe="Conferir atualização do patrimônio/comodato da ONU retirada e instalada.",
            parametros={"id_contrato": id_contrato_str},
        )

    # 12. Checagens Finais estruturadas para a UI ("Validação Final do Operador")
    pop_final = regra_rede.get("pop") or pop
    olt_final = regra_rede.get("olt") or olt
    checagens_finais = _construir_checagens_finais(
        tipo=tipo,
        validacao_os=validacao_os,
        contrato=contrato,
        contratos=contratos,
        multiplos_contratos=multiplos_contratos,
        contrato_validado=contrato_validado,
        onu=onu,
        onus_candidatas=onus_candidatas,
        onu_antiga=onu_antiga,
        onu_antiga_origem=onu_antiga_origem,
        papel_mac=papel_mac,
        deve_desautorizar_antiga=deve_desautorizar_antiga,
        tem_vinculo_anterior=tem_vinculo_anterior,
        mac_serial=mac_serial,
        mac_antigo_str=mac_antigo_str,
        pop=pop_final,
        olt=olt_final,
        pon_id=pon_id,
        cto_label=cto_label,
        id_caixa_str=id_caixa_str,
        ctos_candidatas=ctos_candidatas,
        porta_str=porta_str,
        ocupante=ocupante,
        mesmo_cliente_ocupante=mesmo_cliente_ocupante,
        caixa_definida_operador=caixa_definida_operador,
        autenticacao_norm=autenticacao_norm,
        vlan_resolvida=vlan_resolvida,
        perfil_resolvido=perfil_resolvido,
        retirar_vlan_login=retirar_vlan_login,
        exige_comodato=exige_comodato,
    )

    pronto_aprovacao_final = (
        classificacao == "AUTOMATICO_COM_CONFIRMACAO"
        and not any(c["status"] in ("erro", "pendente") for c in checagens_finais)
    )
    id_caixa_antiga = str(onu_antiga.get("id_caixa_ftth") or "") if isinstance(onu_antiga, dict) else ""
    cto_alterada = bool(
        tipo == "mudanca_endereco"
        or (id_caixa_str and id_caixa_antiga and id_caixa_str != id_caixa_antiga)
        or caixa_definida_operador
    )
    onu_antiga_resumo: Optional[Dict[str, Any]] = (
        {
            "id": str(onu_antiga.get("id") or ""),
            "mac": str(onu_antiga.get("mac") or ""),
            "ponid": str(_extrair_pon_id(onu_antiga) or ""),
        }
        if isinstance(onu_antiga, dict) and onu_antiga.get("id") is not None
        else None
    )

    return {
        "tipo": tipo,
        "classificacao": classificacao,
        "modo_execucao": regra_rede["modo_execucao"],
        "pop": pop_final,
        "olt": olt_final,
        "autenticacao": autenticacao_norm,
        "vlan": vlan_resolvida,
        "perfil": perfil_resolvido,
        "retirar_vlan_login": retirar_vlan_login,
        "papel_mac": papel_mac,
        "onu_antiga_origem": onu_antiga_origem,
        "onu_antiga_resumo": onu_antiga_resumo,
        "fibras_antigas_disponiveis": fibras_antigas_disponiveis,
        "onus_nao_aut_disponiveis": list(contexto.get("onus_nao_aut_disponiveis") or []),
        "observacao": str(extras.get("observacao") or ""),
        "troca_ont_solicitada": bool(troca_ont_solicitada_bool),
        "id_cliente_msg": str(extras.get("id_cliente_msg") or ""),
        "revisao_assistida": bool(revisao_assistida_bool),
        "motivos_bloqueio": motivos_bloqueio,
        "pendencias_escolha": pendencias_escolha,
        "alertas": alertas_plano,
        "cola_manual": cola_manual,
        "multiplos_contratos": multiplos_contratos,
        "contrato_validado": contrato_validado,
        "id_contrato_selecionado": id_contrato_str,
        "mantem_mesmo_contrato": tipo in ("troca_equipamento", "mudanca_endereco"),
        "cto_alterada": cto_alterada,
        "pronto_aprovacao_final": pronto_aprovacao_final,
        "checagens_finais": checagens_finais,
        "contratos_disponiveis": [
            {
                "id": str(c.get("id") or ""),
                "status": c.get("status"),
                "status_label": c.get("status_label") or STATUS_CONTRATO_LABELS.get(str(c.get("status") or "").upper(), c.get("status")),
                "status_internet": c.get("status_internet"),
            }
            for c in contratos
        ],
        "passos": passos,
    }
