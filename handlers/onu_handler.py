import asyncio
import logging
import re
import time
from typing import Dict, Any, List, Optional
from aiogram import Router, F
from aiogram.types import BufferedInputFile, Message, InlineKeyboardButton, InlineKeyboardMarkup

from database import panel
from database.connection import get_db
from database.models import get_tecnico_by_telegram_id, verificar_escopo_colaborador
from services.templates import parse_servico, ServicoData, _extrair_coordenadas
from services import geo_cto, geo_map, provisioning, rules
from config import settings

logger = logging.getLogger(__name__)
onu_router = Router()

ANEXO_TTL_SECONDS = 600
MAPA_TRIGGER_TTL_SECONDS = 300
MAPA_GPS_RECENTE_SECONDS = 120
_anexos_recentes_por_tecnico: Dict[int, Dict[str, Any]] = {}
_pedidos_mapa_pendentes: Dict[int, Dict[str, Any]] = {}


def _salvar_anexo_recente(
    telegram_id: int,
    *,
    latitude: Optional[str] = None,
    longitude: Optional[str] = None,
    precisao_gps_metros: Optional[float] = None,
    foto_file_id: Optional[str] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    ts = now if now is not None else time.time()
    atual = _anexos_recentes_por_tecnico.get(telegram_id)
    if not atual or (ts - float(atual.get("ts", 0))) > ANEXO_TTL_SECONDS:
        atual = {
            "latitude": None,
            "longitude": None,
            "precisao_gps_metros": None,
            "foto_file_id": None,
            "ts": ts,
        }
    if latitude is not None:
        atual["latitude"] = str(latitude)
    if longitude is not None:
        atual["longitude"] = str(longitude)
    if precisao_gps_metros is not None:
        atual["precisao_gps_metros"] = float(precisao_gps_metros)
    if foto_file_id is not None:
        atual["foto_file_id"] = str(foto_file_id)
    atual["ts"] = ts
    _anexos_recentes_por_tecnico[telegram_id] = atual
    return atual


def _mesclar_anexos_recentes(
    telegram_id: int,
    dados: ServicoData,
    *,
    now: Optional[float] = None,
) -> None:
    ts = now if now is not None else time.time()
    anexo = _anexos_recentes_por_tecnico.get(telegram_id)
    if not anexo:
        return
    if (ts - float(anexo.get("ts", 0))) > ANEXO_TTL_SECONDS:
        _anexos_recentes_por_tecnico.pop(telegram_id, None)
        return
    if anexo.get("latitude") and not dados.extras.get("latitude"):
        dados.extras["latitude"] = str(anexo["latitude"])
    if anexo.get("longitude") and not dados.extras.get("longitude"):
        dados.extras["longitude"] = str(anexo["longitude"])
    if anexo.get("precisao_gps_metros") is not None and not dados.extras.get("precisao_gps_metros"):
        dados.extras["precisao_gps_metros"] = str(anexo["precisao_gps_metros"])
    if anexo.get("foto_file_id") and not dados.extras.get("foto_file_id"):
        dados.extras["foto_file_id"] = str(anexo["foto_file_id"])


def _montar_teclado_geo_opcoes(opcoes: List[Dict[str, Any]]) -> Optional[InlineKeyboardMarkup]:
    if not opcoes:
        return None
    linhas = [
        [InlineKeyboardButton(text=str(op["label"]), callback_data=str(op["callback_data"]))]
        for op in opcoes[:5]
    ]
    return InlineKeyboardMarkup(inline_keyboard=linhas)


async def _responder_com_mapa_geo_opcional(
    message: Message,
    texto_html: str,
    *,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    sess_geo: Optional[Dict[str, Any]] = None,
    modo_interativo: bool = True,
    titulo_custom: Optional[str] = None,
) -> None:
    """Envia foto PNG do mapa OpenStreetMap quando há CTOs próximas e `reply_photo` disponível; senão, texto."""
    reply_photo_fn = getattr(message, "reply_photo", None)
    if (
        callable(reply_photo_fn)
        and sess_geo
        and sess_geo.get("caixas_proximas")
        and sess_geo.get("lat_tecnico") is not None
        and sess_geo.get("lon_tecnico") is not None
        and len(texto_html) <= 1000
    ):
        try:
            png_bytes = await geo_map.gerar_mapa_ctos_png(
                lat_tecnico=float(sess_geo["lat_tecnico"]),
                lon_tecnico=float(sess_geo["lon_tecnico"]),
                caixas=sess_geo["caixas_proximas"],
                caixas_contexto=sess_geo.get("caixas_contexto"),
                solicitacao_id=sess_geo.get("solicitacao_id"),
                precisao_gps_metros=sess_geo.get("precisao_gps_metros"),
                raio_expandido=bool(sess_geo.get("raio_expandido")),
                modo_interativo=modo_interativo,
                titulo_custom=titulo_custom,
            )
            if png_bytes:
                sid_num = sess_geo.get("solicitacao_id") or 0
                arquivo = BufferedInputFile(png_bytes, filename=f"mapa_ctos_sol_{sid_num}.png")
                await reply_photo_fn(
                    photo=arquivo,
                    caption=texto_html,
                    parse_mode="HTML",
                    reply_markup=reply_markup,
                )
                return
        except Exception as exc:
            logger.warning("Aviso ao enviar mapa PNG Geo-CTO (usando fallback em texto): %s", exc)

    await message.reply(
        texto_html,
        parse_mode="HTML",
        reply_markup=reply_markup,
    )


async def _tecnico_autorizado_para_mapa(message: Message) -> Optional[Dict[str, Any]]:
    """Valida se o remetente está vinculado/ativo (ou em canal de validação) para consultar o mapa de CTOs."""
    if not message.from_user:
        return None
    uid = message.from_user.id
    autor = message.from_user.full_name or message.from_user.username or f"ID {uid}"
    if message.chat.type == "private":
        if settings.is_validation_user(uid):
            return {"nome": f"{autor} [Validação]", "ativo": True, "ativo_ixc": True, "permissao": True}
        tec = await get_tecnico_by_telegram_id(uid)
        if tec and tec.get("ativo", True) and tec.get("ativo_ixc") and tec.get("permissao") and not tec.get("permissao_expirada"):
            return tec
        return None

    canal = _classificar_canal(message)
    if not canal:
        return None
    if canal in ("privado_validacao", "grupo_validacao") and settings.is_validation_user(uid):
        return {"nome": f"{autor} [Validação]", "ativo": True, "ativo_ixc": True, "permissao": True}
    tec = await get_tecnico_by_telegram_id(uid)
    if tec and tec.get("ativo", True) and tec.get("ativo_ixc") and tec.get("permissao") and not tec.get("permissao_expirada"):
        return tec
    return None


async def _apagar_aviso_mapa_silencioso(bot: Any, pend: Optional[Dict[str, Any]]) -> None:
    """Remove o aviso intermediário de pedido de localização após o mapa PNG ser entregue."""
    if not pend or not bot:
        return
    chat_id = pend.get("prompt_chat_id")
    msg_id = pend.get("prompt_message_id")
    delete_fn = getattr(bot, "delete_message", None)
    if chat_id is None or msg_id is None or not callable(delete_fn):
        return
    try:
        await delete_fn(chat_id, msg_id)
    except Exception as exc:
        logger.debug("Não foi possível apagar aviso intermediário de mapa: %s", exc)


async def _enviar_mapa_consulta_visual(
    message: Message,
    tecnico: Dict[str, Any],
    lat: float,
    lon: float,
    *,
    precisao: Optional[float] = None,
    pend_aviso: Optional[Dict[str, Any]] = None,
) -> None:
    """Gera e envia o mapa PNG somente visual (sem botões inline) das CTOs ao redor."""
    bot = getattr(message, "bot", None)
    try:
        busca = await geo_cto.buscar_caixas_proximas(lat, lon, incluir_contexto=True)
    except Exception as exc:
        logger.warning("Falha ao consultar malha Geo-CTO para mapa avulso: %s", exc)
        await message.reply("⚠️ Não foi possível consultar a malha de CTOs no momento.")
        await _apagar_aviso_mapa_silencioso(bot, pend_aviso)
        return

    if not busca.get("tem_malha"):
        await message.reply("⚠️ A malha geográfica de CTOs ainda não foi importada no painel.")
        await _apagar_aviso_mapa_silencioso(bot, pend_aviso)
        return

    caixas = busca.get("caixas") or []
    if not caixas:
        await message.reply("⚠️ Nenhuma CTO cadastrada num raio de 600m da sua localização atual.")
        await _apagar_aviso_mapa_silencioso(bot, pend_aviso)
        return

    aviso_raio = "⚠️ <i>Raio ampliado para 600m (nenhuma CTO até 250m).</i>\n" if busca.get("raio_expandido") else ""
    ctx_count = len(busca.get("caixas_contexto") or [])
    ctx_txt = " · ⚫ Pontos cinzas = outras CTOs no entorno" if ctx_count > 0 else ""
    links_maps = geo_cto.formatar_lista_ctos_maps_html(caixas, limite=5)
    bloco_links = f"\n\n📍 <b>Abrir CTO no Maps:</b>\n{links_maps}" if links_maps else ""
    legenda = (
        f"{aviso_raio}🗺️ <b>Mapa de CTOs ao seu redor</b>\n"
        f"• 🔵 <b>SUA POSIÇÃO</b> = pino enviado por você{ctx_txt}\n"
        f"• Confira o número <b>1–{len(caixas)}</b> na legenda da imagem para informar o código ERP da CTO."
        f"{bloco_links}"
    )

    sess_visual = {
        "solicitacao_id": 0,
        "lat_tecnico": float(lat),
        "lon_tecnico": float(lon),
        "precisao_gps_metros": precisao,
        "raio_expandido": bool(busca.get("raio_expandido")),
        "caixas_proximas": caixas,
        "caixas_contexto": busca.get("caixas_contexto") or [],
    }
    await _responder_com_mapa_geo_opcional(
        message,
        legenda,
        reply_markup=None,
        sess_geo=sess_visual,
        modo_interativo=False,
        titulo_custom="MAPA DE CAMPO — CONSULTA DE CTOs",
    )
    await panel.add_auditoria(
        "GEO_MAPA_CONSULTA",
        None,
        str(tecnico.get("nome") or "Técnico"),
        f"Mapa visual de CTOs enviado ({len(caixas)} principal(is), {ctx_count} contexto, raio {busca.get('raio_usado', 250)}m)",
    )
    await _apagar_aviso_mapa_silencioso(bot, pend_aviso)


def _classificar_canal(message: Message) -> Optional[str]:
    """
    Retorna o canal autorizado da mensagem:
      - 'privado_validacao': chat privado de usuário listado em TELEGRAM_VALIDATION_USERS
      - 'grupo_validacao': grupo isolado configurado em TELEGRAM_VALIDATION_GROUP_ID
      - 'operacional': grupo operacional configurado em TELEGRAM_GROUP_ID (ou qualquer grupo se vazio)
      - None: chat não autorizado
    """
    if message.chat.type == "private":
        if message.from_user and settings.is_validation_user(message.from_user.id):
            # Ignora comandos de bot (/start, /vincular, /meu_id) no privado, exceto /ping
            msg_txt = getattr(message, "text", None)
            if msg_txt and msg_txt.strip().startswith("/"):
                cmd_base = msg_txt.strip().split()[0].split("@")[0].lower()
                if cmd_base != "/ping":
                    return None
            return "privado_validacao"
        return None

    chat_id_str = str(message.chat.id)
    if settings.TELEGRAM_VALIDATION_GROUP_ID and chat_id_str == str(settings.TELEGRAM_VALIDATION_GROUP_ID):
        return "grupo_validacao"
    if settings.TELEGRAM_GROUP_ID and chat_id_str != str(settings.TELEGRAM_GROUP_ID):
        return None
    return "operacional"


def _grupo_valido(message: Message) -> bool:
    return _classificar_canal(message) is not None


async def _registrar_amostra_background(
    texto: str,
    autor: str,
    dados: Optional[ServicoData],
) -> None:
    try:
        from services.learning import detectar_sugestao_aprendizado
        from services.templates import load_config
        from database import learning as learning_db

        sug = detectar_sugestao_aprendizado(texto, dados, load_config())
        if sug:
            await learning_db.registrar_amostra(
                texto,
                autor,
                sug["motivo"],
                sug.get("trecho", ""),
                sug.get("sugestao"),
                nome_cliente=getattr(dados, "nome", None) if dados else None,
            )
    except Exception as e:
        logger.debug("Falha ao registrar amostra de aprendizado em background: %s", e)


async def _processar_solicitacao_onu(
    message: Message,
    texto: str,
    dados: Optional[ServicoData],
) -> None:
    canal = _classificar_canal(message) or "operacional"
    eh_validacao = canal in ("privado_validacao", "grupo_validacao")

    telegram_id = message.from_user.id
    autor = message.from_user.full_name or message.from_user.username or "Desconhecido"
    username = message.from_user.username
    acionavel = bool(dados and dados.habilitado)

    # Todo texto/legenda do grupo ou canal de validação vira feed no painel
    await panel.add_mensagem(
        message.chat.id, message.message_id, telegram_id, autor, texto, acionavel, username=username
    )
    if not acionavel:
        await _registrar_amostra_background(texto, autor, dados)
        return

    tecnico = await get_tecnico_by_telegram_id(telegram_id)
    if not tecnico or not tecnico.get("ativo", True):
        # No canal de validação, usuários da whitelist podem testar mesmo sem vínculo prévio
        if eh_validacao and settings.is_validation_user(telegram_id):
            tecnico = {"nome": f"{autor} [Validação]", "ativo": True, "ativo_ixc": True, "permissao": True}
        elif tecnico and tecnico.get("ativo_ixc") and tecnico.get("permissao") and tecnico.get("permissao_expirada"):
            exp_txt = tecnico.get("permissao_expira_em") or "data vencida"
            await message.reply(
                f"⏳ <b>Permissão Expirada</b>, {message.from_user.mention_html()}!\n\n"
                f"Sua permissão temporária (<b>{tecnico['nome']}</b> — ID #{tecnico['ixc_id']}) "
                f"venceu em <code>{exp_txt}</code>.\n"
                "Peça ao supervisor ou administrador para renovar o acesso na aba <b>Equipe</b> do painel.",
                parse_mode="HTML",
            )
            await panel.add_auditoria(
                "NEGADO", None, tecnico["nome"],
                f"{dados.rotulo}: permissão temporária expirada em {exp_txt}",
            )
            return
        elif tecnico and tecnico.get("ativo_ixc") and not tecnico.get("permissao"):
            await message.reply(
                f"⛔ <b>Sem Permissão</b>, {message.from_user.mention_html()}!\n\n"
                f"Seu cadastro (<b>{tecnico['nome']}</b> — ID #{tecnico['ixc_id']}) está vinculado, "
                "mas ainda não foi autorizado pelo administrador na aba <b>Colaboradores (Admin)</b> do painel.",
                parse_mode="HTML",
            )
            await panel.add_auditoria("NEGADO", None, tecnico["nome"], f"{dados.rotulo}: colaborador sem permissão liberada no painel")
            return
        else:
            await message.reply(
                f"⛔ <b>Acesso Negado</b>, {message.from_user.mention_html()}!\n\n"
                "Seu usuário não está vinculado ou está inativo no IXC.\n"
                "Abra conversa privada com o bot e digite <code>/start</code> (ou peça ao administrador para vincular você no painel).",
                parse_mode="HTML",
            )
            await panel.add_auditoria("NEGADO", None, autor, f"{dados.rotulo}: técnico não vinculado/inativo")
            return

    # Fase 4 (PoLP em campo): verifica escopo de serviço / POP-OLT do técnico
    escopo_ok, motivo_escopo = verificar_escopo_colaborador(
        tecnico, dados.tipo, cto=dados.cto
    )
    if not escopo_ok:
        dados.extras["revisao_assistida"] = "1"
        dados.extras["fora_escopo_tecnico"] = motivo_escopo
        dados.alertas.append(f"Técnico fora do escopo autorizado: {motivo_escopo}")
        dados.nivel_confianca = "revisao"
        dados.confianca = min(float(dados.confianca), 0.70)

    if dados.faltando:
        from services.rules import get_politicas_operacionais

        politicas = get_politicas_operacionais()
        nomes = {
            "nome": "nome do cliente (ou ID do cadastro no topo)",
            "cto": "CTO",
            "porta": "Porta",
            "mac4": "MAC/GPON (4 últimos dígitos)",
            "mac4_antigo": "GPON/MAC do equipamento antigo (retirado)",
            "taxa": "Forma de pagamento / Taxa",
        }
        lista_faltando_txt = "\n• ".join(nomes.get(f, f) for f in dados.faltando)

        if not politicas.get("incompleta_para_fila_assistida", True):
            await _registrar_amostra_background(texto, autor, dados)
            await message.reply(
                f"⚠️ <b>{dados.rotulo}</b>: faltam dados para registrar:\n• "
                f"{lista_faltando_txt}\n\nReenvie a mensagem completa.",
                parse_mode="HTML",
            )
            await panel.add_auditoria("INCOMPLETA", None, tecnico["nome"], f"{dados.rotulo}: faltando {dados.faltando}")
            return

        # Modo Blindado: encaminha para Revisão Assistida na Fila sem travar o técnico
        dados.extras["revisao_assistida"] = "1"
        dados.extras["campos_faltando_msg"] = ",".join(dados.faltando)
        _mesclar_anexos_recentes(telegram_id, dados)
        if eh_validacao:
            dados.extras["validacao"] = "1"
            dados.extras["canal_validacao"] = canal

        sid = await panel.criar_solicitacao(
            message.chat.id, message.message_id, telegram_id, tecnico["nome"], dados
        )
        prefixo_val = "🧪 [VALIDAÇÃO] " if eh_validacao else ""
        await panel.add_auditoria(
            "REVISAO_ASSISTIDA",
            sid,
            tecnico["nome"],
            f"{prefixo_val}{dados.rotulo} em Revisão Assistida · faltando: {', '.join(dados.faltando)}",
        )

        teclado_geo = None
        sess_geo_criada = None
        dica_geo_txt = ""
        if "cto" in dados.faltando:
            try:
                malha = await geo_cto.obter_status_malha()
                if malha.get("ativas", 0) > 0:
                    lat_ex = dados.extras.get("latitude")
                    lon_ex = dados.extras.get("longitude")
                    prec_ex = dados.extras.get("precisao_gps_metros")
                    sess_geo_criada = await geo_cto.criar_ou_atualizar_sessao_telegram(
                        solicitacao_id=sid,
                        os_externa_id=str(dados.extras.get("id_cliente_msg") or f"SOL-{sid}"),
                        telegram_user_id=telegram_id,
                        chat_id=message.chat.id,
                        lat_tecnico=float(lat_ex) if lat_ex else None,
                        lon_tecnico=float(lon_ex) if lon_ex else None,
                        precisao_gps_metros=float(prec_ex) if prec_ex else None,
                    )
                    teclado_geo = _montar_teclado_geo_opcoes(sess_geo_criada.get("opcoes") or [])
                    if teclado_geo:
                        aviso_raio = " <i>(raio ampliado p/ 600m)</i>" if sess_geo_criada.get("raio_expandido") else ""
                        dica_geo_txt = (
                            f"\n\n🗺️ <b>Veja o mapa acima{aviso_raio}:</b> o pino azul marca onde você está. "
                            f"Toque no número <b>1–{len(sess_geo_criada.get('opcoes') or [])}</b> da CTO utilizada:"
                        )
                    elif not (lat_ex and lon_ex):
                        dica_geo_txt = (
                            "\n\n📍 <b>Dica rápida:</b> envie sua <b>Localização atual</b> neste chat "
                            "para receber o <b>mapa das ruas</b> com as CTOs ao seu redor."
                        )
            except Exception as exc:
                logger.debug("Geo-CTO opcional ignorado na criação da solicitação #%s: %s", sid, exc)

        texto_revisao = (
            f"{'🧪 <b>[MODO VALIDAÇÃO]</b> ' if eh_validacao else ''}"
            f"🛡️ <b>Solicitação #{sid} em Revisão Assistida</b> ({dados.rotulo})\n"
            f"Notamos que faltou informar:\n• {lista_faltando_txt}\n\n"
            f"Seu pedido já foi encaminhado para <b>Revisão Assistida</b> do operador no painel "
            f"(se puder, envie o complemento aqui para agilizar).{dica_geo_txt}"
        )
        await _responder_com_mapa_geo_opcional(
            message,
            texto_revisao,
            reply_markup=teclado_geo,
            sess_geo=sess_geo_criada,
        )
        asyncio.create_task(_registrar_amostra_background(texto, autor, dados))
        asyncio.create_task(provisioning.preparar(sid, bot=getattr(message, "bot", None)))
        return

    _mesclar_anexos_recentes(telegram_id, dados)
    if eh_validacao:
        dados.extras["validacao"] = "1"
        dados.extras["canal_validacao"] = canal

    sid = await panel.criar_solicitacao(message.chat.id, message.message_id, telegram_id, tecnico["nome"], dados)
    prefixo_val = "🧪 [VALIDAÇÃO] " if eh_validacao else ""
    if not escopo_ok:
        await panel.add_auditoria(
            "REVISAO_ASSISTIDA_ESCOPO",
            sid,
            tecnico["nome"],
            f"{prefixo_val}{dados.rotulo} encaminhada para Revisão Assistida ({motivo_escopo})",
        )
        await message.reply(
            f"{'🧪 <b>[MODO VALIDAÇÃO]</b> ' if eh_validacao else ''}"
            f"🛡️ <b>Solicitação #{sid} em Revisão Assistida</b> ({dados.rotulo})\n"
            f"Este pedido está fora do escopo liberado para o seu perfil (<i>{motivo_escopo}</i>) "
            f"e foi encaminhado para conferência manual do operador no painel.",
            parse_mode="HTML",
        )
    else:
        await panel.add_auditoria(
            "SOLICITADA",
            sid,
            tecnico["nome"],
            f"{prefixo_val}{dados.rotulo} · {dados.nome} · CTO {dados.cto} porta {dados.porta} GPON {dados.mac4} taxa {dados.taxa}",
        )
        await message.reply(
            f"{'🧪 <b>[MODO VALIDAÇÃO]</b> ' if eh_validacao else ''}"
            f"🕒 <b>Solicitação #{sid} registrada</b> ({dados.rotulo})\n"
            f"Aguardando validação do operador no painel (respostas serão enviadas apenas neste chat).",
            parse_mode="HTML",
        )
    # Consulta ao IXC em segundo plano para não travar o handler (passa bot para aviso de trava de O.S.)
    asyncio.create_task(provisioning.preparar(sid, bot=getattr(message, "bot", None)))


@onu_router.message(F.location)
async def handle_onu_location(message: Message):
    if not message.from_user or not message.location:
        return
    telegram_id = message.from_user.id
    pend_check = _pedidos_mapa_pendentes.get(telegram_id)
    permitido_privado_mapa = bool(
        message.chat.type == "private"
        and pend_check is not None
        and (time.time() - float(pend_check.get("ts", 0))) <= MAPA_TRIGGER_TTL_SECONDS
    )
    if not (_grupo_valido(message) or permitido_privado_mapa):
        return
    autor = message.from_user.full_name or message.from_user.username or "Desconhecido"
    username = message.from_user.username
    lat_f = float(message.location.latitude)
    lng_f = float(message.location.longitude)
    prec = getattr(message.location, "horizontal_accuracy", None)
    lat = str(lat_f)
    lng = str(lng_f)
    _salvar_anexo_recente(
        telegram_id,
        latitude=lat,
        longitude=lng,
        precisao_gps_metros=float(prec) if prec is not None else None,
    )
    await panel.add_mensagem(
        message.chat.id,
        message.message_id,
        telegram_id,
        autor,
        f"[Localização] {lat}, {lng}",
        False,
        username=username,
    )
    try:
        sess = await geo_cto.anexar_localizacao_sessao_aberta(
            telegram_id,
            lat_f,
            lng_f,
            float(prec) if prec is not None else None,
        )
        if sess:
            teclado = _montar_teclado_geo_opcoes(sess.get("opcoes") or [])
            pend_av = _pedidos_mapa_pendentes.pop(telegram_id, None)
            if teclado:
                aviso = "⚠️ <i>Raio ampliado para 600m (nenhuma CTO até 250m).</i>\n" if sess.get("raio_expandido") else ""
                qtd_op = len(sess.get("opcoes") or [])
                links_maps = geo_cto.formatar_lista_ctos_maps_html(sess.get("caixas_proximas") or [], limite=5)
                bloco_links = f"\n\n📍 <b>Abrir CTO no Maps:</b>\n{links_maps}" if links_maps else ""
                legenda_mapa = (
                    f"{aviso}🗺️ <b>Solicitação #{sess['solicitacao_id']} — Mapa de CTOs ao seu redor</b>\n"
                    f"• 🔵 <b>SUA POSIÇÃO</b> = pino enviado por você\n"
                    f"• Toque no botão <b>1–{qtd_op}</b> correspondente à caixa em que você conectou:"
                    f"{bloco_links}"
                )
                await _responder_com_mapa_geo_opcional(
                    message,
                    legenda_mapa,
                    reply_markup=teclado,
                    sess_geo=sess,
                )
                await _apagar_aviso_mapa_silencioso(getattr(message, "bot", None), pend_av)
                return
            await message.reply(
                f"⚠️ Nenhuma CTO cadastrada num raio de 600m para a solicitação <b>#{sess['solicitacao_id']}</b>. "
                "O operador fará a vinculação pelo painel.",
                parse_mode="HTML",
            )
            await _apagar_aviso_mapa_silencioso(getattr(message, "bot", None), pend_av)
            return

        pend_mapa = _pedidos_mapa_pendentes.pop(telegram_id, None)
        if pend_mapa and (time.time() - float(pend_mapa.get("ts", 0))) <= MAPA_TRIGGER_TTL_SECONDS:
            tec = await _tecnico_autorizado_para_mapa(message)
            if tec:
                await _enviar_mapa_consulta_visual(
                    message,
                    tec,
                    lat_f,
                    lng_f,
                    precisao=float(prec) if prec is not None else None,
                    pend_aviso=pend_mapa,
                )
    except Exception as exc:
        logger.debug("Geo-CTO ao receber localização ignorado: %s", exc)


@onu_router.message(F.photo)
async def handle_onu_photo(message: Message):
    if not _grupo_valido(message) or not message.from_user or not message.photo:
        return
    telegram_id = message.from_user.id
    autor = message.from_user.full_name or message.from_user.username or "Desconhecido"
    username = message.from_user.username
    foto_file_id = message.photo[-1].file_id
    _salvar_anexo_recente(telegram_id, foto_file_id=foto_file_id)

    if message.caption:
        dados = parse_servico(message.caption)
        if dados:
            dados.extras["foto_file_id"] = foto_file_id
            _mesclar_anexos_recentes(telegram_id, dados)
            await _processar_solicitacao_onu(message, message.caption, dados)
            return

    texto_feed = message.caption or f"[Foto] {foto_file_id}"
    await panel.add_mensagem(
        message.chat.id,
        message.message_id,
        telegram_id,
        autor,
        texto_feed,
        False,
        username=username,
    )


_PING_RE = re.compile(r"^/?ping(?:@[A-Za-z0-9_]+)?\s*[!?.]*$", re.IGNORECASE)


def _eh_comando_ping(texto: Optional[str]) -> bool:
    if not texto:
        return False
    return bool(_PING_RE.match(texto.strip()))


async def _responder_ping(message: Message) -> None:
    t0 = time.perf_counter()
    db_ms: Optional[float] = None
    try:
        t_db = time.perf_counter()
        async with get_db() as conn:
            await conn.execute("SELECT 1")
        db_ms = (time.perf_counter() - t_db) * 1000.0
    except Exception as exc:
        logger.debug("Ping SQLite falhou: %s", exc)

    app_ms = (time.perf_counter() - t0) * 1000.0
    detalhe_db = f" <i>(DB: {db_ms:.2f} ms)</i>" if db_ms is not None else ""
    texto_inicial = f"🏓 <b>pong!</b> — <code>{app_ms:.2f} ms</code> (aplicação){detalhe_db}"

    t_tg = time.perf_counter()
    sent = await message.reply(texto_inicial, parse_mode="HTML")
    tg_ms = (time.perf_counter() - t_tg) * 1000.0
    edit_fn = getattr(sent, "edit_text", None)
    if callable(edit_fn):
        try:
            await edit_fn(
                f"{texto_inicial} · Telegram API: <code>{tg_ms:.0f} ms</code>",
                parse_mode="HTML",
            )
        except Exception:
            pass


@onu_router.message(F.text)
async def handle_onu_message(message: Message):
    if not message.from_user:
        return
    if _eh_comando_ping(message.text):
        autorizado_privado = False
        if message.chat.type == "private":
            if settings.is_validation_user(message.from_user.id):
                autorizado_privado = True
            else:
                tec = await get_tecnico_by_telegram_id(message.from_user.id)
                autorizado_privado = bool(tec and tec.get("ativo", True))
        if _grupo_valido(message) or autorizado_privado:
            await _responder_ping(message)
        return

    dados = parse_servico(message.text)
    eh_solicitacao_tecnica = bool(dados and dados.habilitado and (dados.mac4 or dados.porta or dados.nome))
    if not eh_solicitacao_tecnica and rules.detectar_pedido_mapa_cto(message.text):
        tec = await _tecnico_autorizado_para_mapa(message)
        if tec:
            uid = message.from_user.id
            lat_imediata: Optional[float] = None
            lon_imediata: Optional[float] = None
            prec_imediata: Optional[float] = None

            reply_msg = getattr(message, "reply_to_message", None)
            reply_loc = getattr(reply_msg, "location", None) if reply_msg else None
            if reply_loc is not None:
                lat_imediata = float(reply_loc.latitude)
                lon_imediata = float(reply_loc.longitude)
                prec_raw = getattr(reply_loc, "horizontal_accuracy", None)
                prec_imediata = float(prec_raw) if prec_raw is not None else None
            else:
                coords_txt = _extrair_coordenadas(message.text or "")
                if coords_txt:
                    lat_imediata = float(coords_txt[0])
                    lon_imediata = float(coords_txt[1])
                else:
                    anexo = _anexos_recentes_por_tecnico.get(uid)
                    if (
                        anexo
                        and (time.time() - float(anexo.get("ts", 0))) <= MAPA_GPS_RECENTE_SECONDS
                        and anexo.get("latitude")
                        and anexo.get("longitude")
                    ):
                        lat_imediata = float(anexo["latitude"])
                        lon_imediata = float(anexo["longitude"])
                        if anexo.get("precisao_gps_metros") is not None:
                            prec_imediata = float(anexo["precisao_gps_metros"])

            if lat_imediata is not None and lon_imediata is not None:
                pend_old = _pedidos_mapa_pendentes.pop(uid, None)
                await _enviar_mapa_consulta_visual(
                    message,
                    tec,
                    lat_imediata,
                    lon_imediata,
                    precisao=prec_imediata,
                    pend_aviso=pend_old,
                )
                return

            sent = await message.reply(
                "📍 Solicitação de mapa recebida. Envie sua <b>Localização atual</b> neste chat (em até 5 min) para visualizar as CTOs ao seu redor.",
                parse_mode="HTML",
            )
            _pedidos_mapa_pendentes[uid] = {
                "ts": time.time(),
                "chat_id": message.chat.id,
                "prompt_chat_id": getattr(getattr(sent, "chat", None), "id", message.chat.id),
                "prompt_message_id": getattr(sent, "message_id", None),
            }
            return

    if not _grupo_valido(message):
        return
    await _processar_solicitacao_onu(message, message.text, dados)


@onu_router.message(F.text.regexp(r"^/homologar_canal\b"))
async def handle_homologar_canal(message: Message) -> None:
    """Captura o chat/grupo para homologação explícita de Administrador no painel (SbD)."""
    from services import alerts_service
    chat = getattr(message, "chat", None)
    user = getattr(message, "from_user", None)
    if not chat:
        return
    titulo = str(getattr(chat, "title", None) or getattr(chat, "username", None) or f"Chat {chat.id}")
    tipo = str(getattr(chat, "type", "group"))
    autor = str(getattr(user, "full_name", None) or getattr(user, "username", None) or getattr(user, "id", ""))
    reg = await alerts_service.registrar_destino_pendente(chat.id, titulo, tipo, autor)
    st = reg.get("status", "PENDENTE")
    await message.reply(
        f"🛡️ Canal <b>{titulo}</b> (<code>{chat.id}</code>) registrado com status <b>{st}</b>.\n"
        f"Um Administrador deve homologar este destino no painel web (Configurações → Integrações) antes de qualquer envio automático.",
        parse_mode="HTML",
    )
