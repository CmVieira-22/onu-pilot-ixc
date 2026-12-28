"""Serviço de Alertas Proativos, Resumo de Turno e Canais Telegram Homologados (SbD)."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from database.connection import get_db
from services import rules as rules_svc

logger = logging.getLogger(__name__)

VALID_ESCOPOS_TELEGRAM = {"alertas_cto_sla", "resumo_turno", "orientacao_tecnicos"}


def _parse_escopos(raw: Any) -> List[str]:
    if isinstance(raw, (list, tuple)):
        vals = [str(x).strip() for x in raw if str(x).strip()]
    elif raw:
        try:
            parsed = json.loads(str(raw))
            vals = [str(x).strip() for x in parsed] if isinstance(parsed, list) else []
        except Exception:
            vals = [s.strip() for s in str(raw).split(",") if s.strip()]
    else:
        vals = []
    return [v for v in vals if v in VALID_ESCOPOS_TELEGRAM]


async def registrar_destino_pendente(
    chat_id: str | int,
    titulo: str,
    tipo: str = "group",
    solicitado_por: str = "",
) -> Dict[str, Any]:
    """Registra um canal/grupo em estado PENDENTE (Default-Deny até aprovação ADM)."""
    cid = str(chat_id or "").strip()
    if not cid:
        raise ValueError("chat_id inválido")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    async with get_db() as conn:
        cur = await conn.execute("SELECT * FROM telegram_destinos WHERE chat_id = ?", (cid,))
        row = await cur.fetchone()
        if row:
            await conn.execute(
                "UPDATE telegram_destinos SET titulo = ?, tipo = ?, atualizado_em = ? WHERE chat_id = ?",
                (titulo or row["titulo"], tipo or row["tipo"], now, cid),
            )
            await conn.commit()
            d = dict(row)
            d["escopos"] = _parse_escopos(d.get("escopos_json"))
            return d

        await conn.execute(
            """
            INSERT INTO telegram_destinos (chat_id, titulo, tipo, status, escopos_json, solicitado_por, atualizado_em)
            VALUES (?, ?, ?, 'PENDENTE', '[]', ?, ?)
            """,
            (cid, titulo or f"Chat {cid}", tipo, solicitado_por or "bot", now),
        )
        await conn.commit()
    return {
        "chat_id": cid,
        "titulo": titulo or f"Chat {cid}",
        "tipo": tipo,
        "status": "PENDENTE",
        "escopos": [],
    }


async def listar_destinos_telegram() -> List[Dict[str, Any]]:
    async with get_db() as conn:
        cur = await conn.execute("SELECT * FROM telegram_destinos ORDER BY status ASC, atualizado_em DESC")
        rows = [dict(r) for r in await cur.fetchall()]
    for r in rows:
        r["escopos"] = _parse_escopos(r.get("escopos_json"))
    return rows


async def aprovar_destino_telegram(
    chat_id: str,
    escopos: List[str],
    aprovado_por: str,
) -> Optional[Dict[str, Any]]:
    cid = str(chat_id or "").strip()
    esc_ok = _parse_escopos(escopos) or ["alertas_cto_sla", "resumo_turno"]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    async with get_db() as conn:
        cur = await conn.execute(
            """
            UPDATE telegram_destinos
            SET status = 'APROVADO', escopos_json = ?, aprovado_por = ?, aprovado_em = ?, atualizado_em = ?
            WHERE chat_id = ?
            """,
            (json.dumps(esc_ok, ensure_ascii=False), aprovado_por, now, now, cid),
        )
        await conn.commit()
        if cur.rowcount == 0:
            return None
        c2 = await conn.execute("SELECT * FROM telegram_destinos WHERE chat_id = ?", (cid,))
        row = await c2.fetchone()
    if not row:
        return None
    d = dict(row)
    d["escopos"] = _parse_escopos(d.get("escopos_json"))
    return d


async def revogar_destino_telegram(chat_id: str, operador: str) -> bool:
    cid = str(chat_id or "").strip()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    async with get_db() as conn:
        cur = await conn.execute(
            """
            UPDATE telegram_destinos
            SET status = 'REVOGADO', aprovado_por = ?, atualizado_em = ?
            WHERE chat_id = ?
            """,
            (operador, now, cid),
        )
        await conn.commit()
        return cur.rowcount > 0


async def obter_destinos_aprovados(escopo: str) -> List[Dict[str, Any]]:
    async with get_db() as conn:
        cur = await conn.execute("SELECT * FROM telegram_destinos WHERE status = 'APROVADO'")
        rows = [dict(r) for r in await cur.fetchall()]
    saida: List[Dict[str, Any]] = []
    for r in rows:
        escopos = _parse_escopos(r.get("escopos_json"))
        if escopo in escopos:
            r["escopos"] = escopos
            saida.append(r)
    return saida


async def _ja_alertou_recentemente(chave: str, cooldown_minutos: int) -> bool:
    limite = (datetime.now(timezone.utc) - timedelta(minutes=cooldown_minutos)).strftime("%Y-%m-%d %H:%M:%S")
    async with get_db() as conn:
        cur = await conn.execute(
            "SELECT 1 FROM alertas_proativos_log WHERE chave = ? AND criado_em >= ? LIMIT 1",
            (chave, limite),
        )
        return (await cur.fetchone()) is not None


async def _registrar_alerta_enviado(chave: str, tipo: str, chat_id: str, mensagem: str) -> None:
    async with get_db() as conn:
        await conn.execute(
            "INSERT INTO alertas_proativos_log (chave, tipo, chat_id, mensagem) VALUES (?, ?, ?, ?)",
            (chave, tipo, str(chat_id), mensagem[:1000]),
        )
        await conn.commit()


async def verificar_e_disparar_alertas(bot: Any) -> int:
    """Avalia CTOs degradadas e fila parada, disparando apenas em canais homologados pelo ADM."""
    pol = rules_svc.get_politicas_operacionais()
    if not pol.get("alerta_proativo_habilitado"):
        return 0
    destinos = await obter_destinos_aprovados("alertas_cto_sla")
    if not destinos or not bot:
        return 0

    limiar_cto = int(pol.get("alerta_cto_rx_limiar", 3))
    sla_min = int(pol.get("alerta_fila_sla_min", 20))
    enviados = 0

    async with get_db() as conn:
        # 1) Fila pendente acima de X minutos
        corte_sla = (datetime.now(timezone.utc) - timedelta(minutes=sla_min)).strftime("%Y-%m-%d %H:%M:%S")
        cur_sla = await conn.execute(
            "SELECT COUNT(*) as c FROM solicitacoes WHERE status = 'PENDENTE' AND criado_em <= ?",
            (corte_sla,),
        )
        qtd_atraso = int((await cur_sla.fetchone())["c"])
        if qtd_atraso > 0 and not await _ja_alertou_recentemente("sla_fila", 60):
            txt = (
                f"⚠️ <b>Alerta Proativo · SLA de Fila</b>\n"
                f"Há <b>{qtd_atraso}</b> solicitação(ões) aguardando tratativa há mais de <b>{sla_min} min</b>."
            )
            for d in destinos:
                try:
                    await bot.send_message(chat_id=int(d["chat_id"]), text=txt, parse_mode="HTML")
                    await _registrar_alerta_enviado("sla_fila", "SLA_FILA", d["chat_id"], txt)
                    enviados += 1
                except Exception as exc:
                    logger.warning("Falha alerta SLA para %s: %s", d["chat_id"], exc)

        # 2) Mesma CTO com N+ alertas de sinal nas últimas 24h
        corte_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        cur_cto = await conn.execute(
            """
            SELECT cto, COUNT(*) as n
            FROM solicitacoes
            WHERE cto IS NOT NULL AND cto != '' AND criado_em >= ?
              AND (resultado LIKE '%-25%' OR resultado LIKE '%-26%' OR resultado LIKE '%-27%' OR resultado LIKE '%-28%' OR resultado LIKE '%LOS%' OR status = 'ERRO')
            GROUP BY cto
            HAVING n >= ?
            """,
            (corte_24h, limiar_cto),
        )
        for row in await cur_cto.fetchall():
            cto_cod = str(row["cto"]).strip()
            qtd_c = int(row["n"])
            chave = f"cto_deg:{cto_cod.upper()}"
            if await _ja_alertou_recentemente(chave, 240):
                continue
            txt = (
                f"🔥 <b>Alerta Proativo · Hotspot de CTO (24h)</b>\n"
                f"CTO: <code>{cto_cod}</code> acumulou <b>{qtd_c}</b> ativações com alerta óptico/erro nas últimas 24h."
            )
            for d in destinos:
                try:
                    await bot.send_message(chat_id=int(d["chat_id"]), text=txt, parse_mode="HTML")
                    await _registrar_alerta_enviado(chave, "HOTSPOT_CTO", d["chat_id"], txt)
                    enviados += 1
                except Exception as exc:
                    logger.warning("Falha alerta CTO para %s: %s", d["chat_id"], exc)

    return enviados


async def enviar_resumo_turno_se_horario(bot: Any, forcar: bool = False) -> int:
    """Envia resumo diário consolidado no horário configurado para canais homologados."""
    pol = rules_svc.get_politicas_operacionais()
    if not forcar and not pol.get("resumo_turno_habilitado"):
        return 0
    destinos = await obter_destinos_aprovados("resumo_turno")
    if not destinos or not bot:
        return 0

    agora = datetime.now()
    if not forcar:
        hhmm = str(pol.get("resumo_turno_horario") or "18:30")
        if agora.strftime("%H:%M") < hhmm:
            return 0

    chave = f"resumo_turno_{agora.strftime('%Y-%m-%d')}"
    if not forcar and await _ja_alertou_recentemente(chave, 20 * 60):
        return 0

    from services import kpi_service
    kpis = await kpi_service.calcular_dashboard_kpis(periodo="hoje")
    r = kpis.get("resumo") or {}
    txt = (
        f"📊 <b>Resumo de Fim de Turno ({agora.strftime('%d/%m/%Y')})</b>\n"
        f"• Solicitações hoje: <b>{r.get('total_solicitacoes', 0)}</b>\n"
        f"• Sucessos: <b>{r.get('sucessos', 0)}</b> ({r.get('taxa_sucesso_pct', 0)}%)\n"
        f"• Zero-Touch: <b>{r.get('taxa_zero_touch_pct', 0)}%</b> · SLA médio: <b>{r.get('sla_medio_formatado', '—')}</b>\n"
        f"• Pendentes na fila: <b>{r.get('pendentes', 0)}</b>"
    )
    enviados = 0
    for d in destinos:
        try:
            await bot.send_message(chat_id=int(d["chat_id"]), text=txt, parse_mode="HTML")
            await _registrar_alerta_enviado(chave, "RESUMO_TURNO", d["chat_id"], txt)
            enviados += 1
        except Exception as exc:
            logger.warning("Falha resumo turno para %s: %s", d["chat_id"], exc)
    return enviados
