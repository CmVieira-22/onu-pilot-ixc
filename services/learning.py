"""Motor de aprendizado inteligente, Shadow Replay e inferência passiva por correção do operador."""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

LEARNED_RULES_PATH = Path(__file__).resolve().parent.parent / "learned_rules.json"

TIPOS_REGRA_VALIDOS = {
    "sinonimo_servico",
    "sinonimo_rotulo",
    "alias_taxa",
    "gatilho_troca_ont",
    "alias_caixa_ftth",
    "ignorar_ruido",
}

DEFAULT_LEARNED_RULES: Dict[str, Any] = {
    "sinonimo_servico": {},
    "sinonimo_rotulo": {},
    "alias_taxa": {},
    "ignorar_ruido": [],
    "gatilho_troca_ont": [],
    "alias_caixa_ftth": {},
}

_learned_cache: Dict[str, Any] = {"mtime": None, "data": None}

# Rótulos canônicos usados pelo fuzzy matcher (sempre seguros, apenas nomes de campos)
CANONICAL_LABELS: Dict[str, str] = {
    "cto": "cto",
    "caixa": "cto",
    "caixa ftth": "cto",
    "caixa de atendimento": "cto",
    "numero cto": "cto",
    "porta": "porta",
    "porta ftth": "porta",
    "porta cto": "porta",
    "mac": "mac4",
    "gpon": "mac4",
    "gpon novo": "mac4",
    "mac novo": "mac4",
    "onu nova": "mac4",
    "serial": "mac4",
    "onu": "mac4",
    "instalado": "mac4",
    "instalada": "mac4",
    "retirado": "mac4_antigo",
    "retirada": "mac4_antigo",
    "gpon antigo": "mac4_antigo",
    "mac antigo": "mac4_antigo",
    "onu antiga": "mac4_antigo",
    "taxa": "taxa",
    "pagamento": "taxa",
    "forma de pagamento": "taxa",
    "titular": "nome",
    "cliente": "nome",
    "nome": "nome",
    "nome do cliente": "nome",
    "razao social": "nome",
    "id cliente": "id_cliente_msg",
    "id do cliente": "id_cliente_msg",
    "cadastro": "id_cliente_msg",
    "codigo cliente": "id_cliente_msg",
    "observacao": "observacao",
    "observacoes": "observacao",
    "obs": "observacao",
    "patrimonio": "patrimonio",
    "endereco": "endereco",
}

# Correções ortográficas seguras para valores comuns de taxa / pagamento
CANONICAL_TAXA_VALUES: Dict[str, str] = {
    "isento": "isento",
    "isenta": "isento",
    "pix": "pix",
    "dinheiro": "dinheiro",
    "cartao": "cartao",
    "boleto": "boleto",
    "debito": "debito",
    "credito": "credito",
}

