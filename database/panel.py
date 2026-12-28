import hashlib
import json
import re
from typing import Optional, List, Dict, Any, Sequence, Tuple
from .connection import get_db

_SENSITIVE_KEY_RE = re.compile(
    r"(token|senha|password|authorization|secret|api_key|apikey|passwd|credencial)",
    re.IGNORECASE,
)
_CPF_KEY_RE = re.compile(r"(^cpf$|_cpf$|cpf_|cnpj_cpf)", re.IGNORECASE)
_CPF_FORMATTED_RE = re.compile(r"(?<!\d)(\d{3})\.\d{3}\.\d{3}-(\d{2})(?!\d)")
_CPF_RAW_RE = re.compile(r"(?<![0-9A-Za-z])(\d{3})\d{6}(\d{2})(?![0-9A-Za-z])")
_INLINE_AUTH_RE = re.compile(
    r"(?i)(\bauthorization\s*[:=]\s*[\"']?)(?:Basic\s+|Bearer\s+)?[^\"'\s,;}]+([\"']?)"
)
_INLINE_SECRET_RE = re.compile(
    r"(?i)(\b(?:token|senha|password|secret|api_key|apikey)\b\s*[:=]\s*[\"']?)([^\"'\s,;}]+)([\"']?)"
)


def _mascarar_texto(texto: str) -> str:
    res = _CPF_FORMATTED_RE.sub(r"\1.***.***-\2", texto)
    res = _CPF_RAW_RE.sub(r"\1.***.***-\2", res)
    res = _INLINE_AUTH_RE.sub(r"\1***\2", res)
    res = _INLINE_SECRET_RE.sub(r"\1***\3", res)
    return res


def _mascarar_cpf_valor(val: Any) -> Any:
    if val is None:
        return None
    s = str(val).strip()
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11:
        return f"{digits[:3]}.***.***-{digits[9:]}"
    return _mascarar_texto(s)


def mascarar_dados_sensiveis(obj: Any) -> Any:
    """Mascara CPFs de 11 dígitos (ex: 123.***.***-99) e segredos/tokens."""
    if obj is None:
        return None
    if isinstance(obj, str):
        # Se for uma string JSON válida representando dict/list, mascara recursivamente
        stripped = obj.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            try:
                parsed = json.loads(obj)
                masked = mascarar_dados_sensiveis(parsed)
                return json.dumps(masked, ensure_ascii=False)
            except Exception:
                pass
        return _mascarar_texto(obj)
    if isinstance(obj, dict):
        novo: Dict[Any, Any] = {}
        for k, v in obj.items():
            k_str = str(k)
            if _SENSITIVE_KEY_RE.search(k_str):
                novo[k] = "***" if v is not None else None
            elif _CPF_KEY_RE.search(k_str):
                novo[k] = _mascarar_cpf_valor(v)
            else:
                novo[k] = mascarar_dados_sensiveis(v)
        return novo
    if isinstance(obj, list):
        return [mascarar_dados_sensiveis(x) for x in obj]
    if isinstance(obj, tuple):
        return tuple(mascarar_dados_sensiveis(x) for x in obj)
    return obj


def _serializar_campo_auditoria(valor: Any) -> Tuple[Optional[str], str]:
    if valor is None:
        return None, ""
    masked = mascarar_dados_sensiveis(valor)
    if isinstance(masked, str):
        return masked, masked
    s = json.dumps(masked, ensure_ascii=False, sort_keys=True)
    return s, s


def _calcular_hash_auditoria(
    hash_anterior: str,
    evento: str,
    solicitacao_id: Optional[int],
    ator: str,
    detalhe_masked: str,
    antes_str: str,
    depois_str: str,
    modo: Optional[str],
) -> str:
    payload = f"{hash_anterior}|{evento}|{solicitacao_id}|{ator}|{detalhe_masked}|{antes_str}|{depois_str}|{modo}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def add_mensagem(
    chat_id,
    message_id,
    telegram_id,
    autor,
    texto,
    eh_onu=False,
    username: Optional[str] = None,
) -> None:
    async with get_db() as conn:
        await conn.execute(
            "INSERT INTO mensagens_grupo (chat_id, message_id, telegram_id, autor, username, texto, eh_onu) VALUES (?,?,?,?,?,?,?)",
            (str(chat_id), message_id, telegram_id, autor, username, texto, int(eh_onu)),
        )
        await conn.commit()


