from typing import Any
from urllib.parse import quote
from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)
from bot.ui.custom_emojis import ce_id, product_emoji_key


def _build_inline_button(
    text: str,
    callback_data: str | None = None,
    url: str | None = None,
    web_app: WebAppInfo | None = None,
    copy_text: CopyTextButton | None = None,
    style: str | None = None,
    icon_custom_emoji_id: str | None = None,
) -> InlineKeyboardButton:
    kwargs: dict[str, Any] = {"text": text}
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    if web_app is not None:
        kwargs["web_app"] = web_app
    if copy_text is not None:
        kwargs["copy_text"] = copy_text
    fields = InlineKeyboardButton.model_fields
    if style and "style" in fields:
        kwargs["style"] = style
    if icon_custom_emoji_id and "icon_custom_emoji_id" in fields:
        kwargs["icon_custom_emoji_id"] = icon_custom_emoji_id
    return InlineKeyboardButton(**kwargs)


def payment_keyboard(
    order_uid: str,
    card_number: str,
    show_balance_btn: bool,
    stars_amount: int = 0,
    show_ton_btn: bool = False,
) -> InlineKeyboardMarkup:
    clean_card = card_number.replace(" ", "")
    rows: list[list[InlineKeyboardButton]] = [
        [
            _build_inline_button(
                text="Karta raqamni nusxalash",
                copy_text=CopyTextButton(text=clean_card),
                style="primary",
                icon_custom_emoji_id=ce_id("card"),
            )
        ]
    ]
    pay_row: list[InlineKeyboardButton] = []
    if stars_amount > 0:
        pay_row.append(
            _build_inline_button(
                text=f"Stars ({stars_amount} ⭐)",
                callback_data=f"pay_stars:{order_uid}",
                style="primary",
                icon_custom_emoji_id=ce_id("star"),
            )
        )
    if show_ton_btn:
        pay_row.append(
            _build_inline_button(
                text="TON (Gram)",
                callback_data=f"pay_ton:{order_uid}",
                style="primary",
                icon_custom_emoji_id=ce_id("diamond"),
            )
        )
    if pay_row:
        rows.append(pay_row)
    if show_balance_btn:
        rows.append(
            [
                _build_inline_button(
                    text="Balansdan to‘lash",
                    callback_data=f"pay_balance:{order_uid}",
                    style="success",
                    icon_custom_emoji_id=ce_id("money"),
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Bekor qilish",
                callback_data=f"cancel_order:{order_uid}",
                style="danger",
                icon_custom_emoji_id=ce_id("cross"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def ton_payment_keyboard(order_uid: str, ton_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="TON Hamyonda to‘lash",
                    url=ton_url,
                    style="primary",
                    icon_custom_emoji_id=ce_id("diamond"),
                )
            ],
            [
                _build_inline_button(
                    text="To‘lovni avto-tekshirish",
                    callback_data=f"verify_ton:{order_uid}",
                    style="success",
                    icon_custom_emoji_id=ce_id("refresh"),
                )
            ],
            [
                _build_inline_button(
                    text="Orqaga",
                    callback_data=f"back_invoice:{order_uid}",
                    icon_custom_emoji_id=ce_id("home"),
                ),
                _build_inline_button(
                    text="Bekor qilish",
                    callback_data=f"cancel_order:{order_uid}",
                    style="danger",
                    icon_custom_emoji_id=ce_id("cross"),
                ),
            ],
        ]
    )


def admin_hub_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="CMS (Matn/Tugma)",
                    callback_data="adm_nav:cms",
                    style="primary",
                    icon_custom_emoji_id=ce_id("memo"),
                )
            ],
            [
                _build_inline_button(
                    text="Tarif & Mahsulotlar",
                    callback_data="adm_nav:pricing",
                    style="primary",
                    icon_custom_emoji_id=ce_id("money"),
                )
            ],
            [
                _build_inline_button(
                    text="Referal",
                    callback_data="adm_nav:referral",
                    icon_custom_emoji_id=ce_id("handshake"),
                )
            ],
            [
                _build_inline_button(
                    text="To‘lov & Sozlamalar",
                    callback_data="adm_nav:settings",
                    icon_custom_emoji_id=ce_id("card"),
                )
            ],
            [
                _build_inline_button(
                    text="Statistika & Backup",
                    callback_data="adm_nav:stats",
                    icon_custom_emoji_id=ce_id("chart"),
                )
            ],
            [
                _build_inline_button(
                    text="Apilarim API",
                    callback_data="adm_nav:apilarim",
                    icon_custom_emoji_id=ce_id("diamond"),
                )
            ],
            [
                _build_inline_button(
                    text="Rassilka",
                    callback_data="adm_nav:broadcast",
                    icon_custom_emoji_id=ce_id("megaphone"),
                )
            ],
            [
                _build_inline_button(
                    text="Konkurs",
                    callback_data="adm_nav:contest",
                    icon_custom_emoji_id=ce_id("trophy"),
                )
            ],
            [
                _build_inline_button(
                    text="Promokodlar",
                    callback_data="adm_nav:promos",
                    icon_custom_emoji_id=ce_id("gift"),
                ),
                _build_inline_button(
                    text="Sodiqlik darajalari",
                    callback_data="adm_nav:loyalty",
                    icon_custom_emoji_id=ce_id("trophy"),
                ),
            ],
            [
                _build_inline_button(
                    text="Jonli Admin Vidjet",
                    callback_data="open_widget:admin_stats",
                    style="success",
                    icon_custom_emoji_id=ce_id("laptop"),
                )
            ],
            [
                _build_inline_button(
                    text="Foydalanuvchi menyusi",
                    callback_data="adm_nav:user_menu",
                    style="danger",
                    icon_custom_emoji_id=ce_id("home"),
                )
            ],
        ]
    )


