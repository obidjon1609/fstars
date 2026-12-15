import asyncio
import html
import json
import logging
import os
import tempfile
from decimal import Decimal, InvalidOperation
from typing import Any
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, Message
from bot.filters import IsAdminFilter
from bot.keyboards.inline import (
    admin_apilarim_keyboard,
    admin_contest_keyboard,
    admin_cms_item_keyboard,
    admin_cms_list_keyboard,
    admin_hub_keyboard,
    admin_pricing_menu_keyboard,
    admin_product_item_keyboard,
    admin_products_manage_keyboard,
    admin_referral_keyboard,
    admin_settings_keyboard,
    admin_stats_keyboard,
    loyalty_admin_keyboard,
    promo_admin_keyboard,
)
from bot.keyboards.reply import (
    ADMIN_BTN_APILARIM,
    ADMIN_BTN_BROADCAST,
    ADMIN_BTN_CMS,
    ADMIN_BTN_PRICING,
    ADMIN_BTN_REFERRAL,
    ADMIN_BTN_SETTINGS,
    ADMIN_BTN_STATS,
    ADMIN_BTN_USER_MENU,
    cancel_keyboard,
    main_menu_keyboard,
)
from bot.states import AdminState
from bot.ui.custom_emojis import ce
from bot.ui.rich_views import build_admin_stats_rich_message, send_rich_or_fallback
from bot.ui.telegram_ui import safe_answer, safe_edit_text
from database import DatabaseManager
from database.repositories import (
    AuditRepository,
    OrderRepository,
    PromotionRepository,
    ProductRepository,
    UserRepository,
)
from services.apilarim_service import ApilarimService
from services.channel_service import (
    channel_ref_from_link,
    fetch_channel_title,
    normalize_channel_ref,
)
from services.gifter_service import GifterService
from services.pricing_service import PricingService, sync_star_prices
from services.rent_utils import is_valid_ton_address
from services.text_service import TextService


router = Router()
logger = logging.getLogger(__name__)

ALLOWED_SETTING_KEYS = frozenset(
    {
        "card_number",
        "card_holder",
        "support_username",
        "min_post_stars",
        "rent_ton_wallet",
        "ton_wallet",
        "ton_uzs_rate",
        "stars_uzs_rate",
        "ton_auto_verify",
        "nft_markup_percent",
        "apilarim_stars_enabled",
        "apilarim_premium_enabled",
        "apilarim_gifts_enabled",
        "apilarim_rent_enabled",
        "apilarim_nft_enabled",
        "required_channel_link",
        "logs_channel_link",
        "loyalty_silver_threshold",
        "loyalty_gold_threshold",
        "loyalty_platinum_threshold",
    }
)

CHANNEL_LINK_SETTINGS: dict[str, tuple[str, str]] = {
    "required_channel_link": ("required_channel", "required_channel_title"),
    "logs_channel_link": ("logs_channel", "logs_channel_title"),
}


