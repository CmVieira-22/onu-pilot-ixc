"""Sanitizador determinístico de PII (LGPD) para a Base de Conhecimento Isolada.

Remove nomes de clientes, IDs de cadastro no topo, CPFs, telefones, coordenadas GPS,
endereços, seriais GPON e sufixos MAC antes de persistir amostras em `knowledge_base.db`
ou enviar texto para inferência opcional de LLM.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# Termos operacionais que NUNCA devem ser confundidos com nome de pessoa em linha solta
_NOT_CLIENT_NAME = re.compile(
    r"instala|finaliz|troca|servi[cç]o|cto|caixa|porta|mac|gpon|gpom|taxa|pagamento|"
    r"d[eé]bito|cr[eé]dito|cart[aã]o|boleto|sem\s+sinal|reativ|ativa[cç]|ativar|mudan|"
    r"endere[cç]o|retirad|apoio|favor|obrigad|bom\s+dia|boa\s+tarde|boa\s+noite|"
    r"verificar|atualizar|reconfigura|drop|onu|ont|wifi|roteador|fibra|cabo|sinal|"
    r"pot[eê]ncia|splitter|fus[aã]o|ponto|nov[oa]|antig[oa]|subir|liberar|autorizar|"
    r"provisionar|isento|isenta|pix|dinheiro|serial|equipamento|aparelho|piscando|"
    r"queimad|localiza|coord|observa|\bobs\b|\blos\b|\bpon\b|\bolt\b|\bvlan\b|pppoe|ipoe",
    re.I,
)

# URLs de mapas e coordenadas geográficas
_RE_MAPS_URL = re.compile(
    r"https?://(?:www\.)?(?:google\.com(?:\.br)?/maps|maps\.google\.com(?:\.br)?|maps\.app\.goo\.gl|goo\.gl/maps)\S*",
    re.I,
)
_RE_MAPS_3D4D = re.compile(r"!3d[+-]?\d{1,2}\.\d{4,10}!4d[+-]?\d{1,3}\.\d{4,10}")
_RE_COORDS = re.compile(
    r"(?<![0-9A-Za-z.])([+-]?\d{1,2}\.\d{4,10})\s*(?:,|%2[cC]|\s+)\s*([+-]?\d{1,3}\.\d{4,10})(?![0-9A-Za-z.])"
)

# CPF (formatado ou precedido de rótulo CPF) e CNPJ
_RE_CPF_FMT = re.compile(r"\b\d{3}\.\d{3}\.\d{3}\s*-\s*\d{2}\b")
_RE_CNPJ_FMT = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}\s*-\s*\d{2}\b")
_RE_CPF_LABELED = re.compile(
    r"(\b(?:cpf|cnpj|documento|doc)\s*[:;=.\-]?\s*)(\d[\d.\-/ ]{9,18}\d)\b",
    re.I,
)

# Telefones brasileiros (com DDD entre parênteses, +55, hífen de telefone ou rótulo explícito)
_RE_TEL_LABELED = re.compile(
    r"(\b(?:tel(?:efone)?|cel(?:ular)?|fone|whats(?:app)?|contato)\s*[:;=.\-]?\s*)([+\d()\s.\-]{8,22}\d)",
    re.I,
)
_RE_TEL_FMT = re.compile(
    r"(?<!\d)(?:\+55[\s.\-]*)?(?:\([1-9]\d\)[\s.\-]*9?\d{4}[\s.\-]*\d{4}|[1-9]\d[\s.\-]+9\d{4}[\s.\-]+\d{4}|\b9\d{4}-\d{4})\b"
)

# CPF/Celular de 11 dígitos puros remanescentes
_RE_BARE_11_DIGITS = re.compile(r"(?<![0-9A-Za-z])[0-9]{11}(?![0-9A-Za-z])")

# MAC completo separado por : - . (6 octetos) e Seriais GPON/ONU de 12 a 16 chars com dígitos
_RE_FULL_MAC_SEP = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:.\-]){5}[0-9A-Fa-f]{2}\b")
_RE_SERIAL_12_16 = re.compile(
    r"\b(?=[0-9A-Za-z]*\d)(?:[0-9A-Fa-f]{12,16}|[A-Za-z]{4}[0-9A-Fa-f]{8,12})\b"
)

# MAC4 / sufixo após rótulos de equipamento (mac, gpon, instalado, retirado, onu nova/antiga, etc.)
_RE_MAC4_AFTER_LABEL = re.compile(
    r"(\b(?:equipamento\s+(?:instalad[oa]|retirad[oa])|onu\s+(?:nova|antiga|instalada|retirada)|"
    r"(?:mac|gpom|gpon|serial|s/?n|pon|onu)(?:\s+(?:onu|nov[oa]|antig[oa]|instalad[oa]|retirad[oa]))?|"
    r"instalad[oa]|retirad[oa])\s*[:;=.\-\s]\s*)"
    r"([0-9A-Fa-f]{2}[.:\-]?[0-9A-Fa-f]{2})\b",
    re.I,
)

# Rótulos explícitos de ID de cliente, Nome de cliente e Endereço
_RE_ID_CLIENTE_LABEL = re.compile(
    r"^(\s*(?:id(?:\s+do)?\s+cliente|cadastro|c[oó]d(?:igo)?(?:\s+do)?\s+cliente)\s*[:;=.\-]\s*)#?\d{1,10}\s*$",
    re.I,
)
_RE_NOME_LABEL = re.compile(
    r"^(\s*(?:nome(?:\s+do\s+(?:cliente|titular))?|titular|cliente|raz[aã]o\s+social)\s*[:;=.\-]\s*)(.+)$",
    re.I,
)
_RE_ENDERECO_LABEL = re.compile(
    r"^(\s*(?:endere[cç]o(?:\s+novo|\s+atual)?|end)\s*[:;=]\s*)(.+)$",
    re.I,
)
_RE_PLACEHOLDER_CLIENTE = re.compile(r"^\s*\[\s*cliente\s*\]\s*$", re.I)


def _extrair_nome_explicito(
    nome_cliente: Optional[Any], dados_parciais: Optional[Any]
) -> Optional[str]:
    if isinstance(nome_cliente, str) and nome_cliente.strip():
        return nome_cliente.strip()
    for obj in (nome_cliente, dados_parciais):
        if obj is None or isinstance(obj, str):
            continue
        if isinstance(obj, dict):
            cand = obj.get("nome") or obj.get("nome_cliente")
            if isinstance(cand, str) and cand.strip():
                return cand.strip()
        else:
            cand = getattr(obj, "nome", None) or getattr(obj, "nome_cliente", None)
            if isinstance(cand, str) and cand.strip():
                return cand.strip()
    return None


def sanitizar_mensagem_para_kb(
    texto: str,
    nome_cliente: Optional[Any] = None,
    dados_parciais: Optional[Any] = None,
) -> Dict[str, Any]:
    """Anonimiza PII de uma mensagem operacional mantendo intacta sua estrutura gramatical e rótulos."""
    if not texto:
        return {"texto_sanitizado": "", "substituicoes": []}

    substituicoes: List[str] = []

    def _add_sub(tag: str) -> None:
        if tag not in substituicoes:
            substituicoes.append(tag)

    nome_alvo = _extrair_nome_explicito(nome_cliente, dados_parciais)
    s = texto.replace("\xa0", " ")

    # 1. Coordenadas GPS e links de mapa
    if _RE_MAPS_URL.search(s):
        s = _RE_MAPS_URL.sub("[GPS]", s)
        _add_sub("gps")
    if _RE_MAPS_3D4D.search(s):
        s = _RE_MAPS_3D4D.sub("[GPS]", s)
        _add_sub("gps")

    def _sub_coords(m: re.Match) -> str:
        try:
            lat_f, lng_f = float(m.group(1)), float(m.group(2))
            if -90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0:
                _add_sub("gps")
                return "[GPS]"
        except ValueError:
            pass
        return m.group(0)

    s = _RE_COORDS.sub(_sub_coords, s)

    # 2. CPF / CNPJ (formatados ou rotulados)
    if _RE_CPF_LABELED.search(s):
        s = _RE_CPF_LABELED.sub(r"\1[CPF]", s)
        _add_sub("cpf")
    if _RE_CPF_FMT.search(s):
        s = _RE_CPF_FMT.sub("[CPF]", s)
        _add_sub("cpf")
    if _RE_CNPJ_FMT.search(s):
        s = _RE_CNPJ_FMT.sub("[CPF]", s)
        _add_sub("cpf")

    # 3. Telefones (rotulados ou formatados)
    if _RE_TEL_LABELED.search(s):
        s = _RE_TEL_LABELED.sub(r"\1[TEL]", s)
        _add_sub("tel")
    if _RE_TEL_FMT.search(s):
        s = _RE_TEL_FMT.sub("[TEL]", s)
        _add_sub("tel")

    # 11 dígitos contínuos restantes (CPF sem pontuação ou celular sem espaço)
    if _RE_BARE_11_DIGITS.search(s):
        s = _RE_BARE_11_DIGITS.sub("[CPF]", s)
        _add_sub("cpf")

    # 4. Seriais 12-16 caracteres e MACs de 6 octetos
    if _RE_FULL_MAC_SEP.search(s):
        s = _RE_FULL_MAC_SEP.sub("[SERIAL]", s)
        _add_sub("serial")
    if _RE_SERIAL_12_16.search(s):
        s = _RE_SERIAL_12_16.sub("[SERIAL]", s)
        _add_sub("serial")

    # 5. MAC4 após rótulos (ex.: "Mac: D9.08" -> "Mac: [MAC4]")
    if _RE_MAC4_AFTER_LABEL.search(s):
        s = _RE_MAC4_AFTER_LABEL.sub(r"\1[MAC4]", s)
        _add_sub("mac4")

    # 6. Nome explícito fornecido pelo chamador (quando conhecido)
    if nome_alvo and len(nome_alvo) >= 3 and not _RE_PLACEHOLDER_CLIENTE.match(nome_alvo):
        padrao_nome = re.compile(re.escape(nome_alvo), re.I)
        if padrao_nome.search(s):
            s = padrao_nome.sub("[CLIENTE]", s)
            _add_sub("cliente")

    # 7. Processamento linha a linha: ID no topo (primeiras 3 linhas não vazias), rótulos de nome/endereço e linha bare de nome
    linhas_orig = s.splitlines()
    linhas_out: List[str] = []
    idx_nao_vazia = 0
    bare_cliente_mascarado = "[CLIENTE]" in s

    for linha in linhas_orig:
        strip_l = linha.strip()
        if not strip_l:
            linhas_out.append(linha)
            continue

        idx_nao_vazia += 1

        # Placeholder já existente como "[cliente]" -> normaliza para "[CLIENTE]"
        if _RE_PLACEHOLDER_CLIENTE.match(strip_l):
            linhas_out.append("[CLIENTE]")
            bare_cliente_mascarado = True
            _add_sub("cliente")
            continue

        # Número isolado (2..8 dígitos) nas 3 primeiras linhas não-vazias -> [ID_CLIENTE]
        if idx_nao_vazia <= 3 and re.fullmatch(r"#?\d{2,8}", strip_l):
            linhas_out.append("[ID_CLIENTE]")
            _add_sub("id_cliente")
            continue

        # Rótulo explícito de ID/Cadastro do cliente
        m_id_lbl = _RE_ID_CLIENTE_LABEL.match(linha)
        if m_id_lbl:
            linhas_out.append(f"{m_id_lbl.group(1)}[ID_CLIENTE]")
            _add_sub("id_cliente")
            continue

        # Rótulo explícito de Nome/Titular/Cliente
        m_nome = _RE_NOME_LABEL.match(linha)
        if m_nome:
            val_n = m_nome.group(2).strip()
            if val_n and val_n not in ("[CLIENTE]", "[ID_CLIENTE]"):
                if re.fullmatch(r"#?\d{2,8}", val_n):
                    linhas_out.append(f"{m_nome.group(1)}[ID_CLIENTE]")
                    _add_sub("id_cliente")
                else:
                    linhas_out.append(f"{m_nome.group(1)}[CLIENTE]")
                    bare_cliente_mascarado = True
                    _add_sub("cliente")
                continue

        # Rótulo explícito de Endereço
        m_end = _RE_ENDERECO_LABEL.match(linha)
        if m_end:
            val_e = m_end.group(2).strip()
            if val_e and val_e != "[ENDERECO]" and not val_e.startswith("{"):
                linhas_out.append(f"{m_end.group(1)}[ENDERECO]")
                _add_sub("endereco")
                continue

        # Linha bare de nome do cliente (sem separadores de rótulo e sem palavras operacionais)
        if (
            not bare_cliente_mascarado
            and not re.search(r"[:;=\[\]]", strip_l)
            and re.fullmatch(r"[A-Za-zÀ-ÿ'´`. ]{3,60}", strip_l)
            and 2 <= len(strip_l.split()) <= 8
            and not _NOT_CLIENT_NAME.search(strip_l)
        ):
            linhas_out.append("[CLIENTE]")
            bare_cliente_mascarado = True
            _add_sub("cliente")
            continue

        linhas_out.append(linha)

    return {
        "texto_sanitizado": "\n".join(linhas_out),
        "substituicoes": substituicoes,
    }


def sanitizar_texto_kb(texto: str, nome_cliente: Optional[str] = None) -> str:
    """Atalho que retorna diretamente a string anonimizada para persistência em kb_amostras."""
    return sanitizar_mensagem_para_kb(texto, nome_cliente=nome_cliente)["texto_sanitizado"]
