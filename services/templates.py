"""Detecção de tipo de serviço, intenção composta e extração blindada de campos das mensagens."""
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

CONFIG_PATH = Path(__file__).resolve().parent.parent / "services_config.json"


_cache: Dict[str, Any] = {"mtime": None, "data": None}


def load_config() -> Dict[str, Dict[str, Any]]:
    # Recarrega só quando o arquivo muda: editar o JSON vale sem reiniciar o bot.
    mtime = CONFIG_PATH.stat().st_mtime
    if _cache["mtime"] != mtime:
        _cache["data"] = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        _cache["mtime"] = mtime
    return _cache["data"]


TEMPLATE_VARIAVEIS: List[Dict[str, str]] = [
    {"token": "{servico}", "campo": "servico", "rotulo": "Serviço", "dica": "Tipo de serviço (ex.: Instalação, Troca de equipamento)"},
    {"token": "{nome}", "campo": "nome", "rotulo": "Nome do Cliente / Razão Social", "dica": "Nome do titular no IXC"},
    {"token": "{cto}", "campo": "cto", "rotulo": "Caixa de atendimento (CTO)", "dica": "Número/identificação da CTO"},
    {"token": "{porta}", "campo": "porta", "rotulo": "Porta FTTH", "dica": "Número da porta na CTO (ex.: 14)"},
    {"token": "{mac4}", "campo": "mac4", "rotulo": "Últimos 4 dígitos GPON/MAC", "dica": "Autorizar ONU (ex.: E6C0)"},
    {"token": "{mac4_antigo}", "campo": "mac4_antigo", "rotulo": "GPON/MAC Retirado (Troca)", "dica": "Final do equipamento antigo"},
    {"token": "{taxa}", "campo": "taxa", "rotulo": "Taxa / Pagamento", "dica": "Ex.: isento, pix, dinheiro, débito"},
    {"token": "{patrimonio}", "campo": "patrimonio", "rotulo": "Patrimônio", "dica": "Código de patrimônio (opcional)"},
    {"token": "{endereco}", "campo": "endereco", "rotulo": "Endereço", "dica": "Endereço ou referência (opcional)"},
]

_PLACEHOLDER_ALIASES: Dict[str, str] = {
    "servico": "servico",
    "nome": "nome",
    "nome do cliente": "nome",
    "razao social": "nome",
    "titular": "nome",
    "cliente": "nome",
    "id cliente": "id_cliente_msg",
    "cadastro": "id_cliente_msg",
    "cto": "cto",
    "caixa": "cto",
    "caixa de atendimento": "cto",
    "caixa ftth": "cto",
    "porta": "porta",
    "porta ftth": "porta",
    "mac": "mac4",
    "mac4": "mac4",
    "gpon": "mac4",
    "serial": "mac4",
    "mac4 novo": "mac4",
    "instalado": "mac4",
    "mac4 antigo": "mac4_antigo",
    "retirado": "mac4_antigo",
    "taxa": "taxa",
    "pagamento": "taxa",
    "forma de pagamento": "taxa",
    "observacao": "observacao",
    "obs": "observacao",
    "patrimonio": "patrimonio",
    "endereco": "endereco",
}


def _resolver_placeholder(conteudo_chaves: str) -> Optional[str]:
    """Mapeia '{Caixa de atendimento - preenchimento manual}' ou '{cto}' para o campo interno."""
    bruto = re.split(r"[\-;:/|]", conteudo_chaves or "", maxsplit=1)[0]
    chave = _norm(bruto)
    if chave in _PLACEHOLDER_ALIASES:
        return _PLACEHOLDER_ALIASES[chave]
    if chave.startswith("extras "):
        sub = chave[7:].strip().replace(" ", "_")
        return f"extras.{sub}" if sub else None
    for alias, destino in _PLACEHOLDER_ALIASES.items():
        if alias in chave:
            return destino
    slug = chave.replace(" ", "_")
    return f"extras.{slug}" if slug else None