def _parse_required_channels(raw: str) -> list[dict[str, str]]:
    channels: list[dict[str, str]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            raw_ref, raw_link = (part.strip() for part in line.split("|", 1))
            channel_ref = normalize_channel_ref(raw_ref)
            link = raw_link
            if channel_ref is None or not link.startswith(
                ("https://t.me/", "http://t.me/", "https://telegram.me/", "http://telegram.me/")
            ):
                raise ValueError("ID bilan birga to‘g‘ri Telegram havolasini kiriting.")
        else:
            if line.startswith("-") or line.isdigit():
                raise ValueError(
                    "Kanal IDsi bilan birga taklif havolasini "
                    "-100... | https://t.me/+... ko‘rinishida kiriting."
                )
            channel_ref = channel_ref_from_link(line)
            if channel_ref is None:
                raise ValueError(
                    "Kanalni aniqlab bo‘lmadi. Yopiq kanal uchun ID | havola formatidan foydalaning."
                )
            link = line
            if link.startswith("@"):
                link = f"https://t.me/{link.lstrip('@')}"
            elif link.startswith(("t.me/", "telegram.me/")):
                link = f"https://{link}"
            elif not link.startswith(("https://", "http://")):
                link = f"https://t.me/{str(channel_ref).lstrip('@')}"
        if not any(item["ref"] == str(channel_ref) for item in channels):
            channels.append({"ref": str(channel_ref), "link": link})
    if not channels:
        raise ValueError("Kamida bitta kanal kiriting.")
    return channels


APILARIM_ADMIN_SERVICES: tuple[tuple[str, str, str], ...] = (
    ("stars", "apilarim_stars_enabled", "Stars yuborish"),
    ("premium", "apilarim_premium_enabled", "Premium"),
    ("gifts", "apilarim_gifts_enabled", "Oddiy giftlar"),
    ("rent", "apilarim_rent_enabled", "NFT ijara"),
    ("nft", "apilarim_nft_enabled", "NFT sotuv"),
)


def _apilarim_enabled_map(text_service: TextService) -> dict[str, bool]:
    return {key: text_service.get_setting(setting, "1") == "1" for key, setting, _ in APILARIM_ADMIN_SERVICES}


async def _apilarim_admin_text(
    text_service: TextService, apilarim_service: ApilarimService
) -> str:
    lines = [
        f"{ce('diamond')} <b>Apilarim API boshqaruvi</b>\n",
        f"{ce('laptop')} <b>API kalit:</b> {'sozlangan' if apilarim_service.is_configured() else 'SOZLANMAGAN'}",
    ]
    balance_resp = await apilarim_service.get_balance()
    if balance_resp.get("ok"):
        result = balance_resp.get("result")
        if isinstance(result, dict):
            bal = result.get("balance", result.get("balance_uzs", "?"))
            curr = result.get("currency", "UZS")
            lines.append(f"{ce('money')} Balans: <b>{html.escape(str(bal))} {html.escape(str(curr))}</b>")
    else:
        lines.append(f"{ce('alert')} Balans: {html.escape(str(balance_resp.get('message') or 'xatolik'))}")

    enabled = _apilarim_enabled_map(text_service)
    lines.append("")
    for key, _, label in APILARIM_ADMIN_SERVICES:
        state_label = f"{ce('check')} YOQILGAN" if enabled[key] else f"{ce('cross')} O‘CHIRILGAN"
        lines.append(f"{state_label} {label}")
    lines.append("")
    lines.append(
        f"{ce('money')} Narxlar va TON/Stars kurslari: <b>Tarif va narxlar</b> bo‘limida.\n"
        f"{ce('sparkle')} Ustama foiz WebApp va bot narxlariga qo‘llaniladi."
    )
    return "\n".join(lines)


def _pricing_menu_text(
    text_service: TextService, price_info: dict[str, Any]
) -> str:
    result = price_info.get("result")
    if price_info.get("ok") and isinstance(result, dict):
        api_price = html.escape(str(result.get("price_per_star", "Noma’lum")))
        currency = html.escape(str(result.get("currency", "UZS")))
        api_cost = f"{api_price} {currency} / ⭐"
    else:
        api_cost = "Olishda xatolik"

    auto_enabled = text_service.get_setting("auto_price_enabled", "1") == "1"
    auto_label = "yoqilgan" if auto_enabled else "o‘chirilgan"
    markup = text_service.get_int_setting("price_markup_percent", 20)
    sell_price = text_service.get_int_setting("post_star_price_uzs", 250)
    nft_mode = text_service.get_setting("nft_markup_mode", "percent")
    nft_markup = (
        f"x{html.escape(text_service.get_setting('nft_markup_multiplier', '1.2'))}"
        if nft_mode == "multiplier"
        else f"{text_service.get_int_setting('nft_markup_percent', markup)}%"
    )
    surcharge = text_service.get_int_setting("stars_api_surcharge_uzs", 0)
    return (
        f"{ce('money')} <b>Tarif va narxlar</b>\n\n"
        f"{ce('star')} Sotuv narxi: <b>{sell_price:,} so‘m / ⭐</b>\n"
        f"{ce('laptop')} API tannarxi: <b>{api_cost}</b>\n"
        f"{ce('robot')} Avtonarx: <b>{auto_label}</b>\n"
        f"{ce('chart_up')} Umumiy API ustamasi: <b>{markup}%</b>\n"
        f"{ce('diamond')} NFT ustamasi: <b>{nft_markup}</b>\n"
        f"{ce('star')} Stars API qo‘shimchasi: <b>+{surcharge:,} so‘m / ⭐</b>\n\n"
        "Avtonarx API tannarxiga umumiy foiz va har bir ⭐ uchun qo‘shimchani qo‘shib, "
        "har 5 daqiqada yangilaydi."
    )


def _pricing_menu_keyboard(text_service: TextService) -> InlineKeyboardMarkup:
    nft_mode = text_service.get_setting("nft_markup_mode", "percent")
    nft_markup_mode = "Ko‘paytirgich" if nft_mode == "multiplier" else "Foiz"
    fallback_markup = text_service.get_int_setting("price_markup_percent", 20)
    nft_markup_value = (
        f"x{text_service.get_setting('nft_markup_multiplier', '1.2')}"
        if nft_mode == "multiplier"
        else f"{text_service.get_int_setting('nft_markup_percent', fallback_markup)}%"
    )
    return admin_pricing_menu_keyboard(
        text_service.get_setting("auto_price_enabled", "1"),
        text_service.get_int_setting("price_markup_percent", 20),
        nft_markup_mode,
        nft_markup_value,
        text_service.get_int_setting("stars_api_surcharge_uzs", 0),
    )


@router.message(Command("ad"), IsAdminFilter())
async def open_admin_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await safe_answer(
        message,
        f"{ce('laptop')} <b>Admin boshqaruv paneli</b>\n\nKerakli bo‘limni tanlang:",
        reply_markup=admin_hub_keyboard(),
    )


@router.callback_query(F.data.startswith("adm_nav:"), IsAdminFilter())
async def admin_hub_nav_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
    user_repo: UserRepository,
    order_repo: OrderRepository,
    apilarim_service: ApilarimService,
    promotion_repo: PromotionRepository,
) -> None:
    target = callback.data.split(":", 1)[1]
    if target == "hub":
        await safe_edit_text(
            callback.message,
            f"{ce('laptop')} <b>Admin boshqaruv paneli</b>\n\nKerakli bo‘limni tanlang:",
            reply_markup=admin_hub_keyboard(),
        )
    elif target == "cms":
        texts = text_service.get_all_texts()
        await safe_edit_text(
            callback.message,
            f"{ce('memo')} <b>Matn va tugmalar (CMS)</b>\n\nTahrirlash uchun elementni tanlang:",
            reply_markup=admin_cms_list_keyboard(texts),
        )
    elif target == "pricing":
        price_info = await gifter_service.get_price_info()
        await safe_edit_text(
            callback.message,
            _pricing_menu_text(text_service, price_info),
            reply_markup=_pricing_menu_keyboard(text_service),
        )
    elif target == "referral":
        await safe_edit_text(
            callback.message,
            _format_referral_status(text_service),
            reply_markup=admin_referral_keyboard(
                text_service.get_setting("ref_enabled", "1"),
                text_service.get_setting("ref_bonus_type", "purchase"),
                text_service.get_setting("ref_bonus_amount", "5"),
            ),
        )
    elif target == "settings":
        await safe_edit_text(
            callback.message,
            await _settings_text(text_service, gifter_service),
            reply_markup=admin_settings_keyboard(),
        )
    elif target == "stats":
        total_users = await user_repo.count_users()
        stats = await order_repo.get_stats()
        await safe_edit_text(
            callback.message,
            f"{ce('chart')} <b>Bot statistikasi</b>\n\n"
            f"{ce('users')} Jami foydalanuvchilar: <b>{total_users:,}</b>\n"
            f"{ce('bag')} Jami buyurtmalar: <b>{stats['total_orders']:,}</b>\n"
            f"{ce('money')} Jami tushum: <b>{stats['total_revenue']:,} so‘m</b>\n\n"
            f"{ce('calendar')} Bugungi buyurtmalar: <b>{stats['today_orders']:,}</b>\n"
            f"{ce('chart_up')} Bugungi tushum: <b>{stats['today_revenue']:,} so‘m</b>",
            reply_markup=admin_stats_keyboard(),
        )
    elif target == "apilarim":
        await safe_edit_text(
            callback.message,
            await _apilarim_admin_text(text_service, apilarim_service),
            reply_markup=admin_apilarim_keyboard(_apilarim_enabled_map(text_service)),
        )
    elif target == "broadcast":
        await state.set_state(AdminState.broadcast_waiting_message)
        await safe_answer(
            callback.message,
            f"{ce('megaphone')} Barcha foydalanuvchilarga yuboriladigan xabarni (matn, rasm yoki video) yuboring:",
            reply_markup=cancel_keyboard(text_service),
        )
    elif target == "contest":
        await state.clear()
        await safe_edit_text(
            callback.message,
            f"{ce('trophy')} <b>Konkurs boshqaruvi</b>\n\n"
            "Konkurs e'lon qiling, ishtirokchilarni kuzating va g'olibni tanlang.",
            reply_markup=admin_contest_keyboard(),
        )
    elif target == "promos":
        promos = await promotion_repo.list_recent()
        await safe_edit_text(
            callback.message,
            f"{ce('gift')} <b>Promokodlar</b>\n\n"
            "Kod foydalanuvchi balansiga belgilangan bonusni qo‘shadi. "
            "Kod ustiga bosib uni yoqing yoki o‘chiring.",
            reply_markup=promo_admin_keyboard(promos),
        )
    elif target == "loyalty":
        await safe_edit_text(
            callback.message,
            f"{ce('trophy')} <b>Sodiqlik darajalari</b>\n\n"
            f"🥉 Bronza: 0 so‘mdan\n"
            f"🥈 Kumush: {text_service.get_int_setting('loyalty_silver_threshold', 100000):,} so‘m\n"
            f"🥇 Oltin: {text_service.get_int_setting('loyalty_gold_threshold', 500000):,} so‘m\n"
            f"💎 Platina: {text_service.get_int_setting('loyalty_platinum_threshold', 2000000):,} so‘m\n\n"
            "Daraja foydalanuvchining jami xaridiga qarab belgilanadi.",
            reply_markup=loyalty_admin_keyboard(),
        )
    elif target == "user_menu":
        await state.clear()
        await safe_answer(
            callback.message,
            f"{ce('home')} Foydalanuvchi menyusiga qaytdingiz.",
            reply_markup=main_menu_keyboard(text_service),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("apilarim_toggle:"), IsAdminFilter())
