"""Serviços da Visão ADM: Equipamentos a Subir, Agenda do Dia, Potência Óptica e Recibo SHA-256."""
import asyncio
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from database import panel
from services import provisioning, rules
from services.ixc_api import IXCClient

# Estado isolado da varredura assíncrona de ONUs não autorizadas (não bloqueia HTTP nem outros módulos)
_OLT_BG_TTL_SECONDS = 45.0
_OLT_BG_STATE: Dict[str, Any] = {
    "onus": [],
    "transmissores": {},
    "atualizado_em": None,
    "ts": 0.0,
    "varrendo": False,
    "erro": None,
    "task": None,
}


async def _executar_varredura_onus_bg(forcar: bool = False) -> None:
    _OLT_BG_STATE["varrendo"] = True
    try:
        ixc = IXCClient()
        erro_olt: Optional[str] = None
        onus_olt: List[Dict[str, Any]] = []
        tx_map: Dict[str, Dict[str, Any]] = {}
        try:
            if hasattr(ixc, "realizar_nova_consulta_onus"):
                await ixc.realizar_nova_consulta_onus(forcar=forcar)
            onus_olt = await ixc.listar_onus_nao_autorizadas() or []
        except Exception as e:
            erro_olt = str(e)
            onus_olt = list(_OLT_BG_STATE.get("onus") or [])

        try:
            txs = await ixc.listar_transmissores() or []
            for t in txs:
                if t.get("id") is not None:
                    tx_map[str(t["id"])] = t
        except Exception:
            tx_map = dict(_OLT_BG_STATE.get("transmissores") or {})

        _OLT_BG_STATE["onus"] = onus_olt
        if tx_map:
            _OLT_BG_STATE["transmissores"] = tx_map
        _OLT_BG_STATE["erro"] = erro_olt
        _OLT_BG_STATE["ts"] = time.monotonic()
        _OLT_BG_STATE["atualizado_em"] = datetime.now().strftime("%H:%M:%S")
    finally:
        _OLT_BG_STATE["varrendo"] = False
        _OLT_BG_STATE["task"] = None


def disparar_varredura_onus_background(forcar: bool = False) -> bool:
    """Inicia varredura das ONUs não autorizadas em segundo plano sem bloquear o caller."""
    task = _OLT_BG_STATE.get("task")
    if task is not None and not task.done():
        return False
    now = time.monotonic()
    idade = now - float(_OLT_BG_STATE.get("ts") or 0.0)
    if not forcar and _OLT_BG_STATE.get("atualizado_em") and idade < _OLT_BG_TTL_SECONDS:
        return False
    _OLT_BG_STATE["varrendo"] = True
    _OLT_BG_STATE["task"] = asyncio.create_task(_executar_varredura_onus_bg(forcar=forcar))
    return True


def _mac_clean(val: Any) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(val or "")).upper()


