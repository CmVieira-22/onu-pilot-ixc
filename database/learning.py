"""Persistência SQLite na Base de Conhecimento Isolada (`knowledge_base.db`).

Gerencia amostras anonimizadas (ciclo `OBSERVADA -> PROPOSTA / PROPOSTA_LLM -> CONFIRMADA / IGNORADA`),
regras aprendidas (incluindo `gatilho_troca_ont` e `alias_caixa_ftth`), telemetria de uso,
snapshots versionados com rollback em 1 clique e exportação/importação portável sem PII.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Optional

from database.connection import get_db
from database.kb_connection import get_kb_db, get_kb_db_path
from services.kb_sanitizer import sanitizar_texto_kb
from services.learning import (
    TIPOS_REGRA_VALIDOS,
    executar_shadow_replay,
    executar_teste_regressao,
    load_learned_rules,
    norm_text,
    save_learned_rules,
)
from services.rules import get_politicas_operacionais, save_politicas_operacionais


async def _sincronizar_arquivo_regras() -> Dict[str, Any]:
    """Reconstrói learned_rules.json a partir das regras ativas em `knowledge_base.db`."""
    async with get_kb_db() as conn:
        cur = await conn.execute(
            "SELECT tipo_regra, origem, destino FROM kb_regras WHERE ativa = 1 ORDER BY id ASC"
        )
        rows = await cur.fetchall()

    dados: Dict[str, Any] = {
        "sinonimo_servico": {},
        "sinonimo_rotulo": {},
        "alias_taxa": {},
        "ignorar_ruido": [],
        "gatilho_troca_ont": [],
        "alias_caixa_ftth": {},
    }
    for r in rows:
        tr = r["tipo_regra"]
        orig = norm_text(r["origem"])
        dest = (r["destino"] or "").strip()
        if not orig:
            continue
        if tr == "ignorar_ruido":
            if orig not in dados["ignorar_ruido"]:
                dados["ignorar_ruido"].append(orig)
        elif tr == "gatilho_troca_ont":
            if orig not in dados["gatilho_troca_ont"]:
                dados["gatilho_troca_ont"].append(orig)
        elif tr == "alias_caixa_ftth" and dest:
            dados["alias_caixa_ftth"][orig] = dest
        elif tr in ("sinonimo_servico", "sinonimo_rotulo", "alias_taxa") and dest:
            dados[tr][orig] = dest

    return save_learned_rules(dados)


async def _gravar_snapshot_versao(conn, operador: str, motivo: str) -> int:
    """Grava um snapshot imutável do estado atual de `kb_regras` em `kb_versoes`."""
    cur = await conn.execute(
        """
        SELECT tipo_regra, origem, destino, exemplo_texto, ativa, criado_por,
               origem_criacao, usos, correcoes_apos_uso, ultimo_uso
        FROM kb_regras
        ORDER BY id ASC
        """
    )
    regras_atuais = [dict(r) for r in await cur.fetchall()]
    snap_json = json.dumps({"regras": regras_atuais}, ensure_ascii=False)
    cur_ins = await conn.execute(
        "INSERT INTO kb_versoes (operador, motivo, snapshot_json) VALUES (?, ?, ?)",
        (operador or "sistema", motivo, snap_json),
    )
    return int(cur_ins.lastrowid)


def _hidratar_amostra(row_dict: Dict[str, Any]) -> Dict[str, Any]:
    try:
        row_dict["sugestao"] = json.loads(row_dict.get("sugestao_json") or "{}")
    except Exception:
        row_dict["sugestao"] = {}
    try:
        row_dict["impacto"] = json.loads(row_dict.get("impacto_json") or "{}")
    except Exception:
        row_dict["impacto"] = {}
    return row_dict


async def registrar_amostra(
    texto: str,
    autor: str,
    motivo: str,
    trecho: str = "",
    sugestao: Optional[Dict[str, Any]] = None,
    *,
    origem_feedback: str = "parser",
    impacto: Optional[Dict[str, Any]] = None,
    nome_cliente: Optional[str] = None,
    chave_extra_hash: str = "",
) -> Optional[int]:
    """Anonimiza PII e registra (ou incrementa ocorrências de) uma amostra em `kb_amostras`."""
    texto_clean = (texto or "").strip()
    if not texto_clean:
        return None

    texto_san = sanitizar_texto_kb(texto_clean, nome_cliente=nome_cliente)
    trecho_san = sanitizar_texto_kb(trecho, nome_cliente=nome_cliente) if trecho else ""

    base_hash = norm_text(texto_san)
    if chave_extra_hash:
        base_hash = f"{base_hash}|{norm_text(chave_extra_hash)}"
    h = hashlib.sha256(base_hash.encode("utf-8")).hexdigest()[:32]

    sug_json = json.dumps(sugestao or {}, ensure_ascii=False)
    imp_json = json.dumps(impacto or {}, ensure_ascii=False) if impacto is not None else None

    limiar = int(get_politicas_operacionais().get("limiar_ocorrencias_proposta", 2))

    async with get_kb_db() as conn:
        cur = await conn.execute(
            "SELECT id, status, estagio, ocorrencias, sugestao_json, impacto_json "
            "FROM kb_amostras WHERE texto_hash = ?",
            (h,),
        )
        row = await cur.fetchone()
        if row:
            novas_oc = int(row["ocorrencias"] or 1) + 1
            novo_estagio = row["estagio"] or "OBSERVADA"
            if novo_estagio == "OBSERVADA" and (
                novas_oc >= limiar or origem_feedback == "correcao_operador"
            ):
                novo_estagio = "PROPOSTA"

            novo_sug_json = row["sugestao_json"]
            if sugestao and (not novo_sug_json or novo_sug_json == "{}" or origem_feedback == "correcao_operador"):
                novo_sug_json = sug_json
            novo_imp_json = imp_json if imp_json is not None else row["impacto_json"]

            await conn.execute(
                """
                UPDATE kb_amostras
                SET ocorrencias = ?,
                    estagio = ?,
                    sugestao_json = ?,
                    impacto_json = ?,
                    atualizado_em = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (novas_oc, novo_estagio, novo_sug_json, novo_imp_json, row["id"]),
            )
            await conn.commit()
            return int(row["id"])

        estagio_inicial = (
            "PROPOSTA"
            if (1 >= limiar or origem_feedback == "correcao_operador")
            else "OBSERVADA"
        )
        cur2 = await conn.execute(
            """
            INSERT INTO kb_amostras
                (texto_hash, texto, autor, motivo, trecho, sugestao_json, impacto_json,
                 estagio, origem_feedback)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                h,
                texto_san,
                autor or "desconhecido",
                motivo,
                trecho_san,
                sug_json,
                imp_json,
                estagio_inicial,
                origem_feedback,
            ),
        )
        await conn.commit()
        return int(cur2.lastrowid)


async def registrar_proposta_correcao(
    texto: str,
    autor: str,
    proposta: Dict[str, Any],
) -> Optional[int]:
    """Registra proposta gerada passivamente a partir de uma correção humana no card (`PROPOSTA`)."""
    if not isinstance(proposta, dict):
        return None
    sug = proposta.get("sugestao") if isinstance(proposta.get("sugestao"), dict) else dict(proposta)
    tipo_regra = str(sug.get("tipo_regra") or "").strip()
    origem = str(sug.get("origem") or "").strip()
    destino = str(sug.get("destino") or "").strip()
    if not tipo_regra or not origem:
        return None

    impacto = proposta.get("impacto")
    if not isinstance(impacto, dict):
        try:
            impacto = executar_shadow_replay(tipo_regra, origem, destino)
        except Exception:
            impacto = {}

    motivo = str(proposta.get("motivo") or "correcao_operador")
    trecho = str(proposta.get("trecho") or sug.get("descricao") or f"{tipo_regra}:{origem}")
    return await registrar_amostra(
        texto=texto or f"{origem} -> {destino}",
        autor=autor or "operador",
        motivo=motivo,
        trecho=trecho[:120],
        sugestao=sug,
        origem_feedback="correcao_operador",
        impacto=impacto,
        chave_extra_hash=f"{tipo_regra}:{origem}:{destino}",
    )


async def atualizar_amostra_proposta_llm(
    amostra_id: int,
    sugestao: Dict[str, Any],
    impacto: Dict[str, Any],
) -> bool:
    """Atualiza amostra com proposta validada da IA (`PROPOSTA_LLM`), mantendo-a inativa até aprovação humana."""
    async with get_kb_db() as conn:
        cur = await conn.execute(
            """
            UPDATE kb_amostras
            SET estagio = 'PROPOSTA_LLM',
                sugestao_json = ?,
                impacto_json = ?,
                atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                json.dumps(sugestao or {}, ensure_ascii=False),
                json.dumps(impacto or {}, ensure_ascii=False),
                amostra_id,
            ),
        )
        await conn.commit()
        return cur.rowcount > 0


