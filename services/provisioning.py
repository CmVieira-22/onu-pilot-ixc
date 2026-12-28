import json
import logging
import re
from typing import Any, Dict, List, Optional

from config import settings
from database import panel
from services import error_mapper, executor, planner, rules
from services.ixc_api import IXCClient
from services.resolver import resolver, verificar_ocupante_porta
from services.templates import load_config

logger = logging.getLogger(__name__)
ixc_client = IXCClient()


async def _responder(bot, sol, texto: str):
    if not bot:
        return
    try:
        await bot.send_message(
            chat_id=int(sol["chat_id"]),
            text=texto,
            parse_mode="HTML",
            reply_to_message_id=sol["message_id"],
        )
    except Exception:
        logger.exception("Falha ao responder no grupo")


async def preparar(
    sid: int,
    ator: str = "sistema",
    client: Optional[IXCClient] = None,
    bot=None,
    *,
    forcar_consulta_olt: bool = False,
) -> Dict[str, Any]:
    """(Re)consulta o IXC e grava a análise e plano RPA na solicitação. Somente leitura."""
    sol = await panel.get_solicitacao(sid)
    try:
        try:
            res = await resolver(sol, client=client, forcar_consulta_olt=forcar_consulta_olt)
        except TypeError:
            res = await resolver(sol, client=client)
    except Exception as e:
        logger.exception("Erro na consulta ao IXC")
        res = {
            "candidatos": [],
            "onus_final": [],
            "nivel": "validar",
            "alertas": [f"Erro ao consultar o IXC: {e}"],
        }
    await panel.set_resolucao(sid, res)
    await panel.add_auditoria(
        "CONSULTA_IXC",
        sid,
        ator,
        f"nível={res.get('nivel')}; class={res.get('classificacao')}; alertas={len(res.get('alertas', []))}",
    )

    # Auditoria geográfica silenciosa de fim do dia quando o técnico enviou GPS + CTO
    if sol and isinstance(sol.get("extras"), dict):
        ex_sol = sol["extras"]
        if ex_sol.get("latitude") and ex_sol.get("longitude") and not ex_sol.get("geo_auditoria_id"):
            try:
                from services import geo_cto as _geo_cto
                ctx_p = res.get("contexto_plano") if isinstance(res.get("contexto_plano"), dict) else {}
                cto_ctx = ctx_p.get("cto") if isinstance(ctx_p.get("cto"), dict) else {}
                ixc_cx_id = str(ex_sol.get("id_caixa_operador") or cto_ctx.get("id") or "").strip()
                termo_cto = str(ex_sol.get("cto_operador") or cto_ctx.get("descricao") or sol.get("cto") or "").strip()
                pon_ctx = str(ctx_p.get("pon_id") or "").strip() or None
                if ixc_cx_id or termo_cto:
                    cx_malha = await _geo_cto.localizar_caixa_malha_por_termo(
                        termo_cto,
                        ixc_caixa_id=ixc_cx_id or None,
                        pon_id_olt=pon_ctx,
                    )
                    if cx_malha:
                        os_id = str((res.get("validacao_os") or {}).get("os_encontrada", {}) or {}).strip()
                        os_num = ""
                        if isinstance((res.get("validacao_os") or {}).get("os_encontrada"), dict):
                            os_num = str((res["validacao_os"]["os_encontrada"]).get("id") or "")
                        prec_raw = ex_sol.get("precisao_gps_metros")
                        aud_geo = await _geo_cto.registrar_auditoria_gps(
                            solicitacao_id=sid,
                            os_externa_id=os_num or str(ex_sol.get("id_cliente_msg") or f"SOL-{sid}"),
                            telegram_user_id=int(sol.get("telegram_id") or 0),
                            tecnico_nome=str(sol.get("tecnico_nome") or ator),
                            caixa=cx_malha,
                            lat_tecnico=float(ex_sol["latitude"]),
                            lon_tecnico=float(ex_sol["longitude"]),
                            precisao_gps_metros=float(prec_raw) if prec_raw else None,
                            origem_selecao="TEXTO_AUDITADO",
                        )
                        await panel.atualizar_campos_solicitacao(
                            sid,
                            extras_patch={
                                "geo_auditoria_id": str(aud_geo["auditoria_id"]),
                                "geo_distancia_m": str(aud_geo["distancia_metros"]),
                                "geo_nivel_alerta": str(aud_geo["nivel_alerta"]),
                            },
                        )
            except Exception as exc_geo:
                logger.debug("Auditoria GPS silenciosa ignorada para solicitação #%s: %s", sid, exc_geo)
    validacao_os = res.get("validacao_os") if isinstance(res, dict) else None
    if isinstance(validacao_os, dict) and validacao_os.get("aprovada") is False:
        await panel.add_auditoria(
            "TRAVA_OS_ACIONADA",
            sid,
            ator,
            f"status={validacao_os.get('status')}; {'; '.join(validacao_os.get('motivos') or [])}",
        )
        msg_tec = (validacao_os.get("mensagem_tecnico") or "").strip()
        if bot and msg_tec and sol:
            await _responder(bot, sol, msg_tec)
    return res


def _validar_escolha(sol, escolha: Dict[str, Any]):
    """Retorna (erro, payload_ixc). Usado no fluxo legado quando não há plano RPA estruturado."""
    res = sol.get("resolucao") or {}
    cfg = load_config().get(sol["tipo"], {})
    just = (escolha.get("justificativa") or "").strip()
    if res.get("nivel") != "pronto" and len(just) < 5:
        return "Esta solicitação exige validação: informe uma justificativa (mín. 5 caracteres).", None

    id_fibra = str(escolha.get("id_fibra") or "")
    ids_validos = {str(f["id"]) for c in res.get("candidatos", []) for f in c.get("fibras", [])}
    ids_validos |= {str(o["id"]) for o in res.get("onus_final", [])}
    if id_fibra and ids_validos and id_fibra not in ids_validos:
        return "ONU escolhida não pertence à análise desta solicitação.", None

    payload: Dict[str, Any] = {}
    caixa = str(escolha.get("id_caixa_ftth") or "").strip()
    if caixa:
        if not caixa.isdigit():
            return "ID da caixa FTTH deve ser numérico.", None
        if not sol.get("porta"):
            return "Solicitação sem porta para gravar na caixa.", None
        payload["id_caixa_ftth"] = caixa
        payload["ftth_porta"] = str(int(sol["porta"]))
    mac_novo = str(escolha.get("mac_novo") or "").strip()
    if mac_novo:
        if cfg.get("acao") != "trocar_onu":
            return "Troca de MAC só se aplica a 'Troca de equipamento'.", None
        if mac_novo not in {str(o["mac"]) for o in res.get("onus_final", [])}:
            return "MAC escolhido não está entre as ONUs encontradas.", None
        payload["mac"] = mac_novo
    if payload and not id_fibra:
        return "Selecione o registro de ONU do cliente que será atualizado.", None
    return None, payload


