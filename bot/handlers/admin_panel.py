import asyncio
import html
import json
import logging
import os
import tempfile
from decimal import Decimal, InvalidOperation
from typing import Any
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, Message
from bot.admin_ui import (
    ADMIN_MENU_TREE,
    add_breadcrumb,
    delete_admin_input,
    get_admin_panel,
    parent_menu,
    render_admin_panel,
)
from bot.filters import IsAdminFilter
from bot.keyboards.inline import (
    admin_apilarim_keyboard,
    admin_channel_settings_keyboard,
    admin_confirm_keyboard,
    admin_content_keyboard,
    admin_contest_keyboard,
    admin_contests_list_keyboard,
    admin_cms_item_keyboard,
    admin_cms_list_keyboard,
    admin_general_settings_keyboard,
    admin_growth_keyboard,
    admin_hub_keyboard,
    admin_input_keyboard,
    admin_order_detail_keyboard,
    admin_order_list_keyboard,
    admin_orders_keyboard,
    admin_payment_settings_keyboard,
    admin_pricing_menu_keyboard,
    admin_product_item_keyboard,
    admin_products_categories_keyboard,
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
    ContestRepository,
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
from services.pricing_service import (
    PricingService,
    getStarsPrice,
    stars_product_count,
    sync_star_prices,
    catalog_gift_stars,
)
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
        "stars_price",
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


async def _show_admin_input_feedback(
    message: Message,
    bot: Bot,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    panel = get_admin_panel(message.from_user.id)
    await render_admin_panel(
        bot,
        message.from_user.id,
        text,
        reply_markup or admin_input_keyboard(),
        path=panel.path if panel else "menu",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


async def _open_admin_home(
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await state.clear()
    await render_admin_panel(
        bot,
        message.from_user.id,
        f"{ce('laptop')} <b>Admin boshqaruv paneli</b>\n\nKerakli bo‘limni tanlang:",
        admin_hub_keyboard(),
        path="menu",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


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
    sell_price = getStarsPrice(text_service)
    nft_mode = text_service.get_setting("nft_markup_mode", "percent")
    nft_markup = (
        f"x{html.escape(text_service.get_setting('nft_markup_multiplier', '1.2'))}"
        if nft_mode == "multiplier"
        else f"{text_service.get_int_setting('nft_markup_percent', markup)}%"
    )
    surcharge = text_service.get_int_setting("stars_api_surcharge_uzs", 0)
    return (
        f"{ce('money')} <b>Tarif va narxlar</b>\n\n"
        f"{ce('star')} Stars narxi: <b>{sell_price:,} so‘m / ⭐</b>\n"
        f"{ce('laptop')} API tannarxi: <b>{api_cost}</b>\n"
        f"{ce('robot')} Avtonarx: <b>{auto_label}</b>\n"
        f"{ce('chart_up')} Umumiy API ustamasi: <b>{markup}%</b>\n"
        f"{ce('diamond')} NFT ustamasi: <b>{nft_markup}</b>\n"
        f"{ce('star')} Stars API qo‘shimchasi: <b>+{surcharge:,} so‘m / ⭐</b>\n\n"
        "Yagona Stars narxi Post Stars, Gift, Stars paketlari va barcha Telegram Stars "
        "to‘lovlarida ishlatiladi. Avtonarx yoqilgan bo‘lsa, API narxi shu qiymatni "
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
async def open_admin_panel(
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await _open_admin_home(message, state, bot)


@router.callback_query(
    (F.data.startswith("adm_nav:") | F.data.startswith("admin:go:") | (F.data == "admin:back")),
    IsAdminFilter(),
)
async def admin_hub_nav_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
    user_repo: UserRepository,
    order_repo: OrderRepository,
    apilarim_service: ApilarimService,
    promotion_repo: PromotionRepository,
    contest_repo: ContestRepository,
    product_repo: ProductRepository,
) -> None:
    if callback.data == "admin:back":
        panel = get_admin_panel(callback.from_user.id)
        target = parent_menu(panel.path if panel else "menu")
        data = await state.get_data()
        source_chat_id = data.get("broadcast_source_chat_id")
        source_message_id = data.get("broadcast_source_message_id")
        if isinstance(source_chat_id, int) and isinstance(source_message_id, int):
            try:
                await callback.bot.delete_message(source_chat_id, source_message_id)
            except TelegramBadRequest as exc:
                logger.warning(
                    "Could not delete cancelled broadcast source %s: %s",
                    source_message_id,
                    exc,
                )
        await state.clear()
    elif callback.data.startswith("admin:go:"):
        target = callback.data[len("admin:go:") :]
    else:
        legacy_target = callback.data.split(":", 1)[1]
        target = {
            "hub": "menu",
            "pricing": "prices",
            "referral": "growth:referral",
            "apilarim": "services",
            "broadcast": "broadcast",
            "promos": "growth:promos",
            "loyalty": "growth:loyalty",
            "contest": "contests",
        }.get(legacy_target, legacy_target)
    if target not in {"menu", "user_menu"}:
        await state.clear()

    text = ""
    keyboard: InlineKeyboardMarkup = admin_hub_keyboard()
    path = target
    if target in {"menu", "user_menu"}:
        path = "menu"
        text = f"{ce('laptop')} <b>Admin boshqaruv paneli</b>\n\nKerakli bo‘limni tanlang:"
        keyboard = admin_hub_keyboard()
    elif target == "stats":
        total_users = await user_repo.count_users()
        stats = await order_repo.get_stats()
        text = (
            f"{ce('chart')} <b>Bot statistikasi</b>\n\n"
            f"{ce('users')} Jami foydalanuvchilar: <b>{total_users:,}</b>\n"
            f"{ce('bag')} Jami buyurtmalar: <b>{stats['total_orders']:,}</b>\n"
            f"{ce('money')} Jami tushum: <b>{stats['total_revenue']:,} so‘m</b>\n\n"
            f"{ce('calendar')} Bugungi buyurtmalar: <b>{stats['today_orders']:,}</b>\n"
            f"{ce('chart_up')} Bugungi tushum: <b>{stats['today_revenue']:,} so‘m</b>"
        )
        keyboard = admin_stats_keyboard()
    elif target == "orders":
        statuses = await order_repo.get_status_counts()
        pending = [
            order
            for order in await order_repo.get_admin_orders("pending", limit=100)
            if order.get("receipt_file_id")
        ]
        text = (
            f"{ce('bag')} <b>Buyurtmalar</b>\n\n"
            f"⏳ Chek kutmoqda: <b>{len(pending)}</b>\n"
            f"🛠 Jarayonda: <b>{statuses.get('processing', 0)}</b>"
        )
        keyboard = admin_orders_keyboard(
            len(pending), statuses.get("processing", 0)
        )
    elif target in {"orders:pending", "orders:processing"}:
        status = target.rsplit(":", 1)[1]
        orders = await order_repo.get_admin_orders(status, limit=100)
        if status == "pending":
            orders = [order for order in orders if order.get("receipt_file_id")]
        text = (
            f"{ce('bag')} <b>{'Chek kutayotgan buyurtmalar' if status == 'pending' else 'Jarayondagi buyurtmalar'}</b>\n\n"
            f"Ro‘yxat: <b>{len(orders)}</b> ta"
        )
        keyboard = admin_order_list_keyboard(orders[:20], status)
    elif target.startswith("orders:detail:"):
        parts = target.split(":", 4)
        if len(parts) != 4:
            target = "orders"
            path = "orders"
            statuses = await order_repo.get_status_counts()
            pending = [
                order
                for order in await order_repo.get_admin_orders("pending", limit=100)
                if order.get("receipt_file_id")
            ]
            text = f"{ce('bag')} <b>Buyurtmalar</b>\n\n⏳ Chek kutmoqda: <b>{len(pending)}</b>"
            keyboard = admin_orders_keyboard(
                len(pending), statuses.get("processing", 0)
            )
        else:
            status, order_uid = parts[2], parts[3]
            order = await order_repo.get_by_uid(order_uid)
            if not order or order.get("status") != status:
                text = f"{ce('warning')} Buyurtma topilmadi yoki holati o‘zgargan."
                path = f"orders:{status}"
                keyboard = admin_order_list_keyboard(
                    await order_repo.get_admin_orders(status, limit=100), status
                )
            else:
                title = html.escape(str(order.get("item_title") or order["order_type"]))
                username = html.escape(str(order.get("username") or order["user_id"]))
                text = (
                    f"{ce('bag')} <b>{title}</b>\n\n"
                    f"🧾 Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                    f"👤 Foydalanuvchi: <code>{username}</code>\n"
                    f"🎯 Qabul qiluvchi: <code>{html.escape(str(order['target']))}</code>\n"
                    f"🔢 Miqdor: <b>{int(order.get('quantity') or 1)}</b>\n"
                    f"💰 Summa: <b>{int(order['amount_uzs']):,} so‘m</b>\n"
                    f"📌 Holat: <b>{html.escape(status)}</b>\n"
                    f"💳 To‘lov: <b>{html.escape(str(order.get('payment_method') or '—'))}</b>"
                )
                path = f"orders:detail:{status}:{order_uid}"
                manual = status == "processing" and order["order_type"] not in {
                    "apilarim_rent",
                    "apilarim_nft",
                    "apilarim_gift",
                    "post_stars",
                }
                keyboard = admin_order_detail_keyboard(
                    order_uid, status, manual_fulfillment=manual
                )
    elif target == "prices":
        price_info = await gifter_service.get_price_info()
        text = _pricing_menu_text(text_service, price_info)
        keyboard = _pricing_menu_keyboard(text_service)
    elif target == "products":
        text = f"{ce('bag')} <b>Mahsulotlar</b>\n\nKategoriyani tanlang:"
        keyboard = admin_products_categories_keyboard()
    elif target.startswith("product_category:"):
        category = target.split(":", 1)[1]
        products = await product_repo.get_by_category(category, active_only=False)
        text = f"{ce('bag')} <b>{html.escape(category.upper())} mahsulotlari</b>\n\nTahrirlash uchun tanlang:"
        keyboard = admin_products_manage_keyboard(products, category)
        path = f"product_category:{category}"
    elif target == "settings":
        text = f"{ce('settings')} <b>Sozlamalar</b>\n\nBo‘limni tanlang:"
        keyboard = admin_settings_keyboard()
    elif target == "settings:payments":
        text = await _settings_text(text_service, gifter_service)
        keyboard = admin_payment_settings_keyboard()
    elif target == "settings:channels":
        text = await _settings_text(text_service, gifter_service)
        keyboard = admin_channel_settings_keyboard()
    elif target == "settings:general":
        text = await _settings_text(text_service, gifter_service)
        keyboard = admin_general_settings_keyboard()
    elif target == "content":
        text = f"{ce('memo')} <b>Matn va xabarlar</b>\n\nCMS yoki ommaviy xabarni tanlang:"
        keyboard = admin_content_keyboard()
    elif target == "cms":
        texts = text_service.get_all_texts()
        text = f"{ce('memo')} <b>Matn va tugmalar (CMS)</b>\n\nTahrirlash uchun elementni tanlang:"
        keyboard = admin_cms_list_keyboard(texts)
        path = "cms"
    elif target == "growth":
        text = f"{ce('gift')} <b>Rag‘bat</b>\n\nBo‘limni tanlang:"
        keyboard = admin_growth_keyboard()
    elif target == "growth:referral":
        text = _format_referral_status(text_service)
        keyboard = admin_referral_keyboard(
            text_service.get_setting("ref_enabled", "1"),
            text_service.get_setting("ref_bonus_type", "purchase"),
            text_service.get_setting("ref_bonus_amount", "5"),
        )
    elif target == "growth:promos":
        promos = await promotion_repo.list_recent()
        text = (
            f"{ce('gift')} <b>Promokodlar</b>\n\n"
            "Kod foydalanuvchi balansiga belgilangan bonusni qo‘shadi."
        )
        keyboard = promo_admin_keyboard(promos)
    elif target == "growth:loyalty":
        text = (
            f"{ce('trophy')} <b>Sodiqlik darajalari</b>\n\n"
            f"🥉 Bronza: 0 so‘mdan\n"
            f"🥈 Kumush: {text_service.get_int_setting('loyalty_silver_threshold', 100000):,} so‘m\n"
            f"🥇 Oltin: {text_service.get_int_setting('loyalty_gold_threshold', 500000):,} so‘m\n"
            f"💎 Platina: {text_service.get_int_setting('loyalty_platinum_threshold', 2000000):,} so‘m\n\n"
            "Daraja foydalanuvchining jami xaridiga qarab belgilanadi."
        )
        keyboard = loyalty_admin_keyboard()
    elif target == "services":
        text = await _apilarim_admin_text(text_service, apilarim_service)
        keyboard = admin_apilarim_keyboard(_apilarim_enabled_map(text_service))
        path = "services"
    elif target == "contests":
        text = (
            f"{ce('trophy')} <b>Konkurs boshqaruvi</b>\n\n"
            "Konkurs e'lon qiling, ishtirokchilarni kuzating va g'olibni tanlang."
        )
        keyboard = admin_contest_keyboard()
    elif target.startswith("contests:list"):
        contests = (
            await contest_repo.list_recent()
            if target.endswith("recent")
            else await contest_repo.list_active()
        )
        text = f"{ce('trophy')} <b>{'So‘nggi' if target.endswith('recent') else 'Faol'} konkurslar</b>\n\nKonkursni tanlang:"
        keyboard = admin_contests_list_keyboard(contests)
        path = "contests:list"
    elif target.startswith("contests:detail:"):
        contest_id_raw = target.rsplit(":", 1)[-1]
        contest = None
        if contest_id_raw.isdigit():
            contest = await contest_repo.get(int(contest_id_raw))
        if not contest:
            text = f"{ce('warning')} Konkurs topilmadi."
            keyboard = admin_contest_keyboard()
            path = "contests"
        else:
            participants = await contest_repo.get_participants(int(contest["id"]))
            status_label = "🟢 Faol" if contest["status"] == "active" else "⚫ Yakunlangan"
            text = (
                f"{ce('trophy')} <b>Konkurs #{contest['id']}</b> ({status_label})\n\n"
                f"{ce('users')} Kanal: <code>{html.escape(str(contest['channel']))}</code>\n"
                f"{ce('memo')} Matn: {html.escape(str(contest['text'])[:300])}\n"
                f"{ce('trophy')} Sovrin: <b>{html.escape(str(contest.get('prize') or '—'))}</b>\n"
                f"{ce('users')} Ishtirokchilar: <b>{len(participants)}</b> ta"
            )
            keyboard = admin_contest_detail_keyboard(
                int(contest["id"]), contest["status"] == "active"
            )
            path = f"contests:detail:{contest['id']}"
    elif target == "broadcast":
        await state.set_state(AdminState.broadcast_waiting_message)
        text = f"{ce('megaphone')} Barcha foydalanuvchilarga yuboriladigan xabarni (matn, rasm yoki video) yuboring:"
        keyboard = admin_input_keyboard()
        path = "content"
    else:
        path = "menu"
        text = f"{ce('laptop')} <b>Admin boshqaruv paneli</b>\n\nEski yoki noma’lum menyu havolasi. Bosh menyu ochildi."
        keyboard = admin_hub_keyboard()

    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        text,
        keyboard,
        path=path,
        message=callback.message,
    )
    await callback.answer()


@router.callback_query(F.data == "admin:noop", IsAdminFilter())
async def admin_noop_cb(callback: CallbackQuery) -> None:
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        await _apilarim_admin_text(text_service, apilarim_service),
        admin_apilarim_keyboard(_apilarim_enabled_map(text_service)),
        path="services",
        message=callback.message,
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
    bot: Bot,
) -> None:
    await _open_admin_home(message, state, bot)


@router.message(
    F.text.in_({ADMIN_BTN_USER_MENU, "🔙 Foydalanuvchi menyusi"}),
    IsAdminFilter(),
)
async def back_to_user_menu(
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await _open_admin_home(message, state, bot)


@router.message(
    F.text.in_({ADMIN_BTN_CMS, "📝 Matn va tugmalar (CMS)"}),
    IsAdminFilter(),
)
async def open_cms_list(
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await _open_admin_home(message, state, bot)


@router.callback_query(F.data == "cms_back", IsAdminFilter())
async def cms_back_cb(
    callback: CallbackQuery, text_service: TextService
) -> None:
    texts = text_service.get_all_texts()
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('memo')} <b>Matn va tugmalar (CMS)</b>\n\nTahrirlash uchun elementni tanlang:",
        admin_cms_list_keyboard(texts),
        path="cms",
        message=callback.message,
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('memo')} <b>{html.escape(entry['label'])}</b> (<code>{html.escape(key)}</code>)\n"
        f"{ce('folder')} Turi: <b>{html.escape(entry['category'])}</b>\n"
        f"{ce('sparkle')} Custom Emoji ID: <code>{emoji_info}</code>\n\n"
        f"<b>Joriy qiymat:</b>\n<pre>{preview}</pre>",
        admin_cms_item_keyboard(key),
        path=f"cms:item:{key}",
        message=callback.message,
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('edit')} <b>{html.escape(entry['label'])}</b> uchun yangi matn yuboring.\n"
        "<i>Matnni formatlashingiz va premium custom emoji ishlatishingiz mumkin.</i>",
        admin_input_keyboard(),
        path=f"cms:item:{key}",
        message=callback.message,
    )
    await callback.answer()


@router.message(AdminState.cms_waiting_value, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def cms_save_value(
    message: Message,
    state: FSMContext,
    bot: Bot,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    data = await state.get_data()
    key = data["cms_key"]
    category = data["cms_category"]
    entry = text_service.get_text_entry(key)
    if not entry:
        await state.clear()
        await _show_admin_input_feedback(
            message, bot, f"{ce('warning')} Matn topilmadi."
        )
        return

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
            await _show_admin_input_feedback(
                message,
                bot,
                f"{ce('warning')} Tugma matni 1–64 belgi bo‘lishi kerak. Qayta yuboring.",
            )
            return

    await text_service.update_text(key, new_value, custom_emoji_id)
    await audit_repo.log(message.from_user.id, "cms_update", key)
    await state.clear()
    updated = text_service.get_text_entry(key) or entry
    await _show_admin_input_feedback(
        message,
        bot,
        f"{ce('check')} <b>Saqlandi</b>\n\n"
        f"{html.escape(updated['label'])}\n<pre>{html.escape(updated['value'])}</pre>",
        reply_markup=admin_cms_item_keyboard(key),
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
    entry = text_service.get_text_entry(key)
    if entry:
        await render_admin_panel(
            callback.bot,
            callback.from_user.id,
            f"{ce('check')} <b>Asl holatiga qaytarildi</b>\n\n"
            f"{html.escape(entry['label'])}\n<pre>{html.escape(entry['value'])}</pre>",
            admin_cms_item_keyboard(key),
            path=f"cms:item:{key}",
            message=callback.message,
        )
    await callback.answer("Asliga qaytarildi!")


@router.message(
    F.text.in_({ADMIN_BTN_PRICING, "💰 Tarif va narxlar"}),
    IsAdminFilter(),
)
async def open_pricing_menu(
    message: Message,
    state: FSMContext,
    bot: Bot,
) -> None:
    await _open_admin_home(message, state, bot)


@router.callback_query(F.data == "price_menu_back", IsAdminFilter())
async def price_menu_back_cb(
    callback: CallbackQuery,
    text_service: TextService,
    gifter_service: GifterService,
) -> None:
    price_info = await gifter_service.get_price_info()
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        _pricing_menu_text(text_service, price_info),
        _pricing_menu_keyboard(text_service),
        path="prices",
        message=callback.message,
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
        await pricing_service.sync_stars_price()

    price_info = await gifter_service.get_price_info()
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        _pricing_menu_text(text_service, price_info),
        _pricing_menu_keyboard(text_service),
        path="prices",
        message=callback.message,
    )
    await callback.answer("Avtonarx sozlamasi yangilandi.")


@router.callback_query(F.data == "auto_price_markup", IsAdminFilter())
async def auto_price_markup_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.price_waiting_markup)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('chart_up')} API tannarxiga qo‘shiladigan ustamani foizda kiriting (0–500):",
        admin_input_keyboard(),
        path="prices",
        message=callback.message,
    )
    await callback.answer()


@router.message(AdminState.price_waiting_markup, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def save_auto_price_markup(
    message: Message,
    state: FSMContext,
    bot: Bot,
    text_service: TextService,
    gifter_service: GifterService,
    pricing_service: PricingService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or not 0 <= int(raw) <= 500:
        await _show_admin_input_feedback(
            message,
            bot,
            f"{ce('warning')} Ustama 0 dan 500 gacha butun son bo‘lishi kerak. Qayta yuboring.",
        )
        return

    await text_service.set_setting("price_markup_percent", raw)
    await audit_repo.log(message.from_user.id, "update_price_markup", raw)
    synced = await pricing_service.sync_stars_price()
    await state.clear()
    price_info = await gifter_service.get_price_info()
    await _show_admin_input_feedback(
        message,
        bot,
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        _pricing_menu_text(text_service, price_info),
        _pricing_menu_keyboard(text_service),
        path="prices",
        message=callback.message,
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('diamond')} {prompt}",
        admin_input_keyboard(),
        path="prices",
        message=callback.message,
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
    bot: Bot,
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
            await _show_admin_input_feedback(
                message,
                bot,
                f"{ce('warning')} Ko‘paytirgich 1 dan 100 gacha bo‘lishi kerak (masalan: 1.5). Qayta yuboring.",
            )
            return
        value = format(multiplier.normalize(), "f")
        setting_key = "nft_markup_multiplier"
    else:
        if not raw.isdigit() or not 0 <= int(raw) <= 500:
            await _show_admin_input_feedback(
                message,
                bot,
                f"{ce('warning')} NFT foizi 0 dan 500 gacha butun son bo‘lishi kerak. Qayta yuboring.",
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
    await _show_admin_input_feedback(
        message,
        bot,
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )


@router.callback_query(F.data == "stars_api_surcharge", IsAdminFilter())
async def stars_api_surcharge_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.price_waiting_stars_surcharge)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('star')} Har bir ⭐ uchun API tannarxiga qo‘shiladigan so‘mni kiriting (0–1 000 000):",
        admin_input_keyboard(),
        path="prices",
        message=callback.message,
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
    bot: Bot,
    text_service: TextService,
    gifter_service: GifterService,
    pricing_service: PricingService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or not 0 <= int(raw) <= 1_000_000:
        await _show_admin_input_feedback(
            message,
            bot,
            f"{ce('warning')} Qo‘shimcha 0 dan 1 000 000 so‘mgacha butun son bo‘lishi kerak. Qayta yuboring.",
        )
        return

    await text_service.set_setting("stars_api_surcharge_uzs", raw)
    await audit_repo.log(message.from_user.id, "update_stars_api_surcharge", raw)
    auto_enabled = text_service.get_setting("auto_price_enabled", "1") == "1"
    synced = await pricing_service.sync_stars_price() if auto_enabled else False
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
    await _show_admin_input_feedback(
        message,
        bot,
        _pricing_menu_text(text_service, price_info) + status,
        reply_markup=_pricing_menu_keyboard(text_service),
    )


@router.callback_query(F.data.startswith("prod_cat:"), IsAdminFilter())
async def prod_cat_cb(
    callback: CallbackQuery, product_repo: ProductRepository
) -> None:
    category = callback.data.split(":", 1)[1]
    products = await product_repo.get_by_category(category, active_only=False)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('bag')} <b>{html.escape(category.upper())} mahsulotlari</b>\n\nTahrirlash uchun tanlang:",
        admin_products_manage_keyboard(products, category),
        path=f"product_category:{category}",
        message=callback.message,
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('bag')} <b>{html.escape(product['title'])}</b>\n"
        f"{ce('folder')} Bo‘lim: <b>{html.escape(product['category'])}</b>\n"
        f"{ce('money')} Narx: <b>{int(product['price_uzs']):,} so‘m</b>\n"
        f"{ce('sparkle')} Holat: {status_label}",
        admin_product_item_keyboard(
            product_id, int(product["is_active"]), product["category"]
        ),
        path=f"product:{product['category']}:{product_id}",
        message=callback.message,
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
    product = await product_repo.get_by_id(product_id)
    if product and callback.message:
        status_label = "Faol" if int(new_state) == 1 else "O‘chirilgan"
        await render_admin_panel(
            callback.bot,
            callback.from_user.id,
            f"{ce('bag')} <b>{html.escape(product['title'])}</b>\n"
            f"{ce('folder')} Bo‘lim: <b>{html.escape(product['category'])}</b>\n"
            f"{ce('money')} Narx: <b>{int(product['price_uzs']):,} so‘m</b>\n"
            f"{ce('sparkle')} Holat: <b>{status_label}</b>",
            admin_product_item_keyboard(
                product_id, int(new_state), product["category"]
            ),
            path=f"product:{product['category']}:{product_id}",
            message=callback.message,
        )
    await callback.answer("Holat o‘zgartirildi!")


