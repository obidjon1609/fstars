from typing import Any
from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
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
    text_service: TextService, key: str, style: str | None = None
) -> KeyboardButton:
    label, emoji_id = text_service.get_button(key)
    return _build_reply_button(
        text=label, style=style, icon_custom_emoji_id=emoji_id
    )


def main_menu_keyboard(text_service: TextService) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = [
        [
            _cms_reply_button(text_service, "btn_gift", style="primary"),
            _cms_reply_button(text_service, "btn_topup", style="primary"),
        ],
        [
            _cms_reply_button(text_service, "btn_post_stars", style="primary"),
            _cms_reply_button(text_service, "btn_stars_account", style="primary"),
        ],
        [
            _cms_reply_button(text_service, "btn_premium"),
            _cms_reply_button(text_service, "btn_cabinet"),
        ],
        [_cms_reply_button(text_service, "btn_nft_rent", style="primary")],
        [
            _cms_reply_button(text_service, "btn_orders"),
            _cms_reply_button(text_service, "btn_top"),
        ],
    ]
    if text_service.get_setting("ref_enabled", "1") == "1":
        rows.append([_cms_reply_button(text_service, "btn_referral")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def cancel_keyboard(text_service: TextService) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[_cms_reply_button(text_service, "btn_cancel", style="danger")]],
        resize_keyboard=True,
    )


def target_keyboard(text_service: TextService) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [_cms_reply_button(text_service, "btn_self", style="primary")],
            [_cms_reply_button(text_service, "btn_cancel", style="danger")],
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
        current_row.append(_build_reply_button(btn_text, style="primary"))
        if len(current_row) == 2:
            rows.append(current_row)
            current_row = []
    if current_row:
        rows.append(current_row)
    rows.append([_cms_reply_button(text_service, "btn_cancel", style="danger")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_menu_keyboard() -> ReplyKeyboardMarkup:
    rows = [
        [
            _build_reply_button("📝 Matn va tugmalar (CMS)", style="primary"),
            _build_reply_button("💰 Tarif va narxlar", style="primary"),
        ],
        [
            _build_reply_button("🤝 Referal boshqaruvi"),
            _build_reply_button("💳 Karta va sozlamalar"),
        ],
        [
            _build_reply_button("📊 Statistika & Backup"),
            _build_reply_button("📢 Rassilka"),
        ],
        [_build_reply_button("💠 NFT ijarasi", style="primary")],
        [
            _build_reply_button("🔙 Foydalanuvchi menyusi", style="danger"),
        ],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)