def _formatar_msg_diagnostico_telegram(
    sol: Dict[str, Any],
    plano: Dict[str, Any],
    exec_res: Dict[str, Any],
    operador: str,
    retomada: bool = False,
) -> str:
    """Formata resposta resumida com Mini Diagnóstico para o Telegram."""
    rotulo = load_config().get(sol["tipo"], {}).get("rotulo", sol["tipo"])
    diag = exec_res.get("diagnostico") if isinstance(exec_res.get("diagnostico"), dict) else {}
    diag_linhas = []

    if diag.get("sinal_rx") or diag.get("ip_recebido") or diag.get("run_state"):
        olt_parts = [x for x in (
            diag.get("run_state"),
            f"ONT #{diag['onu_id']}" if diag.get("onu_id") else "",
            diag.get("fsp"),
            f"{diag['distancia_m']}m" if diag.get("distancia_m") else "",
        ) if x]
        if olt_parts:
            diag_linhas.append(f"• <b>OLT:</b> {' · '.join(olt_parts)}")
        rx_lbl = f" ({diag['nivel_sinal']})" if diag.get("nivel_sinal") else ""
        tx_val = diag.get("tx_olt") or diag.get("sinal_tx")
        sinal_parts = []
        if diag.get("sinal_rx"):
            sinal_parts.append(f"RX {diag['sinal_rx']} dBm{rx_lbl}")
        if tx_val:
            sinal_parts.append(f"TX {tx_val} dBm")
        if sinal_parts:
            diag_linhas.append(f"• <b>Sinal:</b> {' · '.join(sinal_parts)}")
        if diag.get("ip_recebido") or diag.get("online"):
            ip_str = diag.get("ip_recebido") or "aguardando"
            bloq_tag = " <i>(IP de bloqueio/aviso)</i>" if diag.get("ip_bloqueio") else ""
            on_str = "Online" if str(diag.get("online") or "").upper() == "S" else "Offline"
            diag_linhas.append(f"• <b>Login:</b> {on_str} · IP <code>{ip_str}</code>{bloq_tag}")
        if diag.get("mac_router"):
            diag_linhas.append(f"• <b>MAC Roteador:</b> <code>{diag['mac_router']}</code>")
    else:
        for p_item in (plano.get("passos") or []):
            if p_item.get("codigo") == "VALIDAR_POTENCIA" and p_item.get("detalhe"):
                diag_linhas.append(f"• {p_item['detalhe']}")
                break

    tem_comodato = sol.get("tipo") == "troca_equipamento" or any(
        p.get("codigo") == "LEMBRETE_COMODATO" for p in (plano.get("passos") or [])
    )
    if tem_comodato:
        diag_linhas.append("• <b>Comodato:</b> conferir atualização do equipamento no contrato.")

    cto_efetiva = diag.get("cto_label") or sol.get("cto") or "—"
    porta_efetiva = diag.get("porta") or sol.get("porta") or "—"
    pot_info = ("\n\n🩺 <b>Mini Diagnóstico:</b>\n" + "\n".join(diag_linhas)) if diag_linhas else ""
    modo_tag = "🧪 [SIMULAÇÃO] " if settings.IXC_DRY_RUN else ""
    verbo = "retomada e concluída" if retomada else "concluída"
    acao_op = "Retomado" if retomada else "Executado"
    return (
        f"{modo_tag}✅ <b>{rotulo} {verbo}</b> — {sol['nome_cliente']}\n"
        f"CTO {cto_efetiva} / Porta {porta_efetiva} / GPON {sol.get('mac4') or '—'}"
        f"{pot_info}\n\n"
        f"<i>{acao_op} por {operador}</i>"
    )


async def aprovar(
    bot,
    sid: int,
    operador: str,
    escolha: Dict[str, Any] | None = None,
    client: Optional[IXCClient] = None,
) -> dict:
    escolha = escolha or {}
    sol = await panel.get_solicitacao(sid)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada"}
    if sol["status"] not in ("PENDENTE", "PLANEJADA"):
        return {"ok": False, "erro": f"Solicitação já decidida (status: {sol['status']})"}
    if not sol.get("resolucao"):
        await preparar(sid, client=client)
        sol = await panel.get_solicitacao(sid)

    res_obj = sol.get("resolucao") or {}
    plano = res_obj.get("plano") if isinstance(res_obj, dict) else None
    extras_sol = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}

    # Bloqueia execução se Revisão Assistida ainda estiver ativa sem os dados obrigatórios preenchidos
    if str(extras_sol.get("revisao_assistida") or "") in ("1", "true", "True"):
        faltantes_rev = _calcular_campos_obrigatorios_faltantes(sol, escolha=escolha)
        if faltantes_rev or str(extras_sol.get("campos_faltando_msg") or "").strip():
            detalhe_falt = ", ".join(faltantes_rev) if faltantes_rev else str(extras_sol.get("campos_faltando_msg") or "")
            return {
                "ok": False,
                "status": "REVISAO_ASSISTIDA",
                "erro": (
                    f"Solicitação em Revisão Assistida com campos obrigatórios pendentes ({detalhe_falt}). "
                    "Complete os dados e clique em 'Salvar & Reprocessar no IXC' antes de executar."
                ),
            }

    # Se possui plano RPA estruturado com passos e não é chamada legada sem plano
    if isinstance(plano, dict) and isinstance(plano.get("passos"), list) and plano.get("passos"):
        classificacao = plano.get("classificacao")
        if classificacao in ("MANUAL", "BLOQUEADO"):
            motivo = (
                "Solicitação classificada como MANUAL (PPPOE-ASSISTIDO: PPPoE/não-IPoE). Utilize 'Marcar como concluído manualmente'."
                if classificacao == "MANUAL"
                else f"Solicitação BLOQUEADA: {'; '.join(plano.get('motivos_bloqueio') or ['Verifique bloqueios'])}"
            )
            return {"ok": False, "status": classificacao, "erro": motivo}

        if plano.get("papel_mac") == "ANTIGA_JA_CADASTRADA":
            return {
                "ok": False,
                "status": "REQUER_ESCOLHA",
                "erro": (
                    "Possível inversão de GPON: o MAC informado pertence à ONU antiga já cadastrada. "
                    "Selecione a ONU nova ou corrija o GPON no painel antes de executar."
                ),
            }

        if plano.get("onu_antiga_origem") in ("multiplas_pendente", "escolha_obrigatoria", "exigida_telegram") and not escolha.get("id_fibra_antiga"):
            return {
                "ok": False,
                "status": "REQUER_ESCOLHA",
                "erro": "Confirme ou selecione no painel qual ONU antiga será substituída antes de executar.",
            }

        # Bloqueia execução antes de dar claim se CTO/Porta obrigatórias estiverem pendentes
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
            }

        # Valida confirmações destrutivas antes de dar claim no status
        confirmar_todos = bool(escolha.get("confirmar_destrutivos"))
        confirmados = set(escolha.get("confirmacoes") or [])
        faltando_confirmar = [
            p["codigo"]
            for p in plano.get("passos", [])
            if p.get("destrutivo")
            and p.get("status") not in ("CONCLUIDO", "JA_APLICADA")
            and not confirmar_todos
            and p["codigo"] not in confirmados
        ]
        if faltando_confirmar:
            return {
                "ok": False,
                "status": "CONFIRMACAO_PENDENTE",
                "erro": f"Confirme as ações destrutivas antes de executar: {', '.join(faltando_confirmar)}",
                "faltando_confirmar": faltando_confirmar,
            }

        if not await panel.claim_solicitacao(sid, ("PENDENTE", "PLANEJADA"), "PROCESSANDO", operador):
            return {"ok": False, "erro": "Solicitação já decidida por outro operador"}

        await panel.add_auditoria(
            "APROVADA",
            sid,
            operador,
            json.dumps({"classificacao": classificacao, "escolha": escolha}, ensure_ascii=False),
            modo="SIMULADO" if settings.IXC_DRY_RUN else "REAL",
        )
        exec_res = await executor.executar_plano(
            sid, sol, plano, escolha, operador, client=client or ixc_client
        )
        if isinstance(res_obj, dict) and exec_res.get("diagnostico"):
            res_obj["plano"] = plano
            res_obj["diagnostico"] = exec_res["diagnostico"]
            await panel.set_resolucao(sid, res_obj)
        if exec_res.get("ok"):
            await _responder(
                bot,
                sol,
                _formatar_msg_diagnostico_telegram(sol, plano, exec_res, operador, retomada=False),
            )
        else:
            await _responder(
                bot,
                sol,
                error_mapper.mensagem_telegram(sid, exec_res.get("erro"), "Falha parcial na solicitação"),
            )
        return exec_res

    # Fluxo legado (compatibilidade quando resolucao não possui plano RPA)
    erro, payload = _validar_escolha(sol, escolha)
    if erro:
        return {"ok": False, "erro": erro}
    if not await panel.claim_pendente(sid, "PROCESSANDO", operador):
        return {"ok": False, "erro": "Solicitação já decidida por outro operador"}

    await panel.add_auditoria(
        "APROVADA",
        sid,
        operador,
        json.dumps({"nivel": (sol["resolucao"] or {}).get("nivel"), "escolha": escolha}, ensure_ascii=False),
    )
    try:
        cli = client or ixc_client
        if payload:
            r = await cli.atualizar_fibra(escolha["id_fibra"], payload)
            if r.get("type") != "success":
                return await _falha(bot, sol, "FALHA_IXC", str(r.get("message") or r))
            resumo = ("[SIMULAÇÃO] " if r.get("dry_run") else "") + f"Atualizado no IXC: {payload}"
        else:
            resumo = "Validada pelo operador (nenhuma alteração enviada ao IXC)."
        await panel.finalizar_solicitacao(sid, "SUCESSO", resumo)
        await panel.add_auditoria("EXECUTADA", sid, operador, resumo)
        await _responder(
            bot,
            sol,
            (
                f"✅ <b>{load_config()[sol['tipo']]['rotulo']} validada</b> — {sol['nome_cliente']}\n"
                f"CTO {sol['cto'] or '—'} / Porta {sol['porta'] or '—'} / GPON {sol['mac4'] or '—'}\n"
                f"<i>Validado por {operador}</i>"
            ),
        )
        return {"ok": True, "resultado": resumo}
    except Exception as e:
        logger.exception("Erro ao executar ação")
        return await _falha(bot, sol, "EXCECAO", str(e))


