from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from bot.filters import DynamicButtonFilter
from bot.handlers.moderation import submit_receipt_to_admins
from bot.keyboards.inline import payment_keyboard
from bot.keyboards.reply import cancel_keyboard
from bot.states import TopupState
from bot.ui.custom_emojis import ce, rich_ce
from bot.ui.rich_views import (
    build_invoice_rich_message,
    build_panel_rich_message,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer
from config import Config
from database.repositories import OrderRepository
from services.admin_service import AdminService
from services.log_service import log_order_created
from services.order_service import OrderService
from services.pricing_service import getStarsPrice
from services.text_service import TextService
from services.ton_service import uzs_to_stars


router = Router()
MAX_TOPUP_UZS = 1_000_000_000


@router.message(DynamicButtonFilter("btn_topup"))
async def start_topup(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(TopupState.waiting_for_amount)
    prompt_html = text_service.get_text("topup_ask_amount")
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "Hisobni to‘ldirish",
            "card",
            kv=[("Minimal summa", "1 000 so‘m"), ("Maksimal summa", f"{MAX_TOPUP_UZS:,} so‘m")],
            paragraphs=["To‘ldirmoqchi bo‘lgan summani so‘mda kiriting:"],
            footer=[rich_ce("hourglass"), " Summa kutilmoqda"],
        ),
        fallback_html=prompt_html,
        reply_markup=cancel_keyboard(text_service),
    )


@router.message(TopupState.waiting_for_amount, F.text, ~F.text.startswith("/"))
async def process_topup_amount(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit():
        await safe_answer(message, f"{ce('warning')} Iltimos, faqat butun son kiriting.")
        return

    amount_uzs = int(raw)
    if amount_uzs < 1000 or amount_uzs > MAX_TOPUP_UZS:
        await safe_answer(
            message,
            f"{ce('warning')} Summa <b>1 000</b> dan <b>{MAX_TOPUP_UZS:,} so‘m</b> gacha bo‘lishi kerak.",
        )
        return

    order_uid = OrderService.generate_order_uid()
    created = await order_repo.create_order(
        order_uid=order_uid,
        user_id=message.from_user.id,
        order_type="topup",
        target="balance",
        quantity=1,
        amount_uzs=amount_uzs,
        payment_method="p2p_card",
        status="pending",
        item_title="Hisobni to'ldirish",
    )
    await log_order_created(bot, config, created, message.from_user, text_service)
    await state.update_data(order_uid=order_uid)
    await state.set_state(TopupState.waiting_for_payment)

    card_number = text_service.get_setting("card_number", "8600 0000 0000 0000")
    card_holder = text_service.get_setting("card_holder", "Admin Name")
    invoice = text_service.get_text(
        "payment_invoice",
        order_uid=order_uid,
        item_title="Hisobni to‘ldirish",
        target=f"ID: {message.from_user.id}",
        amount=f"{amount_uzs:,}",
        card_number=card_number,
        card_holder=card_holder,
    )
    rich_inv = build_invoice_rich_message(
        order_uid=order_uid,
        item_title="Hisobni to‘ldirish",
        target=f"ID: {message.from_user.id}",
        amount_str=f"{amount_uzs:,}",
        card_number=card_number,
        card_holder=card_holder,
    )
    stars_amount = uzs_to_stars(
        amount_uzs, getStarsPrice(text_service)
    )
    show_ton_btn = bool(
        text_service.get_setting("ton_wallet")
        or text_service.get_setting("rent_ton_wallet")
    )
    await send_rich_or_fallback(
        message,
        rich_inv,
        fallback_html=invoice,
        reply_markup=payment_keyboard(
            order_uid,
            card_number,
            show_balance_btn=False,
            stars_amount=stars_amount,
            show_ton_btn=show_ton_btn,
        ),
    )


@router.message(TopupState.waiting_for_payment, ~(F.text & F.text.startswith("/")))
async def process_topup_receipt(
    message: Message,
    bot: Bot,
    state: FSMContext,
    config: Config,
    order_repo: OrderRepository,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    data = await state.get_data()
    order_uid = data.get("order_uid")
    if not order_uid:
        await state.clear()
        return
    await submit_receipt_to_admins(
        bot, message, state, order_uid, order_repo, text_service, admin_service
    )
