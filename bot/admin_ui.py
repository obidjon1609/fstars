import logging
from dataclasses import dataclass

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, Message
from aiogram import Bot

from bot.ui.telegram_ui import safe_edit_text, safe_send_message


logger = logging.getLogger(__name__)

ADMIN_MENU_LABELS: dict[str, str] = {
    "menu": "Admin",
    "stats": "Statistika",
    "orders": "Buyurtmalar",
    "orders:pending": "Tasdiq kutayotganlar",
    "orders:processing": "Jarayondagi buyurtmalar",
    "orders:detail": "Buyurtma tafsiloti",
    "prices": "Narxlar",
    "products": "Mahsulotlar",
    "product_category": "Mahsulotlar",
    "product": "Mahsulot",
    "settings": "Sozlamalar",
    "settings:payments": "To‘lovlar",
    "settings:channels": "Kanallar",
    "settings:general": "Umumiy",
    "content": "Matn va xabarlar",
    "cms": "Matn va tugmalar",
    "cms:item": "Matn tafsiloti",
    "growth": "Rag‘bat",
    "growth:referral": "Referal",
    "growth:promos": "Promokodlar",
    "growth:loyalty": "Sodiqlik",
    "services": "Xizmatlar",
    "admins": "Adminlar",
    "backup": "Baza zaxirasi",
    "contests": "Konkurslar",
    "contests:list": "Konkurslar ro‘yxati",
    "contests:detail": "Konkurs tafsiloti",
}

ADMIN_MENU_TREE: dict[str, tuple[tuple[str, str, str], ...]] = {
    "menu": (
        ("stats", "Statistika", "chart"),
        ("orders", "Buyurtmalar", "bag"),
        ("prices", "Narxlar", "money"),
        ("products", "Mahsulotlar", "bag"),
        ("settings", "Sozlamalar", "laptop"),
        ("content", "Matn va xabarlar", "memo"),
        ("growth", "Rag‘bat", "gift"),
        ("admins", "Adminlar", "users"),
        ("backup", "Baza zaxirasi", "inbox"),
        ("contests", "Konkurslar", "trophy"),
    ),
    "orders": (
        ("orders:pending", "Chek kutayotganlar", "hourglass"),
        ("orders:processing", "Jarayondagilar", "refresh"),
    ),
    "settings": (
        ("settings:payments", "To‘lovlar", "card"),
        ("settings:channels", "Kanallar", "megaphone"),
        ("settings:general", "Umumiy", "laptop"),
    ),
    "content": (
        ("cms", "Matn va tugmalar", "memo"),
        ("broadcast", "Ommaviy xabar", "megaphone"),
    ),
    "growth": (
        ("growth:referral", "Referal", "handshake"),
        ("growth:promos", "Promokodlar", "gift"),
        ("growth:loyalty", "Sodiqlik", "diamond"),
    ),
    "products": (
        ("product_category:gift", "Giftlar", "gift"),
        ("product_category:premium", "Premium", "diamond"),
        ("product_category:stars", "Stars paketlari", "stars"),
        ("product_category:smm", "SMM", "chart_up"),
    ),
}

ADMIN_MENU_PARENTS: dict[str, str] = {
    "stats": "menu",
    "orders": "menu",
    "orders:pending": "orders",
    "orders:processing": "orders",
    "orders:detail": "orders:pending",
    "prices": "menu",
    "products": "menu",
    "product_category": "products",
    "product": "product_category",
    "settings": "menu",
    "settings:payments": "settings",
    "settings:channels": "settings",
    "settings:general": "settings",
    "content": "menu",
    "cms": "content",
    "cms:item": "cms",
    "growth": "menu",
    "growth:referral": "growth",
    "growth:promos": "growth",
    "growth:loyalty": "growth",
    "services": "settings:general",
    "admins": "menu",
    "backup": "menu",
    "contests": "menu",
    "contests:list": "contests",
    "contests:detail": "contests:list",
}