async def listar_amostras(
    status: Optional[str] = "PENDENTE",
    limit: int = 50,
    estagio: Optional[str] = None,
) -> List[Dict[str, Any]]:
    clauses: List[str] = []
    params: List[Any] = []
    if status and status != "TODAS":
        clauses.append("status = ?")
        params.append(status)
    if estagio and estagio != "TODOS":
        clauses.append("estagio = ?")
        params.append(estagio)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    async with get_kb_db() as conn:
        cur = await conn.execute(
            f"""
            SELECT * FROM kb_amostras
            {where_sql}
            ORDER BY
                CASE estagio
                    WHEN 'PROPOSTA' THEN 0
                    WHEN 'PROPOSTA_LLM' THEN 1
                    WHEN 'OBSERVADA' THEN 2
                    ELSE 3
                END ASC,
                ocorrencias DESC,
                atualizado_em DESC
            LIMIT ?
            """,
            tuple(params),
        )
        rows = [_hidratar_amostra(dict(r)) for r in await cur.fetchall()]
    return rows


async def get_amostra(amostra_id: int) -> Optional[Dict[str, Any]]:
    async with get_kb_db() as conn:
        cur = await conn.execute("SELECT * FROM kb_amostras WHERE id = ?", (amostra_id,))
        row = await cur.fetchone()
        if not row:
            return None
        return _hidratar_amostra(dict(row))


