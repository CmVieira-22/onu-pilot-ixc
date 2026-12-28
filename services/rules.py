"""Motor de regras declarativas para provisionamento e troca de ONU no IXC."""
import json
import os
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_ROOT_DIR = Path(__file__).resolve().parent.parent
RULES_EXAMPLE_PATH = _ROOT_DIR / "rules_config.example.json"
RULES_PATH = Path(os.getenv("RULES_CONFIG_PATH") or (_ROOT_DIR / "rules_config.json"))


def _ensure_rules_path() -> Path:
    """Garante que RULES_PATH exista, copiando rules_config.example.json no primeiro uso."""
    if RULES_PATH.is_file():
        return RULES_PATH
    if not RULES_PATH.exists() and RULES_EXAMPLE_PATH.is_file():
        RULES_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(RULES_EXAMPLE_PATH, RULES_PATH)
        return RULES_PATH
    if RULES_EXAMPLE_PATH.is_file():
        return RULES_EXAMPLE_PATH
    return RULES_PATH


_ensure_rules_path()

_cache: Dict[str, Any] = {"mtime": None, "data": None, "path": None}
_rules_cache = _cache

VALID_ONU_ANTIGA_MODES = {
    "inferir_ixc_confirmar",
    "exigir_escolha_operador",
    "exigir_no_telegram",
}

DEFAULT_POLITICAS_OPERACIONAIS: Dict[str, Any] = {
    "onu_antiga_ausente": "inferir_ixc_confirmar",
    "incompleta_para_fila_assistida": True,
    "detectar_intencao_composta": True,
    "usar_id_cliente_topo": True,
    "limiar_ocorrencias_proposta": 2,
    "kpi_min_amostra_treinamento": 5,
    "alerta_proativo_habilitado": False,
    "alerta_cto_rx_limiar": 3,
    "alerta_fila_sla_min": 20,
    "alerta_cto_lotacao_pct": 90,
    "resumo_turno_habilitado": False,
    "resumo_turno_horario": "18:30",
    "mapa_cto_avulso_habilitado": True,
    "gatilhos_mapa_cto": [
        "mapa das ctos",
        "mapa de ctos",
        "mapa de cto",
        "mapa cto",
        "mapa das caixas",
        "mapa de caixa",
        "enviar o mapa",
        "encaminhar um mapa",
        "manda o mapa",
        "mandar o mapa",
        "/mapa",
    ],
    "gatilhos_troca_ont_observacao": [
        "trocar o equipamento",
        "trocar equipamento",
        "troca de equipamento",
        "trocar onu",
        "trocar ont",
        "troca de onu",
        "troca de ont",
        "piscando los",
        "aparelho queimado",
        "equipamento queimado",
        "onu queimada",
        "ont queimada",
    ],
}


def load_rules() -> Dict[str, Any]:
    """Carrega rules_config.json com cache baseado em mtime."""
    target = _ensure_rules_path()
    mtime = target.stat().st_mtime
    if _cache["mtime"] != mtime or _cache["data"] is None or _cache.get("path") != str(target):
        _cache["data"] = json.loads(target.read_text(encoding="utf-8"))
        _cache["mtime"] = mtime
        _cache["path"] = str(target)
    return _cache["data"]


def _coerce_bool(val: Any, default: bool) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("1", "true", "yes", "sim", "on"):
            return True
        if s in ("0", "false", "no", "nao", "não", "off"):
            return False
    return default


def _normalizar_lista_gatilhos(raw: Any, default_key: str = "gatilhos_troca_ont_observacao") -> List[str]:
    if isinstance(raw, str):
        itens = re.split(r"[,;\n]+", raw)
    elif isinstance(raw, list):
        itens = [str(x) for x in raw]
    else:
        return list(DEFAULT_POLITICAS_OPERACIONAIS[default_key])
    vistos: set[str] = set()
    saida: List[str] = []
    for item in itens:
        limpo = unicodedata.normalize("NFKD", item.strip().lower()).encode("ascii", "ignore").decode()
        limpo = re.sub(r"\s+", " ", limpo).strip()
        if len(limpo) >= 2 and limpo not in vistos:
            vistos.add(limpo)
            saida.append(limpo)
    return saida