def _extrair_dbm(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    m = re.search(r"([+-]?\d+(?:[.,]\d+)?)", str(val))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def classificar_potencia_optica(rx_val: Any) -> Dict[str, Any]:
    """
    Classifica a potência óptica RX (dBm) conforme docs/visao_adm_equipamentos_agenda.md:
      - Normal: -15.00 dBm até -23.00 dBm
      - Alerta: -23.01 dBm até -27.00 dBm
      - Crítico: pior que -27.00 dBm (ou acima de -15.00 dBm / saturação)
      - Sem leitura: quando não há medição numérica disponível
    """
    rx = _extrair_dbm(rx_val)
    if rx is None:
        return {"rx_dbm": None, "status": "Sem leitura", "nivel": "neutro"}
    if -23.0 <= rx <= -15.0:
        return {"rx_dbm": round(rx, 2), "status": "Normal", "nivel": "normal"}
    if -27.0 <= rx < -23.0:
        return {"rx_dbm": round(rx, 2), "status": "Alerta", "nivel": "alerta"}
    return {"rx_dbm": round(rx, 2), "status": "Crítico", "nivel": "critico"}


def _extrair_potencia_de_registros(sol: Dict[str, Any], passos: List[Dict[str, Any]], logs_aud: List[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float]]:
    """Tenta extrair (rx_dbm, tx_dbm) dos passos executados, resolução ou auditoria da solicitação."""
    rx = tx = None
    for p in passos:
        for fonte in (p.get("depois"), p.get("depois_json"), p.get("detalhe")):
            if isinstance(fonte, dict):
                rx = rx if rx is not None else _extrair_dbm(fonte.get("rx") or fonte.get("sinal_rx") or fonte.get("potencia_rx"))
                tx = tx if tx is not None else _extrair_dbm(fonte.get("tx") or fonte.get("sinal_tx") or fonte.get("potencia_tx"))
            elif isinstance(fonte, str):
                if rx is None and (m := re.search(r"rx\s*[:=]?\s*([+-]?\d+(?:[.,]\d+)?)", fonte, re.I)):
                    rx = _extrair_dbm(m.group(1))
                if tx is None and (m := re.search(r"tx\s*[:=]?\s*([+-]?\d+(?:[.,]\d+)?)", fonte, re.I)):
                    tx = _extrair_dbm(m.group(1))
    for lg in logs_aud:
        det = str(lg.get("detalhe") or "")
        if rx is None and (m := re.search(r"rx\s*[:=]?\s*([+-]?\d+(?:[.,]\d+)?)", det, re.I)):
            rx = _extrair_dbm(m.group(1))
        if tx is None and (m := re.search(r"tx\s*[:=]?\s*([+-]?\d+(?:[.,]\d+)?)", det, re.I)):
            tx = _extrair_dbm(m.group(1))
    return rx, tx


async def listar_equipamentos_a_subir(
    client: Optional[IXCClient] = None,
    forcar_consulta: bool = False,
    nao_bloqueante: bool = False,
) -> Dict[str, Any]:
    """
    Cruza em tempo real:
      1) Provedor -> Autorizar ONUs -> Realizar nova consulta -> fh_onu_nao_autorizadas
      2) Solicitações ativas no painel (PENDENTE, PLANEJADA, PROCESSANDO, EM_EXECUCAO, FALHA_PARCIAL)
    Quando nao_bloqueante=True (usado pelo painel web), retorna imediatamente o cache em memória
    e dispara a varredura OLT em uma task de background isolada — zero travamento.
    """
    onus_olt: List[Dict[str, Any]] = []
    transmissores_map: Dict[str, Dict[str, Any]] = {}
    erro_olt: Optional[str] = None

    if nao_bloqueante and client is None:
        disparar_varredura_onus_background(forcar=forcar_consulta)
        onus_olt = list(_OLT_BG_STATE.get("onus") or [])
        transmissores_map = dict(_OLT_BG_STATE.get("transmissores") or {})
        erro_olt = _OLT_BG_STATE.get("erro")
    else:
        ixc = client or IXCClient()
        try:
            if hasattr(ixc, "realizar_nova_consulta_onus"):
                await ixc.realizar_nova_consulta_onus(forcar=forcar_consulta)
            onus_olt = await ixc.listar_onus_nao_autorizadas() or []
        except Exception as e:
            erro_olt = str(e)
            onus_olt = []

        try:
            txs = await ixc.listar_transmissores() or []
            for t in txs:
                if t.get("id") is not None:
                    transmissores_map[str(t["id"])] = t
        except Exception:
            pass

    # Carrega solicitações ativas do banco local
    solicitacoes: List[Dict[str, Any]] = []
    ids_vistos = set()
    for st in ("PENDENTE", "PLANEJADA", "PROCESSANDO", "EM_EXECUCAO", "FALHA_PARCIAL"):
        for s in (await panel.list_solicitacoes(st) or []):
            if s["id"] not in ids_vistos:
                ids_vistos.add(s["id"])
                solicitacoes.append(s)

    itens: List[Dict[str, Any]] = []
    onus_pareadas = set()

    for sol in solicitacoes:
        mac4_sol = _mac_clean(sol.get("mac4"))[-4:]
        res = sol.get("resolucao") if isinstance(sol.get("resolucao"), dict) else {}
        plano = res.get("plano") if isinstance(res.get("plano"), dict) else {}
        extras = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}

        # Procura match nas ONUs não autorizadas da OLT (com preferência ponto 7)
        matches_olt = rules.selecionar_onu_ponto_preferido(onus_olt, mac4_sol) if mac4_sol else []
        onu_match = matches_olt[0] if matches_olt else None
        if onu_match:
            onus_pareadas.add(str(onu_match.get("id") or _mac_clean(onu_match.get("mac") or onu_match.get("serial"))))

        # Também considera se o resolver já encontrou a ONU no IXC
        onu_resolvida = bool(onu_match or (res.get("onus_final") or []) or plano.get("classificacao") == "AUTOMATICO_COM_CONFIRMACAO")

        if onu_match or onu_resolvida:
            estado_cruzamento = "PRONTA_PARA_SUBIR"
        else:
            estado_cruzamento = "AGUARDANDO_SINAL"

        id_tx = str((onu_match or {}).get("id_transmissor") or (onu_match or {}).get("id_olt") or "")
        tx_obj = transmissores_map.get(id_tx) or {}
        olt_nome = tx_obj.get("descricao") or tx_obj.get("nome") or (
            f"{plano.get('pop') or res.get('pop') or ''} {plano.get('olt') or res.get('olt') or ''}".strip()
        )
        pop, olt = rules.extrair_pop_olt(olt_nome) if olt_nome else (plano.get("pop") or res.get("pop"), plano.get("olt") or res.get("olt"))

        auth_atual = extras.get("autenticacao_operador") or res.get("autenticacao") or plano.get("autenticacao") or "IPoE"
        regra_ipoe = rules.resolver_vlan_perfil(pop, olt, "IPoE")
        regra_pppoe = rules.resolver_vlan_perfil(pop, olt, "PPPoE")

        serial_completo = _mac_clean(
            (onu_match or {}).get("mac")
            or (onu_match or {}).get("serial")
            or (plano.get("cola_manual") or {}).get("mac_serial")
            or extras.get("serial")
            or sol.get("mac4")
        )
        pon_id = (
            (onu_match or {}).get("ponid")
            or (onu_match or {}).get("pon_id")
            or (plano.get("cola_manual") or {}).get("pon_id")
            or ""
        )

        passos = await panel.listar_passos_solicitacao(sol["id"]) or plano.get("passos") or []

        itens.append({
            "estado": estado_cruzamento,
            "solicitacao_id": sol["id"],
            "status_solicitacao": sol["status"],
            "tipo": sol.get("tipo"),
            "criado_em": sol.get("criado_em"),
            "tecnico": sol.get("tecnico_nome"),
            "cliente": sol.get("nome_cliente"),
            "contrato": (plano.get("cola_manual") or {}).get("contrato") or "",
            "cto": (plano.get("cola_manual") or {}).get("cto") or sol.get("cto") or "",
            "porta": sol.get("porta") or "",
            "mac4": mac4_sol,
            "serial": serial_completo,
            "olt_nome": olt_nome or "—",
            "pop": pop or "",
            "olt": olt or "",
            "pon_id": pon_id,
            "perfil": plano.get("perfil") or regra_ipoe.get("perfil") or "",
            "autenticacao": auth_atual,
            "vlan_ipoe": regra_ipoe.get("vlan") or "",
            "vlan_pppoe": regra_pppoe.get("vlan") or "",
            "classificacao": plano.get("classificacao") or sol.get("classificacao") or "",
            "validacao": bool(extras.get("validacao") in ("1", True, "true")),
            "canal_validacao": extras.get("canal_validacao") or "",
            "checklist_prevoo": [
                {"ok": bool(sol.get("cto") and sol.get("porta")), "texto": "CTO e Porta informadas"},
                {"ok": bool(onu_match or onu_resolvida), "texto": f"ONU detectada na OLT{f' (PON {pon_id})' if pon_id else ''}"},
                {"ok": bool(plano.get("vlan") or regra_ipoe.get("vlan")), "texto": "Regra de Perfil e VLAN Uplink compilada"},
            ],
            "passos": passos,
        })

    # ONUs detectadas na OLT que ainda não têm mensagem/solicitação do técnico
    for onu in onus_olt:
        chave = str(onu.get("id") or _mac_clean(onu.get("mac") or onu.get("serial")))
        if chave in onus_pareadas:
            continue
        serial = _mac_clean(onu.get("mac") or onu.get("serial") or onu.get("pon_mac"))
        id_tx = str(onu.get("id_transmissor") or onu.get("id_olt") or "")
        tx_obj = transmissores_map.get(id_tx) or {}
        olt_nome = tx_obj.get("descricao") or tx_obj.get("nome") or (f"OLT #{id_tx}" if id_tx else "OLT")
        pop, olt = rules.extrair_pop_olt(olt_nome)
        regra_ipoe = rules.resolver_vlan_perfil(pop, olt, "IPoE")
        regra_pppoe = rules.resolver_vlan_perfil(pop, olt, "PPPoE")
        pon_id = str(onu.get("ponid") or onu.get("pon_id") or "")

        itens.append({
            "estado": "HARDWARE_IDENTIFICADO",
            "solicitacao_id": None,
            "onu_olt_id": str(onu.get("id") or ""),
            "status_solicitacao": "SEM_OS",
            "tipo": "instalacao",
            "criado_em": None,
            "tecnico": "Aguardando técnico no Telegram",
            "cliente": "Aguardando O.S. / Mensagem",
            "contrato": "",
            "cto": "",
            "porta": "",
            "mac4": serial[-4:] if len(serial) >= 4 else serial,
            "serial": serial,
            "olt_nome": olt_nome,
            "pop": pop or "",
            "olt": olt or "",
            "pon_id": pon_id,
            "perfil": regra_ipoe.get("perfil") or "",
            "autenticacao": "IPoE",
            "vlan_ipoe": regra_ipoe.get("vlan") or "",
            "vlan_pppoe": regra_pppoe.get("vlan") or "",
            "classificacao": "HARDWARE_IDENTIFICADO",
            "checklist_prevoo": [
                {"ok": False, "texto": "Aguardando mensagem do técnico no Telegram"},
                {"ok": True, "texto": f"ONU detectada na OLT{f' (PON {pon_id})' if pon_id else ''}"},
                {"ok": bool(regra_ipoe.get("vlan")), "texto": "Regra de Perfil e VLAN Uplink pronta"},
            ],
            "passos": [],
        })

    ordem_prioridade = {"PRONTA_PARA_SUBIR": 0, "AGUARDANDO_SINAL": 1, "HARDWARE_IDENTIFICADO": 2}
    itens.sort(key=lambda x: (ordem_prioridade.get(x["estado"], 9), -(x["solicitacao_id"] or 0)))

    amostra_onus: List[Dict[str, Any]] = []
    pareadas_sol_map: Dict[str, Any] = {}
    for it in itens:
        if it.get("solicitacao_id") and it.get("mac"):
            pareadas_sol_map[_mac_clean(it.get("mac"))] = it.get("solicitacao_id")

    for onu in onus_olt[:24]:
        mac_raw = str(onu.get("mac") or onu.get("serial") or "").strip()
        mac_cl = _mac_clean(mac_raw)
        id_tx = str(onu.get("id_transmissor") or onu.get("id_olt") or "")
        tx_obj = transmissores_map.get(id_tx) or {}
        olt_lbl = str(tx_obj.get("descricao") or tx_obj.get("nome") or (f"OLT #{id_tx}" if id_tx else "OLT")).strip()
        pon_lbl = str(onu.get("ponid") or onu.get("pon") or onu.get("porta_pon") or "").strip()
        modelo_lbl = str(onu.get("onu_tipo") or onu.get("modelo") or onu.get("tipo") or "").strip()
        sid_match = pareadas_sol_map.get(mac_cl)
        amostra_onus.append({
            "mac": mac_raw,
            "mac4": mac_cl[-4:] if len(mac_cl) >= 4 else mac_cl,
            "olt": olt_lbl,
            "pon": pon_lbl,
            "modelo": modelo_lbl,
            "casada": bool(sid_match),
            "solicitacao_id": sid_match,
        })

    resumo = {
        "prontas": sum(1 for i in itens if i["estado"] == "PRONTA_PARA_SUBIR"),
        "hardware_sem_os": sum(1 for i in itens if i["estado"] == "HARDWARE_IDENTIFICADO"),
        "aguardando_sinal": sum(1 for i in itens if i["estado"] == "AGUARDANDO_SINAL"),
        "total": len(itens),
        "erro_olt": erro_olt,
    }
    olt_scan = {
        "varrendo": bool(_OLT_BG_STATE.get("varrendo")) if nao_bloqueante else False,
        "atualizado_em": _OLT_BG_STATE.get("atualizado_em") if nao_bloqueante else datetime.now().strftime("%H:%M:%S"),
        "total_onus_olt": len(onus_olt),
        "erro": erro_olt,
        "amostra_onus": amostra_onus,
    }
    return {"resumo": resumo, "itens": itens, "olt_scan": olt_scan}


