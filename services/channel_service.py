import logging
import time
from typing import Any

from aiogram import BaseMiddleware, Bot
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import Config
from bot.ui.custom_emojis import ce
from bot.ui.telegram_ui import safe_answer


logger = logging.getLogger(__name__)

_MEMBER_CACHE: dict[tuple[str, int], tuple[bool, float]] = {}
_CACHE_TTL = 60.0
CHECK_CALLBACK = "chan_check"


def normalize_channel_ref(raw: str) -> str | int | None:
    value = (raw or "").strip()
    if not value:
        return None
    if value.startswith("@"):
        return value
    if value.startswith("-"):
        return value
    if value.isdigit():
        return int(value)
    if value.lstrip("-").isdigit():
        return int(value)
    return value


async def is_channel_member(bot: Bot, channel: str | int, user_id: int) -> bool:
    key = (str(channel), int(user_id))
    cached = _MEMBER_CACHE.get(key)
    if cached and time.monotonic() - cached[1] < _CACHE_TTL:
        return cached[0]

    result = True
    try:
        member = await bot.get_chat_member(chat_id=channel, user_id=user_id)
        status = str(getattr(member, "status", "")).lower()
        if status in {"creator", "administrator", "member"}:
            result = True
        elif status == "restricted":
            result = bool(getattr(member, "is_member", True))
        else:
            result = False
    except Exception as exc:
        logger.warning("Channel membership check failed (%s): %s", channel, exc)
        result = True  # fail-open: never brick the bot on misconfiguration

    _MEMBER_CACHE[key] = (result, time.monotonic())
    return result


def invalidate_member_cache(user_id: int) -> None:
    for key in [k for k in _MEMBER_CACHE if k[1] == int(user_id)]:
        _MEMBER_CACHE.pop(key, None)


def channel_join_url(config: Config) -> str | None:
    link = (config.required_channel_link or "").strip()
    if link:
        return link
    channel = config.required_channel
    if isinstance(channel, str) and channel.startswith("@"):
        return f"https://t.me/{channel.lstrip('@')}"
    return None


def channel_join_keyboard(config: Config) -> InlineKeyboardMarkup:
    url = channel_join_url(config)
    buttons: list[list[InlineKeyboardButton]] = []
    if url:
        buttons.append(
            [
                InlineKeyboardButton(
                    text="📢 Kanalga a'zo bo'lish",
                    url=url,
                )
            ]
        )
    buttons.append(
        [
            InlineKeyboardButton(
                text="✅ A'zolikni tekshirish",
                callback_data=CHECK_CALLBACK,
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def join_prompt_text(config: Config) -> str:
    return (
        f"{ce('megaphone')} <b>Kanalimizga a'zo bo'ling</b>\n\n"
        "Botdan foydalanish uchun avval majburiy kanalimizga a'zo bo'lishingiz kerak.\n"
        "Pastdagi tugma orqali a'zo bo'ling, so'ng <b>\"A'zolikni tekshirish\"</b> tugmasini bosing."
    )


async def send_join_prompt(target: Message | CallbackQuery, config: Config) -> None:
    if isinstance(target, CallbackQuery):
        await target.answer(
            "Avval majburiy kanalimizga a'zo bo'ling.", show_alert=True
        )
        if target.message:
            await safe_answer(
                target.message,
                join_prompt_text(config),
                reply_markup=channel_join_keyboard(config),
            )
        return
    await safe_answer(
        target,
        join_prompt_text(config),
        reply_markup=channel_join_keyboard(config),
    )


class RequiredChannelMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: Message | CallbackQuery, data: dict[str, Any]):
        config: Config | None = data.get("config")
        channel_ref = normalize_channel_ref(getattr(config, "required_channel", "") or "")
        if config is None or channel_ref is None:
            return await handler(event, data)

        user = getattr(event, "from_user", None)
        if user is None or user.id in config.admin_ids:
            return await handler(event, data)

        message = event if isinstance(event, Message) else event.message
        if message is None or message.chat.type != "private":
            return await handler(event, data)

        if isinstance(event, CallbackQuery) and event.data == CHECK_CALLBACK:
            return await handler(event, data)

        bot: Bot | None = data.get("bot")
        if bot is None:
            return await handler(event, data)

        member = await is_channel_member(bot, channel_ref, user.id)
        if member:
            return await handler(event, data)

        await send_join_prompt(event, config)
        return None