async def marcar_amostra(amostra_id: int, status: str, operador: str) -> bool:
    novo_estagio_sql = ""
    params: List[Any] = [status, operador]
    if status == "APRENDIDA":
        novo_estagio_sql = ", estagio = 'CONFIRMADA'"
    elif status == "IGNORADA":
        novo_estagio_sql = ", estagio = 'IGNORADA'"
    params.append(amostra_id)

    async with get_kb_db() as conn:
        cur = await conn.execute(
            f"""
            UPDATE kb_amostras
            SET status = ?, decidido_por = ?{novo_estagio_sql}, atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            tuple(params),
        )
        await conn.commit()
        return cur.rowcount > 0


async def listar_regras() -> List[Dict[str, Any]]:
    async with get_kb_db() as conn:
        cur = await conn.execute("SELECT * FROM kb_regras ORDER BY id DESC")
        return [dict(r) for r in await cur.fetchall()]


async def salvar_regra(
    tipo_regra: str,
    origem: str,
    destino: str,
    operador: str,
    exemplo_texto: str = "",
    *,
    origem_criacao: str = "manual",
) -> Dict[str, Any]:
    if tipo_regra not in TIPOS_REGRA_VALIDOS:
        raise ValueError(f"Tipo de regra inválido: {tipo_regra}")

    orig_n = norm_text(origem)
    dest_n = (destino or "").strip()
    if not orig_n:
        raise ValueError("Texto de origem obrigatório.")
    if tipo_regra == "ignorar_ruido" and not dest_n:
        dest_n = "ruido"
    elif tipo_regra == "gatilho_troca_ont" and not dest_n:
        dest_n = "troca_ont"
    elif tipo_regra not in ("ignorar_ruido", "gatilho_troca_ont") and not dest_n:
        raise ValueError("Campo/serviço de destino obrigatório.")

    ex_san = sanitizar_texto_kb(exemplo_texto or "")[:300]
    origem_c = origem_criacao if origem_criacao in ("manual", "fuzzy", "llm", "importacao", "correcao") else "manual"

    async with get_kb_db() as conn:
        await conn.execute(
            """
            INSERT INTO kb_regras
                (tipo_regra, origem, destino, exemplo_texto, ativa, criado_por, origem_criacao)
            VALUES (?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(tipo_regra, origem) DO UPDATE SET
                destino = excluded.destino,
                exemplo_texto = COALESCE(NULLIF(excluded.exemplo_texto, ''), kb_regras.exemplo_texto),
                ativa = 1,
                criado_por = excluded.criado_por,
                origem_criacao = excluded.origem_criacao
            """,
            (tipo_regra, orig_n, dest_n, ex_san, operador, origem_c),
        )
        await _gravar_snapshot_versao(
            conn,
            operador,
            f"salvar_regra:{tipo_regra}:{orig_n}->{dest_n}",
        )
        await conn.commit()
        cur = await conn.execute(
            "SELECT * FROM kb_regras WHERE tipo_regra = ? AND origem = ?",
            (tipo_regra, orig_n),
        )
        regra = dict(await cur.fetchone())

    await _sincronizar_arquivo_regras()
    return regra


async def alternar_regra(
    regra_id: int,
    ativa: bool,
    operador: str = "operador",
) -> Optional[Dict[str, Any]]:
    async with get_kb_db() as conn:
        cur_upd = await conn.execute(
            "UPDATE kb_regras SET ativa = ? WHERE id = ?",
            (1 if ativa else 0, regra_id),
        )
        cur = await conn.execute("SELECT * FROM kb_regras WHERE id = ?", (regra_id,))
        row = await cur.fetchone()
        if cur_upd.rowcount > 0 and row:
            acao = "ativar_regra" if ativa else "pausar_regra"
            await _gravar_snapshot_versao(conn, operador, f"{acao}:#{regra_id}")
        await conn.commit()
    await _sincronizar_arquivo_regras()
    return dict(row) if row else None


async def remover_regra(regra_id: int, operador: str = "operador") -> bool:
    async with get_kb_db() as conn:
        cur = await conn.execute("DELETE FROM kb_regras WHERE id = ?", (regra_id,))
        ok = cur.rowcount > 0
        if ok:
            await _gravar_snapshot_versao(conn, operador, f"remover_regra:#{regra_id}")
        await conn.commit()
    await _sincronizar_arquivo_regras()
    return ok


async def registrar_uso_regra(
    tipo_regra: str,
    origem: str,
    corrigida: bool = False,
) -> bool:
    """Atualiza contadores de uso e saúde (`usos` vs `correcoes_apos_uso`) de uma regra ativa."""
    orig_n = norm_text(origem)
    if not tipo_regra or not orig_n:
        return False
    campo_inc = "correcoes_apos_uso" if corrigida else "usos"
    async with get_kb_db() as conn:
        cur = await conn.execute(
            f"""
            UPDATE kb_regras
            SET {campo_inc} = {campo_inc} + 1,
                ultimo_uso = CURRENT_TIMESTAMP
            WHERE tipo_regra = ? AND origem = ?
            """,
            (tipo_regra, orig_n),
        )
        await conn.commit()
        return cur.rowcount > 0


async def listar_versoes(limit: int = 20) -> List[Dict[str, Any]]:
    async with get_kb_db() as conn:
        cur = await conn.execute(
            "SELECT id, criado_em, operador, motivo, snapshot_json FROM kb_versoes ORDER BY id DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        )
        rows = [dict(r) for r in await cur.fetchall()]

    saida: List[Dict[str, Any]] = []
    for r in rows:
        try:
            snap = json.loads(r.get("snapshot_json") or "{}")
            regras = snap.get("regras") or []
        except Exception:
            regras = []
        saida.append(
            {
                "id": r["id"],
                "criado_em": r["criado_em"],
                "operador": r["operador"],
                "motivo": r["motivo"],
                "total_regras": len(regras),
                "regras_ativas": sum(1 for x in regras if x.get("ativa")),
            }
        )
    return saida


async def rollback_versao(versao_id: int, operador: str) -> Dict[str, Any]:
    """Restaura o conjunto de regras de um snapshot anterior e sincroniza `learned_rules.json`."""
    async with get_kb_db() as conn:
        cur = await conn.execute(
            "SELECT id, motivo, snapshot_json FROM kb_versoes WHERE id = ?",
            (int(versao_id),),
        )
        row = await cur.fetchone()
        if not row:
            raise ValueError(f"Versão #{versao_id} não encontrada na Base de Conhecimento.")

        snap = json.loads(row["snapshot_json"] or "{}")
        regras_snap = snap.get("regras")
        if not isinstance(regras_snap, list):
            raise ValueError(f"Snapshot inválido na versão #{versao_id}.")

        await conn.execute("DELETE FROM kb_regras")
        for r in regras_snap:
            tr = str(r.get("tipo_regra") or "").strip()
            orig = norm_text(str(r.get("origem") or ""))
            dest = str(r.get("destino") or "").strip()
            if tr not in TIPOS_REGRA_VALIDOS or not orig:
                continue
            await conn.execute(
                """
                INSERT OR IGNORE INTO kb_regras
                    (tipo_regra, origem, destino, exemplo_texto, ativa, criado_por,
                     origem_criacao, usos, correcoes_apos_uso, ultimo_uso)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tr,
                    orig,
                    dest,
                    sanitizar_texto_kb(str(r.get("exemplo_texto") or ""))[:300],
                    1 if r.get("ativa", 1) else 0,
                    r.get("criado_por") or operador,
                    r.get("origem_criacao") or "rollback",
                    int(r.get("usos") or 0),
                    int(r.get("correcoes_apos_uso") or 0),
                    r.get("ultimo_uso"),
                ),
            )
        nova_vid = await _gravar_snapshot_versao(
            conn,
            operador,
            f"rollback_para_v{versao_id}",
        )
        await conn.commit()

    await _sincronizar_arquivo_regras()
    return {
        "ok": True,
        "versao_restaurada": int(versao_id),
        "nova_versao_id": nova_vid,
        "regras_restauradas": len(regras_snap),
    }


