"""
Motor de Auditoria de Inconformidades (Atendimentos, Aba Mensagens & O.S. IXC).
100% SOMENTE LEITURA no IXC — nenhuma escrita é executada por este módulo.
"""
from __future__ import annotations

import asyncio
import csv
import html
import io
import logging
import os
import re
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# IDs de assuntos/setores variam de um IXC para outro: ajuste no .env (ver .env.example)
ASSUNTO_INCONFORMIDADES_ID = os.getenv("IXC_ASSUNTO_INCONFORMIDADES_ID", "172")
ASSUNTO_OCORRENCIAS_ID = os.getenv("IXC_ASSUNTO_OCORRENCIAS_ID", "173")
ASSUNTO_DUPLICIDADE_ID = os.getenv("IXC_ASSUNTO_DUPLICIDADE_ID", "136")
SETOR_MANUTENCOES_ID = os.getenv("IXC_SETOR_MANUTENCOES_ID", "8")

# Frases padrão de fechamento raso (exemplos; ajustáveis pelo painel)
FRASES_FECHAMENTO_RASO_PADRAO: List[str] = [
    "chamado finalizado",
    "conexao normalizada",
    "chamado em duplicidade",
    "duplicado",
    "duplicidade",
    "resolvido",
    "finalizado",
    "ok",
    "cliente nao interage",
    "cliente informou normalizacao da conexao",
    "atendimento finalizado por duplicidade",
]

# Frases de promessa vaga calibradas nos assuntos de INCONFORMIDADES e OCORRÊNCIAS
FRASES_PROMESSA_VAGA_PADRAO: List[str] = [
    "sera realizado",
    "iremos alinhar",
    "sera pontuada",
    "sera pontuado",
    "colaborador orientado",
    "colaboradora orientada",
    "equipe informada",
    "equipe informanda",
    "realizada a correcao do processo",
    "vamos alinhar",
    "vamos verificar",
]

REGRAS_META: Dict[str, Dict[str, str]] = {
    "R1": {
        "codigo": "R1",
        "nome": "Fechamento Invertido de SLA",
        "severidade": "ALTA",
        "escopo": "Atendimentos",
        "descricao": "Mesmo cliente com 2+ atendimentos paralelos onde o mais antigo é encerrado e o mais novo fica aberto/posterior, mascarando o SLA.",
    },
    "R2": {
        "codigo": "R2",
        "nome": "Fechamento Raso (Aba Mensagens)",
        "severidade": "ALTA",
        "escopo": "Aba Mensagens",
        "descricao": "Atendimento solucionado com 0 ou 1 mensagem genérica/curta, sem observação e sem diagnóstico IXC.",
    },
    "R3": {
        "codigo": "R3",
        "nome": "Duplicidade de O.S. (Somente O.S.)",
        "severidade": "ALTA",
        "escopo": "Ordens de Serviço",
        "descricao": "Mesmo cliente (id_cliente != 0) e mesmo assunto com 2+ O.S. abertas em janela curta ou 2+ O.S. vinculadas ao mesmo ticket.",
    },
    "R4": {
        "codigo": "R4",
        "nome": "Abertura 'Só por Abrir' (Sem Triagem)",
        "severidade": "MEDIA",
        "escopo": "Ordens de Serviço",
        "descricao": "O.S. aberta com descrição muito curta/vaga, sem triagem na aba Mensagens do ticket ou encerrada em poucos minutos sem execução.",
    },
    "R5": {
        "codigo": "R5",
        "nome": "Inconformidades / Ocorrências sem resolução",
        "severidade": "ALTA",
        "escopo": "Assuntos de inconformidade e ocorrência",
        "descricao": "Tickets de INCONFORMIDADES ou OCORRÊNCIAS encerrados com 0 mensagens, promessa vaga ou texto colado em lote.",
    },
    "R6": {
        "codigo": "R6",
        "nome": "Fila Parada / SLA Estourado ou Assunto Vazio",
        "severidade": "MEDIA",
        "escopo": "Atendimentos",
        "descricao": "Atendimento em aberto sem movimentação acima do limite configurado ou sem assunto preenchido.",
    },
    "R7": {
        "codigo": "R7",
        "nome": "Reabertura Rápida (Reincidência < 48h)",
        "severidade": "MEDIA",
        "escopo": "Atendimentos",
        "descricao": "Atendimento solucionado seguido de novo ticket para o mesmo cliente e assunto em menos de 48 horas.",
    },
}

_LOOKUP_CACHE: Dict[str, Any] = {"ts": 0.0, "setores": {}, "assuntos": {}, "usuarios": {}}


def _norm(texto: Any) -> str:
    raw = str(texto or "").strip().lower()
    raw = unicodedata.normalize("NFKD", raw)
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    raw = re.sub(r"[^\w\s]", " ", raw)
    return re.sub(r"\s+", " ", raw).strip()


def _parse_dt(val: Any) -> Optional[datetime]:
    s = str(val or "").strip()
    if not s or s.startswith("0000-00-00"):
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _fmt_dt(dt: Optional[datetime], fallback: str = "—") -> str:
    if not dt:
        return fallback
    return dt.strftime("%d/%m/%Y %H:%M")


def _resolver_operador_ticket(
    ticket: Dict[str, Any],
    msgs: List[Dict[str, Any]],
    usuarios_map: Dict[str, str],
) -> Tuple[str, str]:
    """Identifica o operador real mesmo quando su_ticket.id_usuarios == '0'."""
    op_id = ""
    if msgs:
        msgs_ord = sorted(msgs, key=lambda m: str(m.get("data") or ""))
        for m in reversed(msgs_ord):
            cand = str(m.get("operador") or "").strip()
            if cand and cand != "0":
                op_id = cand
                break
    if not op_id:
        for campo in ("updated_user", "id_usuarios"):
            cand = str(ticket.get(campo) or "").strip()
            if cand and cand != "0":
                op_id = cand
                break
    if not op_id:
        return "", "(Sem operador)"
    nome = usuarios_map.get(op_id) or f"Operador #{op_id}"
    return op_id, nome