async def retomar(
    bot,
    sid: int,
    operador: str,
    escolha: Dict[str, Any] | None = None,
    client: Optional[IXCClient] = None,
) -> dict:
    """Retoma uma solicitação em estado FALHA_PARCIAL pulando os passos já concluídos."""
    escolha = escolha or {}
    sol = await panel.get_solicitacao(sid)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada"}
    if sol["status"] != "FALHA_PARCIAL":
        return {"ok": False, "erro": f"Apenas solicitações em FALHA_PARCIAL podem ser retomadas (status atual: {sol['status']})"}

    res_obj = sol.get("resolucao") or {}
    plano = (res_obj.get("plano") if isinstance(res_obj, dict) else None) or sol.get("plano")
    if not isinstance(plano, dict) or not plano.get("passos"):
        return {"ok": False, "erro": "Solicitação não possui plano RPA para retomada"}

    if not await panel.claim_solicitacao(sid, ("FALHA_PARCIAL",), "PROCESSANDO", operador):
        return {"ok": False, "erro": "Solicitação já está sendo retomada por outro operador"}

    await panel.add_auditoria(
        "RETOMADA",
        sid,
        operador,
        json.dumps({"escolha": escolha}, ensure_ascii=False),
        modo="SIMULADO" if settings.IXC_DRY_RUN else "REAL",
    )
    # Na retomada, confirmações destrutivas já aprovadas anteriormente permanecem válidas
    escolha_retomada = {"confirmar_destrutivos": True, **escolha}
    exec_res = await executor.executar_plano(
        sid, sol, plano, escolha_retomada, operador, client=client or ixc_client
    )
    if isinstance(res_obj, dict) and exec_res.get("diagnostico"):
        res_obj["plano"] = plano
        res_obj["diagnostico"] = exec_res["diagnostico"]
        await panel.set_resolucao(sid, res_obj)
    if exec_res.get("ok"):
        await _responder(
            bot,
            sol,
            _formatar_msg_diagnostico_telegram(sol, plano, exec_res, operador, retomada=True),
        )
    return exec_res


async def marcar_manual(
    bot,
    sid: int,
    operador: str,
    observacao: str = "",
) -> dict:
    """Finaliza uma solicitação MANUAL (ex.: PPPoE - PPPOE-ASSISTIDO) sem realizar nenhuma escrita no IXC."""
    sol = await panel.get_solicitacao(sid)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada"}
    if not await panel.claim_solicitacao(
        sid, ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"), "PROCESSANDO", operador
    ):
        return {"ok": False, "erro": f"Solicitação já decidida (status: {sol['status']})"}

    obs_limpa = (observacao or "").strip()
    resumo = f"Concluído manualmente pelo operador {operador} (PPPOE-ASSISTIDO: zero escritas automáticas no IXC)"
    if obs_limpa:
        resumo += f" — Obs: {obs_limpa}"

    res_obj = sol.get("resolucao") or {}
    plano = res_obj.get("plano") if isinstance(res_obj, dict) else None
    cola = plano.get("cola_manual") if isinstance(plano, dict) else None

    await panel.finalizar_solicitacao(sid, "SUCESSO", resumo)
    await panel.add_auditoria(
        "MANUAL_CONCLUIDO",
        sid,
        operador,
        resumo,
        antes={"classificacao": (plano or {}).get("classificacao", "MANUAL")},
        depois={"status": "SUCESSO", "cola_manual": cola, "observacao": obs_limpa},
        modo="MANUAL",
    )
    rotulo = load_config().get(sol["tipo"], {}).get("rotulo", sol["tipo"])
    await _responder(
        bot,
        sol,
        (
            f"✅ <b>{rotulo} concluída manualmente</b> — {sol['nome_cliente']}\n"
            f"CTO {sol['cto'] or '—'} / Porta {sol['porta'] or '—'} / GPON {sol['mac4'] or '—'}\n"
            f"<i>Concluído por {operador}</i>"
        ),
    )
    return {"ok": True, "status": "SUCESSO", "modo": "MANUAL", "resultado": resumo}


async def _falha(bot, sol, status: str, msg: str) -> dict:
    await panel.finalizar_solicitacao(sol["id"], status, msg)
    await panel.add_auditoria("FALHA", sol["id"], "sistema", msg)
    await _responder(bot, sol, error_mapper.mensagem_telegram(sol["id"], msg))
    return {"ok": False, "erro": msg}