async def exportar_base_conhecimento() -> Dict[str, Any]:
    """Exporta regras aprendidas e políticas operacionais (100% livre de PII para migração/backup)."""
    regras = await listar_regras()
    regras_limpas = [
        {
            "tipo_regra": r["tipo_regra"],
            "origem": r["origem"],
            "destino": r["destino"],
            "ativa": bool(r["ativa"]),
            "origem_criacao": r.get("origem_criacao") or "manual",
            "usos": int(r.get("usos") or 0),
            "correcoes_apos_uso": int(r.get("correcoes_apos_uso") or 0),
        }
        for r in regras
    ]
    return {
        "formato": "onupilot_kb_v1",
        "exportado_em": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "regras": regras_limpas,
        "learned_rules": load_learned_rules(),
        "politicas_operacionais": get_politicas_operacionais(),
    }


async def importar_base_conhecimento(
    payload: Dict[str, Any],
    operador: str,
) -> Dict[str, Any]:
    """Importa regras e políticas de um JSON exportado, validando cada regra contra o Golden Corpus."""
    if not isinstance(payload, dict):
        raise ValueError("Payload de importação inválido.")

    candidatas: List[Dict[str, Any]] = []
    if isinstance(payload.get("regras"), list):
        for r in payload["regras"]:
            if isinstance(r, dict):
                candidatas.append(r)
    elif isinstance(payload.get("learned_rules"), dict):
        lr = payload["learned_rules"]
        for tr in ("sinonimo_servico", "sinonimo_rotulo", "alias_taxa", "alias_caixa_ftth"):
            for orig, dest in (lr.get(tr) or {}).items():
                candidatas.append({"tipo_regra": tr, "origem": orig, "destino": dest, "ativa": True})
        for orig in lr.get("gatilho_troca_ont") or []:
            candidatas.append(
                {"tipo_regra": "gatilho_troca_ont", "origem": orig, "destino": "troca_ont", "ativa": True}
            )
        for orig in lr.get("ignorar_ruido") or []:
            candidatas.append(
                {"tipo_regra": "ignorar_ruido", "origem": orig, "destino": "ruido", "ativa": True}
            )

    importadas = 0
    ignoradas = 0

    async with get_kb_db() as conn:
        if bool(payload.get("substituir", False)):
            await conn.execute("DELETE FROM kb_regras")

        for item in candidatas:
            tr = str(item.get("tipo_regra") or "").strip()
            orig = norm_text(str(item.get("origem") or ""))
            dest = str(item.get("destino") or "").strip()
            ativa = 1 if item.get("ativa", True) else 0

            if tr not in TIPOS_REGRA_VALIDOS or not orig:
                ignoradas += 1
                continue
            if tr == "ignorar_ruido" and not dest:
                dest = "ruido"
            elif tr == "gatilho_troca_ont" and not dest:
                dest = "troca_ont"
            elif tr not in ("ignorar_ruido", "gatilho_troca_ont") and not dest:
                ignoradas += 1
                continue

            if ativa:
                reg = executar_teste_regressao(tr, orig, dest)
                if not reg["aprovado"]:
                    ignoradas += 1
                    continue

            await conn.execute(
                """
                INSERT INTO kb_regras
                    (tipo_regra, origem, destino, exemplo_texto, ativa, criado_por, origem_criacao)
                VALUES (?, ?, ?, '', ?, ?, 'importacao')
                ON CONFLICT(tipo_regra, origem) DO UPDATE SET
                    destino = excluded.destino,
                    ativa = excluded.ativa,
                    criado_por = excluded.criado_por
                """,
                (tr, orig, dest, ativa, operador or "importacao"),
            )
            importadas += 1

        versao_id = await _gravar_snapshot_versao(
            conn,
            operador or "importacao",
            f"importar_base:{importadas}_regras",
        )
        await conn.commit()

    politicas_salvas = False
    if isinstance(payload.get("politicas_operacionais"), dict):
        save_politicas_operacionais(payload["politicas_operacionais"])
        politicas_salvas = True

    await _sincronizar_arquivo_regras()
    return {
        "ok": True,
        "importadas": importadas,
        "ignoradas": ignoradas,
        "politicas_atualizadas": politicas_salvas,
        "versao_id": versao_id,
    }


