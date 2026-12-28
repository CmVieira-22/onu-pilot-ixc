"""Executor transacional e idempotente de planos RPA no IXC."""
import asyncio
from contextlib import AsyncExitStack
import logging
import re
from typing import Any, Dict, List, Optional

from config import settings
from database import panel
from services import rules
from services.ixc_api import IXCClient
from services.templates import load_config

logger = logging.getLogger(__name__)

_LOCKS: Dict[str, asyncio.Lock] = {}


def get_lock(key: str) -> asyncio.Lock:
    if key not in _LOCKS:
        _LOCKS[key] = asyncio.Lock()
    return _LOCKS[key]


def _extrair_chaves_lock(plano: Dict[str, Any], escolha: Dict[str, Any]) -> List[str]:
    cola = plano.get("cola_manual") or {}
    chaves = set()
    serial = str(escolha.get("mac_novo") or cola.get("mac_serial") or "").strip().upper()
    if serial:
        chaves.add(f"onu:{serial}")
    id_caixa = str(escolha.get("id_caixa_ftth") or cola.get("id_caixa_ftth") or "").strip()
    porta = str(escolha.get("porta") or cola.get("porta") or "").strip()
    if id_caixa and porta:
        chaves.add(f"porta:{id_caixa}:{porta}")
    for p in plano.get("passos") or []:
        params = p.get("parametros") or {}
        if params.get("id_login"):
            chaves.add(f"login:{params['id_login']}")
    return sorted(chaves)


def _eh_erro_descricao_duplicada(res: Any) -> bool:
    if not isinstance(res, dict):
        return False
    msg = str(res.get("message") or res.get("erro") or "")
    return "Já existe outro elemento com a mesma descrição" in msg or "mesma descrição" in msg


def _eh_erro_olt_ocupada(res: Any) -> bool:
    if not isinstance(res, dict):
        return False
    msg = str(res.get("message") or res.get("erro") or "").lower()
    return (
        "system is busy" in msg
        or "número de onu disponível" in msg
        or "numero de onu disponivel" in msg
        or "busy, please try later" in msg
    )


def _extrair_diagnostico_olt(res: Any) -> Dict[str, Any]:
    """Extrai campos estruturados do relatório HTML/texto da OLT (botao_rel_22991) + radpop_radio_cliente_fibra."""
    import html as _html

    if not isinstance(res, dict):
        return {"raw": str(res or "")}

    raw_joined = " ".join(
        str(res.get(k) or "")
        for k in ("raw_text", "message", "resumo", "rotulo", "status", "potencia")
    )
    texto = _html.unescape(raw_joined)
    texto = re.sub(r"\(async\s*\(\)\s*=>.*?\)\(\);?", " ", texto, flags=re.S)
    texto = re.sub(r"\s+", " ", texto).strip()

    def _m(pattern: str) -> str:
        m = re.search(pattern, texto, re.I)
        return m.group(1).strip() if m else ""

    sinal_rx = str(res.get("sinal_rx") or res.get("rx") or "").strip() or _m(r"Sinal\s*Rx\s*:\s*([+-]?\d+(?:[.,]\d+)?)")
    sinal_tx = str(res.get("sinal_tx") or res.get("tx") or "").strip() or _m(r"Sinal\s*Tx\s*:\s*([+-]?\d+(?:[.,]\d+)?)")
    rx_olt = _m(r"Rx\s*olt\s*:\s*([+-]?\d+(?:[.,]\d+)?)")
    tx_olt = _m(r"Tx\s*olt\s*:\s*([+-]?\d+(?:[.,]\d+)?)")
    run_state = _m(r"Run\s*state\s*:\s*([A-Za-z0-9_-]+)").lower()
    config_state = _m(r"Config\s*state\s*:\s*([A-Za-z0-9_-]+)").lower()
    onu_id = _m(r"Onu\s*id\s*:\s*(\d+)")
    fsp = _m(r"F/s/p\s*:\s*([0-9/]+)")
    distancia_m = _m(r"Ont\s*distance\s*\(m\)\s*:\s*(\d+)")
    temperatura = _m(r"Temperatura\s*:\s*([+-]?\d+(?:[.,]\d+)?)")
    voltagem = _m(r"Voltagem\s*:\s*([+-]?\d+(?:[.,]\d+)?)")
    mac_router = _m(r"Mac\s*router\s*:\s*([0-9A-Fa-f:]{11,17})")
    status_pot = str(res.get("rotulo") or "").strip() or _m(r"Status\s*pot[êe]ncia\s*:\s*([A-Za-zÀ-ÿ0-9_-]+)")
    causa_queda = str(res.get("causa_ultima_queda") or "").strip() or _m(r"Causa\s*da\s*[úu]ltima\s*queda\s*:\s*([^\s-][A-Za-z0-9_ -]{0,25})")

    # Classifica nível de sinal RX se numérico
    nivel_sinal = status_pot or ""
    if sinal_rx:
        m_num = re.search(r"([+-]?\d+(?:[.,]\d+)?)", sinal_rx)
        if m_num:
            try:
                rx_f = float(m_num.group(1).replace(",", "."))
                if -23.0 <= rx_f <= -15.0:
                    nivel_sinal = "Normal"
                elif -27.5 <= rx_f < -23.0:
                    nivel_sinal = "Alerta"
                elif rx_f < -27.5 or rx_f > -10.0:
                    nivel_sinal = "Crítico"
            except ValueError:
                pass

    return {
        "sinal_rx": sinal_rx,
        "sinal_tx": sinal_tx,
        "rx_olt": rx_olt,
        "tx_olt": tx_olt,
        "run_state": run_state,
        "config_state": config_state,
        "onu_id": onu_id,
        "fsp": fsp,
        "distancia_m": distancia_m,
        "temperatura": temperatura,
        "voltagem": voltagem,
        "mac_router": mac_router,
        "status_potencia": status_pot,
        "nivel_sinal": nivel_sinal,
        "causa_queda": causa_queda,
        "texto_limpo": texto,
    }