async def definir_autenticacao(
    sid: int,
    autenticacao: str,
    operador: str,
    client: Optional[IXCClient] = None,
) -> dict:
    """Permite ao operador definir explicitamente IPoE ou PPPoE e recalcula VLAN/plano imediatamente."""
    auth_norm = rules.normalizar_autenticacao(autenticacao)
    if auth_norm not in ("IPoE", "PPPoE"):
        return {"ok": False, "erro": f"Autenticação inválida: '{autenticacao}'. Escolha IPoE ou PPPoE."}

    sol = await panel.get_solicitacao(sid)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada"}
    if sol["status"] not in ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"):
        return {"ok": False, "erro": f"Não é possível alterar autenticação no status '{sol['status']}'."}

    res_atual = sol.get("resolucao") if isinstance(sol.get("resolucao"), dict) else {}
    auth_anterior = (
        res_atual.get("autenticacao")
        or (res_atual.get("plano") or {}).get("autenticacao")
        or (sol.get("extras") or {}).get("autenticacao_operador")
        or "indefinida"
    )

    novos_extras = await panel.atualizar_extras_solicitacao(sid, {"autenticacao_operador": auth_norm})
    sol["extras"] = novos_extras

    # Recalcula instantaneamente a partir do contexto já consultado (sem travar esperando nova consulta IXC)
    if res_atual:
        ctx = dict(res_atual.get("contexto_plano") or {})
        if not ctx:
            ctx = {
                "candidatos": res_atual.get("candidatos") or [],
                "onus_candidatas": res_atual.get("onus_final") or [],
                "pop": res_atual.get("pop") or (res_atual.get("plano") or {}).get("pop"),
                "olt": res_atual.get("olt") or (res_atual.get("plano") or {}).get("olt"),
            }
        ctx["autenticacao"] = auth_norm
        plano = planner.gerar_plano(sol, ctx)

        nivel = (
            "pronto"
            if plano.get("classificacao") == "AUTOMATICO_COM_CONFIRMACAO"
            else "validar"
        )
        res_nova = dict(res_atual)
        res_nova["plano"] = plano
        res_nova["classificacao"] = plano.get("classificacao")
        res_nova["nivel"] = nivel
        res_nova["autenticacao"] = auth_norm
        res_nova["autenticacao_origem"] = "operador"
        res_nova["pop"] = plano.get("pop") or res_nova.get("pop")
        res_nova["olt"] = plano.get("olt") or res_nova.get("olt")
        res_nova["contexto_plano"] = ctx
        await panel.set_resolucao(sid, res_nova)
    else:
        res_nova = await preparar(sid, ator=operador, client=client)
        plano = res_nova.get("plano") or {}

    await panel.add_auditoria(
        "DEFINIR_AUTENTICACAO",
        sid,
        operador,
        f"Autenticação definida pelo operador: {auth_anterior} → {auth_norm} (VLAN={plano.get('vlan') or '—'}, Perfil={plano.get('perfil') or '—'}, class={plano.get('classificacao')})",
        antes={"autenticacao": auth_anterior},
        depois={
            "autenticacao": auth_norm,
            "vlan": plano.get("vlan"),
            "perfil": plano.get("perfil"),
            "classificacao": plano.get("classificacao"),
        },
        modo="MANUAL" if auth_norm == "PPPoE" else ("SIMULADO" if settings.IXC_DRY_RUN else "REAL"),
    )
    return {
        "ok": True,
        "autenticacao": auth_norm,
        "classificacao": plano.get("classificacao"),
        "vlan": plano.get("vlan"),
        "perfil": plano.get("perfil"),
    }


async def definir_contrato(
    sid: int,
    id_contrato: str,
    operador: str,
    client: Optional[IXCClient] = None,
) -> Dict[str, Any]:
    """
    Permite ao operador escolher/validar qual contrato do cliente será configurado
    quando há múltiplos contratos, recalculando imediatamente o plano RPA e login.
    """
    id_ctr_str = str(id_contrato or "").strip()
    if not id_ctr_str:
        return {"ok": False, "erro": "Informe o ID do contrato."}

    sol = await panel.get_solicitacao(sid)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada."}
    if sol["status"] not in ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"):
        return {"ok": False, "erro": f"Solicitação não pode ser alterada (status: {sol['status']})."}

    res_atual = sol.get("resolucao") if isinstance(sol.get("resolucao"), dict) else {}
    contratos_disp = []
    for c in (res_atual.get("candidatos") or []):
        contratos_disp.extend(c.get("contratos") or [])
    if contratos_disp and id_ctr_str not in {str(k.get("id")) for k in contratos_disp}:
        return {"ok": False, "erro": f"Contrato #{id_ctr_str} não pertence aos contratos encontrados para esta solicitação."}

    novos_extras = await panel.atualizar_extras_solicitacao(sid, {"id_contrato_operador": id_ctr_str})
    sol["extras"] = novos_extras

    if res_atual:
        ctx = dict(res_atual.get("contexto_plano") or {})
        if not ctx:
            ctx = {
                "candidatos": res_atual.get("candidatos") or [],
                "onus_candidatas": res_atual.get("onus_final") or [],
                "pop": res_atual.get("pop") or (res_atual.get("plano") or {}).get("pop"),
                "olt": res_atual.get("olt") or (res_atual.get("plano") or {}).get("olt"),
                "validacao_os": res_atual.get("validacao_os"),
            }
        ctx.pop("contrato", None)
        ctx.pop("login", None)
        ctx["id_contrato_operador"] = id_ctr_str
        plano = planner.gerar_plano(sol, ctx)

        nivel = (
            "pronto"
            if plano.get("classificacao") == "AUTOMATICO_COM_CONFIRMACAO"
            else "validar"
        )
        res_nova = dict(res_atual)
        res_nova["plano"] = plano
        res_nova["classificacao"] = plano.get("classificacao")
        res_nova["nivel"] = nivel
        res_nova["contexto_plano"] = ctx
        await panel.set_resolucao(sid, res_nova)
    else:
        res_nova = await preparar(sid, ator=operador, client=client)
        plano = res_nova.get("plano") or {}

    await panel.add_auditoria(
        "CONTRATO_DEFINIDO",
        sid,
        operador,
        f"Contrato #{id_ctr_str} selecionado/validado pelo operador (class={plano.get('classificacao')})",
        depois={"id_contrato": id_ctr_str, "classificacao": plano.get("classificacao")},
        modo="SIMULADO" if settings.IXC_DRY_RUN else "REAL",
    )
    return {
        "ok": True,
        "id_contrato": id_ctr_str,
        "classificacao": plano.get("classificacao"),
        "contrato_validado": plano.get("contrato_validado", True),
    }


