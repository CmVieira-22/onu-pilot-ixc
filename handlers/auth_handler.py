import logging
from aiogram import Router, F
from aiogram.types import Message
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State

from database import panel
from database.models import (
    get_tecnico_by_telegram_id,
    list_colaboradores,
    buscar_colaborador_para_vinculo,
    vincular_telegram_colaborador,
)
from services.ixc_api import IXCClient
from services.sync_service import sincronizar_colaboradores

logger = logging.getLogger(__name__)
auth_router = Router()
ixc_client = IXCClient()


class AuthStates(StatesGroup):
    waiting_for_credential = State()


@auth_router.message(Command("meu_id"))
async def cmd_meu_id(message: Message):
    uid = message.from_user.id if message.from_user else 0
    cid = message.chat.id
    tipo = message.chat.type
    await message.reply(
        f"🆔 <b>Seus IDs do Telegram</b>\n\n"
        f"• <b>Seu User ID:</b> <code>{uid}</code>\n"
        f"• <b>Chat ID atual ({tipo}):</b> <code>{cid}</code>\n\n"
        "<i>Cole o User ID em <code>TELEGRAM_VALIDATION_USERS</code> (para testar no privado) "
        "ou o Chat ID em <code>TELEGRAM_VALIDATION_GROUP_ID</code> (para grupo de validação) no arquivo <code>.env</code>.</i>",
        parse_mode="HTML",
    )


@auth_router.message(F.chat.type == "private", CommandStart())
@auth_router.message(F.chat.type == "private", Command("vincular"))
async def cmd_start_auth(message: Message, state: FSMContext):
    telegram_id = message.from_user.id
    tecnico = await get_tecnico_by_telegram_id(telegram_id)

    if tecnico:
        if tecnico.get("ativo"):
            await message.answer(
                f"👋 Olá, <b>{tecnico.get('nome')}</b>!\n\n"
                "Seu acesso já está <b>vinculado e autorizado pelo administrador</b>.\n"
                "Você pode enviar solicitações no grupo operacional normalmente.",
                parse_mode="HTML",
            )
            return
        if tecnico.get("ativo_ixc") and not tecnico.get("permissao"):
            await message.answer(
                f"🕒 Olá, <b>{tecnico.get('nome')}</b> (ID IXC #{tecnico.get('ixc_id')})!\n\n"
                "Seu Telegram já está vinculado ao seu cadastro, mas <b>aguarda liberação de permissão pelo administrador</b> na tela Admin do painel.",
                parse_mode="HTML",
            )
            return

    await state.set_state(AuthStates.waiting_for_credential)
    await message.answer(
        "👋 Bem-vindo ao sistema de autorização de ONUs via IXC Provedor!\n\n"
        "Para vincular seu Telegram ao seu cadastro de colaborador ativo no IXC, digite:\n"
        "• Seu <b>Nome completo</b>, ou\n"
        "• Seu <b>ID de colaborador</b> no IXC, ou\n"
        "• Seu <b>CPF</b> (caso esteja preenchido no IXC):",
        parse_mode="HTML",
    )


@auth_router.message(F.chat.type == "private", AuthStates.waiting_for_credential)
async def process_credential(message: Message, state: FSMContext):
    dado = (message.text or "").strip()
    await message.answer("🔍 Consultando lista de colaboradores ativos...")

    try:
        ativos = await list_colaboradores(apenas_ativos_ixc=True)
        if not ativos:
            await sincronizar_colaboradores(ixc_client)

        matches = await buscar_colaborador_para_vinculo(dado)
        if not matches:
            await message.answer(
                "❌ <b>Nenhum colaborador ativo encontrado</b> com esse dado.\n\n"
                "Tente digitar seu <b>nome completo</b> ou o seu <b>ID de colaborador no IXC</b> (ou peça ao administrador para vincular você diretamente na aba Admin do painel):",
                parse_mode="HTML",
            )
            return

        if len(matches) > 1:
            lista = "\n".join(f"• ID <code>{c['ixc_id']}</code> — {c['nome']}" for c in matches[:10])
            await message.answer(
                f"⚠️ Encontrei mais de um colaborador ativo:\n\n{lista}\n\n"
                "Por favor, responda apenas com o número do seu <b>ID</b> acima:",
                parse_mode="HTML",
            )
            return

        colab = matches[0]
        ixc_id = int(colab["ixc_id"])
        nome = colab["nome"]
        if colab.get("telegram_id") and int(colab["telegram_id"]) != message.from_user.id:
            await message.answer(
                f"⚠️ O colaborador <b>{nome}</b> (ID #{ixc_id}) já está vinculado a outra conta do Telegram.\n"
                "Peça ao administrador para alterar o vínculo na tela Admin do painel.",
                parse_mode="HTML",
            )
            return

        await vincular_telegram_colaborador(
            ixc_id=ixc_id,
            telegram_id=message.from_user.id,
            telegram_username=message.from_user.username,
            telegram_nome=message.from_user.full_name,
        )
        await panel.add_auditoria(
            "VINCULO_TELEGRAM", None, nome,
            f"Colaborador #{ixc_id} vinculou Telegram ID {message.from_user.id} (@{message.from_user.username or 'sem_user'})"
        )
        await state.clear()

        if colab.get("permissao"):
            await message.answer(
                f"✅ <b>Cadastro vinculado com sucesso!</b>\n\n"
                f"• <b>Nome:</b> {nome}\n"
                f"• <b>ID IXC:</b> {ixc_id}\n"
                f"• <b>Permissão:</b> Autorizado\n\n"
                "Você já pode enviar solicitações no grupo operacional.",
                parse_mode="HTML",
            )
        else:
            await message.answer(
                f"✅ <b>Telegram vinculado ao seu cadastro!</b>\n\n"
                f"• <b>Nome:</b> {nome}\n"
                f"• <b>ID IXC:</b> {ixc_id}\n"
                f"• <b>Status:</b> 🕒 Aguardando liberação de permissão pelo administrador no painel.",
                parse_mode="HTML",
            )
    except Exception as e:
        logger.exception("Erro ao processar credencial do colaborador: %s", e)
        await message.answer(
            "🚨 Não foi possível consultar o cadastro agora. Tente novamente em alguns minutos "
            "ou avise a central.",
            parse_mode="HTML",
        )