def _potencia_valida(res: Any) -> tuple[bool, bool, str]:
    """
    Retorna (aceita, indefinida, texto_resumo).
    - Ignora rótulos vazios da OLT como 'Last dying gasp time: -'.
    - Aceita quando Run state == 'online' com RX/TX numéricos reais (não 0.00) ou rótulo aceito.
    - Só rejeita por LOS/offline/DyingGasp quando a ONU está efetivamente offline ou sem leitura real.
    """
    if not isinstance(res, dict):
        return False, True, str(res or "Indefinido")

    diag = _extrair_diagnostico_olt(res)
    texto = diag.get("texto_limpo") or ""
    sinal_rx = diag.get("sinal_rx") or ""
    sinal_tx = diag.get("sinal_tx") or diag.get("tx_olt") or ""
    run_state = diag.get("run_state") or ""

    def _eh_num_valido(val: str) -> bool:
        m = re.search(r"([+-]?\d+(?:[.,]\d+)?)", val or "")
        if not m:
            return False
        try:
            num = float(m.group(1).replace(",", "."))
            return abs(num) > 0.001
        except ValueError:
            return False

    tem_rx = _eh_num_valido(sinal_rx)
    tem_tx = _eh_num_valido(sinal_tx) or _eh_num_valido(diag.get("tx_olt") or "")

    # Monta resumo limpo e legível
    partes = []
    if sinal_rx:
        lbl = f" ({diag['nivel_sinal']})" if diag.get("nivel_sinal") else ""
        partes.append(f"RX: {sinal_rx} dBm{lbl}")
    if diag.get("tx_olt"):
        partes.append(f"TX OLT: {diag['tx_olt']} dBm")
    elif sinal_tx:
        partes.append(f"TX: {sinal_tx} dBm")
    if run_state:
        partes.append(f"OLT: {run_state}")
    if diag.get("onu_id"):
        partes.append(f"ONT #{diag['onu_id']}")
    resumo = " · ".join(partes) if partes else (texto[:200] or "Indefinido")

    if not texto and not tem_rx and not tem_tx:
        return False, True, "Indefinido"

    # Se Run state explicitamente 'offline' -> falha real!
    if run_state == "offline":
        return False, False, resumo

    # Se Run state == 'online' E tem RX numérico real -> ONU SUBIU COM SUCESSO!
    if run_state == "online" and tem_rx:
        return True, False, resumo

    # Remove rótulos informativos da Huawei ('Last dying gasp time: -') antes de procurar LOS/offline no texto livre
    texto_sem_rotulos = re.sub(r"Last\s+dying\s+gasp\s+time\s*:\s*-", "", texto, flags=re.I)
    texto_sem_rotulos = re.sub(r"Last\s+down\s+time\s*:\s*-", "", texto_sem_rotulos, flags=re.I)
    up = texto_sem_rotulos.upper()

    if tem_rx and tem_tx:
        # Tem RX e TX reais diferentes de 0.00 e não está offline -> válido!
        return True, False, resumo

    for termo_ruim in ("LOS", "OFFLINE", "DYINGGASP", "DYING GASP", "SEM SINAL", "SEM POTENCIA", "DESCONECTAD"):
        if termo_ruim in up:
            return False, False, resumo
    if "INDEFINIDO" in up:
        return False, True, resumo
    if rules.potencia_aceita(texto):
        return True, False, resumo
    return False, False, resumo


async def _executar_com_retry_descricao(coro_factory) -> Dict[str, Any]:
    """RETRY-DESCRICAO: Se o IXC retornar 'Já existe outro elemento com a mesma descrição!', reexecuta 1 vez."""
    res = await coro_factory()
    if isinstance(res, dict) and res.get("type") == "error" and _eh_erro_descricao_duplicada(res):
        logger.warning("RETRY-DESCRICAO: IXC retornou descrição duplicada; executando 1 re-salvamento automático.")
        res = await coro_factory()
    return res