def extrair_rotulos_do_template(template_str: Optional[str]) -> Dict[str, str]:
    """Lê um template editável e retorna {rotulo_normalizado: campo_destino} para linhas 'Rótulo [:;=] ... {var}'."""
    mapa: Dict[str, str] = {}
    if not template_str:
        return mapa
    for linha in template_str.splitlines():
        m = re.match(r"^\s*([^:;={}]{2,40}?)\s*[:;=]\s*(.*)$", linha)
        if not m:
            continue
        rotulo_norm = _norm(m.group(1))
        resto = m.group(2)
        ph = re.search(r"\{([^{}]+)\}", resto)
        if ph:
            destino = _resolver_placeholder(ph.group(1))
            if rotulo_norm and destino and destino != "servico":
                mapa[rotulo_norm] = destino
    return mapa


def gerar_modelo_telegram(tipo: str) -> str:
    """Gera o texto do template formatado para enviar/copiar no grupo dos técnicos."""
    cfg = load_config().get(tipo, {})
    tpl = cfg.get("template") or "{servico}\n\n{nome}\n\nCTO: {cto}\nPorta: {porta}\nMac: {mac4}\nTaxa: {taxa}"
    rotulo = cfg.get("rotulo") or tipo
    return re.sub(r"\{servi[cç]o[^{}]*\}", rotulo, tpl, flags=re.I)