@router.callback_query(F.data.startswith("prod_delete:"), IsAdminFilter())
async def prod_delete_cb(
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"🗑 <b>Mahsulotni o‘chirish</b>\n\n"
        f"{html.escape(str(product['title']))} mahsulotini o‘chirmoqchimisiz?",
        admin_confirm_keyboard(f"admin:delete:product:{product_id}"),
        path=f"product:{product['category']}:{product_id}",
        message=callback.message,
    )
    await callback.answer()


@router.callback_query(
    F.data.startswith("admin:confirm:product_delete:"), IsAdminFilter()
)
async def product_delete_confirmation_cb(
    callback: CallbackQuery, product_repo: ProductRepository
) -> None:
    raw_id = callback.data.rsplit(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    product = await product_repo.get_by_id(int(raw_id))
    if not product:
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"🗑 <b>Mahsulotni o‘chirish</b>\n\n"
        f"{html.escape(str(product['title']))} mahsulotini o‘chirmoqchimisiz?",
        admin_confirm_keyboard(f"admin:delete:product:{int(raw_id)}"),
        path=f"product:{product['category']}:{raw_id}",
        message=callback.message,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:delete:product:"), IsAdminFilter())
async def product_delete_confirmed_cb(
    callback: CallbackQuery,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw_id = callback.data.rsplit(":", 1)[1]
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('bag')} <b>{html.escape(category.upper())} mahsulotlari</b>\n\nMahsulot o‘chirildi:",
        admin_products_manage_keyboard(products, category),
        path=f"product_category:{category}",
        message=callback.message,
    )
    await callback.answer("O‘chirildi!")