def montar_diagnostico_final(
    sol: Dict[str, Any],
    plano: Dict[str, Any],
    passos: List[Dict[str, Any]],
    ok: bool,
    erro: str = "",
) -> Dict[str, Any]:
    """
    Constrói o objeto estruturado `diagnostico` pós-execução (para UI, Telegram e auditoria),
    com veredito em 1 segundo, KPIs ópticos/IP, checagens finais e texto pronto para copiar.
    """
    tipo = str(plano.get("tipo") or sol.get("tipo") or "instalacao")
    rotulo_cfg = load_config().get(tipo, {}).get("rotulo")
    tipo_rotulo = rotulo_cfg or {
        "instalacao": "Instalação",
        "troca_equipamento": "Troca de equipamento",
        "mudanca_endereco": "Mudança de endereço",
    }.get(tipo, tipo)

    cola = plano.get("cola_manual") if isinstance(plano.get("cola_manual"), dict) else {}
    pot_step = next((p for p in (passos or []) if p.get("codigo") == "VALIDAR_POTENCIA"), None)
    dep = pot_step.get("depois") if (isinstance(pot_step, dict) and isinstance(pot_step.get("depois"), dict)) else {}

    sinal_rx = str(dep.get("sinal_rx") or "").strip()
    tx_olt = str(dep.get("tx_olt") or "").strip()
    sinal_tx = str(dep.get("sinal_tx") or tx_olt or "").strip()
    rx_olt = str(dep.get("rx_olt") or "").strip()
    nivel_sinal = str(dep.get("nivel_sinal") or "").strip()
    run_state = str(dep.get("run_state") or "").strip().lower()
    onu_id = str(dep.get("onu_id") or "").strip()
    fsp = str(dep.get("fsp") or cola.get("pon_id") or "").strip()
    distancia_m = str(dep.get("distancia_m") or "").strip()
    mac_router = str(dep.get("mac_router") or "").strip()
    ip_recebido = str(dep.get("ip") or "").strip()
    ip_bloqueio = bool(dep.get("ip_bloqueio"))
    online = str(dep.get("online") or "").strip().upper()

    contrato_id = str(plano.get("id_contrato_selecionado") or cola.get("contrato") or "").strip()
    contrato_status = ""
    for c_item in (plano.get("contratos_disponiveis") or []):
        if str(c_item.get("id") or "") == contrato_id:
            contrato_status = str(c_item.get("status_label") or c_item.get("status") or "").strip()
            break
    if any(p.get("codigo") == "ATIVAR_CONTRATO" and p.get("status") in ("CONCLUIDO", "JA_APLICADA") for p in (passos or [])):
        contrato_status = "Ativo"
    if not contrato_status and contrato_id:
        contrato_status = "Ativo"

    extras = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}
    cto_label = str(cola.get("cto") or extras.get("cto_operador") or sol.get("cto") or "").strip()
    id_caixa_ftth = str(cola.get("id_caixa_ftth") or extras.get("id_caixa_operador") or "").strip()
    porta = str(cola.get("porta") or extras.get("porta_operador") or sol.get("porta") or "").strip()
    tem_comodato = tipo == "troca_equipamento" or any(p.get("codigo") == "LEMBRETE_COMODATO" for p in (passos or []))

    # Veredito em 1 segundo
    motivos_atencao: List[str] = []
    if not ok:
        veredito = "ERRO"
        titulo_veredito = "REQUER VERIFICAÇÃO — FALHA NA EXECUÇÃO"
    elif run_state == "offline" or nivel_sinal.lower().startswith("crít") or nivel_sinal.lower().startswith("crit"):
        veredito = "ERRO"
        titulo_veredito = "REQUER VERIFICAÇÃO — ONT OFFLINE OU SINAL CRÍTICO"
    else:
        if ip_bloqueio:
            motivos_atencao.append("IP de bloqueio/aviso")
        if nivel_sinal.lower() == "alerta":
            motivos_atencao.append("Sinal RX em alerta")
        if online == "N" and not ip_recebido:
            motivos_atencao.append("IP ainda aguardando")
        if motivos_atencao:
            veredito = "ATENCAO"
            titulo_veredito = f"ONLINE COM ATENÇÃO ({' · '.join(motivos_atencao)})"
        else:
            veredito = "OK"
            titulo_veredito = "APROVADO — ONT ONLINE"

    # Checklist de checagens finais pós-execução
    itens_checagem_final: List[Dict[str, Any]] = []

    st_olt_status = "erro" if (not ok or run_state == "offline") else ("ok" if run_state == "online" else "atencao")
    olt_parts = [x for x in (run_state or ("pendente" if not ok else "online"), f"ONT #{onu_id}" if onu_id else "", fsp, f"{distancia_m}m" if distancia_m else "") if x]
    itens_checagem_final.append({
        "codigo": "STATUS_OLT",
        "label": "Status na OLT",
        "status": st_olt_status,
        "valor": " · ".join(olt_parts) if olt_parts else "Não confirmado",
        "automatico": True,
        "detalhe": "Estado reportado pela OLT após autorização." if ok else (erro or "Execução interrompida antes da leitura da OLT."),
    })

    if not sinal_rx and not sinal_tx:
        st_sinal = "erro" if not ok else "atencao"
        val_sinal = str(dep.get("potencia") or "Sem leitura")
    elif nivel_sinal.lower().startswith(("crít", "crit")):
        st_sinal = "erro"
        val_sinal = f"RX {sinal_rx} dBm ({nivel_sinal})" + (f" · TX {sinal_tx} dBm" if sinal_tx else "")
    elif nivel_sinal.lower() == "alerta":
        st_sinal = "atencao"
        val_sinal = f"RX {sinal_rx} dBm (Alerta)" + (f" · TX {sinal_tx} dBm" if sinal_tx else "")
    else:
        st_sinal = "ok"
        rx_lbl = f" ({nivel_sinal})" if nivel_sinal else ""
        val_sinal = f"RX {sinal_rx} dBm{rx_lbl}" + (f" · TX {sinal_tx} dBm" if sinal_tx else "")
    itens_checagem_final.append({
        "codigo": "SINAL_OPTICO",
        "label": "Sinal Óptico",
        "status": st_sinal,
        "valor": val_sinal,
        "automatico": True,
        "detalhe": "Leitura RX/TX obtida na OLT/IXC.",
    })

    if ip_recebido and ip_bloqueio:
        st_ip, val_ip, det_ip = "atencao", f"{ip_recebido} (Bloqueio/Aviso)", "Cliente autenticou com IP de bloqueio/aviso — verificar financeiro/contrato."
    elif ip_recebido:
        st_ip, val_ip, det_ip = "ok", f"{ip_recebido}" + (" (Online)" if online == "S" else ""), "IP atribuído com sucesso no login."
    elif online == "S":
        st_ip, val_ip, det_ip = "ok", "Online (RADIUS ativo)", "Login ativo no concentrador."
    elif ok:
        st_ip, val_ip, det_ip = "atencao", "Aguardando IP", "ONT subiu na OLT; aguarde ou confirme IP no login do cliente."
    else:
        st_ip, val_ip, det_ip = "pendente", "Não verificado", "Etapa não concluída."
    itens_checagem_final.append({
        "codigo": "IP_LOGIN",
        "label": "IP / Conectividade",
        "status": st_ip,
        "valor": val_ip,
        "automatico": True,
        "detalhe": det_ip,
    })

    itens_checagem_final.append({
        "codigo": "CAIXA_PORTA",
        "label": "Caixa / Porta Aplicada",
        "status": "ok" if (cto_label or id_caixa_ftth) and porta else "atencao",
        "valor": f"{cto_label or id_caixa_ftth or '—'} / Porta {porta or '—'}",
        "automatico": True,
        "detalhe": "Vínculo aplicado em Cliente Fibra e Login.",
    })

    itens_checagem_final.append({
        "codigo": "CONTRATO",
        "label": "Mesmo Contrato" if tipo in ("troca_equipamento", "mudanca_endereco") else "Contrato",
        "status": "ok" if contrato_id else "atencao",
        "valor": f"#{contrato_id} ({contrato_status})" if contrato_id else "—",
        "automatico": True,
        "detalhe": "Permanece no mesmo contrato do cliente." if tipo in ("troca_equipamento", "mudanca_endereco") else "Contrato vinculado à fibra.",
    })

    if tem_comodato:
        itens_checagem_final.append({
            "codigo": "COMODATO",
            "label": "Comodato",
            "status": "atencao",
            "valor": "Conferir no contrato",
            "automatico": False,
            "detalhe": "Checagem final humana: atualizar equipamento retirado/instalado em Comodato no IXC.",
        })

    itens_checagem_final.append({
        "codigo": "RN_A13",
        "label": "Ordem de Serviço (OS-NAO-FECHA)",
        "status": "ok",
        "valor": "Mantida aberta",
        "automatico": True,
        "detalhe": "O.S. não foi fechada; baixa permanece exclusiva do técnico em campo.",
    })

    # Texto pronto para copiar e colar no atendimento/técnico
    icone_v = "✅" if veredito == "OK" else ("⚠️" if veredito == "ATENCAO" else "❌")
    linhas_copiar = [
        f"{icone_v} {titulo_veredito} | {tipo_rotulo}",
        f"Cliente: {cola.get('cliente') or sol.get('nome_cliente') or '—'} | Contrato: #{contrato_id or '—'} ({contrato_status or '—'})",
        f"CTO: {cto_label or id_caixa_ftth or '—'} | Porta: {porta or '—'} | GPON: {cola.get('mac_serial') or sol.get('mac4') or '—'}",
    ]
    if olt_parts:
        linhas_copiar.append(f"OLT: {' · '.join(olt_parts)}")
    if sinal_rx or sinal_tx:
        linhas_copiar.append(f"Sinal: {val_sinal}")
    if ip_recebido or online:
        linhas_copiar.append(f"Login: {val_ip}")
    if mac_router:
        linhas_copiar.append(f"MAC Roteador: {mac_router}")
    if ip_bloqueio:
        linhas_copiar.append("⚠️ ATENÇÃO: Cliente recebeu IP de bloqueio/aviso!")
    if tem_comodato:
        linhas_copiar.append("📦 Checagem final: conferir Comodato no contrato.")
    if erro and not ok:
        linhas_copiar.append(f"Erro: {erro}")
    linhas_copiar.append("Obs: O.S. mantida aberta para baixa do técnico (OS-NAO-FECHA).")

    return {
        "veredito": veredito,
        "titulo_veredito": titulo_veredito,
        "itens_checagem_final": itens_checagem_final,
        "sinal_rx": sinal_rx,
        "sinal_tx": sinal_tx,
        "tx_olt": tx_olt,
        "rx_olt": rx_olt,
        "nivel_sinal": nivel_sinal,
        "run_state": run_state,
        "onu_id": onu_id,
        "fsp": fsp,
        "distancia_m": distancia_m,
        "mac_router": mac_router,
        "ip_recebido": ip_recebido,
        "ip": ip_recebido,
        "ip_bloqueio": ip_bloqueio,
        "online": online,
        "contrato_id": contrato_id,
        "contrato_status": contrato_status,
        "cto_label": cto_label,
        "id_caixa_ftth": id_caixa_ftth,
        "porta": porta,
        "tipo_servico": tipo,
        "tipo_servico_rotulo": tipo_rotulo,
        "erro": erro if not ok else "",
        "texto_copiar_tecnico": "\n".join(linhas_copiar),
    }