async def get_texto_mensagem_grupo(chat_id: Any, message_id: Any) -> Optional[str]:
    """Busca o texto bruto original da mensagem no grupo pelo par (chat_id, message_id)."""
    if chat_id is None or message_id is None:
        return None
    try:
        msg_id_int = int(message_id)
    except (TypeError, ValueError):
        return None
    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT texto FROM mensagens_grupo WHERE chat_id = ? AND message_id = ? ORDER BY id DESC LIMIT 1",
            (str(chat_id), msg_id_int),
        )
        row = await cur.fetchone()
        return str(row["texto"]) if row and row["texto"] else None


async def list_mensagens(limit: int = 100, after_id: int = 0) -> List[Dict[str, Any]]:
    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT * FROM mensagens_grupo WHERE id > ? ORDER BY id DESC LIMIT ?",
            (after_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]


async def add_auditoria(
    evento: str,
    solicitacao_id: Optional[int],
    ator: str,
    detalhe: str = "",
    antes: Any = None,
    depois: Any = None,
    modo: Optional[str] = None,
    correlation_id: Optional[str] = None,
) -> int:
    sid_norm = int(solicitacao_id) if solicitacao_id is not None else None
    detalhe_masked = mascarar_dados_sensiveis(str(detalhe or ""))
    antes_json, antes_str = _serializar_campo_auditoria(antes)
    depois_json, depois_str = _serializar_campo_auditoria(depois)

    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT hash_atual FROM auditoria ORDER BY id DESC LIMIT 1"
        )
        last_row = await cur.fetchone()
        hash_anterior = (
            last_row["hash_atual"]
            if (last_row and last_row["hash_atual"])
            else "GENESIS"
        )
        hash_atual = _calcular_hash_auditoria(
            hash_anterior=hash_anterior,
            evento=evento,
            solicitacao_id=sid_norm,
            ator=ator,
            detalhe_masked=detalhe_masked,
            antes_str=antes_str,
            depois_str=depois_str,
            modo=modo,
        )
        cur = await conn.execute(
            """INSERT INTO auditoria
               (evento, solicitacao_id, ator, detalhe, antes_json, depois_json, modo, correlation_id, hash_anterior, hash_atual)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                evento,
                sid_norm,
                ator,
                detalhe_masked,
                antes_json,
                depois_json,
                modo,
                correlation_id,
                hash_anterior,
                hash_atual,
            ),
        )
        await conn.commit()
        return cur.lastrowid


async def verificar_integridade_auditoria() -> Dict[str, Any]:
    async with get_db() as conn:
        cur = await conn.execute("SELECT * FROM auditoria ORDER BY id ASC")
        rows = await cur.fetchall()

    hash_esperado_anterior = "GENESIS"
    total_verificados = 0

    for r in rows:
        row = dict(r)
        hash_atual = row.get("hash_atual")
        if not hash_atual:
            continue
        hash_anterior = row.get("hash_anterior") or ""
        if hash_anterior != hash_esperado_anterior:
            return {
                "integro": False,
                "total_verificados": total_verificados,
                "falha_id": row["id"],
            }
        recalculado = _calcular_hash_auditoria(
            hash_anterior=hash_anterior,
            evento=row.get("evento"),
            solicitacao_id=row.get("solicitacao_id"),
            ator=row.get("ator"),
            detalhe_masked=row.get("detalhe") or "",
            antes_str=row.get("antes_json") or "",
            depois_str=row.get("depois_json") or "",
            modo=row.get("modo"),
        )
        if recalculado != hash_atual:
            return {
                "integro": False,
                "total_verificados": total_verificados,
                "falha_id": row["id"],
            }
        total_verificados += 1
        hash_esperado_anterior = hash_atual

    return {
        "integro": True,
        "total_verificados": total_verificados,
        "falha_id": None,
    }


async def list_auditoria(limit: int = 200) -> List[Dict[str, Any]]:
    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT * FROM auditoria ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [dict(r) for r in await cur.fetchall()]


def _extrair_campo_dados(dados: Any, campo: str, default: Any = None) -> Any:
    if isinstance(dados, dict):
        if campo == "nome" and "nome" not in dados and "nome_cliente" in dados:
            return dados.get("nome_cliente", default)
        return dados.get(campo, default)
    if campo == "nome" and not hasattr(dados, "nome") and hasattr(dados, "nome_cliente"):
        return getattr(dados, "nome_cliente", default)
    return getattr(dados, campo, default)


async def criar_solicitacao(
    chat_id, message_id, telegram_id, tecnico_nome, dados
) -> int:
    chat_id_str = str(chat_id)
    msg_id_int = int(message_id)
    tipo = _extrair_campo_dados(dados, "tipo")
    nome = _extrair_campo_dados(dados, "nome")
    cto = _extrair_campo_dados(dados, "cto")
    porta = _extrair_campo_dados(dados, "porta")
    mac4 = _extrair_campo_dados(dados, "mac4")
    taxa = _extrair_campo_dados(dados, "taxa")
    extras = dict(_extrair_campo_dados(dados, "extras") or {})

    correcoes = _extrair_campo_dados(dados, "correcoes")
    if isinstance(correcoes, (list, tuple)) and correcoes:
        extras.setdefault("correcoes_parser", list(correcoes))

    confianca = _extrair_campo_dados(dados, "confianca")
    if confianca is not None:
        try:
            extras.setdefault("confianca_parser", float(confianca))
        except (TypeError, ValueError):
            pass

    nivel_conf = _extrair_campo_dados(dados, "nivel_confianca")
    if nivel_conf:
        extras.setdefault("nivel_confianca_parser", str(nivel_conf))

    alertas = _extrair_campo_dados(dados, "alertas")
    if isinstance(alertas, (list, tuple)) and alertas:
        extras.setdefault("alertas_parser", list(alertas))

    faltando = _extrair_campo_dados(dados, "faltando")
    if isinstance(faltando, (list, tuple)) and faltando:
        extras.setdefault("campos_faltando_msg", list(faltando))

    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT id FROM solicitacoes WHERE chat_id = ? AND message_id = ? LIMIT 1",
            (chat_id_str, msg_id_int),
        )
        existente = await cur.fetchone()
        if existente:
            return int(existente["id"])

        try:
            cur = await conn.execute(
                """INSERT INTO solicitacoes
                   (chat_id, message_id, telegram_id, tecnico_nome, tipo, nome_cliente, cto, porta, mac4, taxa, extras)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    chat_id_str,
                    msg_id_int,
                    telegram_id,
                    tecnico_nome,
                    tipo,
                    nome,
                    cto,
                    porta,
                    mac4,
                    taxa,
                    json.dumps(extras, ensure_ascii=False),
                ),
            )
            await conn.commit()
            return int(cur.lastrowid)
        except Exception:
            cur = await conn.execute(
                "SELECT id FROM solicitacoes WHERE chat_id = ? AND message_id = ? LIMIT 1",
                (chat_id_str, msg_id_int),
            )
            existente = await cur.fetchone()
            if existente:
                return int(existente["id"])
            raise


