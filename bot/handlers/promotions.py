import re
import logging
from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.filters import IsAdminFilter
from bot.keyboards.inline import promo_admin_keyboard
from bot.keyboards.reply import cancel_keyboard
from bot.states import AdminState, PromoState
from bot.ui.custom_emojis import ce
from bot.ui.rich_views import (
    build_promo_redeemed_rich_message,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer, safe_edit_text
from database.repositories import AuditRepository, PromotionRepository
from services.text_service import TextService


logger = logging.getLogger(__name__)
router = Router()
PROMO_CODE_RE = re.compile(r"^[A-Z0-9_-]{3,24}$")


async def _redeem_promo(
    message: Message, raw_code: str, promo_repo: PromotionRepository
) -> None:
    code = raw_code.strip().upper()
    if not PROMO_CODE_RE.fullmatch(code):
        await safe_answer(message, f"{ce('warning')} Promo kod formati noto‘g‘ri.")
        return
    status, amount = await promo_repo.redeem(code, message.from_user.id)
    if status != "redeemed":
        messages = {
            "unavailable": "Bu promo kod topilmadi yoki o‘chirib qo‘yilgan.",
            "expired": "Promo kodning amal qilish muddati tugagan.",
            "exhausted": "Promo koddan foydalanish limiti tugagan.",
            "already_used": "Siz bu promo koddan avval foydalangansiz.",
            "user_missing": "Avval /start buyrug‘i orqali botni ishga tushiring.",
        }
        await safe_answer(
            message,
            f"{ce('warning')} {messages.get(status, 'Promo kodni faollashtirib bo‘lmadi.')}",
        )
        return

    await send_rich_or_fallback(
        message,
        build_promo_redeemed_rich_message(code, amount),
        fallback_html=(
            f"{ce('check')} Promo kod <code>{code}</code> faollashtirildi.\n"
            f"Balansga <b>{amount:,} so‘m</b> qo‘shildi."
        ),
    )


@router.message(Command("promo"))
async def promo_command(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    text_service: TextService,
    promotion_repo: PromotionRepository,
) -> None:
    if command.args:
        await _redeem_promo(message, command.args, promotion_repo)
        return
    await state.set_state(PromoState.waiting_for_code)
    await safe_answer(
        message,
        f"{ce('gift')} Promo kodni yuboring yoki <code>/promo KOD</code> shaklida kiriting:",
        reply_markup=cancel_keyboard(text_service),
    )


@router.callback_query(F.data == "promo:enter")
async def promo_from_rich_button(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
) -> None:
    await callback.answer()
    if callback.message:
        await state.set_state(PromoState.waiting_for_code)
        await safe_answer(
            callback.message,
            f"{ce('gift')} Promo kodni yuboring:",
            reply_markup=cancel_keyboard(text_service),
        )


@router.message(PromoState.waiting_for_code, F.text, ~F.text.startswith("/"))
async def redeem_entered_promo(
    message: Message, state: FSMContext, promotion_repo: PromotionRepository
) -> None:
    await state.clear()
    await _redeem_promo(message, message.text, promotion_repo)


@router.callback_query(F.data == "promo_admin:new", IsAdminFilter())
async def start_promo_creation(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.promo_waiting_details)
    if callback.message:
        await safe_answer(
            callback.message,
            f"{ce('gift')} Kod, balans bonusi, foydalanish limiti va ixtiyoriy amal qilish kunini kiriting:\n"
            "<code>KOD SUMMA LIMIT [KUN]</code>\nMasalan: <code>YANGI500 5000 100 30</code>. "
            "Kun o‘rniga 0 kiritsangiz, muddatsiz bo‘ladi.",
            reply_markup=cancel_keyboard(text_service),
        )
    await callback.answer()


@router.message(
    AdminState.promo_waiting_details,
    F.text,
    ~F.text.startswith("/"),
    IsAdminFilter(),
)
async def create_promo(
    message: Message,
    state: FSMContext,
    promotion_repo: PromotionRepository,
    audit_repo: AuditRepository,
) -> None:
    parts = message.text.split()
    if len(parts) not in {3, 4}:
        await safe_answer(message, "Format: <code>KOD SUMMA LIMIT [KUN]</code>")
        return
    code = parts[0].upper()
    if not PROMO_CODE_RE.fullmatch(code):
        await safe_answer(message, "Kod 3–24 ta lotin harfi, raqam, _ yoki - dan iborat bo‘lsin.")
        return
    if not parts[1].isdigit() or not parts[2].isdigit():
        await safe_answer(message, "Summa va limit musbat butun son bo‘lishi kerak.")
        return
    amount, limit = int(parts[1]), int(parts[2])
    days = int(parts[3]) if len(parts) == 4 and parts[3].isdigit() else -1
    if (
        amount < 1
        or amount > 10_000_000
        or limit < 1
        or limit > 100_000
        or days < 0
        or days > 3650
    ):
        await safe_answer(
            message,
            "Summa 1–10 000 000, limit 1–100 000, amal qilish kuni 0–3650 oralig‘ida bo‘lsin.",
        )
        return
    expires_at = (
        (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        if days
        else None
    )
    if not await promotion_repo.create(
        code, amount, limit, expires_at, message.from_user.id
    ):
        await safe_answer(message, f"{ce('warning')} Bu promo kod avval yaratilgan.")
        return
    await audit_repo.log(
        message.from_user.id,
        "create_promo",
        f"code={code},amount={amount},limit={limit}",
    )
    await state.clear()
    await safe_answer(
        message,
        f"{ce('check')} <b>{code}</b> promo kodi yaratildi.\n"
        f"Bonus: {amount:,} so‘m · Limit: {limit} ta.",
        reply_markup=promo_admin_keyboard(await promotion_repo.list_recent()),
    )


@router.callback_query(F.data.startswith("promo_admin:toggle:"), IsAdminFilter())
async def toggle_promo(
    callback: CallbackQuery, promotion_repo: PromotionRepository
) -> None:
    code = callback.data.rsplit(":", 1)[-1]
    promos = await promotion_repo.list_recent()
    selected = next((promo for promo in promos if promo["code"] == code), None)
    if not selected:
        await callback.answer("Promo kod topilmadi.", show_alert=True)
        return
    updated = await promotion_repo.set_active(code, not bool(selected["is_active"]))
    if not updated:
        await callback.answer("Promo kod holatini o‘zgartirib bo‘lmadi.", show_alert=True)
        return
    refreshed = await promotion_repo.list_recent()
    if callback.message:
        await safe_edit_text(
            callback.message,
            f"{ce('gift')} <b>Promokodlar</b>\n\nRo‘yxatdagi kod ustiga bosib uni yoqing yoki o‘chiring.",
            reply_markup=promo_admin_keyboard(refreshed),
        )
    await callback.answer("Holat yangilandi.")