def webapp_inline_keyboard(webapp_url: str) -> InlineKeyboardMarkup:
    clean = webapp_url.rstrip("/")
    app_url = f"{clean}/app" if not clean.endswith("/app") else clean
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="FStars WebApp (Do‘konni ochish)",
                    web_app=WebAppInfo(url=app_url),
                    style="primary",
                    icon_custom_emoji_id=ce_id("rocket"),
                )
            ],
        ]
    )


def moderation_keyboard(order_uid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Tasdiqlash",
                    callback_data=f"mod_approve:{order_uid}",
                    style="success",
                    icon_custom_emoji_id=ce_id("check"),
                ),
                _build_inline_button(
                    text="Rad etish",
                    callback_data=f"mod_reject:{order_uid}",
                    style="danger",
                    icon_custom_emoji_id=ce_id("cross"),
                ),
            ]
        ]
    )


def manual_fulfillment_keyboard(order_uid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Bajarildi deb belgilash",
                    callback_data=f"mod_complete:{order_uid}",
                    style="success",
                    icon_custom_emoji_id=ce_id("target"),
                )
            ]
        ]
    )


def support_ticket_keyboard(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Javob yozish",
                    callback_data=f"support_reply:{ticket_id}",
                    style="primary",
                    icon_custom_emoji_id=ce_id("write"),
                ),
                _build_inline_button(
                    text="Yopish",
                    callback_data=f"support_close:{ticket_id}",
                    style="success",
                    icon_custom_emoji_id=ce_id("check"),
                ),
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
                    text="Do‘stlarga ulashish",
                    url=share_url,
                    style="primary",
                    icon_custom_emoji_id=ce_id("outbox"),
                )
            ],
            [
                _build_inline_button(
                    text="Havolani nusxalash",
                    copy_text=CopyTextButton(text=ref_url),
                    style="success",
                    icon_custom_emoji_id=ce_id("memo"),
                )
            ],
        ]
    )