@dataclass(frozen=True)
class AdminPanelRef:
    chat_id: int
    message_id: int
    path: str


_ADMIN_PANELS: dict[int, AdminPanelRef] = {}


def get_admin_panel(admin_id: int) -> AdminPanelRef | None:
    return _ADMIN_PANELS.get(admin_id)


def parent_menu(path: str) -> str:
    if path.startswith("product_category:"):
        return "products"
    if path.startswith("product:"):
        parts = path.split(":", 2)
        if len(parts) == 3:
            return f"product_category:{parts[1]}"
    if path.startswith("cms:item:"):
        return "cms"
    if path.startswith("contests:detail:"):
        return "contests:list"
    if path.startswith("orders:detail:"):
        parts = path.split(":", 3)
        if len(parts) >= 3:
            return f"orders:{parts[2]}"
    return ADMIN_MENU_PARENTS.get(path, "menu")


def menu_label(path: str) -> str:
    if path.startswith("product_category:"):
        return "Mahsulotlar"
    if path.startswith("product:"):
        return "Mahsulot"
    if path.startswith("cms:item:"):
        return "Matn tafsiloti"
    if path.startswith("contests:detail:"):
        return "Konkurs tafsiloti"
    if path.startswith("orders:detail:"):
        return "Buyurtma tafsiloti"
    return ADMIN_MENU_LABELS.get(path, "Admin")


def add_breadcrumb(text: str, path: str) -> str:
    labels = ["Admin"]
    chain: list[str] = []
    current = path
    while current != "menu":
        chain.append(menu_label(current))
        current = parent_menu(current)
        if current == "menu":
            break
    labels.extend(reversed(chain))
    breadcrumb = " › ".join(labels)
    return f"🧭 <b>{breadcrumb}</b>\n\n{text}"


async def render_admin_panel(
    bot: Bot,
    admin_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None,
    *,
    path: str,
    message: Message | None = None,
    chat_id: int | None = None,
) -> Message | bool:
    body = add_breadcrumb(text, path)
    current = _ADMIN_PANELS.get(admin_id)
    target_message = message
    target_chat_id = chat_id
    target_message_id: int | None = None

    if target_message is not None:
        target_chat_id = target_message.chat.id
        target_message_id = target_message.message_id
    elif current is not None:
        target_chat_id = current.chat_id
        target_message_id = current.message_id

    if target_message is not None:
        try:
            result = await safe_edit_text(
                target_message, body, reply_markup=reply_markup
            )
            _ADMIN_PANELS[admin_id] = AdminPanelRef(
                target_chat_id, target_message.message_id, path
            )
            return result
        except TelegramBadRequest as exc:
            logger.info("Admin panel edit failed; replacing panel: %s", exc)
    elif target_message_id is not None and target_chat_id is not None:
        try:
            result = await bot.edit_message_text(
                chat_id=target_chat_id,
                message_id=target_message_id,
                text=body,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
            _ADMIN_PANELS[admin_id] = AdminPanelRef(
                target_chat_id, target_message_id, path
            )
            return result
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                _ADMIN_PANELS[admin_id] = AdminPanelRef(
                    target_chat_id, target_message_id, path
                )
                return False
            logger.info("Stored admin panel edit failed; replacing panel: %s", exc)

    if target_chat_id is None:
        raise ValueError("Admin panel chat ID is required to send a new panel.")
    sent = await safe_send_message(
        bot,
        target_chat_id,
        body,
        reply_markup=reply_markup,
        parse_mode="HTML",
    )
    _ADMIN_PANELS[admin_id] = AdminPanelRef(
        target_chat_id, sent.message_id, path
    )
    return sent


async def delete_admin_input(message: Message) -> None:
    try:
        await message.delete()
    except TelegramBadRequest as exc:
        logger.warning(
            "Could not delete admin input message %s from chat %s: %s",
            message.message_id,
            message.chat.id,
            exc,
        )
