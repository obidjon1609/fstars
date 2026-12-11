import html
import logging
import re
import time
from typing import Any

from aiogram import BaseMiddleware, Bot
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
)

from config import Config
from bot.ui.custom_emojis import ce
from bot.ui.telegram_ui import safe_answer


logger = logging.getLogger(__name__)

_MEMBER_CACHE: dict[tuple[str, int], tuple[bool, float]] = {}
_CACHE_TTL = 60.0
CHECK_CALLBACK = "chan_check"
_PENDING_UPDATE_TTL = 600.0
_PENDING_UPDATES: dict[int, tuple[Update, float]] = {}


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


def defer_user_update(user_id: int, update: Update) -> None:
    now = time.monotonic()
    expired = [
        pending_user_id
        for pending_user_id, (_, created_at) in _PENDING_UPDATES.items()
        if now - created_at >= _PENDING_UPDATE_TTL
    ]
    for pending_user_id in expired:
        _PENDING_UPDATES.pop(pending_user_id, None)
    _PENDING_UPDATES[int(user_id)] = (update, now)


def take_deferred_update(user_id: int) -> Update | None:
    pending = _PENDING_UPDATES.pop(int(user_id), None)
    if pending is None:
        return None
    update, created_at = pending
    if time.monotonic() - created_at >= _PENDING_UPDATE_TTL:
        return None
    return update


_TME_LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/(?:s/)?([^\s/?#]+)(?:/(\d+))?(?:/(\d+))?"
)


def channel_ref_from_link(raw: str) -> str | int | None:
    value = (raw or "").strip()
    if not value:
        return None
    if value.startswith(("@", "-")) or value.isdigit():
        return normalize_channel_ref(value)
    match = _TME_LINK_RE.search(value)
    if not match:
        return None
    first, second, _ = match.groups()
    if first == "c" and second:
        return int(f"-100{second}")
    if first in {"+", "joinchat"} or first.startswith("+"):
        return None
    return f"@{first}"


async def fetch_channel_title(bot: Bot, channel_ref: str | int) -> str:
    try:
        chat = await bot.get_chat(chat_id=channel_ref)
    except Exception as exc:
        logger.warning("Channel title lookup failed (%s): %s", channel_ref, exc)
        return ""
    title = getattr(chat, "title", None) or getattr(chat, "username", None) or ""
    return str(title).strip()


def get_required_channel(config: Config, text_service: Any = None) -> str:
    if text_service is not None:
        value = str(text_service.get_setting("required_channel", "") or "").strip()
        if value:
            return value
        link = str(text_service.get_setting("required_channel_link", "") or "").strip()
        ref = channel_ref_from_link(link)
        if ref is not None:
            return str(ref)
    return (config.required_channel or "").strip()


def get_required_channel_link(config: Config, text_service: Any = None) -> str:
    if text_service is not None:
        value = str(text_service.get_setting("required_channel_link", "") or "").strip()
        if value:
            return value
    return (config.required_channel_link or "").strip()


def channel_join_url(config: Config, text_service: Any = None) -> str | None:
    link = get_required_channel_link(config, text_service)
    if link:
        if link.startswith("@"):
            return f"https://t.me/{link.lstrip('@')}"
        return link
    channel = get_required_channel(config, text_service)
    if isinstance(channel, str) and channel.startswith("@"):
        return f"https://t.me/{channel.lstrip('@')}"
    return None


def channel_join_keyboard(config: Config, text_service: Any = None) -> InlineKeyboardMarkup:
    url = channel_join_url(config, text_service)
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


def join_prompt_text(config: Config, text_service: Any = None) -> str:
    channel_label = ""
    if text_service is not None:
        channel_label = (
            str(text_service.get_setting("required_channel_title", "") or "").strip()
            or str(text_service.get_setting("required_channel", "") or "").strip()
        )
    channel_line = (
        f"{ce('megaphone')} Kanal: <b>{html.escape(channel_label)}</b>\n\n"
        if channel_label
        else "\n"
    )
    return (
        f"{ce('megaphone')} <b>Kanalimizga a'zo bo'ling</b>\n\n"
        f"{channel_line}"
        "Botdan foydalanish uchun avval majburiy kanalimizga a'zo bo'lishingiz kerak.\n"
        "Pastdagi tugma orqali a'zo bo'ling, so'ng <b>\"A'zolikni tekshirish\"</b> tugmasini bosing. "
        "Yuborgan xabaringiz 10 daqiqa ichida avtomatik davom etadi; "
        "inline tugmani bosgan bo'lsangiz, uni qayta bosing."
    )


async def send_join_prompt(
    target: Message | CallbackQuery, config: Config, text_service: Any = None
) -> None:
    if isinstance(target, CallbackQuery):
        await target.answer(
            "Avval majburiy kanalimizga a'zo bo'ling.", show_alert=True
        )
        if target.message:
            await safe_answer(
                target.message,
                join_prompt_text(config, text_service),
                reply_markup=channel_join_keyboard(config, text_service),
            )
        return
    await safe_answer(
        target,
        join_prompt_text(config, text_service),
        reply_markup=channel_join_keyboard(config, text_service),
    )


class RequiredChannelMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: Message | CallbackQuery, data: dict[str, Any]):
        config: Config | None = data.get("config")
        text_service = data.get("text_service")
        channel_raw = get_required_channel(config, text_service) if config else ""
        channel_ref = normalize_channel_ref(channel_raw) if channel_raw else None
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

        update = data.get("event_update")
        if isinstance(update, Update) and update.message is not None:
            defer_user_update(user.id, update)
        await send_join_prompt(event, config, text_service)
        return None