async def set_resolucao(sid: int, resolucao: Dict[str, Any]) -> None:
    plano = resolucao.get("plano") if isinstance(resolucao, dict) else None
    plano_json = (
        json.dumps(plano, ensure_ascii=False) if isinstance(plano, dict) else None
    )
    classificacao = (
        (plano.get("classificacao") if isinstance(plano, dict) else None)
        or (resolucao.get("classificacao") if isinstance(resolucao, dict) else None)
    )
    async with get_db() as conn:
        await conn.execute(
            """UPDATE solicitacoes
               SET resolucao=?,
                   nivel=?,
                   plano=COALESCE(?, plano),
                   classificacao=COALESCE(?, classificacao)
               WHERE id=?""",
            (
                json.dumps(resolucao, ensure_ascii=False),
                resolucao.get("nivel") if isinstance(resolucao, dict) else None,
                plano_json,
                classificacao,
                sid,
            ),
        )
        await conn.commit()

    if isinstance(plano, dict) and isinstance(plano.get("passos"), list):
        await salvar_passos_solicitacao(sid, plano["passos"])


async def atualizar_extras_solicitacao(sid: int, novos_extras: Dict[str, Any]) -> Dict[str, Any]:
    """Mescla novos campos no JSON `extras` da solicitação e persiste no SQLite."""
    sol = await get_solicitacao(sid)
    atuais = dict(sol.get("extras") or {}) if sol and isinstance(sol.get("extras"), dict) else {}
    atuais.update(novos_extras or {})
    async with get_db() as conn:
        await conn.execute(
            "UPDATE solicitacoes SET extras = ? WHERE id = ?",
            (json.dumps(atuais, ensure_ascii=False), sid),
        )
        await conn.commit()
    return atuais