def admin_cms_list_keyboard(texts: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for item in texts:
        emoji_key = "speech" if item["category"] == "message" else "sparkle"
        icon_id = item.get("custom_emoji_id") or ce_id(emoji_key)
        rows.append(
            [
                _build_inline_button(
                    text=item["label"],
                    callback_data=f"cms_view:{item['key']}",
                    icon_custom_emoji_id=icon_id,
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Admin Panel",
                callback_data="adm_nav:hub",
                icon_custom_emoji_id=ce_id("home"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_cms_item_keyboard(key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Tahrirlash",
                    callback_data=f"cms_edit:{key}",
                    style="primary",
                    icon_custom_emoji_id=ce_id("edit"),
                ),
                _build_inline_button(
                    text="Asliga qaytarish",
                    callback_data=f"cms_reset:{key}",
                    style="danger",
                    icon_custom_emoji_id=ce_id("refresh"),
                ),
            ],
            [
                _build_inline_button(
                    text="Ro‘yxatga qaytish",
                    callback_data="cms_back",
                    icon_custom_emoji_id=ce_id("home"),
                )
            ],
        ]
    )


def admin_pricing_menu_keyboard(
    auto_price_enabled: str,
    markup_percent: int,
    nft_markup_mode: str = "Foiz",
    nft_markup_value: str = "20%",
    stars_api_surcharge: int = 0,
) -> InlineKeyboardMarkup:
    is_auto = auto_price_enabled == "1"
    auto_label = "Yoqilgan" if is_auto else "O‘chirilgan"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Post Star narxini tahrirlash",
                    callback_data="price_edit_post_star",
                    style="primary",
                    icon_custom_emoji_id=ce_id("star"),
                )
            ],
            [
                _build_inline_button(
                    text=f"Avtonarx: {auto_label}",
                    callback_data="auto_price_toggle",
                    style="success" if is_auto else "danger",
                    icon_custom_emoji_id=ce_id("robot"),
                ),
                _build_inline_button(
                    text=f"Ustama: {markup_percent}%",
                    callback_data="auto_price_markup",
                    icon_custom_emoji_id=ce_id("chart_up"),
                ),
            ],
            [
                _build_inline_button(
                    text=f"NFT ustamasi: {nft_markup_mode}",
                    callback_data="nft_markup_mode_toggle",
                    icon_custom_emoji_id=ce_id("diamond"),
                ),
                _build_inline_button(
                    text=f"Qiymat: {nft_markup_value}",
                    callback_data="nft_markup_value",
                    icon_custom_emoji_id=ce_id("chart_up"),
                ),
            ],
            [
                _build_inline_button(
                    text=f"Stars API: +{stars_api_surcharge:,} so‘m/⭐",
                    callback_data="stars_api_surcharge",
                    icon_custom_emoji_id=ce_id("star"),
                )
            ],
            [
                _build_inline_button(
                    text="Giftlar",
                    callback_data="prod_cat:gift",
                    icon_custom_emoji_id=ce_id("gift"),
                ),
                _build_inline_button(
                    text="Premiumlar",
                    callback_data="prod_cat:premium",
                    icon_custom_emoji_id=ce_id("diamond"),
                ),
            ],
            [
                _build_inline_button(
                    text="Hisobga Stars",
                    callback_data="prod_cat:stars",
                    icon_custom_emoji_id=ce_id("stars"),
                ),
                _build_inline_button(
                    text="SMM xizmatlar",
                    callback_data="prod_cat:smm",
                    icon_custom_emoji_id=ce_id("chart_up"),
                ),
            ],
            [
                _build_inline_button(
                    text="Admin Panel",
                    callback_data="adm_nav:hub",
                    icon_custom_emoji_id=ce_id("home"),
                )
            ],
        ]
    )


def admin_products_manage_keyboard(
    products: list[dict[str, Any]], category: str
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for product in products:
        is_active = int(product["is_active"]) == 1
        emoji_key = (
            product_emoji_key(product.get("api_code"), category, product["title"])
            if is_active
            else "cross"
        )
        rows.append(
            [
                _build_inline_button(
                    text=f"{product['title']} — {int(product['price_uzs']):,} so‘m",
                    callback_data=f"prod_item:{product['id']}",
                    icon_custom_emoji_id=ce_id(emoji_key),
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Yangi qo‘shish",
                callback_data=f"prod_add:{category}",
                style="success",
                icon_custom_emoji_id=ce_id("plus"),
            ),
            _build_inline_button(
                text="Orqaga",
                callback_data="price_menu_back",
                icon_custom_emoji_id=ce_id("home"),
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_product_item_keyboard(
    product_id: int, is_active: int, category: str
) -> InlineKeyboardMarkup:
    toggle_label = "O‘chirish" if is_active == 1 else "Yoqish"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Narxni o‘zgartirish",
                    callback_data=f"prod_edit_price:{product_id}",
                    style="primary",
                    icon_custom_emoji_id=ce_id("edit"),
                ),
                _build_inline_button(
                    text=toggle_label,
                    callback_data=f"prod_toggle:{product_id}",
                    style="danger" if is_active == 1 else "success",
                    icon_custom_emoji_id=ce_id("cross" if is_active == 1 else "check"),
                ),
            ],
            [
                _build_inline_button(
                    text="O‘chirib tashlash",
                    callback_data=f"prod_delete:{product_id}",
                    style="danger",
                    icon_custom_emoji_id=ce_id("cross"),
                ),
                _build_inline_button(
                    text="Orqaga",
                    callback_data=f"prod_cat:{category}",
                    icon_custom_emoji_id=ce_id("home"),
                ),
            ],
        ]
    )


