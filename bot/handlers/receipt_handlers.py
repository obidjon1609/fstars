from aiogram import F, Bot, Router
from aiogram.fsm.context import FSMContext
from aiogram.filters import StateFilter
from aiogram.types import Message

from bot.handlers.moderation import submit_receipt_to_admins
from config import Config
from database.repositories import OrderRepository
from services.text_service import TextService


router = Router()


@router.message(StateFilter(None), F.photo | F.document)
async def receive_receipt(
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