async def apilarim_toggle_cb(
    callback: CallbackQuery,
    text_service: TextService,
    apilarim_service: ApilarimService,
    audit_repo: AuditRepository,
) -> None:
    service_key = callback.data.split(":", 1)[1]
    setting_key = dict((k, s) for k, s, _ in APILARIM_ADMIN_SERVICES).get(service_key)
    if not setting_key:
        await callback.answer("Noto‘g‘ri xizmat.", show_alert=True)
        return
    current = text_service.get_setting(setting_key, "1") == "1"
    new_value = "0" if current else "1"
    await text_service.set_setting(setting_key, new_value)
    await audit_repo.log(
        callback.from_user.id, "apilarim_toggle", f"{service_key}:{new_value}"
    )
    if callback.message:
        await safe_edit_text(
            callback.message,
            await _apilarim_admin_text(text_service, apilarim_service),
            reply_markup=admin_apilarim_keyboard(_apilarim_enabled_map(text_service)),
        )
    await callback.answer(
        "Xizmat yoqildi." if new_value == "1" else "Xizmat o‘chirildi."
    )


@router.message(
    F.text.in_({ADMIN_BTN_APILARIM, "Apilarim API"}),
    IsAdminFilter(),
)
async def open_apilarim_admin(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    apilarim_service: ApilarimService,
) -> None:
    await state.clear()
    await safe_answer(
        message,
        await _apilarim_admin_text(text_service, apilarim_service),
        reply_markup=admin_apilarim_keyboard(_apilarim_enabled_map(text_service)),
    )


