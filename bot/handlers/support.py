import html
import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.filters import IsAdminFilter
from bot.keyboards.inline import support_ticket_keyboard
from bot.keyboards.reply import cancel_keyboard
from bot.states import AdminState, SupportState
from bot.ui.custom_emojis import ce, rich_ce
from bot.ui.rich_views import (
    bot_send_rich_or_fallback,
    build_panel_rich_message,
    build_support_ticket_rich_message,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer
from database.repositories import SupportTicketRepository
from services.admin_service import AdminService
from services.text_service import TextService


logger = logging.getLogger(__name__)
router = Router()
MAX_TICKET_MESSAGE_LENGTH = 3000


async def _prompt_for_support(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(SupportState.waiting_for_message)
    fallback = (
        f"{ce('speech')} <b>Qo‘llab-quvvatlash</b>\n\n"
        "Muammoni qisqacha yozib yuboring. Xabaringiz operatorlarga murojaat sifatida yuboriladi."
    )
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "Qo‘llab-quvvatlash",
            "speech",
            paragraphs=[
                "Muammoni qisqacha yozib yuboring.",
                "Xabaringiz operatorlarga murojaat sifatida yuboriladi.",
            ],
            footer=[rich_ce("hourglass"), " Xabar kutilmoqda"],
        ),
        fallback_html=fallback,
        reply_markup=cancel_keyboard(text_service),
    )


@router.message(Command("support"))
async def start_support(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await _prompt_for_support(message, state, text_service)


@router.callback_query(F.data == "support:new")
async def start_support_from_rich_button(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await callback.answer()
    if callback.message:
        await _prompt_for_support(callback.message, state, text_service)


@router.message(
    SupportState.waiting_for_message,
    F.text,
    ~F.text.startswith("/"),
)
async def submit_support_ticket(
    message: Message,
    bot: Bot,
    state: FSMContext,
    admin_service: AdminService,
    support_ticket_repo: SupportTicketRepository,
    text_service: TextService,
) -> None:
    body = message.text.strip()
    if not body:
        await safe_answer(message, "Iltimos, murojaat matnini kiriting.")
        return
    if len(body) > MAX_TICKET_MESSAGE_LENGTH:
        await safe_answer(
            message,
            f"Murojaat {MAX_TICKET_MESSAGE_LENGTH} belgidan oshmasligi kerak.",
        )
        return

    ticket_id = await support_ticket_repo.create(message.from_user.id, body)
    ticket = await support_ticket_repo.get(ticket_id)
    if ticket is None:
        raise RuntimeError(f"Created support ticket {ticket_id} could not be loaded")
    username = (
        f"@{html.escape(message.from_user.username)}"
        if message.from_user.username
        else "—"
    )
    fallback = (
        f"{ce('speech')} <b>Yangi murojaat #{ticket_id}</b>\n\n"
        f"Foydalanuvchi: {username} (<code>{message.from_user.id}</code>)\n\n"
        f"{html.escape(body)}"
    )
    notified_admins = 0
    for admin_id in await admin_service.admin_ids():
        try:
            await bot_send_rich_or_fallback(
                bot,
                admin_id,
                build_support_ticket_rich_message(
                    ticket_id, message.from_user.id, body
                ),
                fallback_html=fallback,
                reply_markup=support_ticket_keyboard(ticket_id),
            )
            notified_admins += 1
        except Exception:
            logger.exception(
                "Failed to notify admin %s about support ticket %s",
                admin_id,
                ticket_id,
            )

    await state.clear()
    if not notified_admins:
        support = html.escape(text_service.get_setting("support_username", "@admin"))
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                "Murojaat saqlandi",
                "warning",
                kv=[("Murojaat", f"#{ticket_id}")],
                paragraphs=[
                    "Operatorlarga avtomatik yetkazilmadi. Bevosita aloqa qiling.",
                ],
                footer=[rich_ce("speech"), f" Qo‘llab-quvvatlash: {support}"],
            ),
            fallback_html=(
                f"{ce('warning')} Murojaat <code>#{ticket_id}</code> saqlandi, "
                "lekin operatorlarga avtomatik yetkazilmadi.\n"
                f"Bevosita aloqa: {support}"
            ),
        )
        return
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "Murojaat qabul qilindi",
            "check",
            kv=[("Murojaat", f"#{ticket_id}")],
            paragraphs=["Xabaringiz operatorlarga yuborildi."],
            footer=[rich_ce("sparkle"), " Javob tez orada keladi"],
        ),
        fallback_html=(
            f"{ce('check')} Murojaatingiz qabul qilindi. "
            f"Murojaat raqami: <code>#{ticket_id}</code>."
        ),
    )


