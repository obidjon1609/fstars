from typing import Any
from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from bot.ui.custom_emojis import ce_id, product_emoji_key
from services.text_service import TextService


def _build_reply_button(
    text: str,
    style: str | None = None,
    icon_custom_emoji_id: str | None = None,
) -> KeyboardButton:
    kwargs: dict[str, Any] = {"text": text}
    fields = KeyboardButton.model_fields
    if style and "style" in fields:
        kwargs["style"] = style
    if icon_custom_emoji_id and "icon_custom_emoji_id" in fields:
        kwargs["icon_custom_emoji_id"] = icon_custom_emoji_id
    return KeyboardButton(**kwargs)


def _cms_reply_button(
    text_service: TextService,
    key: str,
    style: str | None = None,
    fallback_emoji_key: str | None = None,
) -> KeyboardButton:
    label, emoji_id = text_service.get_button(key)
    resolved_emoji = emoji_id or (ce_id(fallback_emoji_key) if fallback_emoji_key else None)
    return _build_reply_button(
        text=label, style=style, icon_custom_emoji_id=resolved_emoji
    )


def main_menu_keyboard(text_service: TextService) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = [
        [
            _cms_reply_button(text_service, "btn_gift", style="primary", fallback_emoji_key="gift"),
            _cms_reply_button(text_service, "btn_topup", style="primary", fallback_emoji_key="card"),
        ],
        [
            _cms_reply_button(text_service, "btn_post_stars", style="primary", fallback_emoji_key="star"),
            _cms_reply_button(text_service, "btn_stars_account", style="primary", fallback_emoji_key="stars"),
        ],
        [
            _cms_reply_button(text_service, "btn_premium", fallback_emoji_key="diamond"),
            _cms_reply_button(text_service, "btn_cabinet", fallback_emoji_key="user"),
        ],
        [_cms_reply_button(text_service, "btn_nft_rent", style="primary", fallback_emoji_key="diamond")],
        [
            _cms_reply_button(text_service, "btn_orders", fallback_emoji_key="bag"),
            _cms_reply_button(text_service, "btn_top", fallback_emoji_key="trophy"),
        ],
    ]
    if text_service.get_setting("ref_enabled", "1") == "1":
        rows.append(
            [_cms_reply_button(text_service, "btn_referral", fallback_emoji_key="handshake")]
        )
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def cancel_keyboard(text_service: TextService) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [_cms_reply_button(text_service, "btn_cancel", style="danger", fallback_emoji_key="cross")]
        ],
        resize_keyboard=True,
    )


def target_keyboard(text_service: TextService) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [_cms_reply_button(text_service, "btn_self", style="primary", fallback_emoji_key="user")],
            [_cms_reply_button(text_service, "btn_cancel", style="danger", fallback_emoji_key="cross")],
        ],
        resize_keyboard=True,
    )


def products_reply_keyboard(
    products: list[dict[str, Any]], text_service: TextService
) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = []
    current_row: list[KeyboardButton] = []
    for product in products:
        btn_text = f"{product['title']} — {int(product['price_uzs']):,} so‘m"
        emoji_key = product_emoji_key(
            product.get("api_code"),
            str(product.get("category", "")),
            str(product.get("title", "")),
        )
        current_row.append(
            _build_reply_button(
                btn_text,
                style="primary",
                icon_custom_emoji_id=ce_id(emoji_key),
            )
        )
        if len(current_row) == 2:
            rows.append(current_row)
            current_row = []
    if current_row:
        rows.append(current_row)
    rows.append(
        [_cms_reply_button(text_service, "btn_cancel", style="danger", fallback_emoji_key="cross")]
    )
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


ADMIN_BTN_CMS = "Matn va tugmalar (CMS)"
ADMIN_BTN_PRICING = "Tarif va narxlar"
ADMIN_BTN_REFERRAL = "Referal boshqaruvi"
ADMIN_BTN_SETTINGS = "Karta va sozlamalar"
ADMIN_BTN_STATS = "Statistika & Backup"
ADMIN_BTN_BROADCAST = "Rassilka"
ADMIN_BTN_APILARIM = "Apilarim API"
ADMIN_BTN_CONTEST = "Konkurs"
ADMIN_BTN_USER_MENU = "Foydalanuvchi menyusi"


def admin_menu_keyboard() -> ReplyKeyboardMarkup:
    rows = [
        [
            _build_reply_button(ADMIN_BTN_CMS, style="primary", icon_custom_emoji_id=ce_id("memo")),
            _build_reply_button(ADMIN_BTN_PRICING, style="primary", icon_custom_emoji_id=ce_id("money")),
        ],
        [
            _build_reply_button(ADMIN_BTN_REFERRAL, icon_custom_emoji_id=ce_id("handshake")),
            _build_reply_button(ADMIN_BTN_SETTINGS, icon_custom_emoji_id=ce_id("card")),
        ],
        [
            _build_reply_button(ADMIN_BTN_STATS, icon_custom_emoji_id=ce_id("chart")),
            _build_reply_button(ADMIN_BTN_BROADCAST, icon_custom_emoji_id=ce_id("megaphone")),
        ],
        [
            _build_reply_button(ADMIN_BTN_APILARIM, style="primary", icon_custom_emoji_id=ce_id("diamond")),
            _build_reply_button(ADMIN_BTN_CONTEST, style="primary", icon_custom_emoji_id=ce_id("trophy")),
        ],
        [
            _build_reply_button(ADMIN_BTN_USER_MENU, style="danger", icon_custom_emoji_id=ce_id("home")),
        ],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)