async def executar_plano(
    sid: int,
    sol: Dict[str, Any],
    plano: Dict[str, Any],
    escolha: Optional[Dict[str, Any]],
    operador: str,
    client: Optional[IXCClient] = None,
    max_tentativas: int = 3,
    retry_delay_s: float = 0.01,
) -> Dict[str, Any]:
    """
    Executa os passos do plano RPA de forma ordenada, idempotente e auditada.
    """
    escolha = escolha or {}
    ixc = client or IXCClient()
    classificacao = str(plano.get("classificacao") or "")

    # 1. Recusa imediata para MANUAL (PPPOE-ASSISTIDO: PPPoE/outros) ou BLOQUEADO
    if classificacao in ("MANUAL", "BLOQUEADO"):
        motivo = (
            "Plano classificado como MANUAL (PPPOE-ASSISTIDO: autenticação não-IPoE). Nenhuma escrita automática permitida."
            if classificacao == "MANUAL"
            else f"Plano BLOQUEADO: {'; '.join(plano.get('motivos_bloqueio') or ['Verifique bloqueios'])}"
        )
        return {
            "ok": False,
            "status": classificacao,
            "erro": motivo,
            "passos_concluidos": [],
            "passos_pendentes": [p["codigo"] for p in plano.get("passos") or []],
        }

    # 1.5 Recusa execução quando CTO/Porta obrigatórias estão pendentes (ex.: mudança de endereço sem Caixa/Porta)
    cola_chk = plano.get("cola_manual") if isinstance(plano.get("cola_manual"), dict) else {}
    id_caixa_efetivo = str(escolha.get("id_caixa_ftth") or cola_chk.get("id_caixa_ftth") or "").strip()
    porta_efetiva = str(escolha.get("porta") or cola_chk.get("porta") or "").strip()
    pendencias_plano = plano.get("pendencias_escolha") or []
    tem_pendencia_cto_porta = any(
        "Caixa de Atendimento (CTO) pendente" in str(p)
        or "Porta da Caixa de Atendimento (CTO) pendente" in str(p)
        for p in pendencias_plano
    )
    if (plano.get("tipo") == "mudanca_endereco" or tem_pendencia_cto_porta) and (
        not id_caixa_efetivo or not porta_efetiva
    ):
        faltantes = []
        if not id_caixa_efetivo:
            faltantes.append("Caixa de Atendimento (CTO)")
        if not porta_efetiva:
            faltantes.append("Porta")
        return {
            "ok": False,
            "status": "REQUER_ESCOLHA",
            "erro": f"{' e '.join(faltantes)} pendente(s) — informe/selecione no painel antes de executar.",
            "passos_concluidos": [],
            "passos_pendentes": [p["codigo"] for p in plano.get("passos") or []],
        }

    passos: List[Dict[str, Any]] = plano.get("passos") or []
    id_fibra_resolvido: Optional[str] = None
    # Sincroniza status já persistidos no banco para retomada idempotente
    try:
        import json as _json
        persistidos = await panel.listar_passos_solicitacao(sid)
        mapa_status = {p["codigo"]: p["status"] for p in persistidos if p.get("codigo")}
        for db_p in persistidos:
            if db_p.get("status") in ("CONCLUIDO", "JA_APLICADA"):
                dep_raw = db_p.get("depois_json") or db_p.get("depois")
                if isinstance(dep_raw, str) and dep_raw.strip().startswith("{"):
                    try:
                        dep_raw = _json.loads(dep_raw)
                    except Exception:
                        dep_raw = None
                if isinstance(dep_raw, dict):
                    cand_id = str(dep_raw.get("id") or dep_raw.get("id_fibra") or "").strip()
                    if cand_id.isdigit():
                        id_fibra_resolvido = cand_id
        for p in passos:
            st_db = mapa_status.get(p["codigo"])
            if st_db in ("CONCLUIDO", "JA_APLICADA"):
                p["status"] = st_db
    except Exception:
        pass

    # 2. Verifica confirmações explícitas para passos destrutivos pendentes
    confirmar_todos = bool(escolha.get("confirmar_destrutivos"))
    confirmados = set(escolha.get("confirmacoes") or [])
    faltando_confirmar = [
        p["codigo"]
        for p in passos
        if p.get("destrutivo")
        and p.get("status") not in ("CONCLUIDO", "JA_APLICADA")
        and not confirmar_todos
        and p["codigo"] not in confirmados
    ]
    if faltando_confirmar:
        return {
            "ok": False,
            "status": "CONFIRMACAO_PENDENTE",
            "erro": f"Confirmação obrigatória pendente para ações destrutivas: {', '.join(faltando_confirmar)}",
            "faltando_confirmar": faltando_confirmar,
        }

    modo_auditoria = "SIMULADO" if settings.IXC_DRY_RUN else "REAL"
    lock_keys = _extrair_chaves_lock(plano, escolha)

    async with AsyncExitStack() as stack:
        for k in lock_keys:
            await stack.enter_async_context(get_lock(k))

        concluidos: List[str] = []
        for idx, p in enumerate(passos):
            codigo = p["codigo"]
            if p.get("status") in ("CONCLUIDO", "JA_APLICADA"):
                concluidos.append(codigo)
                continue

            params = dict(p.get("parametros") or {})
            antes_step = p.get("antes")
            depois_step = p.get("depois")
            detalhe_step = p.get("detalhe") or ""

            try:
                if codigo == "VALIDAR_TRAVA_OS":
                    detalhe_step = f"Trava de O.S. liberada manualmente por {operador} ({params.get('status_trava') or 'VALIDADA'})."
                    depois_step = {"validado_por": operador, "status_trava": params.get("status_trava")}

                elif codigo == "CONFIRMAR_CONTRATO":
                    detalhe_step = f"Contrato #{params.get('id_contrato') or '—'} validado por {operador}."
                    depois_step = {"id_contrato": params.get("id_contrato"), "validado_por": operador}

                elif codigo == "LIBERAR_PORTA_OCUPANTE":
                    id_login_ocup = str(params.get("id_login_ocupante") or "")
                    id_fibra_ocup = str(params.get("id_fibra_ocupante") or "")
                    res = {"type": "success", "antes": antes_step, "depois": depois_step}
                    if id_login_ocup:
                        res = await _executar_com_retry_descricao(
                            lambda: ixc.limpar_caixa_porta_login(id_login_ocup)
                        )
                    if res.get("type") == "success" and id_fibra_ocup:
                        await _executar_com_retry_descricao(
                            lambda: ixc.atualizar_fibra(id_fibra_ocup, {"id_caixa_ftth": "0", "porta_ftth": "0"})
                        )
                    if res.get("type") == "error":
                        raise RuntimeError(str(res.get("message") or "Falha ao liberar porta ocupante"))
                    antes_step = res.get("antes", antes_step)
                    depois_step = res.get("depois", depois_step)

                elif codigo == "ATIVAR_CONTRATO":
                    id_contrato = str( escolha.get("id_contrato") or params.get("id_contrato") or "" )
                    contrato_atual = await ixc.buscar_contrato(id_contrato)
                    if contrato_atual and str(contrato_atual.get("status") or "").upper() == "A":
                        p["status"] = "JA_APLICADA"
                        antes_step = contrato_atual
                        depois_step = contrato_atual
                        detalhe_step = f"Contrato {id_contrato} já estava Ativo."
                        await panel.atualizar_passo_solicitacao(
                            sid, codigo, "JA_APLICADA", antes=antes_step, depois=depois_step, detalhe=detalhe_step
                        )
                        await panel.add_auditoria(
                            f"PASSO_{codigo}", sid, operador, detalhe_step,
                            antes=antes_step, depois=depois_step, modo=modo_auditoria
                        )
                        concluidos.append(codigo)
                        continue
                    res = await ixc.ativar_contrato(id_contrato)
                    if res.get("type") == "error":
                        raise RuntimeError(str(res.get("message") or "Falha ao ativar pré-contrato"))
                    antes_step = res.get("antes", antes_step)
                    depois_step = res.get("depois", depois_step)

                elif codigo in ("PREENCHER_CLIENTE_FIBRA", "CONFIGURAR_NOVA_ONU_FIBRA", "CHECKUP_E_SALVAR_FIBRA"):
                    id_fibra = str(id_fibra_resolvido or escolha.get("id_fibra") or params.get("id_fibra") or "")
                    campos = dict(params.get("campos") or {})
                    if escolha.get("id_caixa_ftth"):
                        campos["id_caixa_ftth"] = str(escolha["id_caixa_ftth"])
                    if escolha.get("porta"):
                        campos["porta_ftth"] = str(escolha["porta"])
                    res = await _executar_com_retry_descricao(
                        lambda: ixc.atualizar_fibra(id_fibra, campos)
                    )
                    if res.get("type") == "error":
                        raise RuntimeError(str(res.get("message") or f"Falha em {codigo}"))
                    if res.get("id_fibra") and str(res["id_fibra"]).isdigit():
                        id_fibra_resolvido = str(res["id_fibra"])
                    antes_step = res.get("antes", antes_step)
                    depois_step = res.get("depois", depois_step)
                    if codigo == "CHECKUP_E_SALVAR_FIBRA":
                        detalhe_step = (
                            f"Checkup OK — Fibra #{id_fibra_resolvido or id_fibra} salva com "
                            f"Contrato #{campos.get('id_contrato')}, Login #{campos.get('id_login')}, "
                            f"CTO {campos.get('id_caixa_ftth')}/P{campos.get('porta_ftth')}, VLAN {campos.get('vlan')}."
                        )

                elif codigo in ("FORMATAR_LOGIN_SLOT_PON_MAC", "ATUALIZAR_LOCALIZACAO", "ATUALIZAR_LOGIN_TROCA"):
                    id_login = str(escolha.get("id_login") or params.get("id_login") or "")
                    campos = dict(params.get("campos") or {})
                    if escolha.get("id_caixa_ftth") and "id_caixa_ftth" in campos:
                        campos["id_caixa_ftth"] = str(escolha["id_caixa_ftth"])
                    if escolha.get("porta") and "ftth_porta" in campos:
                        campos["ftth_porta"] = str(escolha["porta"])
                    # Se o contrato ainda não tem login criado, cria primeiro via POST /radusuarios e depois edita via PUT
                    if not id_login and codigo == "FORMATAR_LOGIN_SLOT_PON_MAC" and hasattr(ixc, "criar_login"):
                        res_create = await ixc.criar_login({
                            "id_cliente": str(plano.get("cola_manual", {}).get("id_cliente") or ""),
                            "id_contrato": str(plano.get("cola_manual", {}).get("contrato") or ""),
                            **campos,
                        })
                        if res_create.get("type") == "error":
                            raise RuntimeError(str(res_create.get("message") or "Falha ao criar login (POST /radusuarios)"))
                        id_login = str(res_create.get("id") or "")
                    res = await _executar_com_retry_descricao(
                        lambda: ixc.atualizar_login(id_login, campos)
                    )
                    if res.get("type") == "error":
                        raise RuntimeError(str(res.get("message") or f"Falha ao atualizar login ({codigo})"))
                    antes_step = res.get("antes", antes_step)
                    depois_step = res.get("depois", depois_step)

                elif codigo == "ATUALIZAR_LOCALIZACAO_CONTRATO":
                    id_contrato = str(escolha.get("id_contrato") or params.get("id_contrato") or "")
                    campos = dict(params.get("campos") or {})
                    if hasattr(ixc, "atualizar_contrato") and id_contrato and campos:
                        res = await ixc.atualizar_contrato(id_contrato, campos)
                        if res.get("type") == "error":
                            raise RuntimeError(str(res.get("message") or "Falha ao atualizar localização no contrato"))
                        antes_step = res.get("antes", antes_step)
                        depois_step = res.get("depois", depois_step)

                elif codigo == "ATUALIZAR_LOCALIZACAO_CLIENTE":
                    id_cliente = str(params.get("id_cliente") or "")
                    campos = dict(params.get("campos") or {})
                    if hasattr(ixc, "atualizar_cliente") and id_cliente and campos:
                        res = await ixc.atualizar_cliente(id_cliente, campos)
                        if res.get("type") == "error":
                            raise RuntimeError(str(res.get("message") or "Falha ao atualizar localização no cliente"))
                        antes_step = res.get("antes", antes_step)
                        depois_step = res.get("depois", depois_step)

                elif codigo == "DESAUTORIZAR_ONU_ANTIGA":
                    id_fibra_antiga = str(params.get("id_fibra_antiga") or "")
                    res = await ixc.desautorizar_onu(id_fibra_antiga)
                    if res.get("type") == "error":
                        raise RuntimeError(str(res.get("message") or "Falha ao desautorizar ONU antiga"))
                    if params.get("deletar_registro", False):
                        await ixc.deletar_fibra(id_fibra_antiga)
                    antes_step = res.get("antes", antes_step)
                    depois_step = res.get("depois", depois_step)

                elif codigo == "LIMPAR_VINCULO_ANTERIOR_NOVA_ONU":
                    id_fibra = str(escolha.get("id_fibra") or params.get("id_fibra") or "")
                    campos_limpeza = {
                        "id_cliente": "0",
                        "id_contrato": "0",
                        "id_login": "0",
                        "id_caixa_ftth": "0",
                        "porta_ftth": "0",
                    }
                    res = await _executar_com_retry_descricao(
                        lambda: ixc.atualizar_fibra(id_fibra, campos_limpeza)
                    )
                    if res.get("type") == "error":
                        raise RuntimeError(str(res.get("message") or "Falha ao limpar vínculo anterior da nova ONU"))
                    antes_step = res.get("antes", antes_step)
                    depois_step = res.get("depois", depois_step)

                elif codigo == "WORKAROUND_CAIXA_TEMPORARIA":
                    id_login = str(escolha.get("id_login") or params.get("id_login") or "")
                    id_caixa_orig = str(escolha.get("id_caixa_ftth") or params.get("id_caixa_original") or "")
                    porta_orig = str(escolha.get("porta") or params.get("porta_original") or "")
                    id_caixa_temp = str(
                        escolha.get("id_caixa_temporaria") or params.get("id_caixa_temporaria") or ""
                    ).strip()
                    porta_temp = str(
                        escolha.get("porta_temporaria") or params.get("porta_temporaria") or "1"
                    ).strip()
                    if not id_caixa_temp:
                        raise RuntimeError(
                            "Workaround de caixa temporária requer 'id_caixa_temporaria' informado pelo operador."
                        )

                    res_temp = await ixc.atualizar_login(
                        id_login, {"id_caixa_ftth": id_caixa_temp, "ftth_porta": porta_temp}
                    )
                    if res_temp.get("type") == "error":
                        raise RuntimeError(
                            str(res_temp.get("message") or "Falha ao mover login para caixa temporária")
                        )
                    antes_step = res_temp.get("antes", antes_step)
                    try:
                        # Caso haja operação intermediária (ex: destravar fibra na caixa original)
                        if params.get("id_fibra_intermediaria"):
                            r_mid = await ixc.atualizar_fibra(
                                str(params["id_fibra_intermediaria"]),
                                {"id_caixa_ftth": id_caixa_orig, "porta_ftth": porta_orig},
                            )
                            if r_mid.get("type") == "error":
                                raise RuntimeError(
                                    str(r_mid.get("message") or "Falha durante etapa intermediária da caixa temporária")
                                )
                        if escolha.get("simular_falha_workaround") or params.get("simular_falha_workaround"):
                            raise RuntimeError("Falha intermediária durante workaround de caixa temporária")
                    finally:
                        # Restauração garantida da caixa e porta originais do cliente!
                        res_restore = await ixc.atualizar_login(
                            id_login, {"id_caixa_ftth": id_caixa_orig, "ftth_porta": porta_orig}
                        )
                        depois_step = res_restore.get("depois", {"id_caixa_ftth": id_caixa_orig, "ftth_porta": porta_orig})

                elif codigo in ("AUTORIZAR_ONU_OLT", "AUTORIZAR_NOVA_ONU_OLT"):
                    id_fibra = str(id_fibra_resolvido or escolha.get("id_fibra") or params.get("id_fibra") or "")
                    id_nao_aut = params.get("id_onu_nao_autorizada")
                    nao_aut = bool(params.get("nao_autorizada")) and not id_fibra.isdigit()

                    ultimo_erro = None
                    for tentativa in range(1, max_tentativas + 1):
                        if nao_aut and id_nao_aut:
                            res_aut = await ixc.executar_autorizar_onu(str(id_nao_aut))
                            if res_aut.get("type") == "error":
                                if _eh_erro_olt_ocupada(res_aut) and tentativa < max_tentativas:
                                    await asyncio.sleep(retry_delay_s)
                                    continue
                                ultimo_erro = str(res_aut.get("message") or "Erro ao autorizar ONU na OLT")
                                break
                            if res_aut.get("id_fibra"):
                                id_fibra = str(res_aut["id_fibra"])
                                if id_fibra.isdigit():
                                    id_fibra_resolvido = id_fibra

                        res_grav = await _executar_com_retry_descricao(
                            lambda: ixc.gravar_dispositivo_olt(id_fibra)
                        )
                        msg_grav_low = str(res_grav.get("message") or "").lower()
                        eh_falha_grav = (
                            res_grav.get("type") in ("error", "warning")
                            or "falha ao validar" in msg_grav_low
                            or "não encontrado" in msg_grav_low
                            or "nao encontrado" in msg_grav_low
                        )
                        if eh_falha_grav:
                            if _eh_erro_olt_ocupada(res_grav) and tentativa < max_tentativas:
                                logger.warning(
                                    "OLT ocupada na tentativa %d/%d para fibra %s; tentando novamente...",
                                    tentativa, max_tentativas, id_fibra
                                )
                                await asyncio.sleep(retry_delay_s)
                                continue
                            ultimo_erro = str(res_grav.get("message") or "Erro ao gravar dispositivo na OLT")
                            break

                        antes_step = res_grav.get("antes", antes_step)
                        depois_step = res_grav.get("depois", {"id_fibra": id_fibra, "gravado_olt": True, "relatorio": res_grav.get("message")})
                        msg_olt = str(res_grav.get("message") or "").strip()
                        detalhe_step = msg_olt[:500] if msg_olt else f"ONU autorizada/gravada na OLT (tentativa {tentativa}/{max_tentativas})."
                        ultimo_erro = None
                        break

                    if ultimo_erro:
                        raise RuntimeError(ultimo_erro)

                elif codigo == "VALIDAR_POTENCIA":
                    id_fibra = str(id_fibra_resolvido or escolha.get("id_fibra") or params.get("id_fibra") or "")
                    id_login_chk = str(
                        escolha.get("id_login")
                        or params.get("id_login")
                        or next(
                            (
                                (st_p.get("parametros") or {}).get("id_login")
                                for st_p in passos
                                if (st_p.get("parametros") or {}).get("id_login")
                            ),
                            "",
                        )
                        or ""
                    )

                    # Em gravação real: faz refresh a cada 5s (até ~35s = 7 ciclos) validando RX/TX (sem LOS) e IP no login
                    modo_real_live = (not settings.IXC_DRY_RUN) and (client is None)
                    total_ciclos = 7 if modo_real_live else max_tentativas
                    intervalo_s = 5.0 if modo_real_live else retry_delay_s

                    aceita = False
                    resumo_pot = "Indefinido"
                    diag_olt: Dict[str, Any] = {}
                    ip_login = ""
                    ip_bloqueio = False
                    online_login = ""
                    conexao_login = ""
                    concentrador_login = ""
                    mac_login = ""

                    for tentativa in range(1, total_ciclos + 1):
                        if modo_real_live:
                            await asyncio.sleep(intervalo_s)

                        res_pot = await ixc.consultar_potencia_onu(id_fibra)
                        # Complementa com GET direto em radpop_radio_cliente_fibra para pegar sinal_rx e sinal_tx reais
                        if isinstance(res_pot, dict) and not (res_pot.get("sinal_rx") and res_pot.get("sinal_tx")) and id_fibra.isdigit() and hasattr(ixc, "listar"):
                            try:
                                fib_regs = await ixc.listar("radpop_radio_cliente_fibra", "id", id_fibra, rp=1)
                                if fib_regs:
                                    f0 = fib_regs[0]
                                    res_pot = {
                                        **res_pot,
                                        "sinal_rx": res_pot.get("sinal_rx") or f0.get("sinal_rx") or "",
                                        "sinal_tx": res_pot.get("sinal_tx") or f0.get("sinal_tx") or "",
                                        "causa_ultima_queda": f0.get("causa_ultima_queda") or "",
                                    }
                            except Exception:
                                pass

                        # Consulta IP, IP de bloqueio/aviso e status online no login (radusuarios)
                        if id_login_chk and hasattr(ixc, "listar"):
                            try:
                                log_regs = await ixc.listar("radusuarios", "id", id_login_chk, rp=1)
                                if log_regs:
                                    l0 = log_regs[0]
                                    ip_cand = str(l0.get("ip") or "").strip()
                                    ip_aviso = str(l0.get("ip_aviso") or "").strip()
                                    if ip_cand and ip_cand != "0.0.0.0":
                                        ip_login = ip_cand
                                    ip_bloqueio = bool(ip_login and ip_aviso and ip_login == ip_aviso)
                                    online_login = str(l0.get("online") or "").strip().upper()
                                    conexao_login = str(l0.get("conexao") or "").strip()
                                    concentrador_login = str(l0.get("concentrador") or "").strip()
                                    mac_login = str(l0.get("mac") or "").strip()
                            except Exception:
                                pass

                        diag_olt = _extrair_diagnostico_olt(res_pot)
                        aceita, indefinida, resumo_pot = _potencia_valida(res_pot)

                        ip_ok = bool(ip_login) or online_login == "S"
                        ip_tag = (
                            f"IP: {ip_login} (Bloqueio/Aviso)" if (ip_login and ip_bloqueio)
                            else (f"IP: {ip_login}" if ip_login else ("Online" if online_login == "S" else "IP aguardando…"))
                        )

                        # Atualiza progresso ao vivo no checklist a cada 5s
                        if modo_real_live:
                            try:
                                await panel.atualizar_passo_solicitacao(
                                    sid,
                                    codigo,
                                    "EM_EXECUCAO",
                                    detalhe=f"Aguardando ONU subir ({tentativa * 5}s/{total_ciclos * 5}s) · {resumo_pot} · {ip_tag}",
                                )
                            except Exception:
                                pass

                        if aceita and (not modo_real_live or ip_ok or not id_login_chk):
                            diag_completo = {
                                "id_fibra": id_fibra,
                                "run_state": diag_olt.get("run_state") or "online",
                                "config_state": diag_olt.get("config_state") or "",
                                "onu_id": diag_olt.get("onu_id") or "",
                                "fsp": diag_olt.get("fsp") or "",
                                "sinal_rx": diag_olt.get("sinal_rx") or "",
                                "sinal_tx": diag_olt.get("sinal_tx") or "",
                                "tx_olt": diag_olt.get("tx_olt") or "",
                                "rx_olt": diag_olt.get("rx_olt") or "",
                                "nivel_sinal": diag_olt.get("nivel_sinal") or diag_olt.get("status_potencia") or "",
                                "distancia_m": diag_olt.get("distancia_m") or "",
                                "temperatura": diag_olt.get("temperatura") or "",
                                "voltagem": diag_olt.get("voltagem") or "",
                                "mac_router": diag_olt.get("mac_router") or mac_login or "",
                                "ip": ip_login or "",
                                "ip_bloqueio": ip_bloqueio,
                                "online": online_login or "",
                                "conexao": conexao_login or "",
                                "concentrador": concentrador_login or "",
                                "potencia": resumo_pot,
                                "tentativas": tentativa,
                            }
                            depois_step = diag_completo
                            ip_resumo = f" · 🌐 {ip_tag}" if (ip_login or online_login == "S") else ""
                            detalhe_step = (
                                f"Diagnóstico OK: {resumo_pot}{ip_resumo} ({tentativa * 5}s)."
                                if modo_real_live
                                else f"Diagnóstico OK: {resumo_pot}{ip_resumo} (tentativa {tentativa})."
                            )
                            break

                        if not modo_real_live:
                            if indefinida and tentativa < total_ciclos:
                                await asyncio.sleep(retry_delay_s)
                                continue
                            break

                    if not aceita:
                        raise RuntimeError(
                            f"Sem confirmação de sinal RX/TX (possível LOS/offline) após autorização: {resumo_pot}"
                        )
                    if modo_real_live and id_login_chk and not (ip_login or online_login == "S"):
                        # Sinal subiu, mas IP ainda não apareceu no login em 35s — salva diagnóstico parcial e avisa
                        depois_step = {
                            "id_fibra": id_fibra,
                            "run_state": diag_olt.get("run_state") or "online",
                            "onu_id": diag_olt.get("onu_id") or "",
                            "fsp": diag_olt.get("fsp") or "",
                            "sinal_rx": diag_olt.get("sinal_rx") or "",
                            "tx_olt": diag_olt.get("tx_olt") or "",
                            "nivel_sinal": diag_olt.get("nivel_sinal") or "",
                            "distancia_m": diag_olt.get("distancia_m") or "",
                            "mac_router": diag_olt.get("mac_router") or "",
                            "potencia": resumo_pot,
                            "ip": "",
                            "ip_bloqueio": False,
                            "online": online_login or "N",
                        }
                        detalhe_step = f"Sinal OK ({resumo_pot}), porém IP ainda não apareceu no login #{id_login_chk} após {total_ciclos * 5}s — confira diagnóstico."

                elif codigo == "LEMBRETE_COMODATO":
                    detalhe_step = "Lembrete de conferência de comodato registrado."

                # Marca passo como CONCLUIDO
                p["status"] = "CONCLUIDO"
                p["antes"] = antes_step
                p["depois"] = depois_step
                p["detalhe"] = detalhe_step
                await panel.atualizar_passo_solicitacao(
                    sid, codigo, "CONCLUIDO", antes=antes_step, depois=depois_step, detalhe=detalhe_step
                )
                await panel.add_auditoria(
                    f"PASSO_{codigo}",
                    sid,
                    operador,
                    detalhe_step or p.get("titulo") or codigo,
                    antes=antes_step,
                    depois=depois_step,
                    modo=modo_auditoria,
                )
                concluidos.append(codigo)

            except Exception as e:
                msg_erro = str(e)
                p["status"] = "FALHOU"
                p["detalhe"] = msg_erro
                restantes = [x["codigo"] for x in passos[idx:] if x.get("status") not in ("CONCLUIDO", "JA_APLICADA")]
                await panel.atualizar_passo_solicitacao(
                    sid, codigo, "FALHOU", antes=antes_step, depois=depois_step, detalhe=msg_erro
                )
                await panel.add_auditoria(
                    f"FALHA_PASSO_{codigo}",
                    sid,
                    operador,
                    msg_erro,
                    antes=antes_step,
                    depois=depois_step,
                    modo=modo_auditoria,
                )
                resumo_parcial = (
                    f"Falha no passo {codigo}: {msg_erro}. "
                    f"Concluídos: {len(concluidos)}/{len(passos)} ({', '.join(concluidos) or 'nenhum'}). "
                    f"Pendentes: {', '.join(restantes)}."
                )
                diag_falha = montar_diagnostico_final(sol, plano, passos, ok=False, erro=msg_erro)
                await panel.finalizar_solicitacao(sid, "FALHA_PARCIAL", resumo_parcial)
                return {
                    "ok": False,
                    "status": "FALHA_PARCIAL",
                    "erro": msg_erro,
                    "passo_falhou": codigo,
                    "passos_concluidos": concluidos,
                    "passos_pendentes": restantes,
                    "resultado": resumo_parcial,
                    "diagnostico": diag_falha,
                }

        diag_ok = montar_diagnostico_final(sol, plano, passos, ok=True)
        resumo_ok = (
            ("[SIMULAÇÃO] " if settings.IXC_DRY_RUN else "")
            + f"Plano {plano.get('tipo')} executado com sucesso ({len(concluidos)} passos)."
        )
        await panel.finalizar_solicitacao(sid, "SUCESSO", resumo_ok)
        await panel.add_auditoria(
            "PLANO_CONCLUIDO",
            sid,
            operador,
            resumo_ok,
            antes={"classificacao": classificacao},
            depois={"passos_concluidos": concluidos, "veredito": diag_ok.get("veredito")},
            modo=modo_auditoria,
        )
        return {
            "ok": True,
            "status": "SUCESSO",
            "passos_concluidos": concluidos,
            "passos_pendentes": [],
            "resultado": resumo_ok,
            "diagnostico": diag_ok,
        }