@router.callback_query(F.data.startswith("prod_edit_price:"), IsAdminFilter())
async def prod_edit_price_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
    product_repo: ProductRepository,
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Topilmadi.", show_alert=True)
        return
    product = await product_repo.get_by_id(int(raw_id))
    if not product:
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    if product["category"] in {"stars", "gift"}:
        await callback.answer(
            "Stars va Gift narxlari yagona Stars narxidan hisoblanadi.",
            show_alert=True,
        )
        return
    await state.update_data(edit_product_id=int(raw_id))
    await state.set_state(AdminState.product_edit_price)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('money')} Yangi narxni so‘mda kiriting:",
        admin_input_keyboard(),
        path=f"product:{product['category']}:{raw_id}",
        message=callback.message,
    )
    await callback.answer()


@router.message(AdminState.product_edit_price, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def prod_save_new_price(
    message: Message,
    state: FSMContext,
    bot: Bot,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit() or int(raw) <= 0 or int(raw) > 1_000_000_000:
        await _show_admin_input_feedback(
            message, bot, f"{ce('warning')} Iltimos, musbat butun son kiriting."
        )
        return
    data = await state.get_data()
    product_id = int(data["edit_product_id"])
    product = await product_repo.get_by_id(product_id)
    if not product or product["category"] in {"stars", "gift"}:
        await state.clear()
        await _show_admin_input_feedback(
            message,
            bot,
            f"{ce('warning')} Stars va Gift narxlari yagona Stars narxidan hisoblanadi.",
        )
        return
    await product_repo.update_price(product_id, int(raw))
    await audit_repo.log(
        message.from_user.id, "update_product_price", f"{product_id}:{raw}"
    )
    await state.clear()
    await _show_admin_input_feedback(
        message,
        bot,
        f"{ce('check')} Narx <b>{int(raw):,} so‘m</b> ga yangilandi!",
        reply_markup=admin_product_item_keyboard(
            product_id,
            int(product["is_active"]),
            str(product["category"]),
        ),
    )


@router.callback_query(F.data.startswith("prod_add:"), IsAdminFilter())
async def prod_add_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    category = callback.data.split(":", 1)[1]
    await state.update_data(add_category=category)
    await state.set_state(AdminState.product_add_title)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('plus')} <b>{html.escape(category)}</b> bo‘limiga yangi mahsulot nomini kiriting:",
        admin_input_keyboard(),
        path=f"product_category:{category}",
        message=callback.message,
    )
    await callback.answer()