def admin_referral_keyboard(
    ref_enabled: str, bonus_type: str, bonus_amount: str
) -> InlineKeyboardMarkup:
    is_enabled = ref_enabled == "1"
    toggle_text = "Referalni o‘chirish" if is_enabled else "Referalni yoqish"
    toggle_style = "danger" if is_enabled else "success"
    type_label = "Foiz (%)" if bonus_type == "purchase" else "Fiks (so‘m)"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text=toggle_text,
                    callback_data="ref_toggle",
                    style=toggle_style,
                    icon_custom_emoji_id=ce_id("cross" if is_enabled else "check"),
                )
            ],
            [
                _build_inline_button(
                    text=f"Bonus turi ({type_label})",
                    callback_data="ref_switch_type",
                    style="primary",
                    icon_custom_emoji_id=ce_id("refresh"),
                )
            ],
            [
                _build_inline_button(
                    text=f"Bonus miqdori ({bonus_amount})",
                    callback_data="ref_edit_amount",
                    icon_custom_emoji_id=ce_id("edit"),
                )
            ],
            [
                _build_inline_button(
                    text="Admin Panel",
                    callback_data="adm_nav:hub",
                    icon_custom_emoji_id=ce_id("home"),
                )
            ],
        ]
    )


def admin_settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Karta raqamini o‘zgartirish",
                    callback_data="set_edit:card_number",
                    style="primary",
                    icon_custom_emoji_id=ce_id("card"),
                )
            ],
            [
                _build_inline_button(
                    text="Karta egasini o‘zgartirish",
                    callback_data="set_edit:card_holder",
                    icon_custom_emoji_id=ce_id("user"),
                )
            ],
            [
                _build_inline_button(
                    text="Qo‘llab-quvvatlash username",
                    callback_data="set_edit:support_username",
                    icon_custom_emoji_id=ce_id("speech"),
                )
            ],
            [
                _build_inline_button(
                    text="Minimal Post Stars",
                    callback_data="set_edit:min_post_stars",
                    icon_custom_emoji_id=ce_id("star"),
                )
            ],
            [
                _build_inline_button(
                    text="TON ijara hamyoni",
                    callback_data="set_edit:rent_ton_wallet",
                    style="primary",
                    icon_custom_emoji_id=ce_id("diamond"),
                ),
                _build_inline_button(
                    text="Asosiy TON hamyon",
                    callback_data="set_edit:ton_wallet",
                    style="primary",
                    icon_custom_emoji_id=ce_id("coin"),
                ),
            ],
            [
                _build_inline_button(
                    text="Stars kursi (UZS)",
                    callback_data="set_edit:stars_uzs_rate",
                    icon_custom_emoji_id=ce_id("star"),
                ),
                _build_inline_button(
                    text="TON kursi (UZS)",
                    callback_data="set_edit:ton_uzs_rate",
                    icon_custom_emoji_id=ce_id("chart_up"),
                ),
            ],
            [
                _build_inline_button(
                    text="Majburiy kanallar",
                    callback_data="set_edit:required_channel_link",
                    style="primary",
                    icon_custom_emoji_id=ce_id("megaphone"),
                ),
                _build_inline_button(
                    text="Loglar kanali linki",
                    callback_data="set_edit:logs_channel_link",
                    style="primary",
                    icon_custom_emoji_id=ce_id("memo"),
                ),
            ],
            [
                _build_inline_button(
                    text="Admin Panel",
                    callback_data="adm_nav:hub",
                    icon_custom_emoji_id=ce_id("home"),
                )
            ],
        ]
    )


