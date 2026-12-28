"""Handler nativo no Telegram para confirmação de CTO via Botões Inline assinados (Geo-CTO)."""
from __future__ import annotations

import html
import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery

from services import geo_cto, geo_crypto, provisioning

logger = logging.getLogger(__name__)
geo_cto_router = Router()


@geo_cto_router.callback_query(F.data.startswith("gcto:"))
async def handle_geo_cto_callback(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.data:
        await callback.answer("Dados inválidos.", show_alert=True)
        return

    user_id = callback.from_user.id
    autor = callback.from_user.full_name or callback.from_user.username or f"ID {user_id}"

    try:
        res = await geo_cto.confirmar_selecao_telegram(
            callback.data,
            clicking_user_id=user_id,
            tecnico_nome=autor,
        )
    except geo_crypto.GeoCryptoError:
        await callback.answer(
            "⛔ Apenas o técnico responsável por esta solicitação pode confirmar a CTO.",
            show_alert=True,
        )
        return
    except Exception as exc:
        logger.exception("Erro ao validar seleção Geo-CTO no Telegram: %s", exc)
        await callback.answer("Erro interno ao confirmar CTO.", show_alert=True)
        return

    if not res.get("ok"):
        await callback.answer(str(res.get("erro") or "Sessão indisponível."), show_alert=True)
        return

    sid = res.get("solicitacao_id")
    aplicado = None
    if sid:
        try:
            aplicado = await provisioning.aplicar_selecao_geo_cto(
                getattr(callback, "bot", None),
                int(sid),
                autor,
                res,
            )
        except Exception as exc:
            logger.exception("Falha ao aplicar CTO selecionada na solicitação #%s: %s", sid, exc)

    cto_link = geo_cto.formatar_link_maps_cto_html(
        str(res.get("codigo_erp") or ""),
        res.get("latitude"),
        res.get("longitude"),
    )
    num_pino = res.get("numero_pino")
    pino_txt = f"#{num_pino} — " if num_pino else ""
    dist = res.get("distancia_metros")
    dist_txt = f" ({dist}m)" if dist is not None else ""
    sid_txt = f" na solicitação <b>#{sid}</b>" if sid else ""
    destravou = bool(aplicado and aplicado.get("ok") and not aplicado.get("revisao_assistida"))
    compl = (
        "\nEncaminhada para validação/subida no painel."
        if destravou
        else "\nVínculo geográfico registrado com sucesso no painel."
    )
    texto_confirmado = (
        f"✅ <b>CTO {pino_txt}</b>{cto_link}{dist_txt} confirmada por {html.escape(autor)}{sid_txt}!{compl}"
    )

    if callback.message:
        try:
            tem_foto = bool(getattr(callback.message, "photo", None))
            edit_caption_fn = getattr(callback.message, "edit_caption", None)
            if tem_foto and callable(edit_caption_fn):
                await edit_caption_fn(
                    caption=texto_confirmado,
                    parse_mode="HTML",
                    reply_markup=None,
                )
            else:
                await callback.message.edit_text(
                    texto_confirmado,
                    parse_mode="HTML",
                    reply_markup=None,
                )
        except Exception as exc:
            logger.debug("Não foi possível editar mensagem após confirmação Geo-CTO: %s", exc)

    await callback.answer(f"✅ CTO {res.get('codigo_erp')} confirmada!")
