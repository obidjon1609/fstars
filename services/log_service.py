import logging
from typing import Any

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import Config
from bot.ui.custom_emojis import ce
from services.channel_service import channel_ref_from_link


logger = logging.getLogger(__name__)

_bot_username: str | None = None


async def _get_bot_username(bot: Bot) -> str:
    global _bot_username
    if _bot_username:
        return _bot_username
    try:
        me = await bot.get_me()
        _bot_username = me.username or ""
    except Exception as exc:
        logger.warning("Failed to resolve bot username: %s", exc)
        _bot_username = ""
    return _bot_username


SECTION_FOR_ORDER_TYPE: dict[str, str] = {
    "gift": "gift",
    "premium": "premium",
    "smm": "smm",
    "stars": "stars",
    "post_stars": "poststars",
    "topup": "topup",
    "apilarim_rent": "nft",
    "apilarim_nft": "nft",
    "apilarim_gift": "gift",
}

SECTION_LABELS: dict[str, str] = {
    "gift": "🎁 Giftlar",
    "premium": "💎 Premium",
    "smm": "📈 SMM",
    "stars": "⭐ Stars",
    "poststars": "⭐ Post Stars",
    "topup": "💳 Balans to'ldirish",
    "nft": "🖼 NFT'lar",
}


def _order_section(order: dict[str, Any]) -> str:
    return SECTION_FOR_ORDER_TYPE.get(str(order.get("order_type") or ""), "topup")


def _user_label(user: Any, order: dict[str, Any]) -> str:
    if user is None:
        return f"<code>{order.get('user_id')}</code>"
    if isinstance(user, dict):
        username = user.get("username")
        display = user.get("first_name") or user.get("full_name")
        user_id = user.get("user_id") or user.get("id")
    else:
        username = getattr(user, "username", None)
        display = getattr(user, "first_name", None) or getattr(user, "full_name", None)
        user_id = getattr(user, "id", None)
    uid = user_id or order.get("user_id")
    if username:
        name = f"@{str(username).lstrip('@')}"
    elif display:
        name = str(display)
    else:
        name = f"ID:{uid}"
    return f"{name} (<code>{uid}</code>)"


def _order_item_title(order: dict[str, Any]) -> str:
    title = order.get("item_title")
    if title:
        return str(title)
    order_type = str(order.get("order_type") or "buyurtma")
    labels = {
        "gift": "Gift",
        "premium": "Premium",
        "smm": "SMM xizmati",
        "stars": "Stars",
        "post_stars": "Post Stars",
        "topup": "Balans to'ldirish",
        "apilarim_rent": "NFT ijara",
        "apilarim_nft": "NFT sotib olish",
        "apilarim_gift": "Gift yuborish",
    }
    return labels.get(order_type, order_type)


def get_logs_channel(config: Config, text_service: Any = None) -> str:
    if text_service is not None:
        value = str(text_service.get_setting("logs_channel", "") or "").strip()
        if value:
            return value
        link = str(text_service.get_setting("logs_channel_link", "") or "").strip()
        ref = channel_ref_from_link(link)
        if ref is not None:
            return str(ref)
    return (config.logs_channel or "").strip()


async def _send_log(
    bot: Bot,
    config: Config,
    text: str,
    order: dict[str, Any],
    text_service: Any = None,
) -> None:
    channel = get_logs_channel(config, text_service)
    if not channel:
        return
    username = await _get_bot_username(bot)
    section = _order_section(order)
    buttons: list[list[InlineKeyboardButton]] = []
    if username:
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"🛍 {SECTION_LABELS.get(section, 'Bo\'lim')}ga o'tish",
                    url=f"https://t.me/{username}?start={section}",
                )
            ]
        )
        if str(order.get("order_type")) != "topup":
            buttons.append(
                [
                    InlineKeyboardButton(
                        text="💳 To'lash",
                        url=f"https://t.me/{username}?start=topup",
                    )
                ]
            )
    try:
        await bot.send_message(
            chat_id=channel,
            text=text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None,
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.warning("Failed to write to logs channel %s: %s", channel, exc)


async def log_order_created(
    bot: Bot,
    config: Config,
    order: dict[str, Any],
    user: Any = None,
    text_service: Any = None,
) -> None:
    try:
        text = (
            f"{ce('cart')} <b>Yangi buyurtma</b>\n\n"
            f"👤 { _user_label(user, order)}\n"
            f"📦 {_order_item_title(order)}\n"
            f"💰 <b>{int(order.get('amount_uzs') or 0):,} so'm</b>\n"
            f"🆔 <code>{order.get('order_uid')}</code>"
        )
        await _send_log(bot, config, text, order, text_service)
    except Exception as exc:
        logger.warning("log_order_created failed: %s", exc)


async def log_order_paid(
    bot: Bot,
    config: Config,
    order: dict[str, Any],
    method: str,
    user: Any = None,
    text_service: Any = None,
) -> None:
    try:
        text = (
            f"{ce('check')} <b>To'lov tasdiqlandi</b>\n\n"
            f"👤 {_user_label(user, order)}\n"
            f"📦 {_order_item_title(order)}\n"
            f"💳 Usul: <b>{method}</b>\n"
            f"💰 <b>{int(order.get('amount_uzs') or 0):,} so'm</b>\n"
            f"🆔 <code>{order.get('order_uid')}</code>"
        )
        await _send_log(bot, config, text, order, text_service)
    except Exception as exc:
        logger.warning("log_order_paid failed: %s", exc)