def promo_admin_keyboard(
    promos: list[dict[str, Any]] | None = None,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            _build_inline_button(
                text="Yangi promokod",
                callback_data="promo_admin:new",
                style="primary",
                icon_custom_emoji_id=ce_id("plus"),
            )
        ]
    ]
    for promo in promos or []:
        code = str(promo["code"])
        state = "ON" if promo["is_active"] else "OFF"
        rows.append(
            [
                _build_inline_button(
                    text=f"{code} · {int(promo['used_count'])}/{int(promo['max_uses'])} · {state}",
                    callback_data=f"promo_admin:toggle:{code}",
                    icon_custom_emoji_id=ce_id("refresh"),
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Admin panel",
                callback_data="adm_nav:hub",
                icon_custom_emoji_id=ce_id("home"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def loyalty_admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Kumush chegarasi",
                    callback_data="set_edit:loyalty_silver_threshold",
                    icon_custom_emoji_id=ce_id("silver"),
                ),
                _build_inline_button(
                    text="Oltin chegarasi",
                    callback_data="set_edit:loyalty_gold_threshold",
                    icon_custom_emoji_id=ce_id("gold"),
                ),
            ],
            [
                _build_inline_button(
                    text="Platina chegarasi",
                    callback_data="set_edit:loyalty_platinum_threshold",
                    icon_custom_emoji_id=ce_id("diamond"),
                )
            ],
            [
                _build_inline_button(
                    text="Admin panel",
                    callback_data="adm_nav:hub",
                    icon_custom_emoji_id=ce_id("home"),
                )
            ],
        ]
    )


def admin_stats_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Bazani yuklash",
                    callback_data="admin_backup_db",
                    style="primary",
                    icon_custom_emoji_id=ce_id("inbox"),
                ),
                _build_inline_button(
                    text="Jonli Vidjet",
                    callback_data="open_widget:admin_stats",
                    style="success",
                    icon_custom_emoji_id=ce_id("chart"),
                ),
            ],
            [
                _build_inline_button(
                    text="Admin Panel",
                    callback_data="adm_nav:hub",
                    icon_custom_emoji_id=ce_id("home"),
                )
            ],
        ]
    )


APILARIM_SERVICES: tuple[tuple[str, str], ...] = (
    ("stars", "Stars yuborish"),
    ("premium", "Premium", ),
    ("gifts", "Oddiy giftlar"),
    ("rent", "NFT ijara"),
    ("nft", "NFT sotuv"),
)


def apilarim_nft_menu_keyboard(has_tc_link: bool = False) -> InlineKeyboardMarkup:
    link_label = "Profil: tc:// ulangan" if has_tc_link else "Profilni ulash (tc://)"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="NFT ijarasi",
                    callback_data="apirm_mode:rent",
                    style="primary",
                    icon_custom_emoji_id=ce_id("diamond"),
                ),
                _build_inline_button(
                    text="NFT sotib olish",
                    callback_data="apirm_mode:buy",
                    style="primary",
                    icon_custom_emoji_id=ce_id("gift"),
                ),
            ],
            [
                _build_inline_button(
                    text=link_label,
                    callback_data="apirm_tc_panel",
                    style="primary",
                    icon_custom_emoji_id=ce_id("key"),
                )
            ],
            [
                _build_inline_button(
                    text="Mening ijaralarim",
                    callback_data="apirm_my_rentals",
                    icon_custom_emoji_id=ce_id("card"),
                )
            ],
        ]
    )