def save_service_template(tipo: str, dados: Dict[str, Any]) -> Dict[str, Any]:
    """Atualiza a configuração e template de um serviço em services_config.json (hot-reload imediato)."""
    cfg = dict(load_config())
    if tipo not in cfg:
        raise KeyError(f"Serviço '{tipo}' não encontrado em services_config.json.")
    atual = dict(cfg[tipo])
    if "rotulo" in dados and str(dados["rotulo"]).strip():
        atual["rotulo"] = str(dados["rotulo"]).strip()
    if "habilitado" in dados:
        atual["habilitado"] = bool(dados["habilitado"])
    if "template" in dados:
        atual["template"] = str(dados["template"] or "").strip()
    if "palavras_chave" in dados:
        kws = dados["palavras_chave"]
        if isinstance(kws, str):
            kws = [_norm(k) for k in kws.split(",") if _norm(k)]
        elif isinstance(kws, list):
            kws = [_norm(str(k)) for k in kws if _norm(str(k))]
        if kws:
            atual["palavras_chave"] = kws
    if "campos_obrigatorios" in dados and isinstance(dados["campos_obrigatorios"], list):
        permitidos = {"nome", "cto", "porta", "mac4", "taxa"}
        atual["campos_obrigatorios"] = [c for c in dados["campos_obrigatorios"] if c in permitidos]
    cfg[tipo] = atual
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _cache["mtime"] = None
    load_config()
    return atual


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[*_`.\-:;=]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


class ServicoData(BaseModel):
    tipo: str
    rotulo: str
    habilitado: bool
    nome: Optional[str] = None
    cto: Optional[str] = None
    porta: Optional[str] = None
    mac4: Optional[str] = None
    taxa: Optional[str] = None
    extras: Dict[str, str] = Field(default_factory=dict)
    faltando: List[str] = Field(default_factory=list)
    confianca: float = 1.0
    nivel_confianca: str = "confiavel"  # confiavel | revisao | incompleto
    alertas: List[str] = Field(default_factory=list)
    correcoes: List[str] = Field(default_factory=list)


_NOT_NAME = re.compile(
    r"instala|finaliz|troca|cliente|servi[cç]o|cto|porta|mac|gpon|taxa|pagamento|"
    r"d[eé]bito|cr[eé]dito|cart[aã]o|boleto|sem sinal|reativ|mudan|retirad|apoio|"
    r"favor|obrigad|bom dia|boa tarde|boa noite|verificar|atualizar|reconfigura|"
    r"drop|onu|ont|wifi|senha|isento|pix|dinheiro|serial|equipamento|aparelho|"
    r"piscando|queimad|observa|\bobs\b|\blos\b|localiza|coord",
    re.I,
)

# Linhas de Observação (com separadores :, ;, = ou -)
_RE_OBSERVACAO = re.compile(
    r"^\s*(?:observa[cç][aã]o|observa[cç][oõ]es|obs)\s*[:;=.\-]\s*(.+)$",
    re.I,
)
_RE_PLACEHOLDER_CLIENTE = re.compile(r"^\s*\[\s*cliente\s*\]\s*$", re.I)

# Padrões para troca de equipamento (Instalado/Novo vs Retirado/Antigo)
_RE_NOVO = re.compile(
    r"(?:^|[\s/|;,])(?:equipamento\s+instalad[oa]|onu\s+(?:nova|instalada)|"
    r"(?:mac|gpon|serial|pon)\s+(?:nov[oa]|instalad[oa])|instalad[oa])\s*[:;=.\-]?\s*([0-9A-Za-z:.\-]{4,25})",
    re.I,
)
_RE_ANTIGO = re.compile(
    r"(?:^|[\s/|;,])(?:equipamento\s+retirad[oa]|onu\s+(?:antiga|retirada)|"
    r"(?:mac|gpon|serial|pon)\s+(?:antig[oa]|retirad[oa])|retirad[oa])\s*[:;=.\-]?\s*([0-9A-Za-z:.\-]{4,25})",
    re.I,
)

# Padrões de coordenadas (texto livre ou URL do Google Maps)
_RE_COORDS = re.compile(
    r"(?<![0-9A-Za-z.])([+-]?\d{1,2}\.\d{4,10})\s*(?:,|%2[cC]|\s+)\s*([+-]?\d{1,3}\.\d{4,10})(?![0-9A-Za-z.])"
)
_RE_MAPS_3D4D = re.compile(r"!3d([+-]?\d{1,2}\.\d{4,10})!4d([+-]?\d{1,3}\.\d{4,10})")


def _extrair_mac_serial(raw: str) -> Tuple[Optional[str], Optional[str]]:
    """Extrai (mac4, serial_completo) de uma string que contenha sufixo de 4 dígitos ou serial de 12-16 caracteres."""
    if not raw:
        return None, None
    raw_strip = raw.strip()
    all_clean = re.sub(r"[^0-9A-Za-z]", "", raw_strip)
    tokens = [t for t in re.split(r"[\s,;()/|]+", raw_strip) if t]
    if all_clean and len(all_clean) >= 4 and re.fullmatch(r"[0-9A-Fa-f]+", all_clean):
        if all(re.fullmatch(r"[0-9A-Fa-f:.\-]+", t) for t in tokens):
            mac4 = all_clean[-4:].upper()
            serial = all_clean.upper() if 12 <= len(all_clean) <= 16 else None
            return mac4, serial

    for tok in tokens:
        clean = re.sub(r"[^0-9A-Za-z]", "", tok)
        if len(clean) < 4:
            continue
        if re.fullmatch(r"[0-9A-Fa-f]+", clean):
            mac4 = clean[-4:].upper()
            serial = clean.upper() if 12 <= len(clean) <= 16 else None
            return mac4, serial
        if (
            12 <= len(clean) <= 16
            and re.fullmatch(r"[0-9A-Za-z]+", clean)
            and re.search(r"\d", clean)
            and re.fullmatch(r"[0-9A-Fa-f]{4}", clean[-4:])
        ):
            return clean[-4:].upper(), clean.upper()
    return None, None


def _mac4(raw: str) -> Optional[str]:
    mac, _ = _extrair_mac_serial(raw)
    return mac


def _eh_linha_serial_troca(line: str) -> bool:
    """Verifica se a linha é um campo 'Instalado: <serial>' ou 'Retirado: <serial>' e não um cabeçalho de serviço."""
    for rx in (_RE_NOVO, _RE_ANTIGO):
        for m in rx.finditer(line):
            mac, _ = _extrair_mac_serial(m.group(1))
            if mac:
                return True
    return False


def _extrair_observacao_linha(line: str, learned: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Retorna o texto da observação caso a linha seja 'Observação [:;=] ...' (ou rótulo aprendido equivalente)."""
    m = _RE_OBSERVACAO.match(line)
    if m:
        return m.group(1).strip()
    mc = re.match(r"^\s*([^:;=]{2,30}?)\s*[:;=]\s*(.+)$", line)
    if mc and learned is not None:
        from services.learning import resolver_rotulo_fuzzy
        dest, _, _ = resolver_rotulo_fuzzy(mc.group(1), {}, learned)
        if dest == "observacao":
            return mc.group(2).strip()
    return None


def _detectar_tipo(
    lines: List[str],
    cfg: Dict[str, Any],
    learned: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], float, Optional[str]]:
    candidatos: List[str] = []
    # Busca ampliada nas primeiras 10 linhas, ignorando IDs isolados, placeholders e observações
    for l in lines[:10]:
        if re.match(r"^https?://", l, re.I):
            continue
        if re.fullmatch(r"#?\d{2,8}", l) or _RE_PLACEHOLDER_CLIENTE.match(l):
            continue
        if _extrair_observacao_linha(l, learned) is not None:
            continue
        if len(l) > 45:
            continue
        if _eh_linha_serial_troca(l):
            continue
        # Ignora linhas com rótulo explícito que não sejam "Serviço:"
        if re.match(r"^\s*([^:;=]{2,30}?)\s*[:;=]\s*(.+)$", l) and not re.match(
            r"^\s*servi[cç]o\s*[:;=.]", l, re.I
        ):
            continue
        n = _norm(l)
        n = re.sub(r"^servico\s*", "", n)
        if n:
            candidatos.append(n)

    for l in lines:  # campo explícito "Serviço: ..." em qualquer posição
        m = re.match(r"\s*servi[cç]o\s*[:;=.]\s*(.+)", l, re.I)
        if m:
            candidatos.insert(0, _norm(m.group(1)))

    for n in candidatos:
        for tipo, c in cfg.items():
            for kw in c["palavras_chave"]:
                if n == kw or n.startswith(kw + " "):
                    return tipo, 1.0, None

    if learned is not None:
        from services.learning import resolver_servico_fuzzy
        return resolver_servico_fuzzy(candidatos, cfg, learned)
    return None, 0.0, None


def _extrair_coordenadas(text: str) -> Optional[Tuple[str, str]]:
    """Extrai (latitude, longitude) do texto ou link de mapa se estiverem em faixas geográficas válidas."""
    for rx in (_RE_COORDS, _RE_MAPS_3D4D):
        for m in rx.finditer(text):
            lat_s, lng_s = m.group(1), m.group(2)
            try:
                lat_f, lng_f = float(lat_s), float(lng_s)
                if -90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0:
                    return lat_s, lng_s
            except ValueError:
                continue
    return None


def _valor_cto_valido(v_cto: str, learned: Dict[str, Any]) -> bool:
    if not v_cto or len(v_cto) > 30:
        return False
    if re.fullmatch(
        r"x+|n/?a|s/?n|sem\s+n[uú]mero|sem\s+cto|sem\s+placa|sem\s+identifica[cç][aã]o|apagada|\?+|-+",
        v_cto.strip(),
        re.I,
    ):
        return False
    if re.search(r"\d", v_cto):
        return True
    from services.learning import norm_text
    if norm_text(v_cto) in (learned.get("alias_caixa_ftth") or {}):
        return True
    # Aceita apelido alfanumérico explícito após rótulo CTO (ex.: "CDOI RACK")
    return bool(re.fullmatch(r"[A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9 \-_/]{1,28}", v_cto))


def _registrar_cto(d: Dict[str, Any], extras: Dict[str, str], v_cto: str, learned: Dict[str, Any]) -> None:
    from services.learning import norm_text
    d["cto"] = v_cto.upper()
    aliases_cx = learned.get("alias_caixa_ftth") or {}
    cto_n = norm_text(v_cto)
    if cto_n in aliases_cx:
        extras["id_caixa_ftth_aprendido"] = str(aliases_cx[cto_n])


def parse_servico(text: str, learned_override: Optional[Dict[str, Any]] = None) -> Optional[ServicoData]:
    if not text:
        return None
    from services.learning import (
        is_ruido_ignorado,
        load_learned_rules,
        normalizar_taxa_aprendida,
        norm_text,
        resolver_rotulo_fuzzy,
    )
    from services.rules import get_politicas_operacionais

    learned = load_learned_rules(override=learned_override)
    if is_ruido_ignorado(text, learned):
        return None

    lines = [l.strip() for l in text.replace("\xa0", " ").splitlines() if l.strip()]
    if not lines:
        return None

    cfg = load_config()
    politicas = get_politicas_operacionais()
    tipo, conf_tipo, corr_tipo = _detectar_tipo(lines, cfg, learned=learned)
    if not tipo:
        return None

    d: Dict[str, Any] = {}
    extras: Dict[str, str] = {}
    correcoes: List[str] = []
    confiancas: List[float] = [conf_tipo]
    if corr_tipo:
        correcoes.append(corr_tipo)
    titular = nome_campo = bare = None

    coords = _extrair_coordenadas(text)
    if coords:
        extras["latitude"], extras["longitude"] = coords

    # Extrai número isolado (2..8 dígitos) nas primeiras 3 linhas como ID do cliente no topo (ex.: "1001")
    for top_line in lines[:3]:
        m_top_id = re.fullmatch(r"#?(\d{2,8})", top_line)
        if m_top_id:
            extras.setdefault("id_cliente_msg", m_top_id.group(1))
            break

    rotulos_template = extrair_rotulos_do_template(cfg[tipo].get("template"))
    observacoes_partes: List[str] = []

    for idx_l, l in enumerate(lines):
        if re.match(r"^https?://", l, re.I):
            continue
        if idx_l < 3 and re.fullmatch(r"#?\d{2,8}", l):
            continue
        if _RE_PLACEHOLDER_CLIENTE.match(l):
            continue

        # 0) Observação explícita ("Observação; ...", "Obs: ...", etc.) — nunca confunde com serviço, MAC ou nome
        obs_val = _extrair_observacao_linha(l, learned)
        if obs_val:
            observacoes_partes.append(obs_val)
            continue

        # 1) Campos de Troca de Equipamento (Instalado/Novo e/ou Retirado/Antigo)
        achou_troca_na_linha = False
        for m_novo in _RE_NOVO.finditer(l):
            mac_n, serial_n = _extrair_mac_serial(m_novo.group(1))
            if mac_n:
                d["mac4"] = mac_n
                extras["mac4_novo"] = mac_n
                if serial_n:
                    extras["serial_novo"] = serial_n
                    extras["serial"] = serial_n
                achou_troca_na_linha = True

        for m_ant in _RE_ANTIGO.finditer(l):
            mac_a, serial_a = _extrair_mac_serial(m_ant.group(1))
            if mac_a:
                extras["mac4_antigo"] = mac_a
                if serial_a:
                    extras["serial_antigo"] = serial_a
                achou_troca_na_linha = True

        if achou_troca_na_linha:
            continue

        # 2) Rótulos com separadores flexíveis (:, ; ou =) via template, regras aprendidas ou fuzzy matching
        if (mc := re.match(r"^\s*([^:;=]{2,40}?)\s*[:;=]\s*(.+)$", l)):
            rotulo_bruto = mc.group(1)
            valor_c = mc.group(2).strip()
            destino, conf_r, corr_r = resolver_rotulo_fuzzy(rotulo_bruto, rotulos_template, learned)
            if destino and valor_c:
                usou = False
                if destino == "observacao":
                    observacoes_partes.append(valor_c)
                    usou = True
                elif destino == "id_cliente_msg":
                    if (m_idc := re.search(r"\b(\d{1,10})\b", valor_c)):
                        extras["id_cliente_msg"] = m_idc.group(1)
                        usou = True
                elif destino == "nome" and not titular:
                    if re.fullmatch(r"#?(\d{2,8})", valor_c):
                        extras.setdefault("id_cliente_msg", valor_c.lstrip("#"))
                    else:
                        titular = valor_c
                    usou = True
                elif destino == "cto" and "cto" not in d and len(valor_c) <= 30:
                    if (mp_in := re.search(r"\bporta\s*[:;=.]?\s*(\d{1,3})\b", valor_c, re.I)):
                        d.setdefault("porta", mp_in.group(1).zfill(2))
                    v_cto = re.split(r"[\s,/;|.\-]+porta\b", valor_c, maxsplit=1, flags=re.I)[0].strip(" ,;/|-")
                    if _valor_cto_valido(v_cto, learned):
                        _registrar_cto(d, extras, v_cto, learned)
                        usou = True
                elif destino == "porta" and "porta" not in d and (mp_c := re.search(r"(\d{1,3})", valor_c)):
                    d["porta"] = mp_c.group(1).zfill(2)
                    usou = True
                elif destino == "mac4" and "mac4" not in d:
                    mac_c, ser_c = _extrair_mac_serial(valor_c)
                    if mac_c:
                        d["mac4"] = mac_c
                        if ser_c:
                            extras.setdefault("serial", ser_c)
                        usou = True
                elif destino == "mac4_antigo" and "mac4_antigo" not in extras:
                    mac_ca, ser_ca = _extrair_mac_serial(valor_c)
                    if mac_ca:
                        extras["mac4_antigo"] = mac_ca
                        if ser_ca:
                            extras["serial_antigo"] = ser_ca
                        usou = True
                elif destino == "taxa":
                    val_tx, corr_tx = normalizar_taxa_aprendida(valor_c, learned)
                    d["taxa"] = val_tx or None
                    if corr_tx:
                        correcoes.append(corr_tx)
                    usou = True
                elif destino in ("patrimonio", "endereco"):
                    extras[destino] = valor_c
                    usou = True
                elif destino.startswith("extras."):
                    extras[destino[7:]] = valor_c
                    usou = True

                if usou:
                    confiancas.append(conf_r)
                    if corr_r:
                        correcoes.append(corr_r)
                    continue

        if (m := re.match(r"(?:nome\s+do\s+titular|titular)\s*[:;=.]?\s*(.+)", l, re.I)):
            titular = m.group(1).strip()
        elif (m := re.match(r"(?:nome(?:\s+do\s+cliente)?|cliente)\s*[:;=.]?\s*(.+)", l, re.I)):
            nome_campo = m.group(1).strip()
        elif (m := re.match(r"(?:porta(?:\s+(?:da\s+)?cto|\s+ftth)?)\s*[:;=.]?\s*(\d{1,3})\b", l, re.I)):
            d.setdefault("porta", m.group(1).zfill(2))
        elif (m := re.match(r"(?:n[úu]mero\s+(?:da\s+)?cto|nova\s+cto|caixa\s+ftth|cto)\s*[:;=.]?\s*(.+)", l, re.I)):
            resto = m.group(1).strip()
            if (mp := re.search(r"\bporta\s*[:;=.]?\s*(\d{1,3})\b", resto, re.I)):
                d.setdefault("porta", mp.group(1).zfill(2))
            v = re.split(r"[\s,/;|.\-]+porta\b", resto, maxsplit=1, flags=re.I)[0].strip(" ,;/|-")
            if "cto" not in d and _valor_cto_valido(v, learned):
                _registrar_cto(d, extras, v, learned)
        elif (m := re.match(r"(?:mac(?:\s+onu)?|gpon|pon(?:\s+equipamento)?|serial|s/?n|onu)\s*[:;=.\s]\s*(.+)", l, re.I)):
            mac, serial = _extrair_mac_serial(m.group(1))
            if mac:
                d.setdefault("mac4", mac)
            if serial:
                extras.setdefault("serial", serial)
        elif (m := re.match(r"(?:taxa|pagamento|forma\s+de\s+pagamento)\s*[:;=.]?\s*(.*)", l, re.I)):
            val_tx, corr_tx = normalizar_taxa_aprendida(m.group(1).strip(), learned)
            d["taxa"] = val_tx or None
            if corr_tx:
                correcoes.append(corr_tx)
        elif (m := re.match(r"patrim[ôo]nio\s*[:;=.]?\s*(.+)", l, re.I)):
            extras["patrimonio"] = m.group(1).strip()
        elif (m := re.match(r"(?:endere[çc]o|end)\s*[:;=.]?\s*(.+)", l, re.I)):
            extras["endereco"] = m.group(1).strip()
        elif (
            bare is None
            and not re.search(r"[:;=]", l)
            and re.fullmatch(r"[A-Za-zÀ-ÿ'´` ]{3,60}", l)
            and 2 <= len(l.split()) <= 8
            and not _NOT_NAME.search(l)
        ):
            bare = l

    if observacoes_partes:
        extras["observacao"] = " | ".join(observacoes_partes)

    # Detecção de Intenção Composta em Observações (ex.: Mudança de endereço + troca de ONT por LOS)
    if extras.get("observacao") and politicas.get("detectar_intencao_composta", True):
        obs_norm = norm_text(extras["observacao"])
        gatilhos_combinados: List[str] = list(
            politicas.get("gatilhos_troca_ont_observacao") or []
        ) + list(learned.get("gatilho_troca_ont") or [])
        for gatilho in gatilhos_combinados:
            g_norm = norm_text(gatilho)
            if g_norm and g_norm in obs_norm:
                extras["troca_ont_solicitada"] = "1"
                extras["motivo_troca_ont"] = gatilho
                break

    d["nome"] = titular or bare or nome_campo
    d["taxa"] = d.get("taxa")

    c = cfg[tipo]
    id_topo_satisfaz_nome = bool(
        extras.get("id_cliente_msg") and politicas.get("usar_id_cliente_topo", True)
    )
    obrigatorios = list(c.get("campos_obrigatorios", []))
    if tipo == "mudanca_endereco" and "mac4" not in obrigatorios:
        obrigatorios.append("mac4")
    faltando: List[str] = []
    for k in obrigatorios:
        if k == "nome" and not d.get("nome") and id_topo_satisfaz_nome:
            continue
        if not d.get(k):
            faltando.append(k)

    # Política declarativa: exigir GPON/MAC antigo diretamente no Telegram quando aplicável
    if (
        politicas.get("onu_antiga_ausente") == "exigir_no_telegram"
        and (tipo == "troca_equipamento" or extras.get("troca_ont_solicitada") == "1")
        and not extras.get("mac4_antigo")
        and "mac4_antigo" not in faltando
    ):
        faltando.append("mac4_antigo")

    # Evita ruído de conversa: sem nenhum dado estruturado operacional não é uma solicitação
    if not any(d.get(k) for k in ("cto", "porta", "mac4")) and not extras.get("mac4_antigo"):
        return None

    conf_final = round(min(confiancas), 2) if confiancas else 1.0
    alertas: List[str] = []
    inconsistente = False

    troca_composta = extras.get("troca_ont_solicitada") == "1"
    if troca_composta:
        motivo_tr = extras.get("motivo_troca_ont") or "troca de equipamento"
        alertas.append(f"Intenção composta detectada na observação ('{motivo_tr}') — requer conferência humana")
        conf_final = min(conf_final, 0.75)

    if (tipo == "troca_equipamento" or troca_composta) and not extras.get("mac4_antigo"):
        alertas.append("ONU/MAC antigo não informado na mensagem — será inferido no IXC e exige confirmação")
        conf_final = min(conf_final, 0.70)

    if extras.get("observacao") and not troca_composta:
        alertas.append("Mensagem contém observação livre do técnico — ler antes de aprovar")
        conf_final = min(conf_final, 0.85)

    if d.get("mac4") and extras.get("mac4_antigo"):
        m_novo = re.sub(r"[^0-9A-Za-z]", "", str(d["mac4"])).upper()
        m_ant = re.sub(r"[^0-9A-Za-z]", "", str(extras["mac4_antigo"])).upper()
        if m_novo and m_novo == m_ant:
            alertas.append("MAC/GPON novo e antigo são idênticos — conferir com o técnico")
            conf_final = min(conf_final, 0.40)
            inconsistente = True

    if d.get("porta") and str(d["porta"]).strip().isdigit():
        p_num = int(str(d["porta"]).strip())
        if p_num < 1 or p_num > 32:
            alertas.append(f"Porta '{p_num}' fora da faixa usual (1–32) — conferir com o técnico")
            conf_final = min(conf_final, 0.60)

    if d.get("cto") and re.fullmatch(r"\d{1,3}", str(d["cto"]).strip()):
        alertas.append(f"CTO '{d['cto']}' informada apenas como número genérico — pode haver ambiguidade no IXC")
        conf_final = min(conf_final, 0.85)

    if faltando:
        conf_final = min(conf_final, 0.50)

    conf_final = round(conf_final, 2)
    if faltando or inconsistente:
        nivel_confianca = "incompleto"
    elif alertas or conf_final < 0.90:
        nivel_confianca = "revisao"
    else:
        nivel_confianca = "confiavel"

    return ServicoData(
        tipo=tipo,
        rotulo=c["rotulo"],
        habilitado=c.get("habilitado", False),
        nome=d.get("nome"),
        cto=d.get("cto"),
        porta=d.get("porta"),
        mac4=d.get("mac4"),
        taxa=d.get("taxa"),
        extras=extras,
        faltando=faltando,
        confianca=conf_final,
        nivel_confianca=nivel_confianca,
        alertas=alertas,
        correcoes=correcoes,
    )
