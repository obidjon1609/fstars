from aiogram import F, Bot, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from bot.handlers.moderation import submit_receipt_to_admins
from config import Config
from database.repositories import OrderRepository
from services.text_service import TextService


router = Router()


@router.message(Command("shop", "app"))
async def open_shop_app(message: Message, config: Config) -> None:
    if not config.webapp_url:
        await message.answer(
            "WebApp hali sozlanmagan. Railway Variables bo'limiga WEBAPP_URL qo'shing."
        )
        return
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🛍️ Do'konni ochish",
                    web_app=WebAppInfo(url=config.webapp_url),
                )
            ]
        ]
    )
    await message.answer(
        "FStars do'konini oching — katalog, balans va buyurtmalar bir joyda.",
        reply_markup=keyboard,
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
    """Accept a receipt sent after a WebApp-created order."""
    order = await order_repo.get_latest_pending_order(message.from_user.id)
    if not order:
        return
    await submit_receipt_to_admins(
        bot,
        message,
        state,
        str(order["order_uid"]),
        order_repo,
        text_service,
        config,
    )