def apilarim_profile_keyboard(has_tc_link: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            _build_inline_button(
                text="tc:// havolani o‘zgartirish" if has_tc_link else "tc:// havola kiritish",
                callback_data="apirm_tc_set",
                style="primary",
                icon_custom_emoji_id=ce_id("key"),
            )
        ]
    ]
    if has_tc_link:
        rows.append(
            [
                _build_inline_button(
                    text="Ulanishni o‘chirish",
                    callback_data="apirm_tc_remove",
                    icon_custom_emoji_id=ce_id("cross"),
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Orqaga",
                callback_data="apirm_back",
                icon_custom_emoji_id=ce_id("home"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def apilarim_rent_profile_keyboard(has_tc_link: bool) -> InlineKeyboardMarkup:
    display_label = (
        "Profilga chiqarish bilan"
        if has_tc_link
        else "tc:// havola kiritib chiqarish"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text=display_label,
                    callback_data="apirm_rent_profile:yes",
                    style="primary",
                    icon_custom_emoji_id=ce_id("diamond"),
                )
            ],
            [
                _build_inline_button(
                    text="Faqat ijaraga olish",
                    callback_data="apirm_rent_profile:no",
                    icon_custom_emoji_id=ce_id("card"),
                )
            ],
        ]
    )


def apilarim_rentals_keyboard(
    items: list[dict[str, Any]], has_tc_link: bool
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for idx, item in enumerate(items[:10]):
        name = str(item.get("nft_name") or item.get("title") or f"NFT #{idx + 1}")[:32]
        displayed = int(item.get("displayed_count") or 0)
        suffix = " ✓" if displayed > 0 else ""
        rows.append(
            [
                _build_inline_button(
                    text=f"Profilga chiqarish: {name}{suffix}",
                    callback_data=f"apirm_display:{idx}",
                    style="primary",
                    icon_custom_emoji_id=ce_id("diamond"),
                )
            ]
        )
    if not has_tc_link:
        rows.append(
            [
                _build_inline_button(
                    text="tc:// havola kiritish",
                    callback_data="apirm_tc_set",
                    icon_custom_emoji_id=ce_id("key"),
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Orqaga",
                callback_data="apirm_back",
                icon_custom_emoji_id=ce_id("home"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def apilarim_collections_keyboard(
    collections: list[dict[str, Any]], mode: str
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for idx, col in enumerate(collections[:30]):
        name = str(col.get("name") or col.get("title") or f"Kolleksiya #{idx + 1}")[:40]
        rows.append(
            [
                _build_inline_button(
                    text=name,
                    callback_data=f"apirm_col:{mode}:{idx}",
                    icon_custom_emoji_id=ce_id("folder"),
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Barcha NFT'lar",
                callback_data=f"apirm_col:{mode}:all",
                style="primary",
                icon_custom_emoji_id=ce_id("search"),
            ),
            _build_inline_button(
                text="Orqaga",
                callback_data="apirm_back",
                icon_custom_emoji_id=ce_id("home"),
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def apilarim_items_keyboard(
    items: list[dict[str, Any]], mode: str, cursor: str = ""
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for idx, item in enumerate(items[:20]):
        if mode == "rent":
            name = str(item.get("nft_name") or item.get("title") or f"NFT #{idx + 1}")[:36]
            price = item.get("price_per_day_uzs") or item.get("min_price_uzs") or ""
            label = f"{name} · {price} so‘m" if price else name
        else:
            name = str(item.get("nft_name") or item.get("title") or f"NFT #{idx + 1}")[:36]
            price = item.get("price_uzs") or item.get("cost_uzs") or ""
            label = f"{name} · {price} so‘m" if price else name
        rows.append(
            [
                _build_inline_button(
                    text=label[:60],
                    callback_data=f"apirm_item:{mode}:{idx}",
                    icon_custom_emoji_id=ce_id("diamond"),
                )
            ]
        )
    nav: list[InlineKeyboardButton] = []
    if cursor:
        nav.append(
            _build_inline_button(
                text="Keyingisi",
                callback_data=f"apirm_more:{mode}",
                icon_custom_emoji_id=ce_id("refresh"),
            )
        )
    nav.append(
        _build_inline_button(
            text="Kolleksiyalar",
            callback_data=f"apirm_collections:{mode}",
            icon_custom_emoji_id=ce_id("home"),
        )
    )
    rows.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=rows)


GIFT_CATALOG_PAGE_SIZE = 8


def apilarim_gifts_keyboard(
    items: list[dict[str, Any]], page: int = 0
) -> InlineKeyboardMarkup:
    """items: [{"idx": int, "label": str}] — idx indexes the FSM gift_items list."""
    total = len(items)
    page_size = GIFT_CATALOG_PAGE_SIZE
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(int(page), total_pages - 1))
    rows: list[list[InlineKeyboardButton]] = []
    for item in items[page * page_size : (page + 1) * page_size]:
        rows.append(
            [
                _build_inline_button(
                    text=str(item["label"])[:60],
                    callback_data=f"gift_sel:{item['idx']}",
                    icon_custom_emoji_id=ce_id("gift"),
                )
            ]
        )
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(
            _build_inline_button(
                text="◀ Oldingi",
                callback_data=f"gift_page:{page - 1}",
                icon_custom_emoji_id=ce_id("home"),
            )
        )
    if total_pages > 1:
        nav.append(
            _build_inline_button(
                text=f"{page + 1}/{total_pages}",
                callback_data="gift_noop",
                icon_custom_emoji_id=ce_id("bag"),
            )
        )
    if page < total_pages - 1:
        nav.append(
            _build_inline_button(
                text="Keyingi ▶",
                callback_data=f"gift_page:{page + 1}",
                icon_custom_emoji_id=ce_id("refresh"),
            )
        )
    if nav:
        rows.append(nav)
    rows.append(
        [
            _build_inline_button(
                text="Yopish",
                callback_data="gift_close",
                style="danger",
                icon_custom_emoji_id=ce_id("cross"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def apilarim_gift_prompt_keyboard(anonymous: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Sovg‘alar ro‘yxati",
                    callback_data="gift_back",
                    icon_custom_emoji_id=ce_id("home"),
                ),
                _build_inline_button(
                    text=(
                        "Anonim: yoqilgan"
                        if anonymous
                        else "Anonim: o‘chirilgan"
                    ),
                    callback_data="gift_anon",
                    style="primary" if anonymous else None,
                    icon_custom_emoji_id=ce_id("user"),
                ),
            ],
            [
                _build_inline_button(
                    text="Yopish",
                    callback_data="gift_close",
                    style="danger",
                    icon_custom_emoji_id=ce_id("cross"),
                )
            ],
        ]
    )


def apilarim_gift_error_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Qayta urinish",
                    callback_data="gift_retry",
                    style="primary",
                    icon_custom_emoji_id=ce_id("refresh"),
                ),
                _build_inline_button(
                    text="Yopish",
                    callback_data="gift_close",
                    style="danger",
                    icon_custom_emoji_id=ce_id("cross"),
                ),
            ]
        ]
    )


def admin_apilarim_keyboard(enabled: dict[str, bool]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for idx in range(0, len(APILARIM_SERVICES), 2):
        row: list[InlineKeyboardButton] = []
        for key, label in APILARIM_SERVICES[idx : idx + 2]:
            state_label = "ON" if enabled.get(key, True) else "OFF"
            style = "success" if enabled.get(key, True) else "danger"
            row.append(
                _build_inline_button(
                    text=f"{label}: {state_label}",
                    callback_data=f"apilarim_toggle:{key}",
                    style=style,
                    icon_custom_emoji_id=ce_id("check" if enabled.get(key, True) else "cross"),
                )
            )
        rows.append(row)
    rows.append(
        [
            _build_inline_button(
                text="Yangilash",
                callback_data="adm_nav:apilarim",
                icon_custom_emoji_id=ce_id("refresh"),
            ),
            _build_inline_button(
                text="Narxlar",
                callback_data="adm_nav:pricing",
                icon_custom_emoji_id=ce_id("money"),
            ),
        ]
    )
    rows.append(
        [
            _build_inline_button(
                text="Admin Panel",
                callback_data="adm_nav:hub",
                icon_custom_emoji_id=ce_id("home"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_contest_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _build_inline_button(
                    text="Yangi konkurs e'lon qilish",
                    callback_data="contest_admin:new",
                    style="primary",
                    icon_custom_emoji_id=ce_id("plus"),
                )
            ],
            [
                _build_inline_button(
                    text="Faol konkurslar",
                    callback_data="contest_admin:list",
                    icon_custom_emoji_id=ce_id("trophy"),
                ),
                _build_inline_button(
                    text="So'ngi konkurslar",
                    callback_data="contest_admin:recent",
                    icon_custom_emoji_id=ce_id("calendar"),
                ),
            ],
            [
                _build_inline_button(
                    text="Admin Panel",
                    callback_data="adm_nav:hub",
                    icon_custom_emoji_id=ce_id("home"),
                )
            ],
        ]
    )


def admin_contests_list_keyboard(
    contests: list[dict[str, Any]],
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for contest in contests:
        cid = int(contest["id"])
        count = int(contest.get("participants_count") or 0)
        status = str(contest.get("status") or "active")
        label = f"#{cid} - {count} ishtirokchi"
        if status == "finished":
            label += " (yakunlangan)"
        rows.append(
            [
                _build_inline_button(
                    text=label[:60],
                    callback_data=f"contest_admin:view:{cid}",
                    icon_custom_emoji_id=ce_id("trophy"),
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Orqaga",
                callback_data="contest_admin:menu",
                icon_custom_emoji_id=ce_id("home"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_contest_detail_keyboard(contest_id: int, is_active: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if is_active:
        rows.append(
            [
                _build_inline_button(
                    text="Golib tanlash va yakunlash",
                    callback_data=f"contest_admin:finish:{contest_id}",
                    style="primary",
                    icon_custom_emoji_id=ce_id("crown"),
                )
            ]
        )
    rows.append(
        [
            _build_inline_button(
                text="Orqaga",
                callback_data="contest_admin:list",
                icon_custom_emoji_id=ce_id("home"),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)
