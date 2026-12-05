from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from bot.filters import DynamicButtonFilter
from bot.keyboards.inline import webapp_inline_keyboard
from bot.keyboards.reply import admin_menu_keyboard, main_menu_keyboard
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce
from bot.ui.rich_views import build_welcome_rich_message, send_rich_or_fallback
from bot.ui.telegram_ui import safe_answer
from config import Config
from database.repositories import OrderRepository, UserRepository
from services.text_service import TextService


router = Router()


@router.message(CommandStart())
async def handle_start(
    message: Message,
    state: FSMContext,
    config: Config,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    await state.clear()
    referrer_id: int | None = None
    if message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) > 1 and parts[1].startswith("ref_"):
            raw_ref = parts[1][4:].strip()
            if raw_ref.isdigit():
                referrer_id = int(raw_ref)

    user, _ = await user_repo.get_or_create(
        user_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
        referrer_id=referrer_id,
    )
    full_name = str(user.get("full_name") or message.from_user.full_name)
    welcome = text_service.get_text("welcome_message", full_name=full_name)
    post_star_price = text_service.get_int_setting("post_star_price_uzs", 250)
    min_stars = text_service.get_int_setting("min_post_stars", 1)

    rich_msg = build_welcome_rich_message(
        full_name=full_name,
        welcome_html=welcome,
        post_star_price=post_star_price,
        min_stars=min_stars,
    )
    await send_rich_or_fallback(
        message,
        rich_msg,
        fallback_html=welcome,
        reply_markup=main_menu_keyboard(text_service),
        message_effect_id=EFFECT_CELEBRATION,
    )
    if config.webapp_url.startswith("https://"):
        await safe_answer(
            message,
            f"{ce('rocket')} <b>Yangi FStars Web-Ilova tayyor!</b>\n"
            "Do‘kon, Fragment NFTlar, SMM xizmatlar, Stars va TON to‘lovlari bitta ilovada:",
            reply_markup=webapp_inline_keyboard(config.webapp_url),
        )


@router.message(Command("app"))
async def handle_open_webapp(message: Message, config: Config) -> None:
    if not config.webapp_url.startswith("https://"):
        await safe_answer(
            message,
            f"{ce('warning')} <code>WEBAPP_URL</code> sozlanmagan (HTTPS manzil kerak).",
        )
        return
    await safe_answer(
        message,
        f"{ce('rocket')} <b>FStars Web-Ilova</b>\n\nQuyidagi tugma orqali yangi Mini App’ni oching:",
        reply_markup=webapp_inline_keyboard(config.webapp_url),
    )


@router.message(DynamicButtonFilter("btn_cancel"))
async def handle_cancel(
    message: Message,
    state: FSMContext,
    config: Config,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    current_state = await state.get_state()
    data = await state.get_data()
    is_admin_state = bool(
        current_state
        and current_state.startswith("AdminState:")
        and message.from_user
        and message.from_user.id in config.admin_ids
    )
    order_uid = data.get("order_uid")
    if order_uid and message.from_user:
        await order_repo.cancel_pending_order(str(order_uid), message.from_user.id)

    await state.clear()
    if is_admin_state:
        await safe_answer(
            message,
            f"{ce('cross')} Amal bekor qilindi.",
            reply_markup=admin_menu_keyboard(),
        )
        return
    await safe_answer(
        message,
        f"{ce('cross')} Amal bekor qilindi.",
        reply_markup=main_menu_keyboard(text_service),
    )
