import re
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from bot.filters import DynamicButtonFilter
from bot.handlers.moderation import submit_receipt_to_admins
from bot.keyboards.inline import payment_keyboard
from bot.keyboards.reply import cancel_keyboard
from bot.states import PostStarsState
from bot.ui.custom_emojis import ce, rich_ce
from bot.ui.rich_views import (
    build_invoice_rich_message,
    build_panel_rich_message,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer
from bot.ui.widgets import send_stars_calculator_widget
from config import Config
from database.repositories import OrderRepository, UserRepository
from services.admin_service import AdminService
from services.log_service import log_order_created
from services.order_service import OrderService
from services.pricing_service import getStarsPrice
from services.text_service import TextService
from services.ton_service import uzs_to_stars


router = Router()
POST_LINK_PATTERN = re.compile(
    r"^https?://(?:t\.me|telegram\.me)/[A-Za-z0-9_]{4,}/\d+(?:\?.*)?$"
)
MAX_POST_STARS = 1_000_000
MAX_ORDER_UZS = 1_000_000_000


@router.message(DynamicButtonFilter("btn_post_stars"))
async def start_post_stars(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(PostStarsState.waiting_for_link)
    prompt_html = text_service.get_text("post_stars_ask_link")
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "Postga stars yuborish",
            "star",
            paragraphs=[
                "Ommaviy Telegram kanal yoki guruh postining havolasini yuboring:",
                "Masalan: https://t.me/channel/123",
            ],
            footer=[rich_ce("hourglass"), " Havola kutilmoqda"],
        ),
        fallback_html=prompt_html,
        reply_markup=cancel_keyboard(text_service),
    )


@router.message(PostStarsState.waiting_for_link, F.text, ~F.text.startswith("/"))
async def process_post_link(
    message: Message,
    state: FSMContext,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    link = message.text.strip()
    if not POST_LINK_PATTERN.match(link):
        await safe_answer(
            message,
            f"{ce('warning')} Havola noto‘g‘ri. Iltimos, ommaviy Telegram post havolasini yuboring:\n"
            "<i>Masalan: https://t.me/channel/123</i>",
        )
        return

    await state.update_data(post_link=link)
    await state.set_state(PostStarsState.waiting_for_amount)
    price = getStarsPrice(text_service)
    min_stars = text_service.get_int_setting("min_post_stars", 1)
    user = await user_repo.get_by_id(message.from_user.id)
    balance = float(user["balance"]) if user else 0.0

    amount_html = text_service.get_text(
        "post_stars_ask_amount", price=f"{price:,}", min_stars=min_stars
    )
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "Postga stars — miqdor",
            "star",
            kv=[
                ("1 ⭐ narxi", f"{price:,} so‘m"),
                ("Minimal miqdor", str(min_stars)),
                ("Maksimal miqdor", f"{MAX_POST_STARS:,}"),
                ("Balans", f"{balance:,.0f} so‘m"),
            ],
            paragraphs=["Yuboriladigan stars miqdorini kiriting:"],
            footer=[rich_ce("hourglass"), " Miqdor kutilmoqda"],
        ),
        fallback_html=amount_html,
        reply_markup=cancel_keyboard(text_service),
    )
    if message.chat.type == "private":
        await send_stars_calculator_widget(message, price, min_stars, balance)


@router.message(PostStarsState.waiting_for_amount, F.text, ~F.text.startswith("/"))
async def process_post_stars_amount(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    user_repo: UserRepository,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit():
        await safe_answer(message, f"{ce('warning')} Iltimos, faqat butun son kiriting.")
        return

    stars = int(raw)
    min_stars = text_service.get_int_setting("min_post_stars", 1)
    if stars < min_stars or stars > MAX_POST_STARS:
        await safe_answer(
            message,
            f"{ce('warning')} Miqdor <b>{min_stars}</b> dan <b>{MAX_POST_STARS:,}</b> gacha bo‘lishi kerak.",
        )
        return

    data = await state.get_data()
    link = data.get("post_link")
    if not link:
        await state.clear()
        return

    unit_price = getStarsPrice(text_service)
    amount_uzs = stars * unit_price
    if amount_uzs <= 0 or amount_uzs > MAX_ORDER_UZS:
        await safe_answer(message, f"{ce('warning')} Buyurtma summasi ruxsat etilgan limitdan oshdi.")
        return

    order_uid = OrderService.generate_order_uid()
    created = await order_repo.create_order(
        order_uid=order_uid,
        user_id=message.from_user.id,
        order_type="post_stars",
        target=link,
        quantity=stars,
        amount_uzs=amount_uzs,
        payment_method="p2p_card",
        status="pending",
        item_title=f"{stars} ta Post Stars",
    )
    await log_order_created(bot, config, created, message.from_user, text_service)
    await state.update_data(order_uid=order_uid)
    await state.set_state(PostStarsState.waiting_for_payment)

    user = await user_repo.get_by_id(message.from_user.id)
    show_balance_btn = bool(user and float(user["balance"]) >= amount_uzs)
    card_number = text_service.get_setting("card_number", "8600 0000 0000 0000")
    card_holder = text_service.get_setting("card_holder", "Admin Name")

    invoice = text_service.get_text(
        "payment_invoice",
        order_uid=order_uid,
        item_title=f"{stars} ta Post Stars",
        target=link,
        amount=f"{amount_uzs:,}",
        card_number=card_number,
        card_holder=card_holder,
    )
    rich_inv = build_invoice_rich_message(
        order_uid=order_uid,
        item_title=f"{stars} ta Post Stars",
        target=link,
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
            show_balance_btn,
            stars_amount=stars_amount,
            show_ton_btn=show_ton_btn,
        ),
    )


@router.message(PostStarsState.waiting_for_payment, ~(F.text & F.text.startswith("/")))
async def process_post_stars_receipt(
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