async def metricas_aprendizado() -> Dict[str, Any]:
    async with get_kb_db() as kb_conn:
        pendentes = (
            await (
                await kb_conn.execute(
                    "SELECT COUNT(*) FROM kb_amostras WHERE status = 'PENDENTE'"
                )
            ).fetchone()
        )[0]
        propostas = (
            await (
                await kb_conn.execute(
                    "SELECT COUNT(*) FROM kb_amostras WHERE status = 'PENDENTE' AND estagio IN ('PROPOSTA', 'PROPOSTA_LLM')"
                )
            ).fetchone()
        )[0]
        propostas_llm = (
            await (
                await kb_conn.execute(
                    "SELECT COUNT(*) FROM kb_amostras WHERE status = 'PENDENTE' AND estagio = 'PROPOSTA_LLM'"
                )
            ).fetchone()
        )[0]
        aprendidas = (
            await (
                await kb_conn.execute(
                    "SELECT COUNT(*) FROM kb_amostras WHERE status = 'APRENDIDA'"
                )
            ).fetchone()
        )[0]
        regras_ativas = (
            await (
                await kb_conn.execute("SELECT COUNT(*) FROM kb_regras WHERE ativa = 1")
            ).fetchone()
        )[0]
        versoes_total = (
            await (await kb_conn.execute("SELECT COUNT(*) FROM kb_versoes")).fetchone()
        )[0]

    total_msgs = 0
    msgs_onu = 0
    try:
        async with get_db() as conn:
            total_msgs = (
                await (await conn.execute("SELECT COUNT(*) FROM mensagens_grupo")).fetchone()
            )[0]
            msgs_onu = (
                await (
                    await conn.execute(
                        "SELECT COUNT(*) FROM mensagens_grupo WHERE eh_onu = 1"
                    )
                ).fetchone()
            )[0]
    except Exception:
        pass

    return {
        "amostras_pendentes": pendentes,
        "amostras_propostas": propostas,
        "amostras_propostas_llm": propostas_llm,
        "amostras_aprendidas": aprendidas,
        "regras_ativas": regras_ativas,
        "versoes_total": versoes_total,
        "total_mensagens_grupo": total_msgs,
        "mensagens_reconhecidas": msgs_onu,
        "kb_database_path": str(get_kb_db_path()),
    }