@router.message(AdminState.product_add_title, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def prod_add_title(
    message: Message,
    state: FSMContext,
    bot: Bot,
    product_repo: ProductRepository,
    text_service: TextService,
    audit_repo: AuditRepository,
    apilarim_service: ApilarimService,
) -> None:
    title = message.text.strip()
    if not title or len(title) > 64:
        await _show_admin_input_feedback(
            message, bot, f"{ce('warning')} Mahsulot nomi 1–64 belgi bo‘lishi kerak."
        )
        return
    data = await state.get_data()
    category = str(data.get("add_category") or "")
    if category in {"stars", "gift"}:
        count = (stars_product_count({"title": title}) if category == "stars"
                 else await catalog_gift_stars(apilarim_service, {"title": title}))
        if not count:
            await _show_admin_input_feedback(
                message,
                bot,
                "Gift nomini katalogdagidek kiriting." if category == "gift" else
                f"{ce('warning')} Paket nomida Stars miqdori bo‘lishi kerak "
                "(masalan: 100 Stars). Qayta yuboring.",
            )
            return
        price = count * getStarsPrice(text_service)
        product_id = await product_repo.create_product(category, title, price)
        await audit_repo.log(
            message.from_user.id,
            "add_product",
            f"{product_id}:{category}:{title}:{price}",
        )
        await state.clear()
        await _show_admin_input_feedback(
            message,
            bot,
            f"{ce('check')} <b>{html.escape(title)}</b> "
            f"({price:,} so‘m; yagona Stars narxidan hisoblandi) qo‘shildi!",
            reply_markup=admin_products_manage_keyboard(
                await product_repo.get_by_category(category, active_only=False),
                category,
            ),
        )
        return
    await state.update_data(add_title=title)
    await state.set_state(AdminState.product_add_price)
    await render_admin_panel(
        bot,
        message.from_user.id,
        f"{ce('money')} Mahsulot narxini so‘mda kiriting:",
        admin_input_keyboard(),
        path=f"product_category:{category}",
        chat_id=message.chat.id,
    )
    await delete_admin_input(message)


@router.message(AdminState.product_add_price, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def prod_add_price(
    message: Message,
    state: FSMContext,
    bot: Bot,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit() or int(raw) <= 0 or int(raw) > 1_000_000_000:
        await _show_admin_input_feedback(
            message, bot, f"{ce('warning')} Iltimos, musbat butun son kiriting."
        )
        return
    data = await state.get_data()
    category = data["add_category"]
    title = data["add_title"]
    product_id = await product_repo.create_product(category, title, int(raw))
    await audit_repo.log(
        message.from_user.id, "add_product", f"{product_id}:{category}:{title}:{raw}"
    )
    await state.clear()
    await _show_admin_input_feedback(
        message,
        bot,
        f"{ce('check')} <b>{html.escape(title)}</b> ({int(raw):,} so‘m) qo‘shildi!",
        reply_markup=admin_products_manage_keyboard(
            await product_repo.get_by_category(category, active_only=False),
            category,
        ),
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
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await _open_admin_home(message, state, bot)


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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        _format_referral_status(text_service),
        admin_referral_keyboard(
            new_val,
            text_service.get_setting("ref_bonus_type", "purchase"),
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
        path="growth:referral",
        message=callback.message,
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
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        _format_referral_status(text_service),
        admin_referral_keyboard(
            text_service.get_setting("ref_enabled", "1"),
            new_val,
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
        path="growth:referral",
        message=callback.message,
    )
    await callback.answer("Bonus turi almashtirildi!")


@router.callback_query(F.data == "ref_edit_amount", IsAdminFilter())
async def ref_edit_amount_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    await state.set_state(AdminState.ref_waiting_amount)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        f"{ce('gift')} Yangi bonus miqdorini kiriting (foiz uchun 1–100, fiks uchun so‘mda):",
        admin_input_keyboard(),
        path="growth:referral",
        message=callback.message,
    )
    await callback.answer()


@router.message(AdminState.ref_waiting_amount, F.text, ~F.text.startswith("/"), IsAdminFilter())
async def ref_save_amount(
    message: Message,
    state: FSMContext,
    bot: Bot,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip().replace(" ", "")
    if not raw.isdigit() or int(raw) < 0:
        await _show_admin_input_feedback(
            message, bot, f"{ce('warning')} Iltimos, musbat butun son kiriting."
        )
        return
    amount = int(raw)
    bonus_type = text_service.get_setting("ref_bonus_type", "purchase")
    if bonus_type == "purchase" and amount > 100:
        await _show_admin_input_feedback(
            message, bot, f"{ce('warning')} Foiz bonusi 0 dan 100 gacha bo‘lishi kerak."
        )
        return
    if amount > 10_000_000:
        await _show_admin_input_feedback(
            message, bot, f"{ce('warning')} Bonus miqdori juda katta."
        )
        return
    await text_service.set_setting("ref_bonus_amount", str(amount))
    await audit_repo.log(message.from_user.id, "ref_edit_amount", str(amount))
    await state.clear()
    await _show_admin_input_feedback(
        message,
        bot,
        f"{ce('check')} Referal bonus miqdori <b>{amount}</b> ga o‘zgartirildi!",
        reply_markup=admin_referral_keyboard(
            text_service.get_setting("ref_enabled", "1"),
            text_service.get_setting("ref_bonus_type", "purchase"),
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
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
        f"{ce('star')} Stars narxi (barcha bo‘limlar): <b>{getStarsPrice(text_service):,} so‘m / ⭐</b>\n"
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
    bot: Bot,
) -> None:
    await _open_admin_home(message, state, bot)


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
    elif key == "stars_price":
        prompt = (
            f"{ce('star')} 1 ⭐ narxini so‘mda kiriting. Bu yagona narx Post Stars, "
            "Gift, Stars paketlari va barcha Telegram Stars to‘lovlarida ishlatiladi:"
        )
    else:
        prompt = (
            f"{ce('diamond')} TON hamyon manzilini kiriting:"
            if key == "rent_ton_wallet"
            else f"{ce('edit')} <code>{html.escape(key)}</code> uchun yangi qiymat kiriting:"
        )
    panel = get_admin_panel(callback.from_user.id)
    await render_admin_panel(
        callback.bot,
        callback.from_user.id,
        prompt,
        admin_input_keyboard(),
        path=panel.path if panel else "settings",
        message=callback.message,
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
    apilarim_service: ApilarimService | None = None,
) -> None:
    data = await state.get_data()
    key = data["setting_key"]
    if key not in ALLOWED_SETTING_KEYS:
        await state.clear()
        await _show_admin_input_feedback(
            message, bot, f"{ce('warning')} Sozlama topilmadi."
        )
        return
    async def invalid_input(text: str) -> None:
        await _show_admin_input_feedback(message, bot, text)

    val = message.text.strip()
    channel_ref = None
    required_channels: list[dict[str, str]] | None = None
    if key == "required_channel_link":
        try:
            required_channels = _parse_required_channels(val)
        except ValueError as exc:
            await invalid_input(f"{ce('warning')} {html.escape(str(exc))}")
            return
    elif key in CHANNEL_LINK_SETTINGS:
        if val:
            channel_ref = channel_ref_from_link(val)
            if channel_ref is None:
                await invalid_input(
                    f"{ce('warning')} Kanaldan username yoki ID aniqlanmadi. "
                    "To‘g‘ri t.me linkini kiriting.",
                )
                return
    elif not val:
        await invalid_input(f"{ce('warning')} Qiymat bo‘sh bo‘lmasligi kerak.")
        return
    if key == "min_post_stars" and (not val.isdigit() or not 1 <= int(val) <= 100_000):
        await invalid_input(f"{ce('warning')} Kamida 1, ko‘pi bilan 100 000 bo‘lishi kerak.")
        return
    if key.startswith("loyalty_"):
        if not val.isdigit() or int(val) < 1:
            await invalid_input(f"{ce('warning')} Musbat butun son kiriting.")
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
            await invalid_input(
                f"{ce('warning')} Chegaralar Kumush < Oltin < Platina tartibida bo‘lishi kerak.",
            )
            return
    if key in {"rent_ton_wallet", "ton_wallet"} and not is_valid_ton_address(val):
        await invalid_input(f"{ce('warning')} To‘g‘ri TON wallet manzilini kiriting.")
        return
    if key in {"stars_price", "ton_uzs_rate"} and (
        not val.isdigit()
        or int(val) < 1
        or int(val) > (1_000_000 if key == "stars_price" else 10_000_000)
    ):
        await invalid_input(
            f"{ce('warning')} Narx 1 dan 10 000 000 so‘mgacha musbat butun son bo‘lishi kerak.",
        )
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
                await invalid_input(
                    f"{ce('warning')} Bot kanalga kira olmayapti: "
                    f"<code>{html.escape(channel['ref'])}</code>.",
                )
                return
            bot_status = str(getattr(bot_member, "status", "")).lower()
            if bot_status not in {"creator", "administrator"}:
                await invalid_input(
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
                await invalid_input(
                    f"{ce('warning')} <code>{html.escape(channel['ref'])}</code> "
                    "kanaliga botni admin qilib, kanal ma’lumotlarini tekshiring.",
                )
                return
            channel["title"] = channel_title
    if key == "nft_markup_percent" and (not val.isdigit() or int(val) > 500):
        await invalid_input(f"{ce('warning')} 0 dan 500 gacha butun son kiriting.")
        return
    if key == "stars_price":
        await text_service.set_setting("auto_price_enabled", "0")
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
    if key == "stars_price":
        synced_products = await sync_star_prices(text_service, product_repo, apilarim_service)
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
    if key == "stars_price":
        extra = (
            f"\n\n{ce('check')} Barcha Stars hisob-kitoblari yangilandi "
            f"({synced_products} ta paket). Avtonarx o‘chirildi."
        )
    await _show_admin_input_feedback(
        message,
        bot,
        f"{ce('check')} <b>Saqlandi</b> — <code>{html.escape(key)}</code> yangilandi!{extra}",
    )


@router.message(
    F.text.in_({ADMIN_BTN_STATS, "📊 Statistika & Backup"}),
    IsAdminFilter(),
)
async def open_stats_admin(
    message: Message,
    state: FSMContext,
    bot: Bot,
) -> None:
    await _open_admin_home(message, state, bot)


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
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await _open_admin_home(message, state, bot)


@router.message(AdminState.broadcast_waiting_message, ~(F.text & F.text.startswith("/")), IsAdminFilter())
async def execute_broadcast(
    message: Message,
    state: FSMContext,
    user_repo: UserRepository,
    bot: Bot,
) -> None:
    user_ids = await user_repo.get_all_user_ids()
    await state.update_data(
        broadcast_source_chat_id=message.chat.id,
        broadcast_source_message_id=message.message_id,
        broadcast_recipient_count=len(user_ids),
    )
    await state.set_state(AdminState.broadcast_waiting_confirmation)
    await render_admin_panel(
        bot,
        message.from_user.id,
        f"{ce('megaphone')} <b>Ommaviy xabarni tasdiqlang</b>\n\n"
        f"{len(user_ids):,} foydalanuvchiga yuboriladi. Davom etasizmi?",
        admin_confirm_keyboard("admin:confirm:broadcast"),
        path="content",
        chat_id=message.chat.id,
    )


@router.callback_query(F.data == "admin:confirm:broadcast", IsAdminFilter())
async def confirm_broadcast(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    user_repo: UserRepository,
    audit_repo: AuditRepository,
) -> None:
    data = await state.get_data()
    source_chat_id = data.get("broadcast_source_chat_id")
    source_message_id = data.get("broadcast_source_message_id")
    if not isinstance(source_chat_id, int) or not isinstance(source_message_id, int):
        await state.clear()
        await render_admin_panel(
            bot,
            callback.from_user.id,
            f"{ce('warning')} Xabar topilmadi. Rassilkani qaytadan boshlang.",
            admin_content_keyboard(),
            path="content",
            message=callback.message,
        )
        await callback.answer("Xabar topilmadi.", show_alert=True)
        return

    await state.clear()
    user_ids = await user_repo.get_all_user_ids()
    await render_admin_panel(
        bot,
        callback.from_user.id,
        f"{ce('hourglass')} Rassilka boshlandi ({len(user_ids)} ta foydalanuvchi)...",
        admin_input_keyboard(),
        path="content",
        message=callback.message,
    )
    await callback.answer("Rassilka boshlandi.")
    sent_count = 0
    failed_count = 0

    for uid in user_ids:
        try:
            await bot.copy_message(
                chat_id=uid,
                from_chat_id=source_chat_id,
                message_id=source_message_id,
            )
            sent_count += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(exc.retry_after) + 0.5)
            try:
                await bot.copy_message(
                    chat_id=uid,
                    from_chat_id=source_chat_id,
                    message_id=source_message_id,
                )
                sent_count += 1
            except Exception:
                failed_count += 1
        except Exception:
            failed_count += 1
        await asyncio.sleep(0.05)

    await audit_repo.log(
        callback.from_user.id,
        "broadcast",
        f"sent={sent_count},failed={failed_count}",
    )
    try:
        await bot.delete_message(source_chat_id, source_message_id)
    except TelegramBadRequest as exc:
        logger.warning(
            "Could not delete broadcast source message %s: %s",
            source_message_id,
            exc,
        )
    await render_admin_panel(
        bot,
        callback.from_user.id,
        f"{ce('check')} <b>Rassilka yakunlandi!</b>\n\n"
        f"{ce('outbox')} Yuborildi: <b>{sent_count}</b>\n"
        f"{ce('cross')} Yuborilmadi: <b>{failed_count}</b>",
        admin_content_keyboard(),
        path="content",
        message=callback.message,
    )