@router.message(
    F.text.in_({ADMIN_BTN_USER_MENU, "🔙 Foydalanuvchi menyusi"}),
    IsAdminFilter(),
)
async def back_to_user_menu(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.clear()
    await safe_answer(
        message,
        f"{ce('home')} Foydalanuvchi menyusiga qaytdingiz.",
        reply_markup=main_menu_keyboard(text_service),
    )


@router.message(
    F.text.in_({ADMIN_BTN_CMS, "📝 Matn va tugmalar (CMS)"}),
    IsAdminFilter(),
)
async def open_cms_list(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.clear()
    texts = text_service.get_all_texts()
    await safe_answer(
        message,
        f"{ce('memo')} <b>Matn va tugmalar (CMS)</b>\n\nTahrirlash uchun elementni tanlang:",
        reply_markup=admin_cms_list_keyboard(texts),
    )


@router.callback_query(F.data == "cms_back", IsAdminFilter())
async def cms_back_cb(
    callback: CallbackQuery, text_service: TextService
) -> None:
    texts = text_service.get_all_texts()
    await safe_edit_text(
        callback.message,
        f"{ce('memo')} <b>Matn va tugmalar (CMS)</b>\n\nTahrirlash uchun elementni tanlang:",
        reply_markup=admin_cms_list_keyboard(texts),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cms_view:"), IsAdminFilter())
async def cms_view_cb(
    callback: CallbackQuery, text_service: TextService
) -> None:
    key = callback.data.split(":", 1)[1]
    entry = text_service.get_text_entry(key)
    if not entry:
        await callback.answer("Topilmadi.", show_alert=True)
        return
    emoji_info = html.escape(str(entry.get("custom_emoji_id") or "Yo‘q"))
    preview = html.escape(entry["value"])
    await safe_edit_text(
        callback.message,
        f"{ce('memo')} <b>{html.escape(entry['label'])}</b> (<code>{html.escape(key)}</code>)\n"
        f"{ce('folder')} Turi: <b>{html.escape(entry['category'])}</b>\n"
        f"{ce('sparkle')} Custom Emoji ID: <code>{emoji_info}</code>\n\n"
        f"<b>Joriy qiymat:</b>\n<pre>{preview}</pre>",
        reply_markup=admin_cms_item_keyboard(key),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cms_edit:"), IsAdminFilter())
async def cms_edit_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
) -> None:
    key = callback.data.split(":", 1)[1]
    entry = text_service.get_text_entry(key)
    if not entry:
        await callback.answer("Topilmadi.", show_alert=True)
        return
    await state.update_data(cms_key=key, cms_category=entry["category"])
    await state.set_state(AdminState.cms_waiting_value)
    await safe_answer(
        callback.message,
        f"{ce('edit')} <b>{html.escape(entry['label'])}</b> uchun yangi matn yuboring.\n"
        "<i>Matnni formatlashingiz va premium custom emoji ishlatishingiz mumkin.</i>",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(AdminState.cms_waiting_value, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def cms_save_value(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    data = await state.get_data()
    key = data["cms_key"]
    category = data["cms_category"]

    custom_emoji_id: str | None = None
    if message.entities:
        for ent in message.entities:
            if ent.type == "custom_emoji" and ent.custom_emoji_id:
                custom_emoji_id = ent.custom_emoji_id
                break

    if category == "message":
        new_value = message.html_text
    else:
        raw_text = message.text
        if custom_emoji_id and message.entities:
            ent = next(
                (e for e in message.entities if e.type == "custom_emoji"), None
            )
            if ent is not None:
                stripped = (
                    raw_text[: ent.offset] + raw_text[ent.offset + ent.length :]
                ).strip()
                new_value = stripped if stripped else raw_text.strip()
            else:
                new_value = raw_text.strip()
        else:
            new_value = raw_text.strip()
        if not new_value or len(new_value) > 64:
            await safe_answer(
                message, f"{ce('warning')} Tugma matni 1–64 belgi bo‘lishi kerak."
            )
            return

    await text_service.update_text(key, new_value, custom_emoji_id)
    await audit_repo.log(message.from_user.id, "cms_update", key)
    await state.clear()
    await safe_answer(
        message,
        f"{ce('check')} <code>{html.escape(key)}</code> muvaffaqiyatli yangilandi!",
        reply_markup=admin_hub_keyboard(),
    )


@router.callback_query(F.data.startswith("cms_reset:"), IsAdminFilter())
async def cms_reset_cb(
    callback: CallbackQuery,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    key = callback.data.split(":", 1)[1]
    await text_service.reset_text(key)
    await audit_repo.log(callback.from_user.id, "cms_reset", key)
    await callback.answer("Asliga qaytarildi!", show_alert=True)
    await cms_view_cb(callback, text_service)


@router.message(
    F.text.in_({ADMIN_BTN_PRICING, "💰 Tarif va narxlar"}),
    IsAdminFilter(),
)
async def open_pricing_menu(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
) -> None:
    await state.clear()
    price_info = await gifter_service.get_price_info()
    await safe_answer(
        message,
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )


@router.callback_query(F.data == "price_menu_back", IsAdminFilter())
async def price_menu_back_cb(
    callback: CallbackQuery,
    text_service: TextService,
    gifter_service: GifterService,
) -> None:
    price_info = await gifter_service.get_price_info()
    await safe_edit_text(
        callback.message,
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )
    await callback.answer()


@router.callback_query(F.data == "auto_price_toggle", IsAdminFilter())
async def auto_price_toggle_cb(
    callback: CallbackQuery,
    text_service: TextService,
    gifter_service: GifterService,
    pricing_service: PricingService,
) -> None:
    enabled = text_service.get_setting("auto_price_enabled", "1") == "1"
    new_value = "0" if enabled else "1"
    await text_service.set_setting("auto_price_enabled", new_value)
    if new_value == "1":
        await pricing_service.sync_post_star_price()

    price_info = await gifter_service.get_price_info()
    await safe_edit_text(
        callback.message,
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )
    await callback.answer("Avtonarx sozlamasi yangilandi.")


@router.callback_query(F.data == "auto_price_markup", IsAdminFilter())
async def auto_price_markup_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.price_waiting_markup)
    await safe_answer(
        callback.message,
        f"{ce('chart_up')} API tannarxiga qo‘shiladigan ustamani foizda kiriting (0–500):",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(AdminState.price_waiting_markup, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def save_auto_price_markup(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
    pricing_service: PricingService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or not 0 <= int(raw) <= 500:
        await safe_answer(
            message, f"{ce('warning')} Ustama 0 dan 500 gacha butun son bo‘lishi kerak."
        )
        return

    await text_service.set_setting("price_markup_percent", raw)
    await audit_repo.log(message.from_user.id, "update_price_markup", raw)
    synced = await pricing_service.sync_post_star_price()
    await state.clear()
    price_info = await gifter_service.get_price_info()
    await safe_answer(
        message,
        _pricing_menu_text(text_service, price_info)
        + (f"\n\n{ce('check')} Narx API asosida yangilandi." if synced else ""),
        reply_markup=_pricing_menu_keyboard(text_service),
    )


@router.callback_query(F.data == "nft_markup_mode_toggle", IsAdminFilter())
async def nft_markup_mode_toggle_cb(
    callback: CallbackQuery,
    text_service: TextService,
    gifter_service: GifterService,
    audit_repo: AuditRepository,
) -> None:
    current = text_service.get_setting("nft_markup_mode", "percent")
    new_mode = "multiplier" if current != "multiplier" else "percent"
    await text_service.set_setting("nft_markup_mode", new_mode)
    await audit_repo.log(callback.from_user.id, "update_nft_markup_mode", new_mode)
    price_info = await gifter_service.get_price_info()
    await safe_edit_text(
        callback.message,
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )
    await callback.answer("NFT ustama turi o‘zgartirildi.")


@router.callback_query(F.data == "nft_markup_value", IsAdminFilter())
async def nft_markup_value_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    mode = text_service.get_setting("nft_markup_mode", "percent")
    await state.set_state(AdminState.price_waiting_nft_markup)
    prompt = (
        "NFT narxiga qo‘llanadigan ko‘paytirgichni kiriting (1–100, masalan: 1.5 yoki 2):"
        if mode == "multiplier"
        else "NFT narxiga qo‘shiladigan foizni kiriting (0–500):"
    )
    await safe_answer(
        callback.message,
        f"{ce('diamond')} {prompt}",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(
    AdminState.price_waiting_nft_markup,
    F.text,
    ~F.text.startswith("/"),
    IsAdminFilter(),
)
async def save_nft_markup_value(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip().replace(",", ".")
    mode = text_service.get_setting("nft_markup_mode", "percent")
    if mode == "multiplier":
        try:
            multiplier = Decimal(raw)
        except (InvalidOperation, ValueError):
            multiplier = Decimal("0")
        if (
            not multiplier.is_finite()
            or not Decimal("1") <= multiplier <= Decimal("100")
        ):
            await safe_answer(
                message,
                f"{ce('warning')} Ko‘paytirgich 1 dan 100 gacha bo‘lishi kerak (masalan: 1.5).",
            )
            return
        value = format(multiplier.normalize(), "f")
        setting_key = "nft_markup_multiplier"
    else:
        if not raw.isdigit() or not 0 <= int(raw) <= 500:
            await safe_answer(
                message,
                f"{ce('warning')} NFT foizi 0 dan 500 gacha butun son bo‘lishi kerak.",
            )
            return
        value = raw
        setting_key = "nft_markup_percent"

    await text_service.set_setting(setting_key, value)
    await audit_repo.log(
        message.from_user.id, "update_nft_markup_value", f"{mode}:{value}"
    )
    await state.clear()
    price_info = await gifter_service.get_price_info()
    await safe_answer(
        message,
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )


@router.callback_query(F.data == "stars_api_surcharge", IsAdminFilter())
async def stars_api_surcharge_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.price_waiting_stars_surcharge)
    await safe_answer(
        callback.message,
        f"{ce('star')} Har bir ⭐ uchun API tannarxiga qo‘shiladigan so‘mni kiriting (0–1 000 000):",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(
    AdminState.price_waiting_stars_surcharge,
    F.text,
    ~F.text.startswith("/"),
    IsAdminFilter(),
)
async def save_stars_api_surcharge(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
    pricing_service: PricingService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or not 0 <= int(raw) <= 1_000_000:
        await safe_answer(
            message,
            f"{ce('warning')} Qo‘shimcha 0 dan 1 000 000 so‘mgacha butun son bo‘lishi kerak.",
        )
        return

    await text_service.set_setting("stars_api_surcharge_uzs", raw)
    await audit_repo.log(message.from_user.id, "update_stars_api_surcharge", raw)
    auto_enabled = text_service.get_setting("auto_price_enabled", "1") == "1"
    synced = await pricing_service.sync_post_star_price() if auto_enabled else False
    await state.clear()
    price_info = await gifter_service.get_price_info()
    status = (
        f"\n\n{ce('check')} API narxi qo‘shimcha bilan yangilandi."
        if synced
        else (
            "\n\nAvtonarx o‘chiq: qo‘shimcha keyingi API narx yangilanishida qo‘llanadi."
            if not auto_enabled
            else f"\n\n{ce('warning')} API narxi yangilanmadi; qo‘shimcha saqlandi."
        )
    )
    await safe_answer(
        message,
        _pricing_menu_text(text_service, price_info) + status,
        reply_markup=_pricing_menu_keyboard(text_service),
    )


@router.callback_query(F.data == "price_edit_post_star", IsAdminFilter())
async def price_edit_post_star_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.price_waiting_post_star)
    await safe_answer(
        callback.message,
        f"{ce('star')} 1 ta Post Star uchun yangi sotish narxini so‘mda kiriting (masalan: 250):",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(AdminState.price_waiting_post_star, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def save_post_star_price(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit() or int(raw) <= 0 or int(raw) > 10_000_000:
        await safe_answer(message, f"{ce('warning')} Iltimos, 1–10 000 000 oralig‘ida son kiriting.")
        return
    await text_service.set_setting("post_star_price_uzs", raw)
    await text_service.set_setting("auto_price_enabled", "0")
    await audit_repo.log(message.from_user.id, "update_post_star_price", raw)
    await state.clear()
    await safe_answer(
        message,
        f"{ce('check')} Post Star narxi <b>{int(raw):,} so‘m</b> ga yangilandi. Avtonarx o‘chirildi.",
        reply_markup=admin_hub_keyboard(),
    )


@router.callback_query(F.data.startswith("prod_cat:"), IsAdminFilter())
async def prod_cat_cb(
    callback: CallbackQuery, product_repo: ProductRepository
) -> None:
    category = callback.data.split(":", 1)[1]
    products = await product_repo.get_by_category(category, active_only=False)
    await safe_edit_text(
        callback.message,
        f"{ce('bag')} <b>{html.escape(category.upper())} mahsulotlari</b>\n\nTahrirlash uchun tanlang:",
        reply_markup=admin_products_manage_keyboard(products, category),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod_item:"), IsAdminFilter())
async def prod_item_cb(
    callback: CallbackQuery, product_repo: ProductRepository
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    product_id = int(raw_id)
    product = await product_repo.get_by_id(product_id)
    if not product:
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    status_label = (
        f"{ce('check')} Faol"
        if int(product["is_active"]) == 1
        else f"{ce('cross')} O‘chirilgan"
    )
    await safe_edit_text(
        callback.message,
        f"{ce('bag')} <b>{html.escape(product['title'])}</b>\n"
        f"{ce('folder')} Bo‘lim: <b>{html.escape(product['category'])}</b>\n"
        f"{ce('money')} Narx: <b>{int(product['price_uzs']):,} so‘m</b>\n"
        f"{ce('sparkle')} Holat: {status_label}",
        reply_markup=admin_product_item_keyboard(
            product_id, int(product["is_active"]), product["category"]
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod_toggle:"), IsAdminFilter())
async def prod_toggle_cb(
    callback: CallbackQuery,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    product_id = int(raw_id)
    if not await product_repo.get_by_id(product_id):
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    new_state = await product_repo.toggle_active(product_id)
    await audit_repo.log(
        callback.from_user.id, "toggle_product", f"{product_id}:{new_state}"
    )
    await callback.answer("Holat o‘zgartirildi!")
    await prod_item_cb(callback, product_repo)


@router.callback_query(F.data.startswith("prod_delete:"), IsAdminFilter())
async def prod_delete_cb(
    callback: CallbackQuery,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Topilmadi.", show_alert=True)
        return
    product_id = int(raw_id)
    product = await product_repo.get_by_id(product_id)
    if not product:
        await callback.answer("Topilmadi.", show_alert=True)
        return
    category = product["category"]
    await product_repo.delete_product(product_id)
    await audit_repo.log(
        callback.from_user.id, "delete_product", f"{product_id}:{product['title']}"
    )
    products = await product_repo.get_by_category(category, active_only=False)
    await safe_edit_text(
        callback.message,
        f"{ce('bag')} <b>{html.escape(category.upper())} mahsulotlari</b>\n\nMahsulot o‘chirildi:",
        reply_markup=admin_products_manage_keyboard(products, category),
    )
    await callback.answer("O‘chirildi!")


@router.callback_query(F.data.startswith("prod_edit_price:"), IsAdminFilter())
async def prod_edit_price_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Topilmadi.", show_alert=True)
        return
    await state.update_data(edit_product_id=int(raw_id))
    await state.set_state(AdminState.product_edit_price)
    await safe_answer(
        callback.message,
        f"{ce('money')} Yangi narxni so‘mda kiriting:",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(AdminState.product_edit_price, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def prod_save_new_price(
    message: Message,
    state: FSMContext,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit() or int(raw) <= 0 or int(raw) > 1_000_000_000:
        await safe_answer(message, f"{ce('warning')} Iltimos, musbat butun son kiriting.")
        return
    data = await state.get_data()
    product_id = int(data["edit_product_id"])
    await product_repo.update_price(product_id, int(raw))
    await audit_repo.log(
        message.from_user.id, "update_product_price", f"{product_id}:{raw}"
    )
    await state.clear()
    await safe_answer(
        message,
        f"{ce('check')} Narx <b>{int(raw):,} so‘m</b> ga yangilandi!",
        reply_markup=admin_hub_keyboard(),
    )


@router.callback_query(F.data.startswith("prod_add:"), IsAdminFilter())
async def prod_add_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    category = callback.data.split(":", 1)[1]
    await state.update_data(add_category=category)
    await state.set_state(AdminState.product_add_title)
    await safe_answer(
        callback.message,
        f"{ce('plus')} <b>{html.escape(category)}</b> bo‘limiga yangi mahsulot nomini kiriting:",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(AdminState.product_add_title, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def prod_add_title(message: Message, state: FSMContext) -> None:
    title = message.text.strip()
    if not title or len(title) > 64:
        await safe_answer(message, f"{ce('warning')} Mahsulot nomi 1–64 belgi bo‘lishi kerak.")
        return
    await state.update_data(add_title=title)
    await state.set_state(AdminState.product_add_price)
    await safe_answer(message, f"{ce('money')} Mahsulot narxini so‘mda kiriting:")


@router.message(AdminState.product_add_price, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def prod_add_price(
    message: Message,
    state: FSMContext,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit() or int(raw) <= 0 or int(raw) > 1_000_000_000:
        await safe_answer(message, f"{ce('warning')} Iltimos, musbat butun son kiriting.")
        return
    data = await state.get_data()
    category = data["add_category"]
    title = data["add_title"]
    product_id = await product_repo.create_product(category, title, int(raw))
    await audit_repo.log(
        message.from_user.id, "add_product", f"{product_id}:{category}:{title}:{raw}"
    )
    await state.clear()
    await safe_answer(
        message,
        f"{ce('check')} <b>{html.escape(title)}</b> ({int(raw):,} so‘m) qo‘shildi!",
        reply_markup=admin_hub_keyboard(),
    )


def _format_referral_status(text_service: TextService) -> str:
    enabled = text_service.get_setting("ref_enabled", "1")
    bonus_type = text_service.get_setting("ref_bonus_type", "purchase")
    bonus_amount = text_service.get_setting("ref_bonus_amount", "5")
    status_str = (
        f"{ce('check')} Yoqilgan"
        if enabled == "1"
        else f"{ce('cross')} O‘chirilgan"
    )
    type_str = (
        "Xariddan foiz (%)" if bonus_type == "purchase" else "Ro‘yxatdan o‘tish (so‘m)"
    )
    return (
        f"{ce('handshake')} <b>Referal tizimi boshqaruvi</b>\n\n"
        f"{ce('sparkle')} Holat: <b>{status_str}</b>\n"
        f"{ce('refresh')} Bonus turi: <b>{type_str}</b>\n"
        f"{ce('gift')} Bonus miqdori: <b>{html.escape(bonus_amount)}</b>"
    )


@router.message(
    F.text.in_({ADMIN_BTN_REFERRAL, "🤝 Referal boshqaruvi"}),
    IsAdminFilter(),
)
async def open_referral_admin(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.clear()
    await safe_answer(
        message,
        _format_referral_status(text_service),
        reply_markup=admin_referral_keyboard(
            text_service.get_setting("ref_enabled", "1"),
            text_service.get_setting("ref_bonus_type", "purchase"),
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
    )


@router.callback_query(F.data == "ref_toggle", IsAdminFilter())
async def ref_toggle_cb(
    callback: CallbackQuery,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    current = text_service.get_setting("ref_enabled", "1")
    new_val = "0" if current == "1" else "1"
    await text_service.set_setting("ref_enabled", new_val)
    await audit_repo.log(callback.from_user.id, "ref_toggle", new_val)
    await safe_edit_text(
        callback.message,
        _format_referral_status(text_service),
        reply_markup=admin_referral_keyboard(
            new_val,
            text_service.get_setting("ref_bonus_type", "purchase"),
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
    )
    await callback.answer("Yangilandi!")


@router.callback_query(F.data == "ref_switch_type", IsAdminFilter())
async def ref_switch_type_cb(
    callback: CallbackQuery,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    current = text_service.get_setting("ref_bonus_type", "purchase")
    new_val = "register" if current == "purchase" else "purchase"
    await text_service.set_setting("ref_bonus_type", new_val)
    await audit_repo.log(callback.from_user.id, "ref_switch_type", new_val)
    await safe_edit_text(
        callback.message,
        _format_referral_status(text_service),
        reply_markup=admin_referral_keyboard(
            text_service.get_setting("ref_enabled", "1"),
            new_val,
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
    )
    await callback.answer("Bonus turi almashtirildi!")


@router.callback_query(F.data == "ref_edit_amount", IsAdminFilter())
async def ref_edit_amount_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.ref_waiting_amount)
    await safe_answer(
        callback.message,
        f"{ce('gift')} Yangi bonus miqdorini kiriting (foiz uchun 1–100, fiks uchun so‘mda):",
        reply_markup=cancel_keyboard(text_service),
    )
    await callback.answer()


@router.message(AdminState.ref_waiting_amount, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def ref_save_amount(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit() or int(raw) < 0:
        await safe_answer(message, f"{ce('warning')} Iltimos, musbat butun son kiriting.")
        return
    amount = int(raw)
    bonus_type = text_service.get_setting("ref_bonus_type", "purchase")
    if bonus_type == "purchase" and amount > 100:
        await safe_answer(message, f"{ce('warning')} Foiz bonusi 0 dan 100 gacha bo‘lishi kerak.")
        return
    if amount > 10_000_000:
        await safe_answer(message, f"{ce('warning')} Bonus miqdori juda katta.")
        return
    await text_service.set_setting("ref_bonus_amount", str(amount))
    await audit_repo.log(message.from_user.id, "ref_edit_amount", str(amount))
    await state.clear()
    await safe_answer(
        message,
        f"{ce('check')} Referal bonus miqdori <b>{amount}</b> ga o‘zgartirildi!",
        reply_markup=admin_hub_keyboard(),
    )


async def _settings_text(
    text_service: TextService, gifter_service: GifterService
) -> str:
    bal_resp = await gifter_service.get_balance()
    if bal_resp.get("ok"):
        res = bal_resp.get("result") or {}
        bal_val = html.escape(str(res.get("balance", 0)))
        curr_val = html.escape(str(res.get("currency", "")))
        aff_val = html.escape(str(res.get("affordable_stars", 0)))
        api_bal = f"{bal_val} {curr_val} (≈ {aff_val} ⭐)"
    else:
        api_bal = "Olishda xatolik"

    ton_wallet = text_service.get_setting("ton_wallet") or text_service.get_setting("rent_ton_wallet") or "O‘rnatilmagan"
    req_channel = (
        text_service.get_setting("required_channel_title")
        or text_service.get_setting("required_channel")
        or "O‘rnatilmagan"
    )
    try:
        configured_channels = json.loads(
            text_service.get_setting("required_channels", "") or "[]"
        )
    except json.JSONDecodeError:
        configured_channels = []
    if isinstance(configured_channels, list) and len(configured_channels) > 1:
        req_channel += f" (+{len(configured_channels) - 1} ta kanal)"
    loyalty_thresholds = (
        f"🥉 / 🥈 / 🥇 / 💎: "
        f"0 / {text_service.get_int_setting('loyalty_silver_threshold', 100000):,} / "
        f"{text_service.get_int_setting('loyalty_gold_threshold', 500000):,} / "
        f"{text_service.get_int_setting('loyalty_platinum_threshold', 2000000):,} so‘m"
    )
    logs_channel = (
        text_service.get_setting("logs_channel_title")
        or text_service.get_setting("logs_channel")
        or "O‘rnatilmagan"
    )
    return (
        f"{ce('card')} <b>Karta va tizim sozlamalari</b>\n\n"
        f"{ce('megaphone')} Majburiy kanal: <b>{html.escape(req_channel)}</b>\n"
        f"{ce('trophy')} Sodiqlik: <b>{loyalty_thresholds}</b>\n"
        f"{ce('memo')} Loglar kanali: <b>{html.escape(logs_channel)}</b>\n\n"
        f"{ce('card')} Karta: <code>{html.escape(text_service.get_setting('card_number'))}</code>\n"
        f"{ce('user')} Karta egasi: <b>{html.escape(text_service.get_setting('card_holder'))}</b>\n"
        f"{ce('speech')} Support: {html.escape(text_service.get_setting('support_username'))}\n"
        f"{ce('star')} Min Post Stars: <b>{html.escape(text_service.get_setting('min_post_stars'))}</b>\n"
        f"{ce('star')} 1 ⭐ (Stars to‘lov): <b>{html.escape(text_service.get_setting('stars_uzs_rate', '250'))} so‘m</b>\n"
        f"{ce('coin')} 1 TON kursi: <b>{html.escape(text_service.get_setting('ton_uzs_rate', '35000'))} so‘m</b>\n\n"
        f"{ce('diamond')} Ijara TON hamyoni: <code>{html.escape(text_service.get_setting('rent_ton_wallet') or 'O‘rnatilmagan')}</code>\n"
        f"{ce('diamond')} Asosiy TON hamyoni: <code>{html.escape(ton_wallet)}</code>\n\n"
        f"{ce('laptop')} <b>Gifterbot API balansi:</b> {api_bal}"
    )


@router.message(
    F.text.in_({ADMIN_BTN_SETTINGS, "💳 Karta va sozlamalar"}),
    IsAdminFilter(),
)
async def open_settings_admin(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
) -> None:
    await state.clear()
    await safe_answer(
        message,
        await _settings_text(text_service, gifter_service),
        reply_markup=admin_settings_keyboard(),
    )


@router.callback_query(F.data.startswith("set_edit:"), IsAdminFilter())
async def set_edit_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    key = callback.data.split(":", 1)[1]
    if key not in ALLOWED_SETTING_KEYS:
        await callback.answer("Noto‘g‘ri sozlama kaliti.", show_alert=True)
        return
    await state.update_data(setting_key=key)
    await state.set_state(AdminState.settings_waiting_value)
    if key == "required_channel_link":
        prompt = (
            f"{ce('megaphone')} Har bir majburiy kanalni alohida qatorda kiriting:\n"
            "<code>@kanal</code> yoki <code>https://t.me/kanal</code>\n"
            "Yopiq kanal: <code>-1001234567890 | https://t.me/+taklif</code>"
        )
    elif key in CHANNEL_LINK_SETTINGS:
        prompt = (
            f"{ce('megaphone')} Kanal linkini kiriting "
            "(https://t.me/... yoki @username):"
        )
    elif key.startswith("loyalty_"):
        prompt = (
            f"{ce('trophy')} Yangi jami xarid chegarasini so‘mda kiriting. "
            "Darajalar tartibi Kumush < Oltin < Platina bo‘lishi shart:"
        )
    else:
        prompt = (
            f"{ce('diamond')} TON hamyon manzilini kiriting:"
            if key == "rent_ton_wallet"
            else f"{ce('edit')} <code>{html.escape(key)}</code> uchun yangi qiymat kiriting:"
        )
    await safe_answer(
        callback.message, prompt, reply_markup=cancel_keyboard(text_service)
    )
    await callback.answer()


@router.message(AdminState.settings_waiting_value, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def set_save_value(
    message: Message,
    state: FSMContext,
    bot: Bot,
    text_service: TextService,
    audit_repo: AuditRepository,
    product_repo: ProductRepository,
) -> None:
    data = await state.get_data()
    key = data["setting_key"]
    if key not in ALLOWED_SETTING_KEYS:
        await state.clear()
        return
    val = message.text.strip()
    channel_ref = None
    required_channels: list[dict[str, str]] | None = None
    if key == "required_channel_link":
        try:
            required_channels = _parse_required_channels(val)
        except ValueError as exc:
            await safe_answer(message, f"{ce('warning')} {html.escape(str(exc))}")
            return
    elif key in CHANNEL_LINK_SETTINGS:
        if val:
            channel_ref = channel_ref_from_link(val)
            if channel_ref is None:
                await safe_answer(
                    message,
                    f"{ce('warning')} Kanaldan username yoki ID aniqlanmadi. "
                    "To‘g‘ri t.me linkini kiriting.",
                )
                return
    elif not val:
        await safe_answer(message, f"{ce('warning')} Qiymat bo‘sh bo‘lmasligi kerak.")
        return
    if key == "min_post_stars" and (not val.isdigit() or not 1 <= int(val) <= 100_000):
        await safe_answer(message, f"{ce('warning')} Kamida 1, ko‘pi bilan 100 000 bo‘lishi kerak.")
        return
    if key.startswith("loyalty_"):
        if not val.isdigit() or int(val) < 1:
            await safe_answer(message, f"{ce('warning')} Musbat butun son kiriting.")
            return
        thresholds = {
            "loyalty_silver_threshold": text_service.get_int_setting(
                "loyalty_silver_threshold", 100_000
            ),
            "loyalty_gold_threshold": text_service.get_int_setting(
                "loyalty_gold_threshold", 500_000
            ),
            "loyalty_platinum_threshold": text_service.get_int_setting(
                "loyalty_platinum_threshold", 2_000_000
            ),
        }
        thresholds[key] = int(val)
        if not (
            thresholds["loyalty_silver_threshold"]
            < thresholds["loyalty_gold_threshold"]
            < thresholds["loyalty_platinum_threshold"]
        ):
            await safe_answer(
                message,
                f"{ce('warning')} Chegaralar Kumush < Oltin < Platina tartibida bo‘lishi kerak.",
            )
            return
    if key in {"rent_ton_wallet", "ton_wallet"} and not is_valid_ton_address(val):
        await safe_answer(message, f"{ce('warning')} To‘g‘ri TON wallet manzilini kiriting.")
        return
    if key in {"stars_uzs_rate", "ton_uzs_rate"} and (not val.isdigit() or int(val) < 1):
        await safe_answer(message, f"{ce('warning')} Musbat butun son kiriting.")
        return
    if key == "required_channel_link" and required_channels:
        for channel in required_channels:
            channel_ref_value = normalize_channel_ref(channel["ref"])
            try:
                bot_member = (
                    await bot.get_chat_member(channel_ref_value, bot.id)
                    if channel_ref_value is not None
                    else None
                )
            except Exception as exc:
                logger.warning(
                    "Could not verify bot permissions in required channel %s: %s",
                    channel["ref"],
                    exc,
                )
                await safe_answer(
                    message,
                    f"{ce('warning')} Bot kanalga kira olmayapti: "
                    f"<code>{html.escape(channel['ref'])}</code>.",
                )
                return
            bot_status = str(getattr(bot_member, "status", "")).lower()
            if bot_status not in {"creator", "administrator"}:
                await safe_answer(
                    message,
                    f"{ce('warning')} Botni "
                    f"<code>{html.escape(channel['ref'])}</code> kanalida admin qiling.",
                )
                return
            channel_title = (
                await fetch_channel_title(bot, channel_ref_value)
                if channel_ref_value is not None
                else ""
            )
            if not channel_title:
                await safe_answer(
                    message,
                    f"{ce('warning')} <code>{html.escape(channel['ref'])}</code> "
                    "kanaliga botni admin qilib, kanal ma’lumotlarini tekshiring.",
                )
                return
            channel["title"] = channel_title
    if key == "nft_markup_percent" and (not val.isdigit() or int(val) > 500):
        await safe_answer(message, f"{ce('warning')} 0 dan 500 gacha butun son kiriting.")
        return
    old_star_rate = (
        text_service.get_int_setting("stars_uzs_rate", 250)
        if key == "stars_uzs_rate"
        else 0
    )
    await text_service.set_setting(key, val)
    if key == "required_channel_link" and required_channels:
        await text_service.set_setting(
            "required_channels",
            json.dumps(required_channels, ensure_ascii=False),
        )
        await text_service.set_setting("required_channel", required_channels[0]["ref"])
        await text_service.set_setting("required_channel_link", required_channels[0]["link"])
        await text_service.set_setting(
            "required_channel_title", required_channels[0]["title"]
        )
    elif key in CHANNEL_LINK_SETTINGS:
        channel_keys = CHANNEL_LINK_SETTINGS[key]
        channel_key, title_key = channel_keys
        channel_title = ""
        if channel_ref is not None:
            channel_title = await fetch_channel_title(bot, channel_ref)
        await text_service.set_setting(
            channel_key, str(channel_ref) if channel_ref is not None else ""
        )
        await text_service.set_setting(title_key, channel_title)
    synced_products = 0
    if key == "stars_uzs_rate":
        synced_products = await sync_star_prices(
            text_service, product_repo, old_star_rate
        )
    audit_details = (
        f"count={len(required_channels)}"
        if key == "required_channel_link" and required_channels
        else val
    )
    await audit_repo.log(
        message.from_user.id, f"update_setting:{key}", audit_details
    )
    await state.clear()
    extra = ""
    if key == "stars_uzs_rate":
        extra = (
            f"\n\n{ce('check')} Post Star va stars paketlari narxi ham "
            f"yangilandi ({synced_products} ta paket)."
        )
    await safe_answer(
        message,
        f"{ce('check')} <code>{html.escape(key)}</code> yangilandi!{extra}",
        reply_markup=admin_hub_keyboard(),
    )


@router.message(
    F.text.in_({ADMIN_BTN_STATS, "📊 Statistika & Backup"}),
    IsAdminFilter(),
)
async def open_stats_admin(
    message: Message,
    state: FSMContext,
    user_repo: UserRepository,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    await state.clear()
    total_users = await user_repo.count_users()
    stats = await order_repo.get_stats()
    star_price = text_service.get_int_setting("post_star_price_uzs", 250)
    fallback_html = (
        f"{ce('chart')} <b>Bot statistikasi</b>\n\n"
        f"{ce('users')} Jami foydalanuvchilar: <b>{total_users:,}</b>\n"
        f"{ce('bag')} Jami buyurtmalar: <b>{stats['total_orders']:,}</b>\n"
        f"{ce('money')} Jami tushum: <b>{stats['total_revenue']:,} so‘m</b>\n\n"
        f"{ce('calendar')} Bugungi buyurtmalar: <b>{stats['today_orders']:,}</b>\n"
        f"{ce('chart_up')} Bugungi tushum: <b>{stats['today_revenue']:,} so‘m</b>"
    )
    rich_msg = build_admin_stats_rich_message(total_users, stats, star_price)
    await send_rich_or_fallback(
        message,
        rich_msg,
        fallback_html=fallback_html,
        reply_markup=admin_stats_keyboard(),
    )


@router.callback_query(F.data == "admin_backup_db", IsAdminFilter())
async def send_db_backup_cb(
    callback: CallbackQuery, db: DatabaseManager
) -> None:
    tmp_path = os.path.join(
        tempfile.gettempdir(), f"fstars_backup_{os.getpid()}.db"
    )
    try:
        await db.create_backup_snapshot(tmp_path)
        await callback.message.answer_document(
            FSInputFile(tmp_path, filename="bot_backup.db"),
            caption=f"{ce('inbox')} <b>Ma‘lumotlar bazasi zaxira nusxasi</b>",
        )
        await callback.answer()
    except Exception:
        await callback.answer("Zaxira nusxasini yaratishda xatolik.", show_alert=True)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


@router.message(
    F.text.in_({ADMIN_BTN_BROADCAST, "📢 Rassilka"}),
    IsAdminFilter(),
)
async def start_broadcast(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.broadcast_waiting_message)
    await safe_answer(
        message,
        f"{ce('megaphone')} Barcha foydalanuvchilarga yuboriladigan xabarni (matn, rasm yoki video) yuboring:",
        reply_markup=cancel_keyboard(text_service),
    )


@router.message(AdminState.broadcast_waiting_message, ~(F.text & F.text.startswith("/")), IsAdminFilter())
async def execute_broadcast(
    message: Message,
    bot: Bot,
    state: FSMContext,
    user_repo: UserRepository,
    audit_repo: AuditRepository,
) -> None:
    await state.clear()
    user_ids = await user_repo.get_all_user_ids()
    status_msg = await safe_answer(
        message,
        f"{ce('hourglass')} Rassilka boshlandi ({len(user_ids)} ta foydalanuvchi)...",
        reply_markup=admin_hub_keyboard(),
    )
    sent_count = 0
    failed_count = 0

    for uid in user_ids:
        try:
            await bot.copy_message(
                chat_id=uid,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
            )
            sent_count += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(exc.retry_after) + 0.5)
            try:
                await bot.copy_message(
                    chat_id=uid,
                    from_chat_id=message.chat.id,
                    message_id=message.message_id,
                )
                sent_count += 1
            except Exception:
                failed_count += 1
        except Exception:
            failed_count += 1
        await asyncio.sleep(0.05)

    await audit_repo.log(
        message.from_user.id, "broadcast", f"sent={sent_count},failed={failed_count}"
    )
    await safe_edit_text(
        status_msg,
        f"{ce('check')} <b>Rassilka yakunlandi!</b>\n\n"
        f"{ce('outbox')} Yuborildi: <b>{sent_count}</b>\n"
        f"{ce('cross')} Yuborilmadi: <b>{failed_count}</b>",
    )