async def autorizar_via_adm(bot, operador: str, body: Dict[str, Any], client: Optional[IXCClient] = None) -> Dict[str, Any]:
    """Executa autorização unificada pela Visão ADM (define IPoE/PPPoE se enviado e dispara fluxo adequado)."""
    sid = body.get("solicitacao_id") or body.get("id")
    if not sid:
        return {"ok": False, "erro": "Informe solicitacao_id para autorizar."}
    sid_int = int(sid)

    auth = str(body.get("autenticacao") or "").strip()
    if auth:
        res_auth = await provisioning.definir_autenticacao(sid_int, auth, operador, client=client)
        if not res_auth.get("ok"):
            return res_auth

    sol = await panel.get_solicitacao(sid_int)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada."}

    plano = (sol.get("resolucao") or {}).get("plano") or {}
    if plano.get("classificacao") == "MANUAL" or rules.normalizar_autenticacao(auth) == "PPPoE":
        if body.get("concluir_manual"):
            return await provisioning.marcar_manual(bot, sid_int, operador, str(body.get("observacao") or ""))
        return {
            "ok": False,
            "status": "MANUAL",
            "erro": "Conexão PPPoE/Manual (PPPOE-ASSISTIDO): utilize a Cola Rápida e clique em concluir manualmente.",
            "cola_manual": plano.get("cola_manual"),
        }

    return await provisioning.aprovar(bot, sid_int, operador, body, client=client)


