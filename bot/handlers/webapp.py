from aiogram import F, Bot, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import KeyboardButton, Message, PreCheckoutQuery, ReplyKeyboardMarkup, WebAppInfo

from bot.handlers.moderation import submit_receipt_to_admins
from bot.keyboards.reply import admin_menu_keyboard
from config import Config
from database.repositories import OrderRepository
from services.text_service import TextService

router = Router()


def _webapp_keyboard(url: str, label: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label, web_app=WebAppInfo(url=url))]],
        resize_keyboard=True,
        is_persistent=True,
    )


def _webapp_url(config: Config) -> str:
    return f"{config.webapp_url.strip().rstrip('/')}/app"


@router.message(Command("shop", "app"))
async def open_shop_app(message: Message, config: Config) -> None:
    if not config.webapp_url.startswith("https://"):
        await message.answer("WebApp hali sozlanmagan. HTTPS WEBAPP_URL qo'shing.")
        return
    await message.answer(
        "FStars do'konini oching — katalog, balans va buyurtmalar bir joyda.",
        reply_markup=_webapp_keyboard(config.webapp_url, "🛍 FStars WebApp"),
    )


@router.message(Command("ad"))
async def open_admin_app(message: Message, config: Config) -> None:
    if not message.from_user or message.from_user.id not in config.admin_ids:
        await message.answer("Bu bo'lim faqat adminlar uchun.")
        return
    await message.answer(
        "⚡ Admin panel — kerakli boshqaruv bo‘limini tanlang:",
        reply_markup=admin_menu_keyboard(),
    )
    return
    if not config.webapp_url:
        await message.answer("WebApp hali sozlanmagan.")
        return
    await message.answer(
        "⚡ Admin Control Center — barcha boshqaruvlar bitta panelda.",
        reply_markup=_webapp_keyboard(f"{config.webapp_url}?view=admin", "⚡ Admin panel"),
    )


@router.pre_checkout_query()
async def approve_stars_checkout(query: PreCheckoutQuery) -> None:
    await query.answer(
        ok=query.invoice_payload.startswith("fstars:"),
        error_message="Buyurtma topilmadi",
    )


@router.message(F.successful_payment)
async def finish_stars_payment(message: Message, order_repo: OrderRepository) -> None:
    payment = message.successful_payment
    if not payment or not payment.invoice_payload.startswith("fstars:"):
        return
    order_uid = payment.invoice_payload.split(":", 1)[1]
    if await order_repo.mark_paid_external(
        order_uid, "telegram_stars", payment.telegram_payment_charge_id
    ):
        await message.answer(
            f"✅ Stars to'lovi qabul qilindi. Buyurtma: <code>{order_uid}</code>"
        )


@router.message(StateFilter(None), F.photo | F.document)
async def receive_webapp_receipt(
    message: Message,
    bot: Bot,
    state: FSMContext,
    config: Config,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    order = await order_repo.get_latest_pending_order(message.from_user.id)
    if not order:
        return
    await submit_receipt_to_admins(
        bot, message, state, str(order["order_uid"]), order_repo, text_service, config
    )