def get_politicas_operacionais() -> Dict[str, Any]:
    """Retorna políticas operacionais declarativas mescladas com defaults seguros."""
    raw = (load_rules().get("politicas_operacionais") or {})
    if not isinstance(raw, dict):
        raw = {}

    modo_antiga = str(
        raw.get("onu_antiga_ausente")
        or DEFAULT_POLITICAS_OPERACIONAIS["onu_antiga_ausente"]
    ).strip()
    if modo_antiga not in VALID_ONU_ANTIGA_MODES:
        modo_antiga = DEFAULT_POLITICAS_OPERACIONAIS["onu_antiga_ausente"]

    try:
        limiar = int(
            raw.get(
                "limiar_ocorrencias_proposta",
                DEFAULT_POLITICAS_OPERACIONAIS["limiar_ocorrencias_proposta"],
            )
        )
        limiar = max(1, min(100, limiar))
    except (TypeError, ValueError):
        limiar = DEFAULT_POLITICAS_OPERACIONAIS["limiar_ocorrencias_proposta"]

    if "gatilhos_troca_ont_observacao" in raw:
        gatilhos = _normalizar_lista_gatilhos(raw["gatilhos_troca_ont_observacao"], "gatilhos_troca_ont_observacao")
    else:
        gatilhos = list(DEFAULT_POLITICAS_OPERACIONAIS["gatilhos_troca_ont_observacao"])

    if "gatilhos_mapa_cto" in raw:
        gatilhos_mapa = _normalizar_lista_gatilhos(raw["gatilhos_mapa_cto"], "gatilhos_mapa_cto")
    else:
        gatilhos_mapa = list(DEFAULT_POLITICAS_OPERACIONAIS["gatilhos_mapa_cto"])

    try:
        min_amostra = max(1, min(50, int(raw.get("kpi_min_amostra_treinamento", DEFAULT_POLITICAS_OPERACIONAIS["kpi_min_amostra_treinamento"]))))
    except (TypeError, ValueError):
        min_amostra = DEFAULT_POLITICAS_OPERACIONAIS["kpi_min_amostra_treinamento"]

    try:
        al_cto_n = max(2, min(20, int(raw.get("alerta_cto_rx_limiar", DEFAULT_POLITICAS_OPERACIONAIS["alerta_cto_rx_limiar"]))))
    except (TypeError, ValueError):
        al_cto_n = DEFAULT_POLITICAS_OPERACIONAIS["alerta_cto_rx_limiar"]

    try:
        al_sla = max(5, min(240, int(raw.get("alerta_fila_sla_min", DEFAULT_POLITICAS_OPERACIONAIS["alerta_fila_sla_min"]))))
    except (TypeError, ValueError):
        al_sla = DEFAULT_POLITICAS_OPERACIONAIS["alerta_fila_sla_min"]

    try:
        al_lot = max(70, min(100, int(raw.get("alerta_cto_lotacao_pct", DEFAULT_POLITICAS_OPERACIONAIS["alerta_cto_lotacao_pct"]))))
    except (TypeError, ValueError):
        al_lot = DEFAULT_POLITICAS_OPERACIONAIS["alerta_cto_lotacao_pct"]

    resumo_hr = str(raw.get("resumo_turno_horario") or DEFAULT_POLITICAS_OPERACIONAIS["resumo_turno_horario"]).strip()
    if not re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", resumo_hr):
        resumo_hr = DEFAULT_POLITICAS_OPERACIONAIS["resumo_turno_horario"]

    return {
        "onu_antiga_ausente": modo_antiga,
        "incompleta_para_fila_assistida": _coerce_bool(
            raw.get("incompleta_para_fila_assistida"),
            DEFAULT_POLITICAS_OPERACIONAIS["incompleta_para_fila_assistida"],
        ),
        "detectar_intencao_composta": _coerce_bool(
            raw.get("detectar_intencao_composta"),
            DEFAULT_POLITICAS_OPERACIONAIS["detectar_intencao_composta"],
        ),
        "usar_id_cliente_topo": _coerce_bool(
            raw.get("usar_id_cliente_topo"),
            DEFAULT_POLITICAS_OPERACIONAIS["usar_id_cliente_topo"],
        ),
        "limiar_ocorrencias_proposta": limiar,
        "kpi_min_amostra_treinamento": min_amostra,
        "alerta_proativo_habilitado": _coerce_bool(
            raw.get("alerta_proativo_habilitado"),
            DEFAULT_POLITICAS_OPERACIONAIS["alerta_proativo_habilitado"],
        ),
        "alerta_cto_rx_limiar": al_cto_n,
        "alerta_fila_sla_min": al_sla,
        "alerta_cto_lotacao_pct": al_lot,
        "resumo_turno_habilitado": _coerce_bool(
            raw.get("resumo_turno_habilitado"),
            DEFAULT_POLITICAS_OPERACIONAIS["resumo_turno_habilitado"],
        ),
        "resumo_turno_horario": resumo_hr,
        "mapa_cto_avulso_habilitado": _coerce_bool(
            raw.get("mapa_cto_avulso_habilitado"),
            DEFAULT_POLITICAS_OPERACIONAIS["mapa_cto_avulso_habilitado"],
        ),
        "gatilhos_mapa_cto": gatilhos_mapa,
        "gatilhos_troca_ont_observacao": gatilhos,
    }