async def definir_caixa_porta(
    bot,
    sid: int,
    operador: str,
    id_caixa_ftth: str = "",
    cto_descricao: str = "",
    porta: str = "",
    client: Optional[IXCClient] = None,
) -> Dict[str, Any]:
    """
    Permite ao operador definir ou sobrescrever a Caixa de Atendimento (CTO) e/ou Porta
    no painel (essencial para Mudança de Endereço e Troca de Equipamento com mudança de CTO/Porta).
    Persiste em `extras`, re-verifica ocupante na porta alvo, recalcula o plano RPA e audita.
    """
    id_caixa_in = str(id_caixa_ftth or "").strip()
    cto_desc_in = str(cto_descricao or "").strip()
    porta_in = str(porta or "").strip()
    if not id_caixa_in and not cto_desc_in and not porta_in:
        return {"ok": False, "erro": "Informe a Caixa de Atendimento (CTO) e/ou a Porta."}
    if id_caixa_in and not id_caixa_in.isdigit():
        return {"ok": False, "erro": "ID da Caixa de Atendimento (CTO) deve ser numérico."}

    sol = await panel.get_solicitacao(sid)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada."}
    if sol["status"] not in ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"):
        return {"ok": False, "erro": f"Solicitação não pode ser alterada (status: {sol['status']})."}

    res_atual = sol.get("resolucao") if isinstance(sol.get("resolucao"), dict) else {}
    extras_atuais = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}
    ctx_atual = dict(res_atual.get("contexto_plano") or {})
    ixc_cli = client or ixc_client

    antes_caixa = {
        "id_caixa_ftth": extras_atuais.get("id_caixa_operador") or ((ctx_atual.get("cto") or {}).get("id") if isinstance(ctx_atual.get("cto"), dict) else ""),
        "cto_descricao": extras_atuais.get("cto_operador") or ((ctx_atual.get("cto") or {}).get("descricao") if isinstance(ctx_atual.get("cto"), dict) else sol.get("cto") or ""),
        "porta": extras_atuais.get("porta_operador") or sol.get("porta") or "",
    }

    desc_mudou = bool(
        cto_desc_in
        and cto_desc_in.lower() != str(antes_caixa["cto_descricao"] or "").strip().lower()
    )
    if id_caixa_in:
        id_caixa_final = id_caixa_in
    elif desc_mudou:
        # Nova descrição informada sem ID: não herda ID obsoleto da caixa anterior
        id_caixa_final = ""
    else:
        id_caixa_final = str(antes_caixa["id_caixa_ftth"] or "").strip()
    cto_desc_final = cto_desc_in or str(antes_caixa["cto_descricao"] or "").strip()
    porta_raw = porta_in or str(antes_caixa["porta"] or "").strip()
    porta_final = str(int(porta_raw)) if porta_raw.isdigit() else porta_raw
    candidatas_resolvidas: Optional[list] = None

    # Enriquece descrição pelo ID ou tenta resolver ID pela descrição (best-effort sem bloquear se IXC indisponível)
    if id_caixa_in and not cto_desc_in:
        desc_encontrada = ""
        for cx in (ctx_atual.get("ctos_candidatas") or []):
            if str(cx.get("id") or "") == id_caixa_in:
                desc_encontrada = str(cx.get("descricao") or cx.get("nome") or "").strip()
                break
        if not desc_encontrada and hasattr(ixc_cli, "buscar_caixa_ftth"):
            try:
                cx_ixc = await ixc_cli.buscar_caixa_ftth(id_caixa_in)
                if isinstance(cx_ixc, dict):
                    desc_encontrada = str(cx_ixc.get("descricao") or cx_ixc.get("nome") or "").strip()
            except Exception:
                pass
        if not desc_encontrada and hasattr(ixc_cli, "listar_caixas_ftth"):
            try:
                cxs = await ixc_cli.listar_caixas_ftth(id_caixa_in) or []
                for cx in cxs:
                    if str(cx.get("id") or "") == id_caixa_in:
                        desc_encontrada = str(cx.get("descricao") or cx.get("nome") or "").strip()
                        break
            except Exception:
                pass
        cto_desc_final = desc_encontrada or id_caixa_in
    elif not id_caixa_final and cto_desc_in and hasattr(ixc_cli, "listar_caixas_ftth"):
        try:
            cxs = await ixc_cli.listar_caixas_ftth(cto_desc_in) or []
            pon_id_ctx = ctx_atual.get("pon_id")
            exatas = [
                cx for cx in cxs
                if str(cx.get("descricao") or cx.get("nome") or "").strip().lower() == cto_desc_in.lower()
            ]
            filtradas = exatas or rules.validar_cto_por_pon_id(cxs, cto_desc_in, pon_id_ctx) or [
                cx for cx in cxs
                if cto_desc_in.lower() in str(cx.get("descricao") or cx.get("nome") or "").strip().lower()
            ]
            if len(filtradas) == 1:
                id_caixa_final = str(filtradas[0].get("id") or "").strip()
                cto_desc_final = str(filtradas[0].get("descricao") or filtradas[0].get("nome") or cto_desc_in).strip()
            elif filtradas:
                candidatas_resolvidas = filtradas
        except Exception:
            pass

    patch_extras: Dict[str, Any] = {}
    if id_caixa_final:
        patch_extras["id_caixa_operador"] = id_caixa_final
    elif desc_mudou:
        patch_extras["id_caixa_operador"] = ""
    if cto_desc_final:
        patch_extras["cto_operador"] = cto_desc_final
    if porta_final:
        patch_extras["porta_operador"] = porta_final

    novos_extras = await panel.atualizar_extras_solicitacao(sid, patch_extras)
    sol["extras"] = novos_extras
    if cto_desc_final:
        sol["cto"] = cto_desc_final
    if porta_final:
        sol["porta"] = porta_final

    # Re-verifica ocupante na nova CTO/porta
    cands = ctx_atual.get("candidatos") or res_atual.get("candidatos") or []
    id_cli_sol = str(cands[0].get("id_cliente") or cands[0].get("id") or "") if len(cands) == 1 and isinstance(cands[0], dict) else ""
    ocupante = await verificar_ocupante_porta(ixc_cli, id_caixa_final, porta_final, id_cli_sol)

    if res_atual:
        ctx = dict(ctx_atual)
        if not ctx:
            ctx = {
                "candidatos": res_atual.get("candidatos") or [],
                "onus_candidatas": res_atual.get("onus_final") or [],
                "pop": res_atual.get("pop") or (res_atual.get("plano") or {}).get("pop"),
                "olt": res_atual.get("olt") or (res_atual.get("plano") or {}).get("olt"),
                "validacao_os": res_atual.get("validacao_os"),
            }
        if id_caixa_final:
            cto_obj = {"id": id_caixa_final, "descricao": cto_desc_final or id_caixa_final}
            ctx["cto"] = cto_obj
            ctx["ctos_candidatas"] = [cto_obj]
            ctx["id_caixa_operador"] = id_caixa_final
        elif desc_mudou:
            ctx["cto"] = None
            ctx["ctos_candidatas"] = candidatas_resolvidas or []
            ctx.pop("id_caixa_operador", None)
        if cto_desc_final:
            ctx["cto_operador"] = cto_desc_final
        if porta_final:
            ctx["porta_operador"] = porta_final
        ctx["ocupante"] = ocupante

        plano = planner.gerar_plano(sol, ctx)
        validacao_os = res_atual.get("validacao_os") or {}
        if plano.get("classificacao") in ("MANUAL", "BLOQUEADO", "REQUER_ESCOLHA") or validacao_os.get("aprovada") is False:
            nivel = "validar"
        else:
            nivel = "pronto" if plano.get("classificacao") == "AUTOMATICO_COM_CONFIRMACAO" else "validar"

        res_nova = dict(res_atual)
        res_nova["plano"] = plano
        res_nova["classificacao"] = plano.get("classificacao")
        res_nova["nivel"] = nivel
        res_nova["contexto_plano"] = ctx
        # Atualiza alertas mantendo alertas não-CTO de resolução e incorporando os novos do plano
        alertas_atuais = [
            a for a in (res_atual.get("alertas") or [])
            if "CTO" not in a and "Porta" not in a and "Caixa de Atendimento" not in a
        ]
        for al in (plano.get("alertas") or []):
            if al not in alertas_atuais:
                alertas_atuais.append(al)
        res_nova["alertas"] = alertas_atuais
        await panel.set_resolucao(sid, res_nova)
    else:
        res_nova = await preparar(sid, ator=operador, client=ixc_cli)
        plano = res_nova.get("plano") or {}
        nivel = res_nova.get("nivel") or "validar"

    depois_caixa = {
        "id_caixa_ftth": id_caixa_final,
        "cto_descricao": cto_desc_final,
        "porta": porta_final,
        "ocupante": ocupante,
        "classificacao": plano.get("classificacao"),
    }
    await panel.add_auditoria(
        "DEFINIR_CAIXA_PORTA",
        sid,
        operador,
        f"Caixa/Porta definida pelo operador: CTO {cto_desc_final or id_caixa_final or '—'} (ID {id_caixa_final or '—'}) / Porta {porta_final or '—'} (class={plano.get('classificacao')})",
        antes=antes_caixa,
        depois=depois_caixa,
        modo="SIMULADO" if settings.IXC_DRY_RUN else "REAL",
    )
    return {
        "ok": True,
        "id_caixa_ftth": id_caixa_final,
        "cto_descricao": cto_desc_final,
        "porta": porta_final,
        "ocupante": ocupante,
        "classificacao": plano.get("classificacao"),
        "nivel": nivel,
        "plano": plano,
    }