def _ev(
    regra: str,
    tipo_entidade: str,
    entidade_id: str,
    cliente: str,
    setor: str,
    assunto: str,
    operador: str,
    operador_id: str,
    data_abertura: str,
    data_evento: str,
    evidencia: str,
    relacionado: str = "",
    ticket_id: str = "",
    severidade: Optional[str] = None,
) -> Dict[str, Any]:
    meta = REGRAS_META.get(regra, {})
    return {
        "regra": regra,
        "regra_nome": meta.get("nome", regra),
        "severidade": severidade or meta.get("severidade", "MEDIA"),
        "escopo": meta.get("escopo", "Atendimentos"),
        "tipo_entidade": tipo_entidade,
        "entidade_id": str(entidade_id),
        "ticket_id": str(ticket_id or (entidade_id if tipo_entidade == "TICKET" else "")),
        "cliente": cliente or "Cliente não identificado",
        "setor": setor or "—",
        "assunto": assunto or "(Sem assunto)",
        "operador": operador or "(Sem operador)",
        "operador_id": str(operador_id or ""),
        "data_abertura": data_abertura or "—",
        "data_evento": data_evento or "—",
        "evidencia": evidencia,
        "relacionado": relacionado,
    }


def analisar_dados_inconformidades(
    tickets: List[Dict[str, Any]],
    msgs_por_ticket: Dict[str, List[Dict[str, Any]]],
    ordens_servico: List[Dict[str, Any]],
    os_msgs_por_id: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    *,
    setores_map: Optional[Dict[str, str]] = None,
    assuntos_map: Optional[Dict[str, str]] = None,
    usuarios_map: Optional[Dict[str, str]] = None,
    clientes_map: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    agora: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Motor puro e determinístico das 7 regras (R1–R7).
    Não faz chamadas de rede — ideal tanto para produção quanto para testes unitários.
    """
    setores_map = setores_map or {}
    assuntos_map = assuntos_map or {}
    usuarios_map = usuarios_map or {}
    clientes_map = clientes_map or {}
    os_msgs_por_id = os_msgs_por_id or {}
    cfg = params or {}
    agora_dt = agora or datetime.now()

    min_chars_msg = int(cfg.get("min_chars_fechamento", 25))
    janela_dup_os_h = float(cfg.get("janela_dup_os_horas", 72))
    janela_reabertura_h = float(cfg.get("janela_reabertura_horas", 48))
    limite_fila_parada_h = float(cfg.get("limite_fila_parada_horas", 48))
    min_chars_os = int(cfg.get("min_chars_os", 30))

    frases_rasas = [
        _norm(f) for f in (cfg.get("frases_fechamento_raso") or FRASES_FECHAMENTO_RASO_PADRAO)
        if _norm(f)
    ]
    frases_promessa = [
        _norm(f) for f in (cfg.get("frases_promessa_vaga") or FRASES_PROMESSA_VAGA_PADRAO)
        if _norm(f)
    ]

    evidencias: List[Dict[str, Any]] = []

    def nome_cli(cid: Any) -> str:
        s = str(cid or "").strip()
        if not s or s == "0":
            return "(Sem cliente)"
        return clientes_map.get(s) or f"Cliente #{s}"

    def nome_setor(sid: Any) -> str:
        s = str(sid or "").strip()
        if not s or s == "0":
            return "—"
        return setores_map.get(s) or f"Setor #{s}"

    def nome_assunto(aid: Any) -> str:
        s = str(aid or "").strip()
        if not s or s == "0":
            return ""
        return assuntos_map.get(s) or f"Assunto #{s}"

    # ------------------------------------------------------------------
    # Indexação auxiliar de tickets por (cliente, assunto) e por id
    # ------------------------------------------------------------------
    tickets_by_id: Dict[str, Dict[str, Any]] = {}
    by_cli_ass: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    lote_172_173_msgs: Counter = Counter()

    for t in tickets:
        tid = str(t.get("id") or "").strip()
        if not tid:
            continue
        tickets_by_id[tid] = t
        cid = str(t.get("id_cliente") or "").strip()
        aid = str(t.get("id_assunto") or "").strip()
        if cid and cid != "0":
            by_cli_ass[(cid, aid or "_sem_assunto_")].append(t)
        if aid in (ASSUNTO_INCONFORMIDADES_ID, ASSUNTO_OCORRENCIAS_ID):
            ms = msgs_por_ticket.get(tid) or []
            if ms:
                ult = sorted(ms, key=lambda m: str(m.get("data") or ""))[-1]
                ntxt = _norm(ult.get("mensagem"))
                if len(ntxt) >= 12:
                    lote_172_173_msgs[ntxt] += 1

    # ------------------------------------------------------------------
    # R1 — Fechamento Invertido de SLA ("Matar o mais antigo")
    # R7 — Reabertura Rápida (Reincidência < 48h)
    # ------------------------------------------------------------------
    r1_vistos = set()
    r7_vistos = set()

    for (cid, aid), grupo in by_cli_ass.items():
        if len(grupo) < 2:
            continue
        grupo_ord = sorted(grupo, key=lambda x: _parse_dt(x.get("data_criacao")) or datetime.min)
        for i in range(len(grupo_ord)):
            t_ant = grupo_ord[i]
            dt_ant_cri = _parse_dt(t_ant.get("data_criacao"))
            dt_ant_alt = _parse_dt(t_ant.get("data_ultima_alteracao"))
            st_ant = str(t_ant.get("su_status") or "").upper()
            ant_fechado = st_ant in ("S", "C") or str(t_ant.get("status") or "").upper() == "C"
            if not (ant_fechado and dt_ant_cri and dt_ant_alt):
                continue

            for j in range(i + 1, len(grupo_ord)):
                t_nov = grupo_ord[j]
                dt_nov_cri = _parse_dt(t_nov.get("data_criacao"))
                dt_nov_alt = _parse_dt(t_nov.get("data_ultima_alteracao"))
                st_nov = str(t_nov.get("su_status") or "").upper()
                nov_fechado = st_nov in ("S", "C") or str(t_nov.get("status") or "").upper() == "C"
                if not dt_nov_cri:
                    continue

                # R1: novo foi criado ANTES do antigo ser fechado (paralelos) e o antigo foi fechado primeiro
                if dt_nov_cri <= dt_ant_alt:
                    novo_ficou_aberto = not nov_fechado
                    novo_fechou_depois = bool(nov_fechado and dt_nov_alt and dt_nov_alt > dt_ant_alt + timedelta(minutes=5))
                    if (novo_ficou_aberto or novo_fechou_depois) and t_ant["id"] not in r1_vistos:
                        r1_vistos.add(t_ant["id"])
                        ms_ant = msgs_por_ticket.get(str(t_ant["id"])) or []
                        op_id, op_nome = _resolver_operador_ticket(t_ant, ms_ant, usuarios_map)
                        ult_txt = (
                            str(sorted(ms_ant, key=lambda m: str(m.get("data") or ""))[-1].get("mensagem") or "").strip()[:110]
                            if ms_ant else "(sem mensagem)"
                        )
                        horas_mascaradas = max(0.0, (dt_nov_cri - dt_ant_cri).total_seconds() / 3600.0)
                        st_nov_lbl = "em aberto" if novo_ficou_aberto else f"fechado depois ({_fmt_dt(dt_nov_alt)})"
                        evidencias.append(_ev(
                            "R1", "TICKET", t_ant["id"],
                            nome_cli(cid),
                            nome_setor(t_ant.get("id_ticket_setor")),
                            nome_assunto(t_ant.get("id_assunto")),
                            op_nome, op_id,
                            _fmt_dt(dt_ant_cri), _fmt_dt(dt_ant_alt),
                            f"Ticket antigo #{t_ant['id']} fechado enquanto #{t_nov['id']} permaneceu {st_nov_lbl} "
                            f"(~{horas_mascaradas:.1f}h de SLA mascaradas). Msg: \"{ult_txt}\"",
                            relacionado=f"Ticket #{t_nov['id']}",
                            ticket_id=str(t_ant["id"]),
                        ))

                # R7: novo criado APÓS o antigo ser solucionado em menos de janela_reabertura_h
                elif st_ant == "S" and dt_nov_cri > dt_ant_alt:
                    diff_h = (dt_nov_cri - dt_ant_alt).total_seconds() / 3600.0
                    if 0 < diff_h <= janela_reabertura_h and t_nov["id"] not in r7_vistos:
                        r7_vistos.add(t_nov["id"])
                        ms_ant = msgs_por_ticket.get(str(t_ant["id"])) or []
                        op_id, op_nome = _resolver_operador_ticket(t_ant, ms_ant, usuarios_map)
                        evidencias.append(_ev(
                            "R7", "TICKET", t_nov["id"],
                            nome_cli(cid),
                            nome_setor(t_ant.get("id_ticket_setor")),
                            nome_assunto(t_ant.get("id_assunto")),
                            op_nome, op_id,
                            _fmt_dt(dt_ant_cri), _fmt_dt(dt_nov_cri),
                            f"Novo atendimento #{t_nov['id']} aberto {diff_h:.1f}h após #{t_ant['id']} ser marcado como Solucionado.",
                            relacionado=f"Ticket anterior #{t_ant['id']}",
                            ticket_id=str(t_ant["id"]),
                        ))
                        break

    # ------------------------------------------------------------------
    # R2 — Fechamento Raso (Aba Mensagens)
    # R5 — Assuntos de INCONFORMIDADES e OCORRÊNCIAS sem resolução
    # R6 — Fila Parada (> 48h) ou Assunto Vazio
    # ------------------------------------------------------------------
    for t in tickets:
        tid = str(t.get("id") or "").strip()
        if not tid:
            continue
        cid = str(t.get("id_cliente") or "").strip()
        aid = str(t.get("id_assunto") or "").strip()
        su_st = str(t.get("su_status") or "").upper()
        dt_cri = _parse_dt(t.get("data_criacao"))
        dt_alt = _parse_dt(t.get("data_ultima_alteracao"))
        ms = msgs_por_ticket.get(tid) or []
        ms_ord = sorted(ms, key=lambda m: str(m.get("data") or ""))
        ult_m = ms_ord[-1] if ms_ord else {}
        ult_txt_raw = " ".join(str(ult_m.get("mensagem") or "").strip().split())
        ult_txt_norm = _norm(ult_txt_raw)
        ult_obs = str(ult_m.get("observacao") or "").strip()
        diag_id = str(ult_m.get("id_su_diagnostico") or t.get("id_su_diagnostico") or "0").strip()
        op_id, op_nome = _resolver_operador_ticket(t, ms_ord, usuarios_map)

        # R5 — Assuntos de INCONFORMIDADES e OCORRÊNCIAS
        if aid in (ASSUNTO_INCONFORMIDADES_ID, ASSUNTO_OCORRENCIAS_ID) and su_st == "S":
            if tid not in msgs_por_ticket:
                continue  # nunca presumir 0 mensagens se a aba Mensagens não foi consultada
            sem_msg = len(ms_ord) == 0 or not ult_txt_norm
            eh_promessa = any(p in ult_txt_norm for p in frases_promessa)
            eh_lote = bool(ult_txt_norm and lote_172_173_msgs.get(ult_txt_norm, 0) >= 2)
            if sem_msg or eh_promessa or eh_lote:
                motivos_r5 = []
                if sem_msg:
                    motivos_r5.append("finalizado com 0 mensagens")
                if eh_promessa:
                    motivos_r5.append("encerrado apenas com promessa vaga")
                if eh_lote:
                    motivos_r5.append(f"texto copiado em lote ({lote_172_173_msgs[ult_txt_norm]}x)")
                evidencias.append(_ev(
                    "R5", "TICKET", tid,
                    nome_cli(cid),
                    nome_setor(t.get("id_ticket_setor")),
                    nome_assunto(aid) or f"Assunto #{aid}",
                    op_nome, op_id,
                    _fmt_dt(dt_cri), _fmt_dt(dt_alt),
                    f"{'; '.join(motivos_r5).capitalize()}. Msg: \"{ult_txt_raw[:120] or '(vazia)'}\"",
                    ticket_id=tid,
                ))
                continue  # evita duplicar o mesmo inconformidade/ocorrência em R2

        # R2 — Fechamento Raso na aba Mensagens
        if su_st == "S" and tid in msgs_por_ticket:
            sem_diag = diag_id in ("", "0")
            sem_obs = not ult_obs
            msg_abertura = " ".join(str(t.get("menssagem") or "").strip().split())
            assunto_norm = _norm(nome_assunto(aid))
            auto_resolutivo = any(
                k in assunto_norm for k in ("reboot", "rede normalizada", "orientacao", "informacao", "2a via", "boleto")
            )
            resolvido_no_ato = bool(
                dt_cri and dt_alt and abs((dt_alt - dt_cri).total_seconds()) <= 180
            )
            # Se teve 0 msgs na aba Mensagens mas já veio resolvido e bem documentado na abertura (ex: #246774), não é R2
            if len(ms_ord) == 0 and len(msg_abertura) >= 80 and (auto_resolutivo or resolvido_no_ato):
                pass
            else:
                bate_frase = bool(ult_txt_norm) and any(
                    ult_txt_norm == fr or ult_txt_norm.startswith(fr + " ") or (len(ult_txt_norm) <= 65 and fr in ult_txt_norm)
                    for fr in frases_rasas
                )
                muito_curta = len(ult_txt_raw) < min_chars_msg
                if len(ms_ord) <= 1 and sem_obs and sem_diag and (not ult_txt_raw or muito_curta or bate_frase):
                    motivo = "0 mensagens na aba Mensagens" if not ms_ord else (
                        f'frase genérica "{ult_txt_raw[:100]}"' if bate_frase else f'mensagem muito curta ({len(ult_txt_raw)} chars): "{ult_txt_raw}"'
                    )
                    evidencias.append(_ev(
                        "R2", "TICKET", tid,
                        nome_cli(cid),
                        nome_setor(t.get("id_ticket_setor")),
                        nome_assunto(aid),
                        op_nome, op_id,
                        _fmt_dt(dt_cri), _fmt_dt(dt_alt),
                        f"Solucionado com {len(ms_ord)} interação(ões), sem observação/diagnóstico: {motivo}.",
                        ticket_id=tid,
                    ))

        # R6 — Fila Parada ou Assunto Vazio
        aberto = su_st in ("N", "P", "EP") or str(t.get("status") or "").upper() in ("T", "A")
        if aberto:
            ref_dt = dt_alt or dt_cri
            if ref_dt:
                horas_parado = (agora_dt - ref_dt).total_seconds() / 3600.0
                if horas_parado >= limite_fila_parada_h:
                    dias = horas_parado / 24.0
                    evidencias.append(_ev(
                        "R6", "TICKET", tid,
                        nome_cli(cid),
                        nome_setor(t.get("id_ticket_setor")),
                        nome_assunto(aid),
                        op_nome, op_id,
                        _fmt_dt(dt_cri), _fmt_dt(dt_alt),
                        f"Atendimento em aberto ({su_st or t.get('status')}) sem movimentação há {dias:.1f} dia(s) ({int(horas_parado)}h).",
                        ticket_id=tid,
                        severidade="ALTA" if dias >= 5 else "MEDIA",
                    ))
        if not aid or aid == "0":
            evidencias.append(_ev(
                "R6", "TICKET", tid,
                nome_cli(cid),
                nome_setor(t.get("id_ticket_setor")),
                "(Sem assunto)",
                op_nome, op_id,
                _fmt_dt(dt_cri), _fmt_dt(dt_alt),
                f"Atendimento sem Assunto preenchido (Título: \"{str(t.get('titulo') or '').strip()[:80]}\").",
                ticket_id=tid,
                severidade="BAIXA",
            ))

    # ------------------------------------------------------------------
    # R3 — Duplicidade de O.S. (EXCLUSIVAMENTE Ordens de Serviço, id_cliente != 0)
    # R4 — Abertura "Só por Abrir" (Sem Triagem / Encerrada rápido)
    # ------------------------------------------------------------------
    os_por_cli_ass: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    os_por_ticket: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    os_dup_ids_contados = set()

    def _op_os(o: Dict[str, Any]) -> Tuple[str, str]:
        oid = str(o.get("id") or "")
        oms = os_msgs_por_id.get(oid) or []
        for m in oms:
            cand = str(m.get("id_operador") or "").strip()
            if cand and cand != "0":
                return cand, usuarios_map.get(cand) or f"Operador #{cand}"
        tk_id = str(o.get("id_ticket") or "").strip()
        if tk_id and tk_id in tickets_by_id:
            return _resolver_operador_ticket(tickets_by_id[tk_id], msgs_por_ticket.get(tk_id) or [], usuarios_map)
        return "", "(Sem operador)"

    for o in ordens_servico:
        oid = str(o.get("id") or "").strip()
        cid = str(o.get("id_cliente") or "").strip()
        aid = str(o.get("id_assunto") or "").strip()
        tk_id = str(o.get("id_ticket") or "").strip()
        if not oid or not cid or cid == "0":
            continue  # Ignora O.S. internas sem cliente (ex: setor 16 / id_cliente=0)
        if aid:
            os_por_cli_ass[(cid, aid)].append(o)
        if tk_id and tk_id != "0":
            os_por_ticket[tk_id].append(o)

        # R4 — Abertura "Só por Abrir"
        msg_os = " ".join(str(o.get("mensagem") or "").strip().split())
        dt_ab = _parse_dt(o.get("data_abertura"))
        dt_fe = _parse_dt(o.get("data_fechamento"))
        st_os = str(o.get("status") or "").upper()
        tk_msgs = msgs_por_ticket.get(tk_id) if (tk_id and tk_id != "0") else None

        motivos_r4 = []
        if len(msg_os) < min_chars_os:
            motivos_r4.append(f'descrição rasa ({len(msg_os)} chars: "{msg_os or "vazia"}")')
        if tk_msgs is not None and len(tk_msgs) == 0:
            motivos_r4.append(f"ticket de origem #{tk_id} tem 0 mensagens de triagem")
        if st_os == "F" and dt_ab and dt_fe:
            dur_min = (dt_fe - dt_ab).total_seconds() / 60.0
            if 0 <= dur_min <= 15 and len(str(o.get("mensagem_resposta") or "").strip()) < 20:
                motivos_r4.append(f"aberta e finalizada em {dur_min:.0f} min sem resposta técnica")

        if motivos_r4:
            op_id, op_nome = _op_os(o)
            evidencias.append(_ev(
                "R4", "OS", oid,
                nome_cli(cid),
                nome_setor(o.get("setor")),
                nome_assunto(aid),
                op_nome, op_id,
                _fmt_dt(dt_ab), _fmt_dt(dt_fe or dt_ab),
                f"O.S. #{oid} aberta sem triagem adequada: {'; '.join(motivos_r4)}.",
                relacionado=f"Ticket #{tk_id}" if (tk_id and tk_id != "0") else "",
                ticket_id=tk_id if (tk_id and tk_id != "0") else "",
            ))

    # R3a — 2+ O.S. para o mesmo (cliente, assunto) dentro da janela
    for (cid, aid), lista in os_por_cli_ass.items():
        if len(lista) < 2:
            continue
        lista_ord = sorted(lista, key=lambda x: _parse_dt(x.get("data_abertura")) or datetime.min)
        for i in range(1, len(lista_ord)):
            o_prev = lista_ord[i - 1]
            o_cur = lista_ord[i]
            dt_prev = _parse_dt(o_prev.get("data_abertura"))
            dt_cur = _parse_dt(o_cur.get("data_abertura"))
            if not (dt_prev and dt_cur):
                continue
            diff_h = (dt_cur - dt_prev).total_seconds() / 3600.0
            if diff_h <= janela_dup_os_h:
                oid_cur = str(o_cur["id"])
                os_dup_ids_contados.add(oid_cur)
                op_id, op_nome = _op_os(o_cur)
                intervalo_txt = f"{int(diff_h * 60)} min" if diff_h < 2 else f"{diff_h:.1f}h"
                if diff_h * 3600 < 120:
                    intervalo_txt = f"{int(diff_h * 3600)} seg"
                evidencias.append(_ev(
                    "R3", "OS", oid_cur,
                    nome_cli(cid),
                    nome_setor(o_cur.get("setor")),
                    nome_assunto(aid),
                    op_nome, op_id,
                    _fmt_dt(dt_cur), _fmt_dt(dt_cur),
                    f"O.S. #{oid_cur} ({o_cur.get('status')}) aberta {intervalo_txt} após O.S. #{o_prev['id']} ({o_prev.get('status')}) para o mesmo cliente e assunto.",
                    relacionado=f"O.S. #{o_prev['id']}",
                    ticket_id=str(o_cur.get("id_ticket") or ""),
                ))

    # R3b — 2+ O.S. vinculadas ao mesmo ticket (caso fora da janela ou assuntos diferentes)
    for tk_id, lista in os_por_ticket.items():
        if len(lista) < 2:
            continue
        lista_ord = sorted(lista, key=lambda x: _parse_dt(x.get("data_abertura")) or datetime.min)
        for o_cur in lista_ord[1:]:
            oid_cur = str(o_cur["id"])
            if oid_cur in os_dup_ids_contados:
                continue
            os_dup_ids_contados.add(oid_cur)
            op_id, op_nome = _op_os(o_cur)
            dt_cur = _parse_dt(o_cur.get("data_abertura"))
            evidencias.append(_ev(
                "R3", "OS", oid_cur,
                nome_cli(o_cur.get("id_cliente")),
                nome_setor(o_cur.get("setor")),
                nome_assunto(o_cur.get("id_assunto")),
                op_nome, op_id,
                _fmt_dt(dt_cur), _fmt_dt(dt_cur),
                f"Múltiplas O.S. ({len(lista)}) abertas a partir do mesmo atendimento #{tk_id} (ex.: #{lista_ord[0]['id']} e #{oid_cur}).",
                relacionado=f"Ticket #{tk_id}",
                ticket_id=tk_id,
            ))

    # Ordena evidências por severidade (ALTA -> MEDIA -> BAIXA) e regra
    sev_ord = {"ALTA": 0, "MEDIA": 1, "BAIXA": 2}
    evidencias.sort(key=lambda e: (sev_ord.get(e["severidade"], 9), e["regra"], e["entidade_id"]))

    # ------------------------------------------------------------------
    # Agregadores (Resumo, Pareto, Ranking por Setor, Ranking por Operador)
    # ------------------------------------------------------------------
    tot_inconf = len(evidencias)
    por_regra_cnt = Counter(e["regra"] for e in evidencias)
    por_sev_cnt = Counter(e["severidade"] for e in evidencias)

    pareto_regras = []
    for cod, meta in REGRAS_META.items():
        qtd = por_regra_cnt.get(cod, 0)
        pareto_regras.append({
            "codigo": cod,
            "nome": meta["nome"],
            "severidade": meta["severidade"],
            "escopo": meta["escopo"],
            "descricao": meta["descricao"],
            "quantidade": qtd,
            "percentual": round((qtd / tot_inconf * 100.0), 1) if tot_inconf else 0.0,
        })
    pareto_regras.sort(key=lambda x: (-x["quantidade"], x["codigo"]))

    setor_acc: Dict[str, Dict[str, Any]] = {}
    op_acc: Dict[str, Dict[str, Any]] = {}
    for e in evidencias:
        st = e["setor"]
        s_it = setor_acc.setdefault(st, {"setor": st, "total": 0, "alta": 0, "regras": Counter()})
        s_it["total"] += 1
        if e["severidade"] == "ALTA":
            s_it["alta"] += 1
        s_it["regras"][e["regra"]] += 1

        op = e["operador"]
        o_it = op_acc.setdefault(op, {"operador": op, "total": 0, "alta": 0, "r2_raso": 0, "r1_sla": 0, "r3_dup_os": 0, "r5_172_173": 0, "regras": Counter()})
        o_it["total"] += 1
        if e["severidade"] == "ALTA":
            o_it["alta"] += 1
        if e["regra"] == "R2":
            o_it["r2_raso"] += 1
        elif e["regra"] == "R1":
            o_it["r1_sla"] += 1
        elif e["regra"] == "R3":
            o_it["r3_dup_os"] += 1
        elif e["regra"] == "R5":
            o_it["r5_172_173"] += 1
        o_it["regras"][e["regra"]] += 1

    por_setor = []
    for s_it in setor_acc.values():
        top_r = s_it["regras"].most_common(1)[0][0] if s_it["regras"] else "—"
        por_setor.append({
            "setor": s_it["setor"],
            "total": s_it["total"],
            "alta": s_it["alta"],
            "principal_regra": f"{top_r} · {REGRAS_META.get(top_r, {}).get('nome', top_r)}",
        })
    por_setor.sort(key=lambda x: (-x["total"], -x["alta"], x["setor"]))

    por_operador = []
    for o_it in op_acc.values():
        top_r = o_it["regras"].most_common(1)[0][0] if o_it["regras"] else "—"
        por_operador.append({
            "operador": o_it["operador"],
            "total": o_it["total"],
            "alta": o_it["alta"],
            "r2_raso": o_it["r2_raso"],
            "r1_sla": o_it["r1_sla"],
            "r3_dup_os": o_it["r3_dup_os"],
            "r5_172_173": o_it["r5_172_173"],
            "principal_regra": top_r,
        })
    por_operador.sort(key=lambda x: (-x["total"], -x["alta"], x["operador"]))

    os_validas = [o for o in ordens_servico if str(o.get("id_cliente") or "").strip() not in ("", "0")]
    resumo = {
        "tickets_analisados": len(tickets),
        "os_analisadas": len(os_validas),
        "total_inconformidades": tot_inconf,
        "duplicidades_os": por_regra_cnt.get("R3", 0),  # SOMENTE O.S.
        "fechamento_raso_e_sla": por_regra_cnt.get("R1", 0) + por_regra_cnt.get("R2", 0),
        "inconf_172_173_sem_resolucao": por_regra_cnt.get("R5", 0),
        "aberturas_sem_triagem": por_regra_cnt.get("R4", 0),
        "fila_parada_e_sem_assunto": por_regra_cnt.get("R6", 0),
        "reabertura_rapida": por_regra_cnt.get("R7", 0),
        "severidade_alta": por_sev_cnt.get("ALTA", 0),
        "severidade_media": por_sev_cnt.get("MEDIA", 0),
        "severidade_baixa": por_sev_cnt.get("BAIXA", 0),
    }

    return {
        "gerado_em": agora_dt.strftime("%d/%m/%Y %H:%M:%S"),
        "resumo": resumo,
        "pareto_regras": pareto_regras,
        "por_setor": por_setor,
        "por_operador": por_operador,
        "evidencias": evidencias,
    }


async def carregar_lookups_ixc(forcar: bool = False) -> Dict[str, Dict[str, str]]:
    """Carrega mapas de setores, assuntos e usuários do IXC com cache de 10 minutos (somente leitura)."""
    now = time.monotonic()
    if not forcar and _LOOKUP_CACHE["setores"] and (now - _LOOKUP_CACHE["ts"]) < 600.0:
        return {
            "setores": dict(_LOOKUP_CACHE["setores"]),
            "assuntos": dict(_LOOKUP_CACHE["assuntos"]),
            "usuarios": dict(_LOOKUP_CACHE["usuarios"]),
        }

    from services.ixc_api import IXCClient
    client = IXCClient()
    setores_raw, assuntos_raw, usuarios_raw = await asyncio.gather(
        client.listar("su_ticket_setor", "id", "0", oper=">", rp=100),
        client.listar("su_oss_assunto", "id", "0", oper=">", rp=500),
        client.listar("usuarios", "id", "0", oper=">", rp=500),
        return_exceptions=True,
    )
    setores = {str(s["id"]): str(s.get("setor") or f"Setor #{s['id']}") for s in (setores_raw if isinstance(setores_raw, list) else []) if s.get("id")}
    assuntos = {str(a["id"]): str(a.get("assunto") or f"Assunto #{a['id']}") for a in (assuntos_raw if isinstance(assuntos_raw, list) else []) if a.get("id")}
    usuarios = {str(u["id"]): str(u.get("nome") or f"Usuário #{u['id']}") for u in (usuarios_raw if isinstance(usuarios_raw, list) else []) if u.get("id")}

    _LOOKUP_CACHE["ts"] = now
    _LOOKUP_CACHE["setores"] = setores
    _LOOKUP_CACHE["assuntos"] = assuntos
    _LOOKUP_CACHE["usuarios"] = usuarios
    return {"setores": setores, "assuntos": assuntos, "usuarios": usuarios}


async def executar_auditoria_ixc(
    *,
    dias: int = 15,
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    setor_id: str = SETOR_MANUTENCOES_ID,
    incluir_172_173: bool = True,
    limite_tickets: int = 250,
    limite_os: int = 300,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Coleta dados reais do IXC (100% somente leitura) e executa o motor de inconformidades."""
    from services.ixc_api import IXCClient
    client = IXCClient()
    lookups = await carregar_lookups_ixc()

    agora = datetime.now()
    dt_ini = _parse_dt(data_inicio) if data_inicio else (agora - timedelta(days=max(1, min(90, int(dias or 15)))))
    dt_fim = _parse_dt(data_fim) if data_fim else agora
    if dt_fim and dt_fim.hour == 0 and dt_fim.minute == 0:
        dt_fim = dt_fim.replace(hour=23, minute=59, second=59)
    ini_sql = dt_ini.strftime("%Y-%m-%d 00:00:00")

    # 1. Coleta tickets do setor (ou todos) + assuntos inconformidade/ocorrência
    tarefas = []
    if setor_id and setor_id not in ("todos", "0", ""):
        tarefas.append(client.listar("su_ticket", "id_ticket_setor", str(setor_id), oper="=", rp=min(400, limite_tickets)))
    else:
        tarefas.append(client.listar("su_ticket", "data_ultima_alteracao", ini_sql, oper=">=", rp=min(400, limite_tickets)))

    if incluir_172_173:
        tarefas.append(client.listar("su_ticket", "id_assunto", ASSUNTO_INCONFORMIDADES_ID, oper="=", rp=80))
        tarefas.append(client.listar("su_ticket", "id_assunto", ASSUNTO_OCORRENCIAS_ID, oper="=", rp=80))

    tarefas.append(client.listar("su_oss_chamado", "data_abertura", ini_sql, oper=">=", rp=min(400, limite_os)))

    resultados = await asyncio.gather(*tarefas, return_exceptions=True)
    ordens_raw = resultados[-1] if isinstance(resultados[-1], list) else []
    tickets_map: Dict[str, Dict[str, Any]] = {}
    for bloco in resultados[:-1]:
        if not isinstance(bloco, list):
            continue
        for t in bloco:
            tid = str(t.get("id") or "").strip()
            if not tid:
                continue
            # Mantém tickets em aberto para R6 ou atualizados/criados no período (e sempre inconformidade/ocorrência)
            dt_ref = _parse_dt(t.get("data_ultima_alteracao")) or _parse_dt(t.get("data_criacao"))
            aberto = str(t.get("su_status") or "").upper() in ("N", "P", "EP")
            eh_172_173 = str(t.get("id_assunto") or "") in (ASSUNTO_INCONFORMIDADES_ID, ASSUNTO_OCORRENCIAS_ID)
            if aberto or eh_172_173 or (dt_ref and dt_ini <= dt_ref <= dt_fim):
                tickets_map[tid] = t

    tickets_list = list(tickets_map.values())

    # Filtra O.S. dentro do intervalo
    ordens_list = []
    for o in ordens_raw:
        dt_ab = _parse_dt(o.get("data_abertura"))
        if dt_ab and dt_ini <= dt_ab <= dt_fim:
            ordens_list.append(o)

    # 2. Coleta aba Mensagens (su_mensagens) em lotes paralelos controlados
    sem = asyncio.Semaphore(10)
    tids_para_msgs = [
        str(t["id"]) for t in tickets_list
        if str(t.get("su_status") or "").upper() == "S"
        or str(t.get("id_assunto") or "") in (ASSUNTO_INCONFORMIDADES_ID, ASSUNTO_OCORRENCIAS_ID)
    ][:400]
    # Inclui tickets vinculados a O.S. para checar R4
    for o in ordens_list:
        tk_o = str(o.get("id_ticket") or "").strip()
        if tk_o and tk_o != "0" and tk_o not in tids_para_msgs and len(tids_para_msgs) < 450:
            tids_para_msgs.append(tk_o)

    async def _fetch_msgs(tid: str) -> Tuple[str, List[Dict[str, Any]]]:
        async with sem:
            try:
                ms = await client.listar("su_mensagens", "id_ticket", tid, oper="=", rp=20)
                return tid, ms if isinstance(ms, list) else []
            except Exception:
                return tid, []

    msgs_res = await asyncio.gather(*[_fetch_msgs(tid) for tid in tids_para_msgs])
    msgs_por_ticket = {tid: ms for tid, ms in msgs_res}

    # 3. Resolve nomes de clientes apenas dos IDs encontrados (em lotes leves)
    cids = sorted({
        str(x.get("id_cliente") or "").strip()
        for x in (tickets_list + ordens_list)
        if str(x.get("id_cliente") or "").strip() not in ("", "0")
    })[:120]

    async def _fetch_cli(cid: str) -> Tuple[str, str]:
        async with sem:
            try:
                r = await client.listar("cliente", "id", cid, oper="=", rp=1)
                if r and isinstance(r, list):
                    return cid, str(r[0].get("razao") or r[0].get("fantasia") or f"Cliente #{cid}")
            except Exception:
                pass
            return cid, f"Cliente #{cid}"

    clis_res = await asyncio.gather(*[_fetch_cli(cid) for cid in cids])
    clientes_map = dict(clis_res)

    resultado = analisar_dados_inconformidades(
        tickets=tickets_list,
        msgs_por_ticket=msgs_por_ticket,
        ordens_servico=ordens_list,
        setores_map=lookups["setores"],
        assuntos_map=lookups["assuntos"],
        usuarios_map=lookups["usuarios"],
        clientes_map=clientes_map,
        params=params,
        agora=agora,
    )
    resultado["filtros"] = {
        "dias": dias,
        "data_inicio": dt_ini.strftime("%Y-%m-%d"),
        "data_fim": dt_fim.strftime("%Y-%m-%d"),
        "setor_id": setor_id,
        "setor_nome": lookups["setores"].get(str(setor_id), "Todos os setores") if setor_id not in ("", "todos", "0") else "Todos os setores",
        "incluir_172_173": incluir_172_173,
    }
    return resultado


async def obter_mensagens_ticket_ixc(ticket_id: str) -> Dict[str, Any]:
    """Busca a linha do tempo completa da aba Mensagens de um atendimento (prova documental)."""
    from services.ixc_api import IXCClient
    client = IXCClient()
    lookups = await carregar_lookups_ixc()
    tk_raw, msgs_raw = await asyncio.gather(
        client.listar("su_ticket", "id", str(ticket_id), oper="=", rp=1),
        client.listar("su_mensagens", "id_ticket", str(ticket_id), oper="=", rp=50),
        return_exceptions=True,
    )
    tk = tk_raw[0] if (isinstance(tk_raw, list) and tk_raw) else {}
    msgs = msgs_raw if isinstance(msgs_raw, list) else []
    msgs_ord = sorted(msgs, key=lambda m: str(m.get("data") or ""))

    mensagens_fmt = []
    for m in msgs_ord:
        op_id = str(m.get("operador") or "").strip()
        mensagens_fmt.append({
            "id": str(m.get("id") or ""),
            "data": str(m.get("data") or "—"),
            "operador_id": op_id,
            "operador": lookups["usuarios"].get(op_id) or (f"Operador #{op_id}" if op_id and op_id != "0" else "(Sem operador)"),
            "mensagem": str(m.get("mensagem") or ""),
            "observacao": str(m.get("observacao") or ""),
            "su_status": str(m.get("su_status") or ""),
            "visibilidade": str(m.get("visibilidade_mensagens") or ""),
            "id_su_diagnostico": str(m.get("id_su_diagnostico") or "0"),
        })

    return {
        "ok": True,
        "ticket": {
            "id": str(tk.get("id") or ticket_id),
            "titulo": str(tk.get("titulo") or ""),
            "setor": lookups["setores"].get(str(tk.get("id_ticket_setor") or ""), "—"),
            "assunto": lookups["assuntos"].get(str(tk.get("id_assunto") or ""), "(Sem assunto)"),
            "su_status": str(tk.get("su_status") or ""),
            "data_criacao": str(tk.get("data_criacao") or ""),
            "data_ultima_alteracao": str(tk.get("data_ultima_alteracao") or ""),
            "mensagem_abertura": str(tk.get("menssagem") or ""),
        },
        "mensagens": mensagens_fmt,
    }


def _csv_safe(val: Any) -> Any:
    """Previne CSV / Formula Injection (OWASP CWE-1236) no Excel/LibreOffice."""
    if val is None:
        return ""
    if isinstance(val, (int, float, bool)):
        return val
    s = str(val)
    if s and (s[0] in ("=", "+", "-", "@", "\t", "\r") or (s.lstrip()[:1] in ("=", "+", "@"))):
        if not re.match(r"^-\d+(?:[.,]\d+)?(?:\s*(?:dBm|%|ms|s|m|km))?$", s.strip(), re.I):
            return "'" + s
    return s


def gerar_csv_inconformidades(resultado: Dict[str, Any]) -> str:
    """Gera CSV UTF-8 com BOM pronto para abrir no Excel com acentuação preservada."""
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\n")
    w.writerow([
        "Regra", "Nome da Regra", "Severidade", "Tipo", "ID",
        "Cliente", "Setor", "Assunto", "Operador Responsável",
        "Data Abertura", "Data Evento", "Relacionado", "Evidência / Mensagem",
    ])
    for e in (resultado.get("evidencias") or []):
        w.writerow([
            _csv_safe(e.get("regra", "")),
            _csv_safe(e.get("regra_nome", "")),
            _csv_safe(e.get("severidade", "")),
            _csv_safe(e.get("tipo_entidade", "")),
            _csv_safe(e.get("entidade_id", "")),
            _csv_safe(e.get("cliente", "")),
            _csv_safe(e.get("setor", "")),
            _csv_safe(e.get("assunto", "")),
            _csv_safe(e.get("operador", "")),
            _csv_safe(e.get("data_abertura", "")),
            _csv_safe(e.get("data_evento", "")),
            _csv_safe(e.get("relacionado", "")),
            _csv_safe(e.get("evidencia", "")),
        ])
    return buf.getvalue()


def gerar_html_relatorio_inconformidades(resultado: Dict[str, Any]) -> str:
    """Gera relatório executivo HTML 100% offline pronto para Ctrl+P -> Salvar como PDF."""
    e_h = lambda v: html.escape(str(v or ""))
    res = resultado.get("resumo") or {}
    flt = resultado.get("filtros") or {}
    pareto = resultado.get("pareto_regras") or []
    ops = (resultado.get("por_operador") or [])[:15]
    evs = (resultado.get("evidencias") or [])[:120]

    pareto_rows = "".join(
        f"<tr><td><b>{e_h(p['codigo'])}</b></td><td>{e_h(p['nome'])}</td><td>{e_h(p['severidade'])}</td>"
        f"<td class='num'><b>{p['quantidade']}</b></td><td class='num'>{p['percentual']}%</td></tr>"
        for p in pareto if p["quantidade"] > 0
    ) or "<tr><td colspan='5'>Nenhuma inconformidade detectada.</td></tr>"

    op_rows = "".join(
        f"<tr><td><b>{e_h(o['operador'])}</b></td><td class='num'><b>{o['total']}</b></td>"
        f"<td class='num'>{o['alta']}</td><td class='num'>{o['r2_raso']}</td>"
        f"<td class='num'>{o['r3_dup_os']}</td><td class='num'>{o['r5_172_173']}</td></tr>"
        for o in ops
    ) or "<tr><td colspan='6'>Sem dados por operador.</td></tr>"

    ev_rows = "".join(
        f"<tr><td><b>{e_h(ev['regra'])}</b></td><td>{e_h(ev['severidade'])}</td>"
        f"<td>{e_h(ev['tipo_entidade'])} #{e_h(ev['entidade_id'])}</td><td>{e_h(ev['cliente'])}</td>"
        f"<td>{e_h(ev['setor'])}</td><td><b>{e_h(ev['operador'])}</b></td>"
        f"<td>{e_h(ev['data_evento'])}</td><td>{e_h(ev['evidencia'])}</td></tr>"
        for ev in evs
    ) or "<tr><td colspan='8'>Nenhuma evidência no período.</td></tr>"

    return f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>Relatório de Inconformidades IXC — ONU Pilot IXC</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;color:#0f172a;background:#fff;margin:24px;font-size:12.5px}}
h1{{margin:0 0 4px;font-size:20px}}
.sub{{color:#475569;margin-bottom:18px}}
.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:20px}}
.card{{border:1px solid #cbd5e1;border-radius:8px;padding:10px 12px;background:#f8fafc}}
.card .lbl{{font-size:11px;color:#475569;text-transform:uppercase;font-weight:700}}
.card .val{{font-size:22px;font-weight:700;margin-top:4px}}
h2{{font-size:15px;margin:20px 0 8px;border-bottom:2px solid #e2e8f0;padding-bottom:4px}}
table{{width:100%;border-collapse:collapse;margin-bottom:16px;font-size:11.5px}}
th{{background:#e2e8f0;text-align:left;padding:7px 8px;border:1px solid #cbd5e1}}
td{{padding:6px 8px;border:1px solid #e2e8f0;vertical-align:top}}
tr:nth-child(even) td{{background:#f8fafc}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}
@media print{{body{{margin:10mm}}.no-print{{display:none}}}}
</style>
</head>
<body>
<h1>Relatório Executivo de Inconformidades — IXC</h1>
<div class="sub">
  Gerado em {e_h(resultado.get('gerado_em'))} · Setor: <b>{e_h(flt.get('setor_nome', 'Manutenções'))}</b> ·
  Período: <b>{e_h(flt.get('data_inicio', '—'))}</b> até <b>{e_h(flt.get('data_fim', '—'))}</b> ·
  Tickets analisados: <b>{res.get('tickets_analisados', 0)}</b> · O.S. analisadas: <b>{res.get('os_analisadas', 0)}</b>
</div>
<div class="cards">
  <div class="card"><div class="lbl">Total Inconformidades</div><div class="val">{res.get('total_inconformidades', 0)}</div></div>
  <div class="card"><div class="lbl">O.S. Duplicadas (Só O.S.)</div><div class="val">{res.get('duplicidades_os', 0)}</div></div>
  <div class="card"><div class="lbl">Fech. Raso / SLA Invertido</div><div class="val">{res.get('fechamento_raso_e_sla', 0)}</div></div>
  <div class="card"><div class="lbl">Inconformidades sem resolução</div><div class="val">{res.get('inconf_172_173_sem_resolucao', 0)}</div></div>
</div>
<h2>1. Pareto de Inconformidades por Regra</h2>
<table><thead><tr><th>Cód.</th><th>Regra</th><th>Severidade</th><th class="num">Qtd</th><th class="num">%</th></tr></thead><tbody>{pareto_rows}</tbody></table>
<h2>2. Ranking por Operador Responsável (via Aba Mensagens)</h2>
<table><thead><tr><th>Operador</th><th class="num">Total</th><th class="num">Alta Sev.</th><th class="num">R2 Raso</th><th class="num">R3 Dup. O.S.</th><th class="num">R5 Inconf.</th></tr></thead><tbody>{op_rows}</tbody></table>
<h2>3. Amostra de Evidências Auditáveis (até 120 registros)</h2>
<table><thead><tr><th>Regra</th><th>Sev.</th><th>Entidade</th><th>Cliente</th><th>Setor</th><th>Operador</th><th>Data</th><th>Evidência</th></tr></thead><tbody>{ev_rows}</tbody></table>
</body>
</html>"""