@router.callback_query(F.data.startswith("support_reply:"), IsAdminFilter())
async def start_ticket_reply(
    callback: CallbackQuery,
    state: FSMContext,
    support_ticket_repo: SupportTicketRepository,
    text_service: TextService,
) -> None:
    try:
        ticket_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Murojaat raqami noto‘g‘ri.", show_alert=True)
        return
    ticket = await support_ticket_repo.get(ticket_id)
    if not ticket or ticket["status"] != "open":
        await callback.answer("Murojaat topilmadi yoki yopilgan.", show_alert=True)
        return
    await state.set_state(AdminState.support_waiting_reply)
    await state.update_data(support_ticket_id=ticket_id)
    if callback.message:
        await safe_answer(
            callback.message,
            f"{ce('write')} <b>#{ticket_id}</b> murojaatiga javob matnini yuboring:",
            reply_markup=cancel_keyboard(text_service),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("support_close:"), IsAdminFilter())
async def close_support_ticket(
    callback: CallbackQuery,
    bot: Bot,
    support_ticket_repo: SupportTicketRepository,
) -> None:
    try:
        ticket_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Murojaat raqami noto‘g‘ri.", show_alert=True)
        return
    ticket = await support_ticket_repo.get(ticket_id)
    if not ticket:
        await callback.answer("Murojaat topilmadi.", show_alert=True)
        return
    if not await support_ticket_repo.close(ticket_id):
        await callback.answer("Murojaat allaqachon yopilgan.", show_alert=True)
        return
    await bot_send_rich_or_fallback(
        bot,
        int(ticket["user_id"]),
        build_panel_rich_message(
            "Murojaat yopildi",
            "check",
            kv=[("Murojaat", f"#{ticket_id}")],
            paragraphs=["Qo‘llab-quvvatlash murojaatingiz yopildi."],
            footer=[rich_ce("sparkle"), " Yana yordam kerak bo‘lsa, /support"],
        ),
        fallback_html=(
            f"{ce('check')} Qo‘llab-quvvatlash murojaatingiz "
            f"<code>#{ticket_id}</code> yopildi."
        ),
    )
    await callback.answer("Murojaat yopildi.")


@router.message(
    AdminState.support_waiting_reply,
    F.text,
    ~F.text.startswith("/"),
    IsAdminFilter(),
)
async def send_ticket_reply(
    message: Message,
    bot: Bot,
    state: FSMContext,
    support_ticket_repo: SupportTicketRepository,
) -> None:
    reply = message.text.strip()
    if not reply:
        await safe_answer(message, "Javob matni bo‘sh bo‘lmasin.")
        return
    data = await state.get_data()
    ticket_id = int(data.get("support_ticket_id", 0))
    ticket = await support_ticket_repo.get(ticket_id)
    if not ticket or ticket["status"] != "open":
        await state.clear()
        await safe_answer(message, "Murojaat topilmadi yoki yopilgan.")
        return
    if not await support_ticket_repo.add_message(ticket_id, message.from_user.id, reply):
        await state.clear()
        await safe_answer(message, "Murojaatga javob yuborib bo‘lmadi.")
        return
    try:
        await bot_send_rich_or_fallback(
            bot,
            int(ticket["user_id"]),
            build_panel_rich_message(
                f"Operator javobi · #{ticket_id}",
                "speech",
                kv=[("Murojaat", f"#{ticket_id}")],
                paragraphs=[reply],
                footer=[rich_ce("sparkle"), " Operator javobi"],
            ),
            fallback_html=(
                f"{ce('speech')} <b>Operator javobi · #{ticket_id}</b>\n\n"
                f"{html.escape(reply)}"
            ),
        )
    except Exception:
        logger.exception("Failed to deliver reply to support ticket %s", ticket_id)
        await safe_answer(
            message,
            "Javob saqlandi, lekin foydalanuvchiga yetkazilmadi. "
            "U botni qayta ochganini tekshiring.",
        )
        await state.clear()
        return
    await state.clear()
    await safe_answer(message, f"{ce('check')} Javob #{ticket_id} murojaatiga yuborildi.")