# Corpus de ouro para teste de regressão automático antes de ativar qualquer regra aprendida
GOLDEN_CORPUS: List[Dict[str, Any]] = [
    {
        "texto": "Instalação\n\nJoão Pedro Ferreira\n\nCTO: 54\nPorta: 14\nMac: E6C0\nTaxa: isento",
        "esperado": {"tipo": "instalacao", "cto": "54", "porta": "14", "mac4": "E6C0", "taxa": "isento"},
    },
    {
        "texto": "Troca de equipamento\n\nMaria Silva\n\nInstalado: 485754430000ACE0\nRetirado: 4857544311223344",
        "esperado": {"tipo": "troca_equipamento", "mac4": "ACE0"},
    },
    {
        "texto": "Mudança de endereço\n\nJoão Pereira\nCTO: 12\nPorta: 05\nMac: 9A1B",
        "esperado": {"tipo": "mudanca_endereco", "cto": "12", "porta": "05", "mac4": "9A1B"},
    },
    {
        "texto": (
            "1001\n"
            "[cliente]\n\n"
            "Mudança de endereço \n\n"
            "Observação; será necessário trocar o equipamento devido o antigo aparelho está piscando Los \n\n"
            "CTO: 7\n"
            "PORTA: 14\n"
            "Mac: D9.08\n"
            "Forma de pagamento: Débito"
        ),
        "esperado": {
            "tipo": "mudanca_endereco",
            "cto": "7",
            "porta": "14",
            "mac4": "D908",
            "taxa": "Débito",
            "extras": {
                "id_cliente_msg": "1001",
                "troca_ont_solicitada": "1",
            },
        },
    },
    {
        "texto": "Bom dia pessoal, tudo bem? Alguém sabe se a OLT 01 voltou?",
        "esperado": None,
    },
]


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[*_`.\-:;=]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def collapse_repeats(s: str) -> str:
    """Reduz letras repetidas exageradas (ex.: 'ctooo' -> 'cto', 'portaaa' -> 'porta')."""
    return re.sub(r"([a-z])\1{2,}", r"\1", s)


def damerau_levenshtein(a: str, b: str) -> int:
    """Distância de Damerau-Levenshtein (inserção, remoção, substituição e transposição adjacente)."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    d = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        d[i][0] = i
    for j in range(lb + 1):
        d[0][j] = j
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(
                d[i - 1][j] + 1,          # deleção
                d[i][j - 1] + 1,          # inserção
                d[i - 1][j - 1] + cost,   # substituição
            )
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + cost)  # transposição
    return d[la][lb]


def _normalizar_estrutura_regras(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    src = raw or {}
    return {
        "sinonimo_servico": dict(src.get("sinonimo_servico") or {}),
        "sinonimo_rotulo": dict(src.get("sinonimo_rotulo") or {}),
        "alias_taxa": dict(src.get("alias_taxa") or {}),
        "ignorar_ruido": list(src.get("ignorar_ruido") or []),
        "gatilho_troca_ont": list(src.get("gatilho_troca_ont") or []),
        "alias_caixa_ftth": dict(src.get("alias_caixa_ftth") or {}),
    }


def load_learned_rules(override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if override is not None:
        return _normalizar_estrutura_regras(override)
    if not LEARNED_RULES_PATH.exists():
        return _normalizar_estrutura_regras(DEFAULT_LEARNED_RULES)
    mtime = LEARNED_RULES_PATH.stat().st_mtime
    if _learned_cache["mtime"] != mtime or _learned_cache["data"] is None:
        try:
            raw = json.loads(LEARNED_RULES_PATH.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        _learned_cache["data"] = _normalizar_estrutura_regras(raw)
        _learned_cache["mtime"] = mtime
    return _learned_cache["data"]


def save_learned_rules(data: Dict[str, Any]) -> Dict[str, Any]:
    clean = {
        "sinonimo_servico": {
            norm_text(k): str(v).strip()
            for k, v in (data.get("sinonimo_servico") or {}).items()
            if norm_text(k) and str(v).strip()
        },
        "sinonimo_rotulo": {
            norm_text(k): str(v).strip()
            for k, v in (data.get("sinonimo_rotulo") or {}).items()
            if norm_text(k) and str(v).strip()
        },
        "alias_taxa": {
            norm_text(k): str(v).strip()
            for k, v in (data.get("alias_taxa") or {}).items()
            if norm_text(k) and str(v).strip()
        },
        "ignorar_ruido": sorted(
            {norm_text(x) for x in (data.get("ignorar_ruido") or []) if norm_text(x)}
        ),
        "gatilho_troca_ont": sorted(
            {norm_text(x) for x in (data.get("gatilho_troca_ont") or []) if norm_text(x)}
        ),
        "alias_caixa_ftth": {
            norm_text(k): str(v).strip()
            for k, v in (data.get("alias_caixa_ftth") or {}).items()
            if norm_text(k) and str(v).strip()
        },
    }
    LEARNED_RULES_PATH.write_text(
        json.dumps(clean, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    _learned_cache["mtime"] = None
    return load_learned_rules()


def is_ruido_ignorado(texto: str, learned: Dict[str, Any]) -> bool:
    t_norm = norm_text(texto)
    if not t_norm:
        return True
    for padrao in learned.get("ignorar_ruido") or []:
        p = norm_text(padrao)
        if p and (t_norm == p or (len(p) >= 8 and p in t_norm)):
            return True
    return False


def resolver_servico_fuzzy(
    candidatos: List[str],
    cfg: Dict[str, Any],
    learned: Dict[str, Any],
) -> Tuple[Optional[str], float, Optional[str]]:
    """Tenta resolver serviço via sinônimos aprendidos e depois Damerau-Levenshtein."""
    sinonimos = learned.get("sinonimo_servico") or {}
    for cand in candidatos:
        c = collapse_repeats(cand)
        if c in sinonimos and sinonimos[c] in cfg:
            return sinonimos[c], 0.97, f"serviço aprendido: '{cand}' → '{sinonimos[c]}'"
        for sin_k, tipo_dest in sinonimos.items():
            if sin_k and tipo_dest in cfg and (c == sin_k or c.startswith(sin_k + " ")):
                return tipo_dest, 0.97, f"serviço aprendido: '{cand}' → '{tipo_dest}'"

    # Fuzzy Damerau-Levenshtein apenas em palavras-chave com >= 5 caracteres
    melhor: Tuple[Optional[str], float, Optional[str]] = (None, 0.0, None)
    for cand in candidatos:
        c = collapse_repeats(cand)
        if len(c) < 5 or len(c) > 35:
            continue
        for tipo, info in cfg.items():
            for kw in info.get("palavras_chave") or []:
                kw_n = norm_text(kw)
                if len(kw_n) < 5:
                    continue
                kw_words = kw_n.split()
                c_words = c.split()
                alvo_c = " ".join(c_words[: len(kw_words)]) if len(c_words) >= len(kw_words) else c
                dist = damerau_levenshtein(alvo_c, kw_n)
                max_dist = 2 if len(kw_n) >= 7 else 1
                if dist <= max_dist:
                    score = max(0.0, 1.0 - (dist / max(len(alvo_c), len(kw_n))))
                    if score >= 0.78 and score > melhor[1]:
                        melhor = (tipo, round(score, 2), f"typo serviço: '{alvo_c}' → '{kw_n}'")
    return melhor


def resolver_rotulo_fuzzy(
    rotulo_raw: str,
    rotulos_template: Dict[str, str],
    learned: Dict[str, Any],
) -> Tuple[Optional[str], float, Optional[str]]:
    """Resolve um rótulo de campo ('Potra', 'Cxa', 'Gpom') via template, regras aprendidas ou fuzzy."""
    r = collapse_repeats(norm_text(rotulo_raw))
    if not r:
        return None, 0.0, None

    # 1. Exato no template editável
    if r in rotulos_template:
        return rotulos_template[r], 1.0, None

    # 2. Exato nas regras aprendidas pelo operador
    sin_rot = learned.get("sinonimo_rotulo") or {}
    if r in sin_rot:
        return sin_rot[r], 0.97, f"rótulo aprendido: '{rotulo_raw.strip()}' → '{sin_rot[r]}'"

    # 3. Exato nos rótulos canônicos
    if r in CANONICAL_LABELS:
        return CANONICAL_LABELS[r], 1.0, None

    # 4. Fuzzy Damerau-Levenshtein
    if len(r) < 3 or len(r) > 28:
        return None, 0.0, None

    alvos = dict(CANONICAL_LABELS)
    alvos.update(rotulos_template)

    melhor: Tuple[Optional[str], float, Optional[str]] = (None, 0.0, None)
    for chave, destino in alvos.items():
        if len(chave) < 3:
            continue
        dist = damerau_levenshtein(r, chave)
        max_dist = 2 if len(chave) >= 7 else 1
        if dist <= max_dist:
            score = max(0.0, 1.0 - (dist / max(len(r), len(chave))))
            min_score = 0.66 if len(chave) == 3 else 0.75
            if score >= min_score and score > melhor[1]:
                melhor = (destino, round(score, 2), f"typo rótulo: '{rotulo_raw.strip()}' → '{chave}'")
    return melhor


def normalizar_taxa_aprendida(valor: str, learned: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """Normaliza variações de escrita no campo taxa (ex.: 'isemto' -> 'isento')."""
    v_strip = (valor or "").strip()
    if not v_strip:
        return v_strip, None
    v_norm = collapse_repeats(norm_text(v_strip))
    aliases = learned.get("alias_taxa") or {}
    if v_norm in aliases:
        return aliases[v_norm], f"taxa aprendida: '{v_strip}' → '{aliases[v_norm]}'"
    if v_norm in CANONICAL_TAXA_VALUES:
        return v_strip, None
    if 4 <= len(v_norm) <= 12:
        for chave, canon in CANONICAL_TAXA_VALUES.items():
            if damerau_levenshtein(v_norm, chave) <= 1:
                return canon, f"typo taxa: '{v_strip}' → '{canon}'"
    return v_strip, None


def detectar_sugestao_aprendizado(
    texto: str,
    dados_parciais: Optional[Any],
    cfg: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Analisa uma mensagem não reconhecida ou incompleta e sugere regra para aprovação em 1 clique."""
    if not texto or len(texto.strip()) < 6:
        return None
    learned = load_learned_rules()
    if is_ruido_ignorado(texto, learned):
        return None

    lines = [l.strip() for l in texto.replace("\xa0", " ").splitlines() if l.strip()]
    if not lines:
        return None

    tem_rotulos = sum(1 for l in lines if re.match(r"^\s*[^:;=]{2,30}\s*[:;=]\s*\S+", l))
    tem_hex4 = bool(re.search(r"\b[0-9A-Fa-f]{2}[.:\-]?[0-9A-Fa-f]{2}\b", texto) and re.search(r"\d", texto))
    tem_numero = bool(re.search(r"\b\d{1,4}\b", texto))

    if dados_parciais is None:
        if tem_rotulos < 2 and not (tem_rotulos >= 1 and tem_hex4):
            return None
        motivo = "servico_nao_reconhecido"
        # Escolhe a primeira linha que não seja apenas número isolado de ID de cliente
        linha_cand = next(
            (l for l in lines[:4] if not re.fullmatch(r"#?\d{2,8}", l) and not re.match(r"^\s*\[cliente\]\s*$", l, re.I)),
            lines[0],
        )
        primeira = norm_text(linha_cand)
        sugestao = {
            "tipo_regra": "sinonimo_servico",
            "origem": primeira[:40],
            "destino": "instalacao",
            "descricao": f"Reconhecer '{linha_cand[:40]}' como serviço Instalação",
        }
        return {
            "motivo": motivo,
            "trecho": linha_cand[:60],
            "sugestao": sugestao,
        }

    faltando = list(getattr(dados_parciais, "faltando", []) or [])
    if not faltando:
        return None

    rotulos_conhecidos = set(CANONICAL_LABELS.keys()) | set((learned.get("sinonimo_rotulo") or {}).keys())
    trecho_desc = None
    rotulo_desconhecido = None
    for l in lines:
        m = re.match(r"^\s*([^:;=]{2,30}?)\s*[:;=]\s*(.+)$", l)
        if not m:
            continue
        r_norm = norm_text(m.group(1))
        if r_norm and r_norm not in rotulos_conhecidos and r_norm != "servico":
            rotulo_desconhecido = m.group(1).strip()
            trecho_desc = l[:80]
            break

    campo_alvo = faltando[0]
    if rotulo_desconhecido:
        sugestao = {
            "tipo_regra": "sinonimo_rotulo",
            "origem": norm_text(rotulo_desconhecido),
            "destino": campo_alvo,
            "descricao": f"Mapear rótulo '{rotulo_desconhecido}' → campo '{campo_alvo}'",
        }
        return {
            "motivo": "rotulo_desconhecido",
            "trecho": trecho_desc,
            "sugestao": sugestao,
        }

    if tem_numero:
        return {
            "motivo": "campo_faltando",
            "trecho": f"Faltando: {', '.join(faltando)}",
            "sugestao": {
                "tipo_regra": "sinonimo_rotulo",
                "origem": "",
                "destino": campo_alvo,
                "descricao": f"Faltou extrair '{campo_alvo}'",
            },
        }
    return None


def _construir_regras_simuladas(
    atual: Dict[str, Any],
    tipo_regra: str,
    origem: str,
    destino: str,
) -> Dict[str, Any]:
    simulado = _normalizar_estrutura_regras(atual)
    orig_n = norm_text(origem)
    dest_s = (destino or "").strip()
    if not orig_n:
        return simulado

    if tipo_regra == "ignorar_ruido":
        if orig_n not in simulado["ignorar_ruido"]:
            simulado["ignorar_ruido"].append(orig_n)
    elif tipo_regra == "gatilho_troca_ont":
        if orig_n not in simulado["gatilho_troca_ont"]:
            simulado["gatilho_troca_ont"].append(orig_n)
    elif tipo_regra == "alias_caixa_ftth" and dest_s:
        simulado["alias_caixa_ftth"][orig_n] = dest_s
    elif tipo_regra in ("sinonimo_servico", "sinonimo_rotulo", "alias_taxa") and dest_s:
        simulado[tipo_regra][orig_n] = dest_s
    return simulado


def executar_teste_regressao(
    tipo_regra: str,
    origem: str,
    destino: str,
    amostras_extras: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Simula a nova regra contra o Golden Corpus antes de ativá-la, garantindo zero regressões."""
    from services.templates import parse_servico

    atual = load_learned_rules()
    simulado = _construir_regras_simuladas(atual, tipo_regra, origem, destino)

    corpus = list(GOLDEN_CORPUS) + list(amostras_extras or [])
    falhas = []
    for idx, caso in enumerate(corpus, 1):
        res = parse_servico(caso["texto"], learned_override=simulado)
        esp = caso.get("esperado")
        if esp is None:
            if res is not None:
                falhas.append(f"Caso #{idx}: ruído virou '{res.tipo}' indevidamente.")
            continue
        if res is None:
            falhas.append(f"Caso #{idx}: deixou de ser reconhecido (esperado '{esp.get('tipo')}').")
            continue
        for campo, val_esp in esp.items():
            if campo == "extras" and isinstance(val_esp, dict):
                for ek, ev in val_esp.items():
                    obt_e = res.extras.get(ek)
                    if str(obt_e or "").lower() != str(ev).lower():
                        falhas.append(
                            f"Caso #{idx}: extras['{ek}'] mudou de '{ev}' para '{obt_e}'."
                        )
            else:
                val_obt = getattr(res, campo, None)
                if str(val_obt or "").lower() != str(val_esp).lower():
                    falhas.append(
                        f"Caso #{idx}: campo '{campo}' mudou de '{val_esp}' para '{val_obt}'."
                    )

    return {
        "aprovado": len(falhas) == 0,
        "total_casos": len(corpus),
        "falhas": falhas,
    }


def executar_shadow_replay(
    tipo_regra: str,
    origem: str,
    destino: str,
    historico_textos: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    """Executa Shadow Replay contra o Golden Corpus + até 100 mensagens reais do histórico."""
    from services.kb_sanitizer import sanitizar_texto_kb
    from services.templates import parse_servico

    reg = executar_teste_regressao(tipo_regra, origem, destino)
    atual = load_learned_rules()
    simulado = _construir_regras_simuladas(atual, tipo_regra, origem, destino)

    textos_limpos: List[str] = []
    for item in (historico_textos or [])[:100]:
        if isinstance(item, dict):
            t = str(item.get("texto") or "").strip()
        else:
            t = str(item or "").strip()
        if t:
            textos_limpos.append(t)

    recuperadas = 0
    exemplos_recuperados: List[str] = []
    regressoes_hist: List[str] = []
    orig_n = norm_text(origem)

    for idx, txt in enumerate(textos_limpos, 1):
        antes = parse_servico(txt, learned_override=atual)
        depois = parse_servico(txt, learned_override=simulado)

        melhorou = False
        if antes is None and depois is not None:
            melhorou = True
        elif antes is not None and depois is not None:
            if len(depois.faltando) < len(antes.faltando):
                melhorou = True
            elif (
                tipo_regra == "gatilho_troca_ont"
                and antes.extras.get("troca_ont_solicitada") != "1"
                and depois.extras.get("troca_ont_solicitada") == "1"
            ):
                melhorou = True
            elif (
                tipo_regra == "alias_caixa_ftth"
                and not antes.extras.get("id_caixa_ftth_aprendido")
                and bool(depois.extras.get("id_caixa_ftth_aprendido"))
            ):
                melhorou = True
            elif (
                tipo_regra == "alias_taxa"
                and (antes.taxa or "") != (depois.taxa or "")
                and (depois.taxa or "").lower() == (destino or "").strip().lower()
            ):
                melhorou = True
            elif (
                tipo_regra == "sinonimo_rotulo"
                and destino == "mac4_antigo"
                and not antes.extras.get("mac4_antigo")
                and bool(depois.extras.get("mac4_antigo"))
            ):
                melhorou = True

        if melhorou:
            recuperadas += 1
            if len(exemplos_recuperados) < 5:
                exemplos_recuperados.append(sanitizar_texto_kb(txt)[:140])

        # Verifica regressão nas mensagens válidas do histórico (exceto quando a regra é ignorar_ruido intencional)
        if tipo_regra != "ignorar_ruido" and antes is not None:
            if depois is None:
                regressoes_hist.append(
                    f"Histórico #{idx}: mensagem antes reconhecida ({antes.tipo}) deixou de ser reconhecida."
                )
            elif len(depois.faltando) > len(antes.faltando) and orig_n:
                regressoes_hist.append(
                    f"Histórico #{idx}: passou a faltar {depois.faltando} (antes: {antes.faltando})."
                )

    todas_falhas = list(reg["falhas"]) + regressoes_hist
    return {
        "aprovado": len(todas_falhas) == 0,
        "tipo_regra": tipo_regra,
        "origem": orig_n,
        "destino": (destino or "").strip(),
        "total_casos": reg["total_casos"] + len(textos_limpos),
        "total_golden": reg["total_casos"],
        "total_historico": len(textos_limpos),
        "recuperadas_do_historico": recuperadas,
        "regressoes": len(todas_falhas),
        "falhas": todas_falhas,
        "detalhes_regressoes": todas_falhas,
        "exemplos_recuperados": exemplos_recuperados,
    }


def _dict_de_estado_solicitacao(obj: Optional[Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if obj is None:
        return {}, {}
    if hasattr(obj, "model_dump"):
        base = obj.model_dump()
    elif isinstance(obj, dict):
        base = dict(obj)
    else:
        base = {}

    raw_ext = base.get("extras")
    if isinstance(raw_ext, str):
        try:
            extras = json.loads(raw_ext) if raw_ext.strip() else {}
        except Exception:
            extras = {}
    elif isinstance(raw_ext, dict):
        extras = dict(raw_ext)
    else:
        extras = {}
    return base, extras


def _extrair_gatilho_curto_observacao(obs_texto: str) -> str:
    """Extrai trecho curto e expressivo (2..6 palavras) de uma observação indicando troca/defeito."""
    obs_n = norm_text(obs_texto)
    if not obs_n:
        return ""
    # Procura janela ao redor de termos de equipamento/defeito se existirem
    palavras = obs_n.split()
    ancoras = {"trocar", "troca", "substituir", "piscando", "queimado", "queimada", "defeito", "travando", "inoperante", "los", "verm"}
    for idx, w in enumerate(palavras):
        if w in ancoras:
            ini = max(0, idx - 1)
            fim = min(len(palavras), ini + 4)
            trecho = " ".join(palavras[ini:fim]).strip()
            if len(trecho) >= 4:
                return trecho[:60]
    return " ".join(palavras[:5])[:60]


def inferir_propostas_de_correcao(
    texto_original: str,
    antes: Optional[Any],
    corrigido: Optional[Any],
) -> List[Dict[str, Any]]:
    """Compara passivamente o que o operador corrigiu no card contra o texto bruto da mensagem.

    Nunca bloqueia a operação: retorna apenas propostas seguras já aprovadas no teste de regressão.
    """
    from services.rules import get_politicas_operacionais
    from services.templates import _mac4, load_config

    d_antes, ext_antes = _dict_de_estado_solicitacao(antes)
    d_corr, ext_corr = _dict_de_estado_solicitacao(corrigido)
    learned = load_learned_rules()
    cfg = load_config()
    politicas = get_politicas_operacionais()

    texto_limpo = (texto_original or "").replace("\xa0", " ").strip()
    lines = [l.strip() for l in texto_limpo.splitlines() if l.strip()]

    candidatas: List[Dict[str, Any]] = []
    chaves_vistas: set[Tuple[str, str]] = set()

    def _propor(tipo_regra: str, origem_raw: str, destino_raw: str, descricao: str, motivo: str) -> None:
        orig_n = norm_text(origem_raw)
        dest_s = (destino_raw or "").strip()
        if not orig_n or len(orig_n) < 2:
            return
        if (tipo_regra, orig_n) in chaves_vistas:
            return
        reg = executar_teste_regressao(tipo_regra, orig_n, dest_s)
        if not reg["aprovado"]:
            return
        chaves_vistas.add((tipo_regra, orig_n))
        candidatas.append(
            {
                "tipo_regra": tipo_regra,
                "origem": orig_n,
                "destino": dest_s,
                "descricao": descricao,
                "motivo": motivo,
                "trecho": origem_raw.strip()[:80],
                "impacto": reg,
            }
        )

    # 1. Correção de Serviço (ex.: frase no cabeçalho não reconhecida antes)
    tipo_antes = str(d_antes.get("tipo") or "").strip()
    tipo_corr = str(d_corr.get("tipo") or "").strip()
    if tipo_corr in cfg and tipo_corr != tipo_antes and lines:
        kws_existentes = {norm_text(k) for info in cfg.values() for k in (info.get("palavras_chave") or [])}
        kws_existentes |= set((learned.get("sinonimo_servico") or {}).keys())
        for l in lines[:4]:
            if re.fullmatch(r"#?\d{2,8}", l) or re.search(r"[:;=]", l):
                continue
            cand_s = norm_text(l)
            if 4 <= len(cand_s) <= 40 and cand_s not in kws_existentes:
                # Evita propor nome do cliente como sinônimo de serviço
                nome_c = norm_text(str(d_corr.get("nome_cliente") or d_corr.get("nome") or d_antes.get("nome_cliente") or ""))
                if nome_c and cand_s == nome_c:
                    continue
                _propor(
                    "sinonimo_servico",
                    l,
                    tipo_corr,
                    f"Reconhecer '{l.strip()}' como serviço '{cfg[tipo_corr].get('rotulo', tipo_corr)}'",
                    "correcao_servico",
                )
                break

    # 2. Correção de Rótulo desconhecido (valor corrigido aparece em uma linha 'Rótulo: valor' do texto)
    rotulos_conhecidos = set(CANONICAL_LABELS.keys()) | set((learned.get("sinonimo_rotulo") or {}).keys())
    pares_campos = [
        ("cto", d_antes.get("cto"), d_corr.get("cto")),
        ("porta", d_antes.get("porta"), d_corr.get("porta")),
        ("mac4", d_antes.get("mac4"), d_corr.get("mac4")),
        ("mac4_antigo", ext_antes.get("mac4_antigo"), ext_corr.get("mac4_antigo") or d_corr.get("mac4_antigo")),
        ("taxa", d_antes.get("taxa"), d_corr.get("taxa")),
        ("id_cliente_msg", ext_antes.get("id_cliente_msg"), ext_corr.get("id_cliente_msg") or d_corr.get("id_cliente_msg")),
    ]
    for campo, val_a, val_c in pares_campos:
        s_a = str(val_a or "").strip()
        s_c = str(val_c or "").strip()
        if not s_c or s_c.upper() == s_a.upper():
            continue
        for l in lines:
            m = re.match(r"^\s*([^:;=]{2,35}?)\s*[:;=]\s*(.+)$", l)
            if not m:
                continue
            rot_raw, val_linha = m.group(1).strip(), m.group(2).strip()
            rot_n = norm_text(rot_raw)
            if not rot_n or rot_n in rotulos_conhecidos or rot_n == "servico":
                continue

            bateu = False
            if campo in ("mac4", "mac4_antigo"):
                m_lin = _mac4(val_linha)
                m_cor = _mac4(s_c)
                bateu = bool(m_lin and m_cor and m_lin == m_cor)
            elif campo == "porta":
                mp_l = re.search(r"\b(\d{1,3})\b", val_linha)
                mp_c = re.search(r"\b(\d{1,3})\b", s_c)
                bateu = bool(mp_l and mp_c and int(mp_l.group(1)) == int(mp_c.group(1)))
            else:
                bateu = norm_text(val_linha) == norm_text(s_c)

            if bateu:
                _propor(
                    "sinonimo_rotulo",
                    rot_raw,
                    campo,
                    f"Mapear rótulo '{rot_raw}' → campo '{campo}'",
                    "correcao_rotulo",
                )
                break

    # 3. Gatilho de Troca de ONT em Observação (operador indicou troca ou ONU antiga e havia observação não coberta)
    obs_texto = str(
        ext_corr.get("observacao")
        or d_corr.get("observacao")
        or ext_antes.get("observacao")
        or ""
    ).strip()
    if not obs_texto and lines:
        for l in lines:
            m_obs = re.match(r"^\s*(?:observa[cç][aã]o|observa[cç][oõ]es|obs)\s*[:;=.\-]\s*(.+)$", l, re.I)
            if m_obs:
                obs_texto = m_obs.group(1).strip()
                break

    indicou_troca = (
        (tipo_antes != "troca_equipamento" and tipo_corr == "troca_equipamento")
        or (
            ext_antes.get("troca_ont_solicitada") != "1"
            and (
                ext_corr.get("troca_ont_solicitada") == "1"
                or bool(ext_corr.get("mac4_antigo") and not ext_antes.get("mac4_antigo"))
                or bool(ext_corr.get("id_fibra_antiga_operador") and not ext_antes.get("id_fibra_antiga_operador"))
            )
        )
    )
    if obs_texto and indicou_troca:
        obs_norm = norm_text(obs_texto)
        gatilhos_atuais = [
            norm_text(g)
            for g in (politicas.get("gatilhos_troca_ont_observacao") or [])
            + (learned.get("gatilho_troca_ont") or [])
            if norm_text(g)
        ]
        if not any(g in obs_norm for g in gatilhos_atuais):
            novo_gat = _extrair_gatilho_curto_observacao(obs_texto)
            if len(novo_gat) >= 4:
                _propor(
                    "gatilho_troca_ont",
                    novo_gat,
                    "troca_ont",
                    f"Detectar intenção de troca quando observação contiver '{novo_gat}'",
                    "correcao_gatilho_troca",
                )

    # 4. Apelido de Caixa FTTH (operador selecionou id_caixa_ftth quando CTO original era apelido textual)
    cto_orig = str(d_antes.get("cto") or "").strip()
    id_caixa_novo = str(
        d_corr.get("id_caixa_ftth")
        or ext_corr.get("id_caixa_ftth")
        or ""
    ).strip()
    if cto_orig and id_caixa_novo and id_caixa_novo.isdigit():
        cto_orig_n = norm_text(cto_orig)
        # Só propõe alias quando o texto da CTO possui letras (ex.: "cdoi rack", "galpao norte"), não número puro
        if (
            len(cto_orig_n) >= 3
            and re.search(r"[a-z]", cto_orig_n)
            and not re.match(r"^(?:cto|caixa|cx|p\d+)\s*\d+$", cto_orig_n)
            and cto_orig_n not in (learned.get("alias_caixa_ftth") or {})
        ):
            _propor(
                "alias_caixa_ftth",
                cto_orig,
                id_caixa_novo,
                f"Mapear apelido de caixa '{cto_orig}' → Caixa FTTH #{id_caixa_novo}",
                "correcao_alias_caixa",
            )

    # 5. Alias de Taxa (operador normalizou texto de taxa diferente)
    taxa_antes = str(d_antes.get("taxa") or "").strip()
    taxa_corr = str(d_corr.get("taxa") or "").strip()
    if (
        taxa_antes
        and taxa_corr
        and norm_text(taxa_antes) != norm_text(taxa_corr)
        and norm_text(taxa_antes) not in CANONICAL_TAXA_VALUES
        and norm_text(taxa_antes) not in (learned.get("alias_taxa") or {})
    ):
        _propor(
            "alias_taxa",
            taxa_antes,
            taxa_corr,
            f"Normalizar forma de pagamento/taxa '{taxa_antes}' → '{taxa_corr}'",
            "correcao_taxa",
        )

    return candidatas
