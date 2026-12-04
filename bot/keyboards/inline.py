from typing import Any
from urllib.parse import quote
from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup


def _build_inline_button(
    text: str,
    callback_data: str | None = None,
    url: str | None = None,
    copy_text: CopyTextButton | None = None,
    style: str | None = None,
    icon_custom_emoji_id: str | None = None,
) -> InlineKeyboardButton:
    kwargs: dict[str, Any] = {"text": text}
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    if copy_text is not None:
        kwargs["copy_text"] = copy_text
    fields = InlineKeyboardButton.model_fields
    if style and "style" in fields:
        kwargs["style"] = style
    if icon_custom_emoji_id and "icon_custom_emoji_id" in fields:
        kwargs["icon_custom_emoji_id"] = icon_custom_emoji_id
    return InlineKeyboardButton(**kwargs)


def payment_keyboard(
    order_uid: str, card_number: str, show_balance_btn: bool
) -> InlineKeyboardMarkup:
    clean_card = card_number.replace(" ", "")
    rows: list[list[InlineKeyboardButton]] = [
        [
            _build_inline_button(
                text="📋 Karta raqamni nusxalash",
                copy_text=CopyTextButton(text=clean_card),
                style="primary",
            )
        ]
    ]
    if show_balance_btn:
        rows.append(
            [
                _build_inline_button(
                    text="💰 Balansdan to‘lash",
                    callback_data=f"pay_balance:{order_uid}",
                    style="success",
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="❌ Bekor qilish",
                callback_data=f"cancel_order:{order_uid}",
                style="danger",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def moderation_keyboard(order_uid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="✅ Tasdiqlash",
                    callback_data=f"mod_approve:{order_uid}",
                    style="success",
                ),
                _build_inline_button(
                    text="❌ Rad etish",
                    callback_data=f"mod_reject:{order_uid}",
                    style="danger",
                ),
            ]
        ]
    )


def manual_fulfillment_keyboard(order_uid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="🎯 Bajarildi deb belgilash",
                    callback_data=f"mod_complete:{order_uid}",
                    style="success",
                )
            ]
        ]
    )


def referral_keyboard(bot_username: str, user_id: int) -> InlineKeyboardMarkup:
    ref_url = f"https://t.me/{bot_username}?start=ref_{user_id}"
    share_text = quote("Telegram Stars, Gift va Premium xizmatlarini arzon narxda oling!")
    share_url = f"https://t.me/share/url?url={quote(ref_url)}&text={share_text}"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="📤 Do‘stlarga ulashish",
                    url=share_url,
                    style="primary",
                )
            ],
            [
                _build_inline_button(
                    text="📋 Havolani nusxalash",
                    copy_text=CopyTextButton(text=ref_url),
                    style="success",
                )
            ],
        ]
    )


def admin_cms_list_keyboard(texts: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for item in texts:
        prefix = "💬" if item["category"] == "message" else "🔘"
        rows.append(
            [
                _build_inline_button(
                    text=f"{prefix} {item['label']}",
                    callback_data=f"cms_view:{item['key']}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_cms_item_keyboard(key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="✏️ Tahrirlash",
                    callback_data=f"cms_edit:{key}",
                    style="primary",
                ),
                _build_inline_button(
                    text="♻️ Asliga qaytarish",
                    callback_data=f"cms_reset:{key}",
                    style="danger",
                ),
            ],
            [
                _build_inline_button(
                    text="⬅️ Ro‘yxatga qaytish",
                    callback_data="cms_back",
                )
            ],
        ]
    )


def admin_pricing_menu_keyboard(
    auto_price_enabled: str, markup_percent: int
) -> InlineKeyboardMarkup:
    auto_label = "🟢 Yoqilgan" if auto_price_enabled == "1" else "🔴 O‘chirilgan"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="⭐ Post Star narxini tahrirlash",
                    callback_data="price_edit_post_star",
                    style="primary",
                )
            ],
            [
                _build_inline_button(
                    text=f"🤖 Avtonarx: {auto_label}",
                    callback_data="auto_price_toggle",
                ),
                _build_inline_button(
                    text=f"📈 Ustama: {markup_percent}%",
                    callback_data="auto_price_markup",
                ),
            ],
            [
                _build_inline_button(
                    text="🎁 Giftlarni boshqarish",
                    callback_data="prod_cat:gift",
                ),
                _build_inline_button(
                    text="💎 Premiumlarni boshqarish",
                    callback_data="prod_cat:premium",
                ),
            ],
            [
                _build_inline_button(
                    text="🌟 Hisobga Stars boshqaruvi",
                    callback_data="prod_cat:stars",
                )
            ],
        ]
    )


