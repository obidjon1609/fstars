import html
import json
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
    channels = get_required_channels(config, text_service)
    if channels:
        return str(channels[0]["ref"])
    if text_service is not None:
        value = str(text_service.get_setting("required_channel", "") or "").strip()
        if value:
            return value
        link = str(text_service.get_setting("required_channel_link", "") or "").strip()
        ref = channel_ref_from_link(link)
        if ref is not None:
            return str(ref)
    return (config.required_channel or "").strip()


def get_required_channels(
    config: Config, text_service: Any = None
) -> list[dict[str, str]]:
    if text_service is not None:
        raw_channels = str(text_service.get_setting("required_channels", "") or "").strip()
        if raw_channels:
            try:
                configured = json.loads(raw_channels)
            except json.JSONDecodeError:
                logger.warning("Ignoring invalid required_channels setting")
                configured = []
            if isinstance(configured, list):
                channels: list[dict[str, str]] = []
                for item in configured:
                    if not isinstance(item, dict):
                        continue
                    ref = normalize_channel_ref(str(item.get("ref", "")))
                    if ref is None:
                        continue
                    link = str(item.get("link", "") or "").strip()
                    if not link and isinstance(ref, str) and ref.startswith("@"):
                        link = f"https://t.me/{ref.lstrip('@')}"
                    channels.append(
                        {
                            "ref": str(ref),
                            "link": link,
                            "title": str(item.get("title", "") or str(ref)),
                        }
                    )
                if channels:
                    return channels

    channel = ""
    link = ""
    title = ""
    if text_service is not None:
        channel = str(text_service.get_setting("required_channel", "") or "").strip()
        link = str(text_service.get_setting("required_channel_link", "") or "").strip()
        title = str(text_service.get_setting("required_channel_title", "") or "").strip()
    if not channel:
        channel = (config.required_channel or "").strip()
    if not link:
        link = (config.required_channel_link or "").strip()
    ref = normalize_channel_ref(channel) if channel else channel_ref_from_link(link)
    if ref is None:
        return []
    if not link and isinstance(ref, str) and ref.startswith("@"):
        link = f"https://t.me/{ref.lstrip('@')}"
    if link.startswith("@"):
        link = f"https://t.me/{link.lstrip('@')}"
    return [{"ref": str(ref), "link": link, "title": title or str(ref)}]


def get_required_channel_link(config: Config, text_service: Any = None) -> str:
    channels = get_required_channels(config, text_service)
    if channels:
        return channels[0]["link"]
    if text_service is not None:
        value = str(text_service.get_setting("required_channel_link", "") or "").strip()
        if value:
            return value
    return (config.required_channel_link or "").strip()


def channel_join_url(config: Config, text_service: Any = None) -> str | None:
    link = get_required_channel_link(config, text_service)
    return link or None


def channel_join_keyboard(config: Config, text_service: Any = None) -> InlineKeyboardMarkup:
    buttons: list[list[InlineKeyboardButton]] = []
    channels = get_required_channels(config, text_service)
    for index, channel in enumerate(channels, start=1):
        url = channel["link"]
        if not url:
            continue
        title = channel["title"]
        text = (
            f"📢 {title} kanaliga a'zo bo'lish"
            if len(channels) == 1
            else f"📢 {index}-kanalga a'zo bo'lish"
        )
        buttons.append(
            [
                InlineKeyboardButton(
                    text=text[:64],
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
    channels = get_required_channels(config, text_service)
    channel_label = ", ".join(channel["title"] for channel in channels)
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
        channels = get_required_channels(config, text_service) if config else []
        if config is None or not channels:
            return await handler(event, data)

        user = getattr(event, "from_user", None)
        if user is None:
            return await handler(event, data)
        admin_service = data.get("admin_service")
        if admin_service is not None:
            if await admin_service.is_admin(user.id):
                return await handler(event, data)
        elif user.id in config.admin_ids:
            return await handler(event, data)

        message = event if isinstance(event, Message) else event.message
        if message is None or message.chat.type != "private":
            return await handler(event, data)

        if isinstance(event, CallbackQuery) and event.data == CHECK_CALLBACK:
            return await handler(event, data)

        bot: Bot | None = data.get("bot")
        if bot is None:
            return await handler(event, data)

        member = True
        for channel in channels:
            channel_ref = normalize_channel_ref(channel["ref"])
            if channel_ref is None or not await is_channel_member(
                bot, channel_ref, user.id
            ):
                member = False
                break
        if member:
            return await handler(event, data)

        update = data.get("event_update")
        if isinstance(update, Update) and update.message is not None:
            defer_user_update(user.id, update)
        await send_join_prompt(event, config, text_service)
        return None