def _obter_politicas_seguras() -> Dict[str, Any]:
    defaults = {
        "onu_antiga_ausente": "inferir_ixc_confirmar",
        "incompleta_para_fila_assistida": True,
        "detectar_intencao_composta": True,
        "usar_id_cliente_topo": True,
        "limiar_ocorrencias_proposta": 2,
        "gatilhos_troca_ont_observacao": [],
    }
    try:
        pol = getattr(rules, "get_politicas_operacionais", lambda: dict(defaults))()
        if isinstance(pol, dict):
            return {**defaults, **pol}
    except Exception:
        pass
    return defaults


def _calcular_campos_obrigatorios_faltantes(
    sol: Dict[str, Any],
    escolha: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Verifica quais campos operacionais obrigatórios ainda estão ausentes na solicitação."""
    escolha = escolha or {}
    tipo = str(sol.get("tipo") or "instalacao")
    cfg = load_config().get(tipo, {})
    obrig_cfg = list(cfg.get("campos_obrigatorios") or [])
    extras = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}
    pol = _obter_politicas_seguras()

    faltantes: List[str] = []
    tem_cliente = bool(
        str(sol.get("nome_cliente") or "").strip()
        or (pol.get("usar_id_cliente_topo", True) and str(extras.get("id_cliente_msg") or "").strip())
    )
    if "nome" in obrig_cfg and not tem_cliente:
        faltantes.append("nome")
    if "cto" in obrig_cfg and not (
        str(sol.get("cto") or "").strip()
        or str(extras.get("id_caixa_operador") or "").strip()
        or str(extras.get("cto_operador") or "").strip()
        or str(escolha.get("id_caixa_ftth") or "").strip()
    ):
        faltantes.append("cto")
    if "porta" in obrig_cfg and not (
        str(sol.get("porta") or "").strip()
        or str(extras.get("porta_operador") or "").strip()
        or str(escolha.get("porta") or "").strip()
    ):
        faltantes.append("porta")
    if ("mac4" in obrig_cfg or tipo in ("instalacao", "troca_equipamento")) and not str(sol.get("mac4") or "").strip():
        faltantes.append("mac4")

    troca_ont = str(extras.get("troca_ont_solicitada") or "") in ("1", "true", "True")
    if (
        pol.get("onu_antiga_ausente") == "exigir_no_telegram"
        and (tipo == "troca_equipamento" or troca_ont)
        and not (
            str(extras.get("mac4_antigo") or "").strip()
            or str(extras.get("id_fibra_antiga_operador") or "").strip()
            or str(extras.get("nenhuma_onu_antiga_operador") or "") in ("1", "true", "True")
        )
    ):
        faltantes.append("mac4_antigo")

    return faltantes


def _detectar_gatilho_troca_em_observacao(observacao: str) -> Optional[str]:
    obs_low = (observacao or "").strip().lower()
    if not obs_low:
        return None
    pol = _obter_politicas_seguras()
    if not pol.get("detectar_intencao_composta", True):
        return None
    gatilhos: List[str] = list(pol.get("gatilhos_troca_ont_observacao") or [])
    try:
        from services import learning as _learning_svc
        learned = _learning_svc.load_learned_rules()
        if isinstance(learned, dict):
            gatilhos.extend(learned.get("gatilho_troca_ont") or [])
    except Exception:
        pass
    for g in gatilhos:
        g_clean = str(g or "").strip().lower()
        if g_clean and g_clean in obs_low:
            return g_clean
    return None


def _montar_snapshot_correcao(sol: Dict[str, Any]) -> Dict[str, Any]:
    ex = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}
    res = sol.get("resolucao") if isinstance(sol.get("resolucao"), dict) else {}
    ctx = res.get("contexto_plano") if isinstance(res.get("contexto_plano"), dict) else {}
    cto_ctx = ctx.get("cto") if isinstance(ctx.get("cto"), dict) else {}
    return {
        "tipo": sol.get("tipo") or "",
        "nome": sol.get("nome_cliente") or "",
        "nome_cliente": sol.get("nome_cliente") or "",
        "cto": sol.get("cto") or "",
        "porta": sol.get("porta") or "",
        "mac4": sol.get("mac4") or "",
        "taxa": sol.get("taxa") or "",
        "id_cliente_msg": ex.get("id_cliente_msg") or "",
        "mac4_antigo": ex.get("mac4_antigo") or "",
        "id_fibra_antiga_operador": ex.get("id_fibra_antiga_operador") or "",
        "nenhuma_onu_antiga_operador": ex.get("nenhuma_onu_antiga_operador") or "",
        "observacao": ex.get("observacao") or "",
        "troca_ont_solicitada": ex.get("troca_ont_solicitada") or "",
        "id_caixa_ftth": ex.get("id_caixa_operador") or str(cto_ctx.get("id") or ""),
        "extras": dict(ex),
    }


def _reconstruir_texto_fallback(sol: Dict[str, Any]) -> str:
    ex = sol.get("extras") if isinstance(sol.get("extras"), dict) else {}
    linhas = []
    if ex.get("id_cliente_msg"):
        linhas.append(str(ex["id_cliente_msg"]))
    if sol.get("nome_cliente"):
        linhas.append(str(sol["nome_cliente"]))
    rotulo = load_config().get(str(sol.get("tipo") or ""), {}).get("rotulo") or str(sol.get("tipo") or "")
    if rotulo:
        linhas.append(rotulo)
    if ex.get("observacao"):
        linhas.append(f"Observação: {ex['observacao']}")
    if sol.get("cto"):
        linhas.append(f"CTO: {sol['cto']}")
    if sol.get("porta"):
        linhas.append(f"Porta: {sol['porta']}")
    if sol.get("mac4"):
        linhas.append(f"Mac: {sol['mac4']}")
    if ex.get("mac4_antigo"):
        linhas.append(f"Retirado: {ex['mac4_antigo']}")
    if sol.get("taxa"):
        linhas.append(f"Taxa: {sol['taxa']}")
    return "\n".join(linhas)


async def corrigir_solicitacao(
    bot,
    sid: int,
    operador: str,
    dados: Dict[str, Any],
    client: Optional[IXCClient] = None,
) -> Dict[str, Any]:
    """
    Atualiza campos e overrides de contingência de uma solicitação pelo operador no painel,
    reprocessa imediatamente contra o IXC (resolver + planner + passos), audita em SHA-256
    e infere propostas de conhecimento em segundo plano (100% não-bloqueante).
    """
    dados = dados or {}
    sol_antes = await panel.get_solicitacao(sid)
    if not sol_antes:
        return {"ok": False, "erro": "Solicitação não encontrada."}
    if sol_antes["status"] not in ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"):
        return {"ok": False, "erro": f"Solicitação não pode ser corrigida no status '{sol_antes['status']}'."}

    snapshot_antes = _montar_snapshot_correcao(sol_antes)
    extras_atuais = dict(sol_antes.get("extras") or {}) if isinstance(sol_antes.get("extras"), dict) else {}
    extras_patch: Dict[str, Any] = {}

    # 1. Validação e normalização das colunas principais
    tipos_validos = set(load_config().keys()) | {"instalacao", "troca_equipamento", "mudanca_endereco"}
    novo_tipo: Optional[str] = None
    if "tipo" in dados and dados.get("tipo") is not None and str(dados.get("tipo")).strip():
        cand_tipo = str(dados["tipo"]).strip()
        if cand_tipo not in tipos_validos:
            return {"ok": False, "erro": f"Tipo de serviço inválido: '{cand_tipo}'."}
        novo_tipo = cand_tipo

    novo_nome: Optional[str] = None
    if "nome_cliente" in dados and dados.get("nome_cliente") is not None:
        novo_nome = str(dados["nome_cliente"]).strip()
    elif "nome" in dados and dados.get("nome") is not None:
        novo_nome = str(dados["nome"]).strip()

    novo_cto: Optional[str] = None
    if "cto" in dados and dados.get("cto") is not None:
        novo_cto = str(dados["cto"]).strip().upper()
        if novo_cto != str(sol_antes.get("cto") or "").strip().upper():
            extras_patch["cto_operador"] = novo_cto if novo_cto else None
            if "id_caixa_ftth" not in dados and "id_caixa_operador" not in dados:
                extras_patch["id_caixa_operador"] = None

    if "id_caixa_ftth" in dados or "id_caixa_operador" in dados:
        raw_cx = dados.get("id_caixa_ftth") if "id_caixa_ftth" in dados else dados.get("id_caixa_operador")
        cx_str = str(raw_cx or "").strip()
        if cx_str and not cx_str.isdigit():
            return {"ok": False, "erro": "ID da Caixa FTTH deve ser numérico."}
        extras_patch["id_caixa_operador"] = cx_str if cx_str else None

    nova_porta: Optional[str] = None
    if "porta" in dados and dados.get("porta") is not None:
        p_raw = str(dados["porta"]).strip()
        if p_raw and not p_raw.isdigit():
            return {"ok": False, "erro": "Porta FTTH deve ser numérica."}
        nova_porta = p_raw.zfill(2) if p_raw else ""
        extras_patch["porta_operador"] = str(int(p_raw)) if p_raw else None

    novo_mac4: Optional[str] = None
    if "mac4" in dados and dados.get("mac4") is not None:
        m_raw = str(dados["mac4"]).strip()
        if not m_raw:
            novo_mac4 = ""
        else:
            m_clean = re.sub(r"[^0-9A-Za-z]", "", m_raw).upper()
            if len(m_clean) < 4 or not re.fullmatch(r"[0-9A-F]{4}", m_clean[-4:]):
                return {
                    "ok": False,
                    "erro": "GPON/MAC inválido: informe ao menos os 4 últimos caracteres hexadecimais (ex.: D908).",
                }
            novo_mac4 = m_clean[-4:]
            if 12 <= len(m_clean) <= 16:
                extras_patch["serial"] = m_clean

    nova_taxa: Optional[str] = None
    if "taxa" in dados and dados.get("taxa") is not None:
        nova_taxa = str(dados["taxa"]).strip()

    # 2. Campos em extras
    if "id_cliente_msg" in dados:
        id_cli_raw = str(dados.get("id_cliente_msg") or "").strip()
        id_cli_digits = re.sub(r"\D", "", id_cli_raw)
        if id_cli_raw and not id_cli_digits:
            return {"ok": False, "erro": "ID do cadastro do cliente deve ser numérico (ex.: 1001)."}
        extras_patch["id_cliente_msg"] = id_cli_digits if id_cli_digits else None

    if "mac4_antigo" in dados:
        ma_raw = str(dados.get("mac4_antigo") or "").strip()
        if not ma_raw:
            extras_patch["mac4_antigo"] = None
            extras_patch["serial_antigo"] = None
        else:
            ma_clean = re.sub(r"[^0-9A-Za-z]", "", ma_raw).upper()
            if len(ma_clean) < 4 or not re.fullmatch(r"[0-9A-F]{4}", ma_clean[-4:]):
                return {"ok": False, "erro": "GPON antigo inválido: informe 4 caracteres hexadecimais (ex.: 1111)."}
            extras_patch["mac4_antigo"] = ma_clean[-4:]
            if 12 <= len(ma_clean) <= 16:
                extras_patch["serial_antigo"] = ma_clean
            if "nenhuma_onu_antiga_operador" not in dados:
                extras_patch["nenhuma_onu_antiga_operador"] = None

    if "id_fibra_antiga_operador" in dados:
        id_fa = str(dados.get("id_fibra_antiga_operador") or "").strip()
        extras_patch["id_fibra_antiga_operador"] = id_fa if id_fa else None
        if id_fa and "nenhuma_onu_antiga_operador" not in dados:
            extras_patch["nenhuma_onu_antiga_operador"] = None

    if "nenhuma_onu_antiga_operador" in dados:
        val_nenhuma = dados.get("nenhuma_onu_antiga_operador")
        eh_nenhuma = str(val_nenhuma or "").strip().lower() in ("1", "true", "sim", "s")
        extras_patch["nenhuma_onu_antiga_operador"] = "1" if eh_nenhuma else None
        if eh_nenhuma:
            extras_patch["id_fibra_antiga_operador"] = None

    if "observacao" in dados:
        obs_str = str(dados.get("observacao") or "").strip()
        extras_patch["observacao"] = obs_str if obs_str else None
        if "troca_ont_solicitada" not in dados:
            gatilho = _detectar_gatilho_troca_em_observacao(obs_str) if obs_str else None
            if gatilho:
                extras_patch["troca_ont_solicitada"] = "1"
                extras_patch["motivo_troca_ont"] = gatilho
            elif not obs_str:
                extras_patch["troca_ont_solicitada"] = None
                extras_patch["motivo_troca_ont"] = None

    if "troca_ont_solicitada" in dados:
        t_val = dados.get("troca_ont_solicitada")
        eh_troca_ont = str(t_val or "").strip().lower() in ("1", "true", "sim", "s")
        extras_patch["troca_ont_solicitada"] = "1" if eh_troca_ont else None

    # 3. Persiste prévia para avaliar se campos obrigatórios já estão completos e limpar revisao_assistida
    extras_previa = dict(extras_atuais)
    for k_ex, v_ex in extras_patch.items():
        if v_ex is None:
            extras_previa.pop(k_ex, None)
        else:
            extras_previa[k_ex] = v_ex

    sol_previa = {
        **sol_antes,
        "tipo": novo_tipo if novo_tipo is not None else sol_antes.get("tipo"),
        "nome_cliente": novo_nome if novo_nome is not None else sol_antes.get("nome_cliente"),
        "cto": novo_cto if novo_cto is not None else sol_antes.get("cto"),
        "porta": nova_porta if nova_porta is not None else sol_antes.get("porta"),
        "mac4": novo_mac4 if novo_mac4 is not None else sol_antes.get("mac4"),
        "taxa": nova_taxa if nova_taxa is not None else sol_antes.get("taxa"),
        "extras": extras_previa,
    }
    faltantes_pos = _calcular_campos_obrigatorios_faltantes(sol_previa)
    if not faltantes_pos:
        extras_patch["revisao_assistida"] = None
        extras_patch["campos_faltando_msg"] = None
    elif extras_atuais.get("revisao_assistida") == "1":
        extras_patch["revisao_assistida"] = "1"
        extras_patch["campos_faltando_msg"] = ",".join(faltantes_pos)

    sol_atualizada = await panel.atualizar_campos_solicitacao(
        sid,
        tipo=novo_tipo,
        nome_cliente=novo_nome,
        cto=novo_cto,
        porta=nova_porta,
        mac4=novo_mac4,
        taxa=nova_taxa,
        extras_patch=extras_patch,
    )
    if not sol_atualizada:
        return {"ok": False, "erro": "Falha ao persistir correção da solicitação."}

    # 4. Reexecuta resolver contra o IXC + persiste resolução e sincroniza passos
    ixc_cli = client or ixc_client
    try:
        try:
            res = await resolver(sol_atualizada, client=ixc_cli, forcar_consulta_olt=True)
        except TypeError:
            res = await resolver(sol_atualizada, client=ixc_cli)
    except Exception as e:
        logger.exception("Erro ao reconsultar o IXC após correção da solicitação #%s", sid)
        res = {
            "candidatos": [],
            "onus_final": [],
            "nivel": "validar",
            "classificacao": "BLOQUEADO",
            "alertas": [f"Erro ao consultar o IXC: {e}"],
            "plano": planner.gerar_plano(sol_atualizada, {"candidatos": [], "onus_candidatas": []}),
        }
    await panel.set_resolucao(sid, res)
    sol_final = await panel.get_solicitacao(sid) or {**sol_atualizada, "resolucao": res}
    plano = res.get("plano") if isinstance(res.get("plano"), dict) else {}
    snapshot_depois = _montar_snapshot_correcao(sol_final)

    # 5. Feedback passivo não-bloqueante para a Base de Conhecimento (jamais trava o atendimento!)
    propostas: List[Dict[str, Any]] = []
    try:
        texto_original = await panel.get_texto_mensagem_grupo(
            sol_antes.get("chat_id"), sol_antes.get("message_id")
        )
        if not texto_original:
            texto_original = _reconstruir_texto_fallback(sol_antes)

        from services import learning as _learning_svc
        from database import learning as _learning_db

        fn_inferir = getattr(_learning_svc, "inferir_propostas_de_correcao", None)
        fn_reg_prop = getattr(_learning_db, "registrar_proposta_correcao", None)
        if callable(fn_inferir) and texto_original:
            inferidas = fn_inferir(texto_original, snapshot_antes, snapshot_depois) or []
            for prop in inferidas:
                if not isinstance(prop, dict):
                    continue
                prop_item = dict(prop)
                if callable(fn_reg_prop):
                    try:
                        amostra_id = await fn_reg_prop(
                            texto_original,
                            str(sol_antes.get("tecnico_nome") or operador or "operador"),
                            prop_item,
                        )
                        if amostra_id is not None:
                            prop_item["amostra_id"] = amostra_id
                    except Exception:
                        logger.debug("Falha não-bloqueante ao registrar proposta de correção na KB", exc_info=True)
                propostas.append(prop_item)
    except Exception:
        logger.debug("Feedback passivo de aprendizado ignorado por exceção não-bloqueante", exc_info=True)

    # 6. Auditoria encadeada SHA-256
    await panel.add_auditoria(
        "CORRIGIR_DADOS_SOLICITACAO",
        sid,
        operador,
        f"Dados corrigidos e reprocessados no IXC (class={plano.get('classificacao')}, nível={res.get('nivel')}, propostas_kb={len(propostas)})",
        antes=snapshot_antes,
        depois={**snapshot_depois, "classificacao": plano.get("classificacao"), "nivel": res.get("nivel")},
        modo="SIMULADO" if settings.IXC_DRY_RUN else "REAL",
    )

    return {
        "ok": True,
        "solicitacao_id": sid,
        "classificacao": plano.get("classificacao"),
        "nivel": res.get("nivel"),
        "plano": plano,
        "propostas_conhecimento": propostas,
    }


async def aplicar_selecao_geo_cto(
    bot,
    sid: int,
    ator: str,
    selecao_geo: Dict[str, Any],
    client: Optional[IXCClient] = None,
) -> Dict[str, Any]:
    """Aplica na solicitação a CTO escolhida pelo técnico via botão inline do Telegram e reprocessa o plano."""
    sol = await panel.get_solicitacao(sid)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada."}
    if sol["status"] not in ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"):
        return {"ok": False, "erro": f"Solicitação já está em status {sol['status']}."}

    codigo_erp = str(selecao_geo.get("codigo_erp") or "").strip()
    ixc_caixa_id = str(selecao_geo.get("ixc_caixa_id") or "").strip()
    extras_atuais = dict(sol.get("extras") or {}) if isinstance(sol.get("extras"), dict) else {}

    extras_patch: Dict[str, Any] = {
        "cto_operador": codigo_erp or None,
        "geo_auditoria_id": str(selecao_geo.get("auditoria_id") or ""),
        "geo_distancia_m": str(selecao_geo.get("distancia_metros") or ""),
        "geo_nivel_alerta": str(selecao_geo.get("nivel_alerta") or ""),
    }
    if ixc_caixa_id and ixc_caixa_id.isdigit():
        extras_patch["id_caixa_operador"] = ixc_caixa_id

    extras_previa = {**extras_atuais, **{k: v for k, v in extras_patch.items() if v is not None}}
    sol_previa = {**sol, "cto": codigo_erp or sol.get("cto"), "extras": extras_previa}
    faltantes_pos = _calcular_campos_obrigatorios_faltantes(sol_previa)
    if not faltantes_pos:
        extras_patch["revisao_assistida"] = None
        extras_patch["campos_faltando_msg"] = None
    elif extras_atuais.get("revisao_assistida") == "1":
        extras_patch["campos_faltando_msg"] = ",".join(faltantes_pos)

    sol_atualizada = await panel.atualizar_campos_solicitacao(
        sid,
        cto=codigo_erp or None,
        extras_patch=extras_patch,
    )
    if not sol_atualizada:
        return {"ok": False, "erro": "Falha ao gravar CTO na solicitação."}

    ixc_cli = client or ixc_client
    try:
        res = await resolver(sol_atualizada, client=ixc_cli)
    except Exception as exc:
        logger.warning("Erro ao reconsultar IXC após seleção Geo-CTO na solicitação #%s: %s", sid, exc)
        res = sol_atualizada.get("resolucao") or {}
    if res:
        await panel.set_resolucao(sid, res)

    await panel.add_auditoria(
        "GEO_CTO_SELECIONADA",
        sid,
        ator,
        (
            f"CTO '{codigo_erp}' (IXC ID={ixc_caixa_id or 'pendente'}) selecionada no Telegram · "
            f"distância={selecao_geo.get('distancia_metros')}m ({selecao_geo.get('nivel_alerta')})"
        ),
        modo="SIMULADO" if settings.IXC_DRY_RUN else "REAL",
    )
    return {
        "ok": True,
        "solicitacao_id": sid,
        "codigo_erp": codigo_erp,
        "ixc_caixa_id": ixc_caixa_id,
        "revisao_assistida": bool(faltantes_pos),
    }


async def rejeitar(bot, sid: int, operador: str, motivo: str = "") -> dict:
    sol = await panel.get_solicitacao(sid)
    if not sol:
        return {"ok": False, "erro": "Solicitação não encontrada"}
    if not await panel.claim_solicitacao(
        sid, ("PENDENTE", "PLANEJADA", "FALHA_PARCIAL"), "REJEITADA", operador
    ):
        return {"ok": False, "erro": f"Solicitação já decidida (status: {sol['status']})"}
    motivo = motivo.strip() or "Sem motivo informado"
    await panel.finalizar_solicitacao(sid, "REJEITADA", motivo)
    await panel.add_auditoria("REJEITADA", sid, operador, motivo)
    await _responder(bot, sol, f"🚫 <b>Solicitação #{sid} rejeitada</b> por {operador}.\nMotivo: {motivo}")
    return {"ok": True}