async def atualizar_campos_solicitacao(
    sid: int,
    *,
    tipo: Optional[str] = None,
    nome_cliente: Optional[str] = None,
    cto: Optional[str] = None,
    porta: Optional[str] = None,
    mac4: Optional[str] = None,
    taxa: Optional[str] = None,
    extras_patch: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Atualiza colunas não-None de `solicitacoes` e faz merge no JSON `extras`
    (removendo chaves cujo valor em `extras_patch` seja `None`).
    """
    sol = await get_solicitacao(sid)
    if not sol:
        return None

    sets: List[str] = []
    params: List[Any] = []

    if tipo is not None:
        sets.append("tipo = ?")
        params.append(str(tipo))
    if nome_cliente is not None:
        sets.append("nome_cliente = ?")
        params.append(str(nome_cliente))
    if cto is not None:
        sets.append("cto = ?")
        params.append(str(cto))
    if porta is not None:
        sets.append("porta = ?")
        params.append(str(porta))
    if mac4 is not None:
        sets.append("mac4 = ?")
        params.append(str(mac4))
    if taxa is not None:
        sets.append("taxa = ?")
        params.append(str(taxa))

    if extras_patch is not None:
        atuais_extras = (
            dict(sol.get("extras") or {}) if isinstance(sol.get("extras"), dict) else {}
        )
        for k, v in extras_patch.items():
            if v is None:
                atuais_extras.pop(k, None)
            else:
                atuais_extras[k] = v
        sets.append("extras = ?")
        params.append(json.dumps(atuais_extras, ensure_ascii=False))

    if sets:
        params.append(sid)
        async with get_db() as conn:
            await conn.execute(
                f"UPDATE solicitacoes SET {', '.join(sets)} WHERE id = ?",
                tuple(params),
            )
            await conn.commit()

    return await get_solicitacao(sid)


def _row(r) -> Dict[str, Any]:
    d = dict(r)
    for k in ("resolucao", "extras", "plano"):
        if k in d:
            try:
                d[k] = (
                    json.loads(d[k])
                    if isinstance(d.get(k), str) and d.get(k)
                    else d.get(k)
                )
            except (TypeError, ValueError):
                d[k] = None
    return d


async def get_solicitacao(sid: int) -> Optional[Dict[str, Any]]:
    async with get_db() as conn:
        cur = await conn.execute("SELECT * FROM solicitacoes WHERE id = ?", (sid,))
        row = await cur.fetchone()
        return _row(row) if row else None


async def list_solicitacoes(
    status: Optional[str] = None, limit: int = 200
) -> List[Dict[str, Any]]:
    async with get_db() as conn:
        if status:
            cur = await conn.execute(
                "SELECT * FROM solicitacoes WHERE status = ? ORDER BY id DESC LIMIT ?",
                (status, limit),
            )
        else:
            cur = await conn.execute(
                "SELECT * FROM solicitacoes ORDER BY id DESC LIMIT ?", (limit,)
            )
        return [_row(r) for r in await cur.fetchall()]


async def salvar_passos_solicitacao(sid: int, passos: List[Dict[str, Any]]) -> None:
    codigos_atuais = [str(p["codigo"]) for p in passos if isinstance(p, dict) and p.get("codigo")]
    async with get_db() as conn:
        if codigos_atuais:
            placeholders = ",".join("?" for _ in codigos_atuais)
            await conn.execute(
                f"DELETE FROM solicitacao_passos "
                f"WHERE solicitacao_id = ? AND codigo NOT IN ({placeholders}) "
                f"AND status NOT IN ('CONCLUIDO', 'JA_APLICADA')",
                (sid, *codigos_atuais),
            )
        else:
            await conn.execute(
                "DELETE FROM solicitacao_passos WHERE solicitacao_id = ? AND status NOT IN ('CONCLUIDO', 'JA_APLICADA')",
                (sid,),
            )
        for idx, p in enumerate(passos):
            ordem = int(p.get("ordem") if p.get("ordem") is not None else (idx + 1))
            codigo = str(p["codigo"])
            titulo = str(p.get("titulo") or codigo)
            modo = str(p.get("modo") or "AUTO")
            destrutivo = int(bool(p.get("destrutivo", False)))
            status = str(p.get("status") or "PENDENTE")

            if "antes_json" in p and p["antes_json"] is not None:
                antes_json = str(mascarar_dados_sensiveis(p["antes_json"]))
            else:
                antes_json, _ = _serializar_campo_auditoria(p.get("antes"))

            if "depois_json" in p and p["depois_json"] is not None:
                depois_json = str(mascarar_dados_sensiveis(p["depois_json"]))
            else:
                depois_json, _ = _serializar_campo_auditoria(p.get("depois"))

            detalhe = (
                mascarar_dados_sensiveis(str(p["detalhe"]))
                if p.get("detalhe") is not None
                else None
            )

            await conn.execute(
                """INSERT INTO solicitacao_passos
                   (solicitacao_id, ordem, codigo, titulo, modo, destrutivo, status, antes_json, depois_json, detalhe, atualizado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                   ON CONFLICT(solicitacao_id, codigo) DO UPDATE SET
                       ordem = excluded.ordem,
                       titulo = excluded.titulo,
                       modo = excluded.modo,
                       destrutivo = excluded.destrutivo,
                       status = excluded.status,
                       antes_json = COALESCE(excluded.antes_json, solicitacao_passos.antes_json),
                       depois_json = COALESCE(excluded.depois_json, solicitacao_passos.depois_json),
                       detalhe = COALESCE(excluded.detalhe, solicitacao_passos.detalhe),
                       atualizado_em = CURRENT_TIMESTAMP
                """,
                (
                    sid,
                    ordem,
                    codigo,
                    titulo,
                    modo,
                    destrutivo,
                    status,
                    antes_json,
                    depois_json,
                    detalhe,
                ),
            )
        await conn.commit()


def _parse_json_safe(val: Optional[str]) -> Any:
    if not val:
        return None
    try:
        return json.loads(val)
    except Exception:
        return val


async def listar_passos_solicitacao(sid: int) -> List[Dict[str, Any]]:
    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT * FROM solicitacao_passos WHERE solicitacao_id = ? ORDER BY ordem ASC, id ASC",
            (sid,),
        )
        rows = await cur.fetchall()
        result: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["destrutivo"] = bool(d.get("destrutivo"))
            d["antes"] = _parse_json_safe(d.get("antes_json"))
            d["depois"] = _parse_json_safe(d.get("depois_json"))
            result.append(d)
        return result


async def atualizar_passo_solicitacao(
    sid: int,
    codigo: str,
    status: str,
    antes: Any = None,
    depois: Any = None,
    detalhe: Optional[str] = None,
) -> None:
    antes_json, _ = _serializar_campo_auditoria(antes)
    depois_json, _ = _serializar_campo_auditoria(depois)
    detalhe_masked = (
        mascarar_dados_sensiveis(str(detalhe)) if detalhe is not None else None
    )

    async with get_db() as conn:
        cur = await conn.execute(
            """UPDATE solicitacao_passos
               SET status = ?,
                   antes_json = COALESCE(?, antes_json),
                   depois_json = COALESCE(?, depois_json),
                   detalhe = COALESCE(?, detalhe),
                   atualizado_em = CURRENT_TIMESTAMP
               WHERE solicitacao_id = ? AND codigo = ?""",
            (status, antes_json, depois_json, detalhe_masked, sid, codigo),
        )
        if cur.rowcount == 0:
            cur_ord = await conn.execute(
                "SELECT COALESCE(MAX(ordem), 0) + 1 AS prox FROM solicitacao_passos WHERE solicitacao_id = ?",
                (sid,),
            )
            row_ord = await cur_ord.fetchone()
            prox_ordem = int(row_ord["prox"]) if row_ord else 1
            await conn.execute(
                """INSERT INTO solicitacao_passos
                   (solicitacao_id, ordem, codigo, titulo, modo, destrutivo, status, antes_json, depois_json, detalhe, atualizado_em)
                   VALUES (?, ?, ?, ?, 'AUTO', 0, ?, ?, ?, ?, CURRENT_TIMESTAMP)""",
                (
                    sid,
                    prox_ordem,
                    codigo,
                    codigo,
                    status,
                    antes_json,
                    depois_json,
                    detalhe_masked,
                ),
            )

        # Sincroniza também o passo dentro de solicitacoes.resolucao.plano.passos se existir
        cur_sol = await conn.execute(
            "SELECT resolucao, plano FROM solicitacoes WHERE id = ?", (sid,)
        )
        row_sol = await cur_sol.fetchone()
        if row_sol and row_sol["resolucao"]:
            try:
                res_obj = json.loads(row_sol["resolucao"])
                plano_obj = res_obj.get("plano") if isinstance(res_obj, dict) else None
                if isinstance(plano_obj, dict) and isinstance(
                    plano_obj.get("passos"), list
                ):
                    alterou = False
                    for p in plano_obj["passos"]:
                        if isinstance(p, dict) and p.get("codigo") == codigo:
                            p["status"] = status
                            if antes is not None:
                                p["antes"] = mascarar_dados_sensiveis(antes)
                            if depois is not None:
                                p["depois"] = mascarar_dados_sensiveis(depois)
                            if detalhe_masked is not None:
                                p["detalhe"] = detalhe_masked
                            alterou = True
                    if alterou:
                        await conn.execute(
                            "UPDATE solicitacoes SET resolucao = ?, plano = ? WHERE id = ?",
                            (
                                json.dumps(res_obj, ensure_ascii=False),
                                json.dumps(plano_obj, ensure_ascii=False),
                                sid,
                            ),
                        )
            except Exception:
                pass

        await conn.commit()


async def claim_solicitacao(
    sid: int,
    status_permitidos: Sequence[str] = ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"),
    novo_status: str = "PROCESSANDO",
    operador: str = "sistema",
) -> bool:
    """Transição atômica a partir de qualquer status em status_permitidos -> novo_status."""
    statuses = tuple(status_permitidos)
    if not statuses:
        return False
    placeholders = ",".join("?" for _ in statuses)
    async with get_db() as conn:
        cur = await conn.execute(
            f"UPDATE solicitacoes SET status=?, decidido_por=?, decidido_em=CURRENT_TIMESTAMP "
            f"WHERE id=? AND status IN ({placeholders})",
            (novo_status, operador, sid, *statuses),
        )
        await conn.commit()
        return cur.rowcount == 1


async def claim_pendente(sid: int, novo_status: str, operador: str) -> bool:
    """Transição atômica PENDENTE -> novo_status. Evita aprovação dupla."""
    return await claim_solicitacao(sid, ("PENDENTE",), novo_status, operador)


async def finalizar_solicitacao(sid: int, status: str, resultado: str) -> None:
    async with get_db() as conn:
        await conn.execute(
            "UPDATE solicitacoes SET status=?, resultado=? WHERE id=?",
            (status, resultado, sid),
        )
        await conn.commit()


async def stats() -> Dict[str, int]:
    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT status, COUNT(*) c FROM solicitacoes GROUP BY status"
        )
        return {r["status"]: r["c"] for r in await cur.fetchall()}