def admin_products_manage_keyboard(
    products: list[dict[str, Any]], category: str
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for product in products:
        status_icon = "🟢" if int(product["is_active"]) == 1 else "🔴"
        rows.append(
            [
                _build_inline_button(
                    text=f"{status_icon} {product['title']} — {int(product['price_uzs']):,} so‘m",
                    callback_data=f"prod_item:{product['id']}",
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="➕ Yangi qo‘shish",
                callback_data=f"prod_add:{category}",
                style="success",
            ),
            _build_inline_button(
                text="⬅️ Orqaga",
                callback_data="price_menu_back",
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_product_item_keyboard(
    product_id: int, is_active: int, category: str
) -> InlineKeyboardMarkup:
    toggle_label = "🔴 O‘chirish" if is_active == 1 else "🟢 Yoqish"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="✏️ Narxni o‘zgartirish",
                    callback_data=f"prod_edit_price:{product_id}",
                    style="primary",
                ),
                _build_inline_button(
                    text=toggle_label,
                    callback_data=f"prod_toggle:{product_id}",
                ),
            ],
            [
                _build_inline_button(
                    text="🗑 O‘chirish",
                    callback_data=f"prod_delete:{product_id}",
                    style="danger",
                ),
                _build_inline_button(
                    text="⬅️ Orqaga",
                    callback_data=f"prod_cat:{category}",
                ),
            ],
        ]
    )


def admin_referral_keyboard(
    ref_enabled: str, bonus_type: str, bonus_amount: str
) -> InlineKeyboardMarkup:
    toggle_text = "🟢 Yoqish / 🔴 O‘chirish"
    toggle_style = "success" if ref_enabled != "1" else "danger"
    type_label = "Foiz (%)" if bonus_type == "purchase" else "Fiks (so‘m)"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text=f"{toggle_text}",
                    callback_data="ref_toggle",
                    style=toggle_style,
                )
            ],
            [
                _build_inline_button(
                    text=f"🔄 Bonus turini almashtirish ({type_label})",
                    callback_data="ref_switch_type",
                    style="primary",
                )
            ],
            [
                _build_inline_button(
                    text=f"✏️ Bonus miqdorini kiritish ({bonus_amount})",
                    callback_data="ref_edit_amount",
                )
            ],
        ]
    )


def admin_settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="💳 Karta raqamini o‘zgartirish",
                    callback_data="set_edit:card_number",
                    style="primary",
                )
            ],
            [
                _build_inline_button(
                    text="👤 Karta egasini o‘zgartirish",
                    callback_data="set_edit:card_holder",
                )
            ],
            [
                _build_inline_button(
                    text="🆘 Qo‘llab-quvvatlash username",
                    callback_data="set_edit:support_username",
                )
            ],
            [
                _build_inline_button(
                    text="🔢 Minimal Post Stars",
                    callback_data="set_edit:min_post_stars",
                )
            ],
            [
                _build_inline_button(
                    text="💎 TON ijara hamyoni",
                    callback_data="set_edit:rent_ton_wallet",
                    style="primary",
                )
            ],
        ]
    )


def admin_stats_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="📥 Bazani yuklash",
                    callback_data="admin_backup_db",
                    style="primary",
                )
            ]
        ]
    )


def nft_rent_catalog_keyboard(
    items: list[dict[str, Any]],
) -> InlineKeyboardMarkup:
    rows = [
        [
            _build_inline_button(
                text=f"{item['title']} — {item['daily_price']}",
                callback_data=f"rent_nft:{item['id']}",
            )
        ]
        for item in items
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def rent_admin_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="➕ NFT qo‘shish",
                    callback_data="rentadmin_add",
                    style="success",
                ),
                _build_inline_button(
                    text="📋 NFT ro‘yxati",
                    callback_data="rentadmin_list",
                ),
            ],
            [
                _build_inline_button(
                    text="🧾 Ijara buyurtmalari",
                    callback_data="rentadmin_orders",
                )
            ],
        ]
    )


def rent_admin_items_keyboard(
    items: list[dict[str, Any]],
) -> InlineKeyboardMarkup:
    rows = [
        [
            _build_inline_button(
                text=f"{'🟢' if item['is_active'] else '🔴'} {item['title']}",
                callback_data=f"rentadmin_item:{item['id']}",
            )
        ]
        for item in items
    ]
    rows.append(
        [
            _build_inline_button(
                text="➕ NFT qo‘shish",
                callback_data="rentadmin_add",
                style="success",
            ),
            _build_inline_button(text="↩️ Orqaga", callback_data="rentadmin_back"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def rent_admin_item_keyboard(nft_id: int, is_active: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="💰 Kunlik narxni o‘zgartirish",
                    callback_data=f"rentadmin_price:{nft_id}",
                    style="primary",
                )
            ],
            [
                _build_inline_button(
                    text="🔴 Ijarani yopish" if is_active else "🟢 Ijarani yoqish",
                    callback_data=f"rentadmin_toggle:{nft_id}",
                ),
                _build_inline_button(
                    text="↩️ Orqaga", callback_data="rentadmin_list"
                ),
            ]
        ]
    )


def rent_payment_review_keyboard(rental_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="✅ To‘lov tekshirildi",
                    callback_data=f"rent_payment_ok:{rental_id}",
                    style="success",
                )
            ]
        ]
    )


def rent_payment_keyboard(rental_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="❌ Bekor qilish (faqat TON yubormagan bo‘lsangiz)",
                    callback_data=f"rent_cancel:{rental_id}",
                    style="danger",
                )
            ]
        ]
    )


def rent_installation_keyboard(rental_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="✅ Fragment’da o‘rnatildi — ijarani boshlash",
                    callback_data=f"rent_activate:{rental_id}",
                    style="success",
                )
            ]
        ]
    )


def rent_removal_keyboard(rental_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="✅ Fragment’dan olib tashlandi",
                    callback_data=f"rent_remove_done:{rental_id}",
                    style="success",
                )
            ]
        ]
    )