def save_politicas_operacionais(novas: Dict[str, Any]) -> Dict[str, Any]:
    """Valida e persiste politicas_operacionais em rules_config.json (hot-reload imediato)."""
    if not isinstance(novas, dict):
        raise ValueError("Formato inválido para políticas operacionais.")

    atuais = get_politicas_operacionais()

    if "onu_antiga_ausente" in novas:
        modo = str(novas["onu_antiga_ausente"] or "").strip()
        if modo not in VALID_ONU_ANTIGA_MODES:
            raise ValueError(
                f"Modo 'onu_antiga_ausente' inválido: {modo!r}. "
                f"Valores aceitos: {sorted(VALID_ONU_ANTIGA_MODES)}"
            )
        atuais["onu_antiga_ausente"] = modo

    for campo_bool in (
        "incompleta_para_fila_assistida",
        "detectar_intencao_composta",
        "usar_id_cliente_topo",
        "mapa_cto_avulso_habilitado",
        "alerta_proativo_habilitado",
        "resumo_turno_habilitado",
    ):
        if campo_bool in novas:
            val_b = novas[campo_bool]
            if not isinstance(val_b, (bool, int, str)):
                raise ValueError(f"Valor booleano inválido para '{campo_bool}'.")
            atuais[campo_bool] = _coerce_bool(val_b, atuais[campo_bool])

    for k_int, lo_i, hi_i in (
        ("kpi_min_amostra_treinamento", 1, 50),
        ("alerta_cto_rx_limiar", 2, 20),
        ("alerta_fila_sla_min", 5, 240),
        ("alerta_cto_lotacao_pct", 70, 100),
    ):
        if k_int in novas:
            try:
                v_int = int(novas[k_int])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Valor inteiro inválido para '{k_int}'.") from exc
            atuais[k_int] = max(lo_i, min(hi_i, v_int))

    if "resumo_turno_horario" in novas:
        hr_str = str(novas["resumo_turno_horario"] or "").strip()
        if not re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", hr_str):
            raise ValueError("Horário do resumo de turno deve estar no formato HH:MM.")
        atuais["resumo_turno_horario"] = hr_str

    if "limiar_ocorrencias_proposta" in novas:
        try:
            lim = int(novas["limiar_ocorrencias_proposta"])
        except (TypeError, ValueError) as exc:
            raise ValueError("Limiar de ocorrências deve ser um número inteiro.") from exc
        if lim < 1 or lim > 100:
            raise ValueError("Limiar de ocorrências deve estar entre 1 e 100.")
        atuais["limiar_ocorrencias_proposta"] = lim

    if "gatilhos_troca_ont_observacao" in novas:
        raw_g = novas["gatilhos_troca_ont_observacao"]
        if not isinstance(raw_g, (list, str)):
            raise ValueError("Lista de gatilhos deve ser uma lista ou texto separado por vírgula.")
        atuais["gatilhos_troca_ont_observacao"] = _normalizar_lista_gatilhos(raw_g, "gatilhos_troca_ont_observacao")

    if "gatilhos_mapa_cto" in novas:
        raw_gm = novas["gatilhos_mapa_cto"]
        if not isinstance(raw_gm, (list, str)):
            raise ValueError("Lista de gatilhos de mapa deve ser uma lista ou texto separado por vírgula.")
        atuais["gatilhos_mapa_cto"] = _normalizar_lista_gatilhos(raw_gm, "gatilhos_mapa_cto")

    cfg_completa = dict(load_rules())
    cfg_completa["politicas_operacionais"] = atuais
    RULES_PATH.write_text(
        json.dumps(cfg_completa, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    _cache["mtime"] = None
    _cache["data"] = None
    load_rules()
    return get_politicas_operacionais()


_EXCLUSOES_MAPA_CTO: Tuple[str, ...] = (
    "segue foto do mapa",
    "segue o mapa",
    "foto do mapa",
    "localizacao da residencia",
    "localizacao do cliente",
    "ultima baixa",
    "ultima localizacao",
)


def _norm_texto_gatilho(texto: str) -> str:
    s = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    s = re.sub(r"[,.;:!?\"'`()\[\]{}]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def detectar_pedido_mapa_cto(
    texto: Optional[str],
    politicas: Optional[Dict[str, Any]] = None,
) -> bool:
    """Detecta pedido de mapa de CTOs por trigger word, filtrando ruídos e solicitações de cliente."""
    if not texto or not str(texto).strip():
        return False
    pol = politicas if isinstance(politicas, dict) else get_politicas_operacionais()
    if not _coerce_bool(pol.get("mapa_cto_avulso_habilitado"), True):
        return False

    bruto = str(texto).strip()
    linhas_nao_vazias = [ln for ln in bruto.splitlines() if ln.strip()]
    if len(bruto) > 180 or len(linhas_nao_vazias) > 3:
        return False

    norm = _norm_texto_gatilho(bruto)
    if not norm:
        return False

    for exc_termo in _EXCLUSOES_MAPA_CTO:
        if exc_termo in norm:
            return False

    gatilhos = pol.get("gatilhos_mapa_cto")
    if not isinstance(gatilhos, list):
        gatilhos = list(DEFAULT_POLITICAS_OPERACIONAIS["gatilhos_mapa_cto"])

    tokens = norm.split()
    primeiro_cmd = tokens[0].split("@")[0] if tokens else ""

    for gat in gatilhos:
        g_norm = _norm_texto_gatilho(str(gat))
        if not g_norm:
            continue
        if g_norm.startswith("/"):
            if primeiro_cmd == g_norm or g_norm in tokens:
                return True
        elif re.search(rf"(?<![a-z0-9]){re.escape(g_norm)}(?![a-z0-9])", norm):
            return True
    return False


def limpar_mac_serial(raw: Optional[str]) -> str:
    """Remove separadores (: - . espaços) e retorna o MAC/Serial em maiúsculas."""
    if not raw:
        return ""
    return re.sub(r"[^0-9A-Za-z]", "", str(raw)).upper()


def normalizar_pop_olt(
    pop_raw: Optional[str], olt_raw: Optional[str]
) -> Tuple[Optional[str], Optional[str]]:
    """
    Normaliza representações de POP e OLT para o padrão da tabela de regras:
    - "POP 01", "POP02", "pop1", "POP-03" -> "POP1", "POP2", "POP3"
    - "OLT-01", "OLT 01", "OLT1", "olt 2" -> "OLT 1", "OLT 2"
    """
    pop_norm: Optional[str] = None
    if pop_raw is not None and str(pop_raw).strip():
        s_pop = str(pop_raw).strip()
        m_pop = re.search(r"^(?:pop[\s\-_]*)?0*(\d+)$", s_pop, re.I)
        if not m_pop:
            m_pop = re.search(r"\bpop[\s\-_]*0*(\d+)\b", s_pop, re.I)
        if m_pop:
            pop_norm = f"POP{int(m_pop.group(1))}"
        else:
            pop_norm = s_pop.upper()

    olt_norm: Optional[str] = None
    if olt_raw is not None and str(olt_raw).strip():
        s_olt = str(olt_raw).strip()
        if s_olt == "*":
            olt_norm = "*"
        else:
            m_olt = re.search(r"^(?:olt[\s\-_]*)?0*(\d+)$", s_olt, re.I)
            if not m_olt:
                m_olt = re.search(r"\bolt[\s\-_]*0*(\d+)\b", s_olt, re.I)
            if m_olt:
                olt_norm = f"OLT {int(m_olt.group(1))}"
            else:
                olt_norm = s_olt.upper()

    return pop_norm, olt_norm


def extrair_pop_olt(
    nome_transmissor: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    """
    Identifica (POP, OLT) a partir do nome/descrição do transmissor (OLT).
    Consulta aliases_transmissor primeiro e depois aplica regex tolerante à ordem.
    """
    if not nome_transmissor or not str(nome_transmissor).strip():
        return None, None

    texto = str(nome_transmissor).strip()
    rules = load_rules()
    aliases: Dict[str, Dict[str, str]] = rules.get("aliases_transmissor", {})

    # 1. Busca exata ou case-insensitive nos aliases
    texto_upper = texto.upper()
    for alias_key, target in aliases.items():
        if alias_key.upper() == texto_upper or alias_key.upper() in texto_upper:
            return normalizar_pop_olt(target.get("pop"), target.get("olt"))

    # 2. Extração por regex em qualquer ordem ("Huawei - OLT 01 - POP 01", "OLT2 POP1", etc.)
    m_pop = re.search(r"pop[\s\-_]*0*(\d+)", texto, re.I)
    m_olt = re.search(r"olt[\s\-_]*0*(\d+)", texto, re.I)

    pop = f"POP{int(m_pop.group(1))}" if m_pop else None
    olt = f"OLT {int(m_olt.group(1))}" if m_olt else None
    return pop, olt


def normalizar_autenticacao(auth_raw: Optional[str]) -> str:
    """
    Normaliza o tipo de autenticação do login no IXC:
    - "IPoE", "IPOE", "I", "D" (DHCP no IXC), "DHCP" -> "IPoE"
    - "PPPoE", "PPPOE", "P", "L" (Login no IXC), "LOGIN" -> "PPPoE"
    - Outros valores -> string limpa em maiúsculas ou "DESCONHECIDO".
    """
    if auth_raw is None:
        return "DESCONHECIDO"
    s = str(auth_raw).strip()
    if not s:
        return "DESCONHECIDO"
    su = s.upper()
    if su in ("IPOE", "I", "D", "DHCP"):
        return "IPoE"
    if su in ("PPPOE", "P", "L", "LOGIN"):
        return "PPPoE"
    return su


def resolver_vlan_perfil(
    pop: Optional[str], olt: Optional[str], autenticacao: Optional[str]
) -> Dict[str, Any]:
    """
    Resolve VLAN de uplink, Perfil de fibra e modo de execução conforme PPPOE-ASSISTIDO.
    - PPPOE-ASSISTIDO: Automação permitida SOMENTE para IPoE com VLAN e Perfil resolvidos ("AUTOMATICO").
    - Para PPPoE e qualquer outra autenticação != IPoE, retorna modo_execucao="MANUAL"
      (preservando vlan e perfil resolvidos para exibição na cola rápida do operador).
    - Para IPoE sem VLAN ou Perfil mapeados, retorna modo_execucao="BLOQUEADO".
    """
    rules = load_rules()
    vlans_map: Dict[str, Any] = rules.get("vlans", {})
    perfis_map: Dict[str, str] = rules.get("perfis_por_pop", {})

    pop_norm, olt_norm = normalizar_pop_olt(pop, olt)
    # Caso o chamador tenha passado o nome completo do transmissor em `pop`
    if pop_norm and pop_norm not in vlans_map:
        ext_pop, ext_olt = extrair_pop_olt(pop)
        if ext_pop:
            pop_norm = ext_pop
            if not olt_norm and ext_olt:
                olt_norm = ext_olt

    auth_norm = normalizar_autenticacao(autenticacao)

    vlan: Optional[str] = None
    perfil: Optional[str] = perfis_map.get(pop_norm) if pop_norm else None
    retirar_vlan_login: bool = False

    pop_entry = vlans_map.get(pop_norm) if pop_norm else None
    olt_entry: Optional[Dict[str, Any]] = None
    if isinstance(pop_entry, dict):
        if olt_norm and olt_norm in pop_entry:
            olt_entry = pop_entry[olt_norm]
        elif "*" in pop_entry:
            olt_entry = pop_entry["*"]

    if isinstance(olt_entry, dict):
        retirar_vlan_login = bool(olt_entry.get("retirar_vlan_login", False))
        if auth_norm in olt_entry:
            vlan = str(olt_entry[auth_norm])
        elif auth_norm != "IPoE" and "PPPoE" in olt_entry:
            vlan = str(olt_entry["PPPoE"])

    if auth_norm == "IPoE":
        if vlan and perfil:
            modo_execucao = "AUTOMATICO"
            motivo = None
        else:
            modo_execucao = "BLOQUEADO"
            motivo = (
                f"Não foi possível resolver VLAN/Perfil para POP={pop_norm or '?'} "
                f"e OLT={olt_norm or '?'} em IPoE."
            )
    else:
        modo_execucao = "MANUAL"
        motivo = (
            f"Autenticação {auth_norm} exige processo manual pelo operador "
            "(PPPOE-ASSISTIDO: automação exclusiva para IPoE)."
        )

    return {
        "pop": pop_norm,
        "olt": olt_norm,
        "autenticacao": auth_norm,
        "vlan": vlan,
        "perfil": perfil,
        "retirar_vlan_login": retirar_vlan_login,
        "modo_execucao": modo_execucao,
        "motivo": motivo,
    }


def extrair_slot_pon(pon_id: Optional[str]) -> Optional[str]:
    """
    Extrai '<SLOT>/<PON>' de um PON ID de 2 ou 3 segmentos.
    Ex.: '0/2/13' -> '2/13', '0/0/5' -> '0/5', '2/13' -> '2/13'.
    """
    if not pon_id or not str(pon_id).strip():
        return None
    s = str(pon_id).strip()
    m = re.search(r"(\d+)\s*/\s*(\d+)(?:\s*/\s*(\d+))?", s)
    if not m:
        return None
    if m.group(3) is not None:
        return f"{int(m.group(2))}/{int(m.group(3))}"
    return f"{int(m.group(1))}/{int(m.group(2))}"


def formatar_login_ativacao(
    pon_id: Optional[str], mac_serial: Optional[str]
) -> Optional[str]:
    """
    Formata o login de ativação no padrão '<SLOT>/<PON>/<MAC_CLEAN>'.
    Ex.: ('0/2/13', '48:57:54:43:00:00:ac:e0') -> '2/13/485754430000ACE0'.
    """
    slot_pon = extrair_slot_pon(pon_id)
    mac_clean = limpar_mac_serial(mac_serial)
    if not slot_pon or not mac_clean:
        return None
    return f"{slot_pon}/{mac_clean}"


def formatar_login_troca(
    login_atual: Optional[str],
    novo_mac_serial: Optional[str],
    mac_antigo: Optional[str] = None,
) -> Optional[str]:
    """
    Preserva o prefixo existente do login_atual e substitui apenas o serial/MAC final
    pelo novo_mac_serial sem duplicar:
    - '2/13/OLDMAC' -> '2/13/NEWMAC'
    - '2464/OLDMAC' -> '2464/NEWMAC'
    - '2464' -> '2464/NEWMAC'
    """
    if not login_atual or not str(login_atual).strip():
        return None
    novo_clean = limpar_mac_serial(novo_mac_serial)
    if not novo_clean:
        return None

    atual = str(login_atual).strip().rstrip("/")
    if not atual:
        return None

    # Evita duplicação caso o login já termine com o novo MAC/serial
    if atual.upper().endswith(f"/{novo_clean}"):
        prefix = atual[: -(len(novo_clean) + 1)]
        return f"{prefix}/{novo_clean}"

    antigo_clean = limpar_mac_serial(mac_antigo) if mac_antigo else ""
    parts = [p.strip() for p in atual.split("/") if p.strip()]
    if not parts:
        return None

    if len(parts) == 1:
        if antigo_clean and parts[0].upper() == antigo_clean:
            return novo_clean
        return f"{parts[0]}/{novo_clean}"

    last = parts[-1]
    last_clean = limpar_mac_serial(last)

    # Identifica se o último segmento é um MAC/serial antigo a ser substituído
    is_old_mac = (
        bool(antigo_clean and last_clean.endswith(antigo_clean))
        or (not last.isdigit())
        or len(last) >= 4
        or len(parts) >= 3
    )

    if is_old_mac:
        prefix = "/".join(parts[:-1])
    else:
        prefix = "/".join(parts)

    # Garante que o prefixo não termine já com o novo MAC
    if prefix.upper().endswith(f"/{novo_clean}"):
        return prefix
    if prefix.upper() == novo_clean:
        return novo_clean
    return f"{prefix}/{novo_clean}"


def validar_cto_por_pon_id(
    caixas: List[Dict[str, Any]],
    numero_caixa: Optional[str],
    pon_id: Optional[str],
) -> List[Dict[str, Any]]:
    """
    Filtra caixas de atendimento (CTOs) que correspondem ao numero_caixa informado
    E cuja descrição/nome contém o '<SLOT>/<PON>' extraído do pon_id
    (ex.: '2/13' dentro de 'CTO-01-2/13-54').
    """
    if not caixas:
        return []

    slot_pon = extrair_slot_pon(pon_id)
    pon_regex = None
    if slot_pon:
        slot_s, pon_s = slot_pon.split("/", 1)
        pon_regex = re.compile(
            rf"(?<!\d)0*{re.escape(slot_s)}\s*/\s*0*{re.escape(pon_s)}(?!\d)"
        )

    num_raw = str(numero_caixa or "").strip().upper()
    num_core = re.sub(r"^(?:CTO|CAIXA|CX)[\s\-_]*", "", num_raw, flags=re.I).strip()

    filtradas: List[Dict[str, Any]] = []
    for cx in caixas:
        texto = " ".join(
            str(cx.get(k) or "")
            for k in ("descricao", "nome", "codigo", "numero", "identificacao")
        ).strip()
        if not texto:
            continue

        if pon_regex and not pon_regex.search(texto):
            continue

        if num_raw:
            texto_upper = texto.upper()
            # Remove o trecho slot/pon para que números de slot/pon não colidam com o número da caixa
            texto_sem_pon = (
                pon_regex.sub(" ", texto_upper) if pon_regex else texto_upper
            )
            tokens = [
                t
                for t in re.split(r"[^0-9A-Z]+", texto_sem_pon)
                if t
            ]
            match_num = False
            if len(num_raw) > 3 and num_raw in texto_upper:
                match_num = True
            else:
                for tok in tokens:
                    tok_core = re.sub(r"^(?:CTO|CAIXA|CX)", "", tok)
                    if tok == num_core or tok_core == num_core:
                        match_num = True
                        break
                    if (
                        num_core.isdigit()
                        and tok_core.isdigit()
                        and int(tok_core) == int(num_core)
                    ):
                        match_num = True
                        break
            if not match_num:
                continue

        filtradas.append(cx)

    return filtradas


def _extrair_mac_onu(onu: Dict[str, Any]) -> str:
    for key in ("mac", "serial", "sn", "mac_onu", "gpon_serial"):
        val = onu.get(key)
        if val:
            return limpar_mac_serial(str(val))
    return ""


def _extrair_ponto_onu(onu: Dict[str, Any]) -> str:
    for key in (
        "ponto_transmissao",
        "id_ponto_transmissao",
        "ponto",
        "id_ponto",
    ):
        val = onu.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def selecionar_onu_ponto_preferido(
    onus: List[Dict[str, Any]], mac4: Optional[str]
) -> List[Dict[str, Any]]:
    """
    Filtra ONUs cujo MAC/serial limpo termina com `mac4`.
    Se houver múltiplos registros e pelo menos um tiver ponto de transmissão == '7'
    (configurado em `ponto_transmissao_preferido`), retorna apenas os de ponto '7'.
    """
    if not onus:
        return []

    target = limpar_mac_serial(mac4) if mac4 else ""
    if target:
        candidatas = [
            o for o in onus if _extrair_mac_onu(o).endswith(target)
        ]
    else:
        candidatas = list(onus)

    if len(candidatas) <= 1:
        return candidatas

    ponto_pref = str(
        load_rules().get("ponto_transmissao_preferido", "7")
    ).strip()
    preferidas = [
        o for o in candidatas if _extrair_ponto_onu(o) == ponto_pref
    ]
    return preferidas if preferidas else candidatas


def potencia_aceita(rotulo_ou_texto: Optional[str]) -> bool:
    """Verifica se o rótulo/texto de potência contém um dos valores aceitos ('Regular', 'Adequado')."""
    if not rotulo_ou_texto:
        return False
    texto_upper = str(rotulo_ou_texto).upper()
    rotulos = load_rules().get("potencia_rotulos_aceitos", ["Regular", "Adequado"])
    return any(str(r).upper() in texto_upper for r in rotulos)