async def listar_agenda_do_dia(
    data_iso: Optional[str] = None,
    operador: Optional[str] = None,
    tecnico: Optional[str] = None,
    status_potencia: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Monta a linha do tempo cronológica da Agenda do Dia com potência óptica e hash SHA-256 rastreável.
    """
    alvo_data = (data_iso or datetime.now(timezone.utc).strftime("%Y-%m-%d")).strip()
    todas = await panel.list_solicitacoes(None, limit=500)
    auditoria_all = await panel.list_auditoria(1000)
    integridade = await panel.verificar_integridade_auditoria()

    aud_por_sid: Dict[int, List[Dict[str, Any]]] = {}
    for a in auditoria_all:
        sid = a.get("solicitacao_id")
        if sid is not None:
            aud_por_sid.setdefault(int(sid), []).append(a)

    registros: List[Dict[str, Any]] = []
    for sol in todas:
        ts_ref = str(sol.get("decidido_em") or sol.get("criado_em") or "")
        if alvo_data and not ts_ref.startswith(alvo_data):
            continue
        if sol.get("status") not in ("SUCESSO", "APROVADA", "EXECUTADA", "FALHA_PARCIAL", "REJEITADA"):
            continue

        op_sol = str(sol.get("decidido_por") or "")
        tec_sol = str(sol.get("tecnico_nome") or "")
        if operador and operador.lower() not in op_sol.lower():
            continue
        if tecnico and tecnico.lower() not in tec_sol.lower():
            continue

        sid = int(sol["id"])
        logs_sid = aud_por_sid.get(sid, [])
        passos = await panel.listar_passos_solicitacao(sid)
        rx, tx = _extrair_potencia_de_registros(sol, passos, logs_sid)
        pot_info = classificar_potencia_optica(rx)

        if status_potencia and pot_info["nivel"] != status_potencia.lower():
            continue

        res = sol.get("resolucao") if isinstance(sol.get("resolucao"), dict) else {}
        plano = res.get("plano") if isinstance(res.get("plano"), dict) else {}
        cola = plano.get("cola_manual") if isinstance(plano.get("cola_manual"), dict) else {}
        extras = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}

        # Último hash SHA-256 vinculado à solicitação
        log_hash = next((l for l in logs_sid if l.get("hash_atual")), None)
        hash_atual = log_hash.get("hash_atual") if log_hash else None

        registros.append({
            "solicitacao_id": sid,
            "horario": ts_ref,
            "status": sol.get("status"),
            "operador": op_sol or "sistema",
            "tecnico": tec_sol or "—",
            "cliente": sol.get("nome_cliente") or "—",
            "contrato": cola.get("contrato") or "",
            "cto": cola.get("cto") or sol.get("cto") or "—",
            "porta": sol.get("porta") or "—",
            "serial": cola.get("mac_serial") or extras.get("serial") or sol.get("mac4") or "—",
            "modo": extras.get("autenticacao_operador") or res.get("autenticacao") or plano.get("autenticacao") or "IPoE",
            "potencia_rx": pot_info["rx_dbm"],
            "potencia_tx": round(tx, 2) if tx is not None else None,
            "potencia_status": pot_info["status"],
            "potencia_nivel": pot_info["nivel"],
            "hash_atual": hash_atual,
            "hash_valido": bool(hash_atual and integridade.get("integro")),
            "resultado": sol.get("resultado") or "",
        })

    return {
        "data": alvo_data,
        "integridade": integridade,
        "total": len(registros),
        "registros": registros,
    }


async def gerar_recibo_auditoria(sid: int) -> Optional[Dict[str, Any]]:
    """Emite o comprovante rastreável assinado por SHA-256 de uma solicitação para auditoria / O.S."""
    sol = await panel.get_solicitacao(sid)
    if not sol:
        return None
    passos = await panel.listar_passos_solicitacao(sid)
    auditoria_all = await panel.list_auditoria(1000)
    logs_sid = [a for a in auditoria_all if a.get("solicitacao_id") == sid]
    integridade = await panel.verificar_integridade_auditoria()

    rx, tx = _extrair_potencia_de_registros(sol, passos, logs_sid)
    pot_info = classificar_potencia_optica(rx)

    res = sol.get("resolucao") if isinstance(sol.get("resolucao"), dict) else {}
    plano = res.get("plano") if isinstance(res.get("plano"), dict) else {}
    cola = plano.get("cola_manual") if isinstance(plano.get("cola_manual"), dict) else {}
    extras = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}

    log_ultimo = next((l for l in logs_sid if l.get("hash_atual")), None)

    return {
        "recibo_id": f"REC-ONU-{sid:06d}",
        "gerado_em": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "solicitacao_id": sid,
        "status": sol.get("status"),
        "tipo": sol.get("tipo"),
        "cliente": sol.get("nome_cliente"),
        "contrato": cola.get("contrato") or "",
        "cto": cola.get("cto") or sol.get("cto"),
        "porta": sol.get("porta"),
        "serial": cola.get("mac_serial") or extras.get("serial") or sol.get("mac4"),
        "login": cola.get("login_sugerido") or "",
        "modo_autenticacao": extras.get("autenticacao_operador") or res.get("autenticacao") or plano.get("autenticacao") or "IPoE",
        "vlan_uplink": plano.get("vlan") or cola.get("vlan") or "",
        "perfil": plano.get("perfil") or cola.get("perfil") or "",
        "operador": sol.get("decidido_por") or "sistema",
        "tecnico": sol.get("tecnico_nome"),
        "decidido_em": sol.get("decidido_em") or sol.get("criado_em"),
        "resultado": sol.get("resultado"),
        "potencia": {
            "rx_dbm": pot_info["rx_dbm"],
            "tx_dbm": round(tx, 2) if tx is not None else None,
            "status": pot_info["status"],
            "nivel": pot_info["nivel"],
        },
        "rastreabilidade_sha256": {
            "hash_anterior": log_ultimo.get("hash_anterior") if log_ultimo else None,
            "hash_atual": log_ultimo.get("hash_atual") if log_ultimo else None,
            "cadeia_integra": bool(integridade.get("integro")),
            "total_nos_verificados": integridade.get("total_verificados", 0),
        },
        "passos": passos,
        "eventos_auditoria": [
            {
                "id": l.get("id"),
                "criado_em": l.get("criado_em"),
                "evento": l.get("evento"),
                "ator": l.get("ator"),
                "modo": l.get("modo"),
                "detalhe": l.get("detalhe"),
                "hash_atual": l.get("hash_atual"),
            }
            for l in logs_sid
        ],
    }
