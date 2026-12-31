import asyncio
import hashlib
import html
import math
import logging
from pathlib import Path
import re
from sqlite3 import IntegrityError
import time
from decimal import Decimal, ROUND_CEILING
from typing import Any
from aiogram import Bot
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    MenuButtonWebApp,
    WebAppInfo,
)
from aiohttp import web

from bot.keyboards.inline import (
    manual_fulfillment_keyboard,
    moderation_keyboard,
)
from bot.ui.custom_emojis import (
    EFFECT_CELEBRATION,
    ce,
    product_emoji_key,
    strip_custom_emojis_html,
    strip_keyboard_custom_emojis,
)
from bot.ui.telegram_ui import safe_send_message
from config import Config
from database import (
    AuditRepository,
    DatabaseManager,
    OrderRepository,
    ProductRepository,
    UserRepository,
)
from services.admin_service import AdminService
from services.apilarim_service import ApilarimService
from services.gifter_service import GifterService
from services.log_service import log_order_created, log_order_paid
from services.order_service import OrderService, APILARIM_ORDER_TYPES
from services import rental_display
from services.flow_checkout import checkout
from services.pricing_service import (
    getStarsPrice,
    nft_price_markup_factor,
    stars_product_count,
    catalog_gift_stars,
    gift_units,
    sync_star_prices,
)
from services.referral_service import ReferralService
from services.rent_utils import (
    format_ton,
    is_valid_ton_address,
)
from services.text_service import TextService
from services.ton_service import (
    TonService,
    build_ton_transfer_link,
    uzs_to_nano_ton,
    uzs_to_stars,
)
from webapp.auth import TelegramAuthUser, get_dev_fallback_user, verify_telegram_init_data
from webapp.middleware import RateLimiter, api_middleware
from webapp.schemas import (
    CATALOG_CATEGORIES,
    MAX_ORDER_UZS,
    PAYMENT_METHODS,
    ApiError,
    parse_positive_int,
    validate_catalog_target,
    validate_post_stars_input,
    validate_topup_amount,
)
from webapp.timezone_theme import resolve_timezone_theme


logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_RECEIPT_BYTES = 8 * 1024 * 1024  # 8 MB

APP_CONFIG = web.AppKey("config", Config)
APP_DB = web.AppKey("db", DatabaseManager)
APP_USER_REPO = web.AppKey("user_repo", UserRepository)
APP_PRODUCT_REPO = web.AppKey("product_repo", ProductRepository)
APP_ORDER_REPO = web.AppKey("order_repo", OrderRepository)
APP_AUDIT_REPO = web.AppKey("audit_repo", AuditRepository)
APP_TEXT_SERVICE = web.AppKey("text_service", TextService)
APP_GIFTER_SERVICE = web.AppKey("gifter_service", GifterService)
APP_BOT = web.AppKey("bot", Bot)
APP_ORDER_SERVICE = web.AppKey("order_service", OrderService)
APP_REFERRAL_SERVICE = web.AppKey("referral_service", ReferralService)
APP_TON_SERVICE = web.AppKey("ton_service", TonService)
APP_APILARIM_SERVICE = web.AppKey("apilarim_service", ApilarimService)
APP_ADMIN_SERVICE = web.AppKey("admin_service", AdminService)
APP_STARTED_AT = web.AppKey("started_at", float)
APP_BOT_STATE = web.AppKey("bot_state", dict)
APP_WRITE_LIMITER = web.AppKey("write_limiter", RateLimiter)

ORDER_STATUS_LABELS: dict[str, str] = {
    "pending": "To‘lov kutilmoqda",
    "processing": "Jarayonda",
    "completed": "Bajarildi",
    "partial": "Qisman bajarildi",
    "rejected": "Rad etildi",
    "api_failed": "Xatolik (qaytarildi)",
    "review": "Tekshiruvda",
    "cancelled": "Bekor qilindi",
}

def _detect_receipt_kind(data: bytes, content_type: str, filename: str) -> tuple[str, bool] | None:
    """Validate receipt image/PDF via magic bytes, returning (extension, is_photo)."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", True
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", True
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", True
    if data.startswith(b"%PDF"):
        return "pdf", False
    lower_ct = (content_type or "").lower()
    lower_name = (filename or "").lower()
    if lower_ct == "application/pdf" or lower_name.endswith(".pdf"):
        if b"%PDF" in data[:1024]:
            return "pdf", False
    return None


def _get_ton_wallet(text_service: TextService) -> str:
    return (
        text_service.get_setting("ton_wallet")
        or text_service.get_setting("rent_ton_wallet")
        or ""
    ).strip()


def _admin_ids(config: Config) -> tuple[int, ...]:
    if config.admin_ids:
        return config.admin_ids
    return (config.primary_admin_id,) if config.primary_admin_id else ()


async def _admin_id_set(app: web.Application) -> set[int]:
    service = app.get(APP_ADMIN_SERVICE)
    if service is not None:
        return await service.admin_ids()
    return set(_admin_ids(app[APP_CONFIG]))


async def _get_bot_username(app: web.Application) -> str:
    bot_state: dict[str, Any] = app[APP_BOT_STATE]
    cached = bot_state.get("username")
    if cached:
        return str(cached)
    bot: Bot = app[APP_BOT]
    try:
        me = await bot.get_me()
        username = (me.username or "").strip()
    except Exception:
        username = ""
    if username:
        bot_state["username"] = username
    return username


def _authenticate(request: web.Request) -> TelegramAuthUser:
    init_data = (
        request.headers.get("X-Telegram-Init-Data")
        or request.headers.get("Authorization", "").removeprefix("tma ").strip()
        or request.query.get("initData", "")
    )
    if not init_data:
        dev_user = get_dev_fallback_user(request.remote)
        if dev_user is not None:
            return dev_user
    config: Config = request.app[APP_CONFIG]
    return verify_telegram_init_data(init_data, config.bot_token)


def _enforce_rate_limit(
    request: web.Request, user_id: int, scope: str, limiter_key: web.AppKey[RateLimiter] = APP_WRITE_LIMITER
) -> None:
    limiter: RateLimiter = request.app[limiter_key]
    if not limiter.check(f"{scope}:{user_id}"):
        raise ApiError(
            "rate_limited",
            "So‘rovlar juda tez yuborildi. Iltimos, biroz kuting.",
            status=429,
        )


async def _read_json_body(request: web.Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception as exc:
        raise ApiError("invalid_json", "JSON ma’lumoti noto‘g‘ri.") from exc
    if not isinstance(payload, dict):
        raise ApiError("invalid_json", "So‘rov ob’ekt bo‘lishi kerak.")
    return payload


async def _read_optional_json_body(request: web.Request) -> dict[str, Any]:
    raw = await request.read()
    if not raw or not raw.strip():
        return {}
    try:
        payload = await request.json()
    except Exception as exc:
        raise ApiError("invalid_json", "JSON ma’lumoti noto‘g‘ri.") from exc
    if not isinstance(payload, dict):
        raise ApiError("invalid_json", "So‘rov ob’ekt bo‘lishi kerak.")
    return payload


async def _fulfill_paid_order(
    app: web.Application,
    order: dict[str, Any],
    method_label: str,
) -> dict[str, Any]:
    bot: Bot = app[APP_BOT]
    config: Config = app[APP_CONFIG]
    order_repo: OrderRepository = app[APP_ORDER_REPO]
    user_repo: UserRepository = app[APP_USER_REPO]
    order_service: OrderService = app[APP_ORDER_SERVICE]
    referral_service: ReferralService = app[APP_REFERRAL_SERVICE]
    text_service: TextService = app[APP_TEXT_SERVICE]

    order_uid = str(order["order_uid"])
    order_type = str(order["order_type"])
    user_id = int(order["user_id"])
    amount_uzs = int(order["amount_uzs"])

    payer = await user_repo.get_by_id(user_id)
    await log_order_paid(bot, config, order, method_label, payer, text_service)

    if order_type == "topup":
        await user_repo.credit_balance(user_id, float(amount_uzs))
        await order_repo.update_status(order_uid, "completed")
        await referral_service.award_bonus_for_order(bot, user_id, amount_uzs)
        try:
            await safe_send_message(
                bot,
                user_id,
                f"{ce('check')} <b>{html.escape(method_label)} orqali hisobingiz to‘ldirildi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{ce('money')} Summa: <b>{amount_uzs:,} so‘m</b>",
                message_effect_id=EFFECT_CELEBRATION,
            )
        except Exception:
            pass
        return (await order_repo.get_by_uid(order_uid)) or order

    await user_repo.add_total_spent(user_id, float(amount_uzs))
    if order_type == "post_stars":
        try:
            await safe_send_message(
                bot,
                user_id,
                f"{ce('check')} <b>{html.escape(method_label)} orqali to‘lov qabul qilindi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{ce('hourglass')} Postga stars yuborish boshlandi...",
            )
        except Exception:
            pass
        await order_service.execute_post_stars_order(bot, order)
        return (await order_repo.get_by_uid(order_uid)) or order

    if order_type in APILARIM_ORDER_TYPES:
        try:
            await safe_send_message(
                bot,
                user_id,
                f"{ce('check')} <b>{html.escape(method_label)} orqali to‘lov qabul qilindi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{ce('hourglass')} NFT buyurtmasi bajarilmoqda...",
            )
        except Exception:
            pass
        await order_service.execute_apilarim_order(bot, order)
        return (await order_repo.get_by_uid(order_uid)) or order

    try:
        await safe_send_message(
            bot,
            user_id,
            f"{ce('check')} <b>{html.escape(method_label)} orqali buyurtma qabul qilindi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('hourglass')} Adminlar buyurtmangizni bajarishga kirishdi.",
            message_effect_id=EFFECT_CELEBRATION,
        )
    except Exception:
        pass

    title_line = (
        f"{ce('bag')} Xizmat: <b>{html.escape(str(order['item_title']))}</b>\n"
        if order.get("item_title")
        else ""
    )
    fulfillment_text = (
        f"{ce('target')} <b>WebApp buyurtma ({html.escape(method_label)})</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('bag')} Turi: <b>{html.escape(order_type)}</b>\n"
        f"{title_line}"
        f"{ce('user')} Manzil: <code>{html.escape(str(order['target']))}</code>\n"
        f"{ce('star')} Miqdor: <b>{order['quantity']}</b>\n"
        f"{ce('money')} Summa: <b>{amount_uzs:,} so‘m</b>"
    )
    kb = manual_fulfillment_keyboard(order_uid)
    await asyncio.gather(
        *(
            safe_send_message(bot, aid, fulfillment_text, reply_markup=kb)
            for aid in await _admin_id_set(app)
        ),
        return_exceptions=True,
    )
    return (await order_repo.get_by_uid(order_uid)) or order


def _serialize_order(order: dict[str, Any], text_service: TextService) -> dict[str, Any]:
    amount_uzs = int(order["amount_uzs"])
    stars_rate = getStarsPrice(text_service)
    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    wallet = _get_ton_wallet(text_service)
    amount_nano = uzs_to_nano_ton(amount_uzs, ton_rate) if wallet else 0
    order_uid = str(order["order_uid"])
    return {
        "order_uid": order_uid,
        "external_order_id": order.get("external_order_id"),
        "order_type": order["order_type"],
        "item_title": order.get("item_title") or order["order_type"],
        "target": order["target"],
        "quantity": int(order["quantity"]),
        "amount_uzs": amount_uzs,
        "payment_method": order["payment_method"],
        "has_receipt": bool(order.get("receipt_file_id")),
        "status": order["status"],
        "status_label": ORDER_STATUS_LABELS.get(str(order["status"]), str(order["status"])),
        "created_at": order.get("created_at"),
        "stars_amount": uzs_to_stars(amount_uzs, stars_rate),
        "ton_amount": format_ton(amount_nano) if amount_nano else None,
        "ton_url": build_ton_transfer_link(wallet, amount_nano, order_uid) if wallet else None,
        "ton_wallet": wallet or None,
    }


async def handle_index(request: web.Request) -> web.StreamResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise web.HTTPNotFound(text="WebApp frontend not found")
    return web.FileResponse(
        index_path,
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


async def handle_health(request: web.Request) -> web.Response:
    db: DatabaseManager = request.app[APP_DB]
    conn = db.get_connection()
    await conn.execute("SELECT 1")
    theme = resolve_timezone_theme(request.query.get("tz"))
    started_at = float(request.app[APP_STARTED_AT])
    return web.json_response(
        {
            "ok": True,
            "status": "healthy",
            "db": "ok",
            "uptime_seconds": round(time.monotonic() - started_at, 1),
            "timezone": theme["timezone"],
            "season": theme["season"],
        }
    )


async def handle_bootstrap(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    user_repo: UserRepository = request.app[APP_USER_REPO]
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    config: Config = request.app[APP_CONFIG]

    (user, _), pending_orders, bot_username = await asyncio.gather(
        user_repo.get_or_create(
            user_id=auth_user.user_id,
            username=auth_user.username,
            full_name=auth_user.full_name,
        ),
        order_repo.count_user_pending_orders(auth_user.user_id),
        _get_bot_username(request.app),
    )

    ton_wallet = _get_ton_wallet(text_service)
    rent_wallet = text_service.get_setting("rent_ton_wallet").strip()
    card_number = text_service.get_setting("card_number", "8600 0000 0000 0000")
    card_holder = text_service.get_setting("card_holder", "Admin Name")
    ref_enabled = text_service.get_setting("ref_enabled", "1") == "1"
    ref_bonus_type = text_service.get_setting("ref_bonus_type", "purchase")
    ref_bonus_amount = text_service.get_int_setting("ref_bonus_amount", 5)

    theme = resolve_timezone_theme(request.query.get("tz"))
    return web.json_response(
        {
            "ok": True,
            "user": {
                "user_id": int(user["user_id"]),
                "username": user.get("username"),
                "full_name": user.get("full_name") or auth_user.full_name,
                "photo_url": auth_user.photo_url,
                "is_premium": auth_user.is_premium,
                "is_admin": auth_user.user_id in await _admin_id_set(request.app),
                "balance": round(float(user.get("balance") or 0)),
                "total_spent": round(float(user.get("total_spent") or 0)),
                "referrals_count": int(user.get("referrals_count") or 0),
                "pending_orders": pending_orders,
            },
            "referral": {
                "enabled": ref_enabled,
                "bonus_type": ref_bonus_type,
                "bonus_amount": ref_bonus_amount,
                "link": f"https://t.me/{bot_username}?start=ref_{auth_user.user_id}"
                if bot_username
                else "",
            },
            "rates": {
                "min_post_stars": text_service.get_int_setting("min_post_stars", 1),
                "stars_price": getStarsPrice(text_service),
                "ton_uzs_rate": text_service.get_int_setting("ton_uzs_rate", 35000),
            },
            "payments": {
                "card_enabled": bool(card_number),
                "card_number": card_number,
                "card_holder": card_holder,
                "stars_enabled": True,
                "ton_enabled": bool(ton_wallet),
                "ton_wallet": ton_wallet,
                "rent_ton_enabled": bool(rent_wallet),
                "rent_ton_wallet": rent_wallet,
            },
            "support_username": text_service.get_setting("support_username", "@admin"),
            "theme": theme,
        }
    )


async def handle_catalog(request: web.Request) -> web.Response:
    _authenticate(request)
    product_repo: ProductRepository = request.app[APP_PRODUCT_REPO]
    text_service: TextService = request.app[APP_TEXT_SERVICE]

    stars_rate = getStarsPrice(text_service)
    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    stars_price = getStarsPrice(text_service)
    min_post_stars = text_service.get_int_setting("min_post_stars", 1)

    raw_products = await product_repo.get_active_catalog()
    products: list[dict[str, Any]] = []
    counts: dict[str, int] = {"stars": 0, "premium": 0, "smm": 0, "gift": 0}
    gift_catalog = await _apilarim(request).get_gifts() if any(
        p["category"] == "gift" for p in raw_products) else None
    for row in raw_products:
        cat = str(row["category"])
        if cat in {"stars", "gift"}:
            stars_count = await _product_stars(request, row, gift_catalog)
            if not stars_count:
                continue
            price_uzs = stars_count * stars_rate
        else:
            price_uzs = int(row["price_uzs"])
        if cat in counts:
            counts[cat] += 1
        ton_nano = uzs_to_nano_ton(price_uzs, ton_rate)
        products.append(
            {
                "id": int(row["id"]),
                "category": cat,
                "api_code": row.get("api_code"),
                "title": row["title"],
                "price_uzs": price_uzs,
                "stars_price": uzs_to_stars(price_uzs, stars_rate),
                "ton_price": format_ton(ton_nano),
                "emoji_key": product_emoji_key(row.get("api_code"), cat, str(row["title"])),
            }
        )

    return web.json_response(
        {
            "ok": True,
            "counts": counts,
            "post_stars": {
                "price_uzs": stars_price,
                "min_stars": min_post_stars,
                "presets": [50, 100, 250, 500, 1000],
            },
            "products": products,
        }
    )


async def handle_list_orders(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    text_service: TextService = request.app[APP_TEXT_SERVICE]

    orders = await order_repo.get_user_orders(auth_user.user_id, limit=30)
    return web.json_response(
        {
            "ok": True,
            "orders": [_serialize_order(o, text_service) for o in orders],
        }
    )


async def _build_payment_payload(
    app: web.Application,
    order: dict[str, Any],
    payment_method: str,
) -> dict[str, Any]:
    bot: Bot = app[APP_BOT]
    text_service: TextService = app[APP_TEXT_SERVICE]
    order_uid = str(order["order_uid"])
    amount_uzs = int(order["amount_uzs"])
    stars_rate = getStarsPrice(text_service)
    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)

    if payment_method == "telegram_stars":
        stars_amount = uzs_to_stars(amount_uzs, stars_rate)
        try:
            invoice_link = await bot.create_invoice_link(
                title=str(order.get("item_title") or f"Buyurtma {order_uid}")[:32],
                description=f"{order['order_type']} | {amount_uzs:,} so‘m"[:255],
                payload=f"order:{order_uid}",
                provider_token="",
                currency="XTR",
                prices=[LabeledPrice(label="Telegram Stars", amount=stars_amount)],
            )
        except Exception as exc:
            logger.warning("Failed to create Telegram Stars invoice link: %s", exc)
            raise ApiError(
                "stars_invoice_failed",
                "Telegram Stars to‘lov havolasini yaratib bo‘lmadi.",
                status=502,
            ) from exc
        return {
            "method": "telegram_stars",
            "invoice_link": invoice_link,
            "stars_amount": stars_amount,
        }

    if payment_method == "ton":
        wallet = _get_ton_wallet(text_service)
        if not wallet:
            raise ApiError("ton_not_configured", "TON hamyoni sozlanmagan.", status=400)
        amount_nano = uzs_to_nano_ton(amount_uzs, ton_rate)
        return {
            "method": "ton",
            "wallet": wallet,
            "amount_nano": amount_nano,
            "amount_ton": format_ton(amount_nano),
            "comment": order_uid,
            "ton_url": build_ton_transfer_link(wallet, amount_nano, order_uid),
        }

    card_number = text_service.get_setting("card_number", "8600 0000 0000 0000")
    card_holder = text_service.get_setting("card_holder", "Admin Name")
    return {
        "method": "p2p_card",
        "card_number": card_number,
        "card_holder": card_holder,
        "amount_uzs": amount_uzs,
    }


async def handle_create_order(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "create_order")
    body = await _read_json_body(request)

    user_repo: UserRepository = request.app[APP_USER_REPO]
    product_repo: ProductRepository = request.app[APP_PRODUCT_REPO]
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    text_service: TextService = request.app[APP_TEXT_SERVICE]

    user, _ = await user_repo.get_or_create(
        user_id=auth_user.user_id,
        username=auth_user.username,
        full_name=auth_user.full_name,
    )

    order_type = str(body.get("order_type") or "").strip()
    payment_method = str(body.get("payment_method") or "p2p_card").strip()
    if payment_method not in PAYMENT_METHODS:
        raise ApiError("invalid_payment_method", "Noto‘g‘ri to‘lov usuli.")

    if order_type == "post_stars":
        min_stars = text_service.get_int_setting("min_post_stars", 1)
        unit_price = getStarsPrice(text_service)
        link, qty = validate_post_stars_input(
            str(body.get("link") or body.get("target") or ""),
            body.get("quantity"),
            min_stars,
        )
        amount_uzs = qty * unit_price
        if amount_uzs <= 0 or amount_uzs > MAX_ORDER_UZS:
            raise ApiError("out_of_range", "Buyurtma summasi limitdan oshdi.")
        target = link
        item_title = f"{qty} ta Post Stars"
    elif order_type == "topup":
        if payment_method == "balance":
            raise ApiError(
                "invalid_payment_method",
                "Hisob to‘ldirishni balansdan to‘lab bo‘lmaydi.",
            )
        amount_uzs = validate_topup_amount(body.get("amount_uzs"))
        target = "balance"
        qty = 1
        item_title = "Hisobni to‘ldirish"
    elif order_type in CATALOG_CATEGORIES:
        product_id = parse_positive_int(body.get("product_id"), "Mahsulot ID")
        product = await product_repo.get_by_id(product_id)
        if not product or not product["is_active"] or product["category"] != order_type:
            raise ApiError(
                "product_not_found",
                "Tanlangan xizmat topilmadi yoki faol emas.",
                status=404,
            )
        target = validate_catalog_target(
            order_type,
            str(body.get("target") or ""),
            auth_user.user_id,
            auth_user.username,
        )
        qty = 1
        if order_type in {"stars", "gift"}:
            count = await _product_stars(request, product)
            if not count:
                raise ApiError("PRICE_UNAVAILABLE", "Mahsulot narxi topilmadi.", status=503)
            if order_type == "stars":
                qty = count
            amount_uzs = count * getStarsPrice(text_service)
        else:
            amount_uzs = int(product["price_uzs"])
        item_title = str(product["title"])
    else:
        raise ApiError("invalid_order_type", "Noto‘g‘ri xizmat turi.")

    if payment_method == "balance" and float(user["balance"]) < amount_uzs:
        raise ApiError(
            "insufficient_balance",
            "Balansingizda mablag‘ yetarli emas. Hisobni to‘ldiring yoki boshqa to‘lov usulini tanlang.",
        )
    if payment_method == "ton" and not _get_ton_wallet(text_service):
        raise ApiError("ton_not_configured", "TON hamyoni hozircha sozlanmagan.")

    order_uid = OrderService.generate_order_uid()
    order = await order_repo.create_order(
        order_uid=order_uid,
        user_id=auth_user.user_id,
        order_type=order_type,
        target=target,
        quantity=qty,
        amount_uzs=amount_uzs,
        payment_method="p2p_card" if payment_method == "balance" else payment_method,
        status="pending",
        item_title=item_title,
    )
    if payment_method == "balance":
        paid = await user_repo.pay_order_from_balance(
            order_uid, auth_user.user_id, amount_uzs
        )
        if not paid:
            await order_repo.cancel_pending_order(order_uid, auth_user.user_id)
            raise ApiError(
                "insufficient_balance",
                "Balansdan yechishda xatolik yuz berdi (mablag‘ yetarli emas).",
                status=409,
            )
        paid_order = await order_repo.get_by_uid(order_uid) or {
            **order,
            "payment_method": "balance",
        }
        await log_order_created(
            request.app[APP_BOT], request.app[APP_CONFIG], paid_order, auth_user, text_service
        )
        updated_order = await _fulfill_paid_order(request.app, paid_order, "Balans")
        fresh_user = await user_repo.get_by_id(auth_user.user_id)
        return web.json_response(
            {
                "ok": True,
                "order": _serialize_order(updated_order, text_service),
                "payment": {"method": "balance", "paid": True},
                "balance": round(float(fresh_user["balance"])) if fresh_user else 0,
            }
        )

    _, payment_info = await asyncio.gather(
        log_order_created(
            request.app[APP_BOT], request.app[APP_CONFIG], order, auth_user, text_service
        ),
        _build_payment_payload(request.app, order, payment_method),
    )
    return web.json_response(
        {
            "ok": True,
            "order": _serialize_order(order, text_service),
            "payment": payment_info,
        }
    )


async def _load_user_order(request: web.Request, auth_user: TelegramAuthUser) -> dict[str, Any]:
    order_uid = request.match_info["order_uid"]
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    order = await order_repo.get_by_uid(order_uid)
    if not order or int(order["user_id"]) != auth_user.user_id:
        raise ApiError("order_not_found", "Buyurtma topilmadi.", status=404)
    return order


async def handle_pay_order_balance(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "pay_balance")
    order = await _load_user_order(request, auth_user)
    if order["status"] != "pending" or order["order_type"] == "topup":
        raise ApiError("invalid_state", "Bu buyurtmani balansdan to‘lab bo‘lmaydi.")
    if order.get("receipt_file_id"):
        raise ApiError("receipt_already_sent", "Chek allaqachon yuborilgan.")

    user_repo: UserRepository = request.app[APP_USER_REPO]
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    amount_uzs = int(order["amount_uzs"])
    paid = await user_repo.pay_order_from_balance(
        order["order_uid"], auth_user.user_id, amount_uzs
    )
    if not paid:
        raise ApiError(
            "insufficient_balance",
            "Balansingizda mablag‘ yetarli emas yoki buyurtma holati o‘zgargan.",
            status=409,
        )
    updated_order = await _fulfill_paid_order(request.app, order, "Balans")
    fresh_user = await user_repo.get_by_id(auth_user.user_id)
    return web.json_response(
        {
            "ok": True,
            "order": _serialize_order(updated_order, text_service),
            "balance": round(float(fresh_user["balance"])) if fresh_user else 0,
        }
    )


async def handle_order_stars_invoice(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "stars_invoice")
    order = await _load_user_order(request, auth_user)
    if order["status"] != "pending":
        raise ApiError("invalid_state", "Buyurtma allaqachon ko‘rib chiqilgan.")
    payment_info = await _build_payment_payload(request.app, order, "telegram_stars")
    return web.json_response({"ok": True, "payment": payment_info})


async def handle_verify_order_ton(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "verify_ton")
    order = await _load_user_order(request, auth_user)
    if order["status"] != "pending":
        raise ApiError("already_processed", "Buyurtma allaqachon tasdiqlangan.")

    text_service: TextService = request.app[APP_TEXT_SERVICE]
    ton_service: TonService = request.app[APP_TON_SERVICE]
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    user_repo: UserRepository = request.app[APP_USER_REPO]

    wallet = _get_ton_wallet(text_service)
    if not wallet:
        raise ApiError("ton_not_configured", "TON hamyoni sozlanmagan.")

    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    amount_nano = uzs_to_nano_ton(int(order["amount_uzs"]), ton_rate)
    order_uid = str(order["order_uid"])
    tx_hash = await ton_service.find_matching_payment(wallet, amount_nano, order_uid)
    if not tx_hash:
        return web.json_response(
            {
                "ok": False,
                "verified": False,
                "error": {
                    "code": "tx_not_found",
                    "message": "Tranzaksiya hali tarmoqda topilmadi. 10–20 soniyadan keyin qayta tekshiring.",
                },
            },
            status=200,
        )

    new_status = "completed" if order["order_type"] == "topup" else "processing"
    ok = await order_repo.mark_paid_external(
        order_uid, "ton", tx_hash, new_status=new_status
    )
    if not ok:
        raise ApiError("tx_already_used", "Ushbu tranzaksiya allaqachon ishlatilgan.", status=409)

    updated = await _fulfill_paid_order(request.app, order, "TON (Gram)")
    fresh_user = await user_repo.get_by_id(auth_user.user_id)
    return web.json_response(
        {
            "ok": True,
            "verified": True,
            "tx_hash": tx_hash,
            "order": _serialize_order(updated, text_service),
            "balance": round(float(fresh_user["balance"])) if fresh_user else 0,
        }
    )


async def _send_receipt_to_admin(
    bot: Bot,
    admin_id: int,
    *,
    is_photo: bool,
    file_bytes: bytes,
    filename: str,
    caption: str,
    kb: InlineKeyboardMarkup,
) -> tuple[int, str | None, str | None] | None:
    async def _send(
        cap: str, markup: InlineKeyboardMarkup
    ) -> tuple[int, str | None, str | None]:
        input_file = BufferedInputFile(file_bytes, filename=filename)
        if is_photo:
            sent = await bot.send_photo(
                admin_id, photo=input_file, caption=cap, reply_markup=markup
            )
            return (
                sent.message_id,
                sent.photo[-1].file_id if sent.photo else None,
                sent.photo[-1].file_unique_id if sent.photo else None,
            )
        sent = await bot.send_document(
            admin_id, document=input_file, caption=cap, reply_markup=markup
        )
        return (
            sent.message_id,
            sent.document.file_id if sent.document else None,
            sent.document.file_unique_id if sent.document else None,
        )

    try:
        return await _send(caption, kb)
    except Exception as exc:
        if "emoji" in str(exc).lower() or "premium" in str(exc).lower():
            try:
                return await _send(
                    strip_custom_emojis_html(caption),
                    strip_keyboard_custom_emojis(kb),
                )
            except Exception:
                pass
        logger.warning("Failed to send WebApp receipt to admin %s: %s", admin_id, exc)
        return None


async def handle_upload_receipt(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "upload_receipt")
    order = await _load_user_order(request, auth_user)
    if order["status"] != "pending" or order.get("receipt_file_id"):
        raise ApiError(
            "invalid_state",
            "Bu buyurtma uchun chek yuborib bo‘lmaydi yoki allaqachon yuborilgan.",
        )

    reader = await request.multipart()
    file_bytes: bytes | None = None
    filename = "receipt"
    content_type = ""
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name != "receipt":
            continue
        filename = part.filename or "receipt"
        content_type = part.headers.get("Content-Type", "")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await part.read_chunk(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_RECEIPT_BYTES:
                raise ApiError(
                    "file_too_large",
                    "Chek fayli hajmi 8 MB dan oshmasligi kerak.",
                    status=413,
                )
            chunks.append(chunk)
        file_bytes = b"".join(chunks)
        break

    if not file_bytes:
        raise ApiError("missing_file", "Chek fayli (rasm yoki PDF) tanlanmadi.")

    detected = _detect_receipt_kind(file_bytes, content_type, filename)
    if not detected:
        raise ApiError(
            "invalid_file_type",
            "Faqat JPG, PNG, WEBP rasm yoki PDF chek yuborish mumkin.",
        )
    ext, is_photo = detected

    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    config: Config = request.app[APP_CONFIG]
    bot: Bot = request.app[APP_BOT]
    order_uid = str(order["order_uid"])

    digest = f"webapp_{hashlib.sha256(file_bytes).hexdigest()[:40]}"
    if await order_repo.receipt_exists(digest):
        raise ApiError(
            "duplicate_receipt",
            "Ushbu chek avval ishlatilgan! Yangi to‘lov chekini yuboring.",
            status=409,
        )

    user_mention = (
        f"${html.escape(auth_user.username)}"
        if auth_user.username
        else f"<code>{auth_user.user_id}</code>"
    )
    title_line = (
        f"{ce('bag')} Xizmat: <b>{html.escape(str(order['item_title']))}</b>\n"
        if order.get("item_title")
        else ""
    )
    caption = (
        f"{ce('memo')} <b>WebApp to‘lov cheki!</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('user')} Foydalanuvchi: {user_mention} (<code>{auth_user.user_id}</code>)\n"
        f"{ce('bag')} Turi: <b>{html.escape(str(order['order_type']))}</b>\n"
        f"{title_line}"
        f"{ce('target')} Manzil: <code>{html.escape(str(order['target']))}</code>\n"
        f"{ce('star')} Miqdor: <b>{order['quantity']}</b>\n"
        f"{ce('money')} Summa: <b>{int(order['amount_uzs']):,} so‘m</b>"
    )

    admins = await _admin_id_set(request.app)
    admin_messages: dict[str, int] = {}
    kb = moderation_keyboard(order_uid)
    tg_file_id: str | None = None
    tg_unique_id: str | None = None

    send_results = await asyncio.gather(
        *(
            _send_receipt_to_admin(
                bot,
                admin_id,
                is_photo=is_photo,
                file_bytes=file_bytes,
                filename=f"{order_uid}.{ext}",
                caption=caption,
                kb=kb,
            )
            for admin_id in admins
        )
    )
    for admin_id, sent in zip(admins, send_results):
        if sent is None:
            continue
        message_id, file_id, unique_id = sent
        admin_messages[str(admin_id)] = message_id
        if file_id:
            tg_file_id = file_id
        if unique_id:
            tg_unique_id = unique_id

    unique_token = tg_unique_id or digest
    file_ref = tg_file_id or digest
    if tg_unique_id and await order_repo.receipt_exists(tg_unique_id):
        raise ApiError(
            "duplicate_receipt",
            "Ushbu chek avval ishlatilgan! Yangi to‘lov chekini yuboring.",
            status=409,
        )

    saved = await order_repo.set_receipt(order_uid, file_ref, unique_token)
    if not saved:
        raise ApiError(
            "receipt_conflict",
            "Chek saqlanmadi (buyurtma holati o‘zgargan yoki chek takrorlangan).",
            status=409,
        )
    if admin_messages:
        await order_repo.set_admin_messages(order_uid, admin_messages)

    updated = await order_repo.get_by_uid(order_uid)
    return web.json_response(
        {
            "ok": True,
            "order": _serialize_order(updated or order, text_service),
            "message": "Chek qabul qilindi va moderatorlarga yuborildi!",
        }
    )


async def handle_cancel_order(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    order = await _load_user_order(request, auth_user)
    if order.get("receipt_file_id"):
        raise ApiError(
            "receipt_already_sent",
            "Chek yuborilgan buyurtmani bekor qilib bo‘lmaydi.",
        )
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    cancelled = await order_repo.cancel_pending_order(order["order_uid"], auth_user.user_id)
    if not cancelled:
        raise ApiError("invalid_state", "Buyurtmani bekor qilib bo‘lmaydi.")
    return web.json_response({"ok": True})


async def handle_leaderboard(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    user_repo: UserRepository = request.app[APP_USER_REPO]
    top = await user_repo.get_top_spenders(limit=10)
    items = []
    for idx, row in enumerate(top, start=1):
        uid = int(row["user_id"])
        items.append(
            {
                "rank": idx,
                "full_name": row.get("full_name") or f"User #{str(uid)[-4:]}",
                "total_spent": round(float(row.get("total_spent") or 0)),
                "is_me": uid == auth_user.user_id,
            }
        )
    return web.json_response({"ok": True, "items": items})


# ---------- Admin Panel API ----------


async def _require_admin(request: web.Request) -> TelegramAuthUser:
    auth_user = _authenticate(request)
    if auth_user.user_id not in await _admin_id_set(request.app):
        raise ApiError("forbidden", "Bu bo‘lim faqat administratorlar uchun.", status=403)
    return auth_user


def _serialize_admin_order(order: dict[str, Any]) -> dict[str, Any]:
    return {
        "order_uid": str(order["order_uid"]),
        "order_type": order["order_type"],
        "item_title": order.get("item_title") or order["order_type"],
        "user_id": int(order["user_id"]),
        "username": order.get("username"),
        "full_name": order.get("full_name"),
        "target": order["target"],
        "quantity": int(order["quantity"]),
        "amount_uzs": int(order["amount_uzs"]),
        "payment_method": order["payment_method"],
        "payment_tx": order.get("payment_tx"),
        "has_receipt": bool(order.get("receipt_file_id")),
        "status": order["status"],
        "status_label": ORDER_STATUS_LABELS.get(str(order["status"]), str(order["status"])),
        "processed_by": order.get("processed_by"),
        "created_at": order.get("created_at"),
    }


async def handle_admin_overview(request: web.Request) -> web.Response:
    await _require_admin(request)
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    user_repo: UserRepository = request.app[APP_USER_REPO]
    product_repo: ProductRepository = request.app[APP_PRODUCT_REPO]

    counts, stats, users_count, products = await asyncio.gather(
        order_repo.get_status_counts(),
        order_repo.get_stats(),
        user_repo.count_users(),
        product_repo.get_all(),
    )

    return web.json_response(
        {
            "ok": True,
            "overview": {
                "total_orders": stats["total_orders"],
                "total_revenue": stats["total_revenue"],
                "today_orders": stats["today_orders"],
                "today_revenue": stats["today_revenue"],
                "users_count": users_count,
                "products_total": len(products),
                "products_active": sum(1 for p in products if p["is_active"]),
                "status_counts": counts,
            },
        }
    )


async def handle_admin_orders(request: web.Request) -> web.Response:
    await _require_admin(request)
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]

    status = (request.query.get("status") or "").strip()
    if status and status not in ORDER_STATUS_LABELS:
        status = ""
    try:
        limit = min(100, max(1, int(request.query.get("limit", "50"))))
    except ValueError:
        limit = 50

    orders = await order_repo.get_admin_orders(status or None, limit=limit)
    return web.json_response(
        {
            "ok": True,
            "orders": [_serialize_admin_order(o) for o in orders],
        }
    )


async def handle_admin_order_action(request: web.Request) -> web.Response:
    admin_user = await _require_admin(request)
    admin_id = admin_user.user_id
    order_uid = request.match_info["order_uid"]
    action = request.match_info["action"]
    if action not in {"approve", "reject", "complete"}:
        raise ApiError("invalid_action", "Noto‘g‘ri amal.", status=404)

    app = request.app
    bot: Bot = app[APP_BOT]
    config: Config = app[APP_CONFIG]
    order_repo: OrderRepository = app[APP_ORDER_REPO]
    user_repo: UserRepository = app[APP_USER_REPO]
    audit_repo: AuditRepository = app[APP_AUDIT_REPO]
    order_service: OrderService = app[APP_ORDER_SERVICE]
    referral_service: ReferralService = app[APP_REFERRAL_SERVICE]
    text_service: TextService = app[APP_TEXT_SERVICE]

    order = await order_repo.get_by_uid(order_uid)
    if not order:
        raise ApiError("order_not_found", "Buyurtma topilmadi.", status=404)

    if action == "approve":
        async with order_service.moderation_lock:
            claimed = await order_repo.claim_pending_order(order_uid, admin_id)
            if not claimed:
                raise ApiError(
                    "already_processed",
                    "Buyurtma allaqachon ko‘rib chiqilgan.",
                    status=409,
                )
            order = await order_repo.get_by_uid(order_uid) or order
        await audit_repo.log(admin_id, "webapp_approve_order", order_uid)

        order_type = str(order["order_type"])
        user_id = int(order["user_id"])
        amount_uzs = int(order["amount_uzs"])

        payer = await user_repo.get_by_id(user_id)
        await log_order_paid(
            bot,
            config,
            order,
            str(order.get("payment_method") or "karta"),
            payer,
            text_service,
        )

        if order_type == "topup":
            await user_repo.credit_balance(user_id, float(amount_uzs))
            await order_repo.update_status(order_uid, "completed", processed_by=admin_id)
            await referral_service.award_bonus_for_order(bot, user_id, amount_uzs)
            try:
                await safe_send_message(
                    bot,
                    user_id,
                    f"{ce('check')} <b>Hisobingiz to‘ldirildi!</b>\n\n"
                    f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                    f"{ce('money')} Qo‘shilgan summa: <b>{amount_uzs:,} so‘m</b>",
                    message_effect_id=EFFECT_CELEBRATION,
                )
            except Exception:
                pass
        elif order_type == "post_stars":
            await user_repo.add_total_spent(user_id, float(amount_uzs))
            try:
                await safe_send_message(
                    bot,
                    user_id,
                    f"{ce('check')} <b>To‘lov tasdiqlandi!</b>\n\n"
                    f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                    f"{ce('hourglass')} Postga stars yuborish boshlandi...",
                )
            except Exception:
                pass
            await order_service.execute_post_stars_order(bot, order)
        elif order_type in APILARIM_ORDER_TYPES:
            await user_repo.add_total_spent(user_id, float(amount_uzs))
            try:
                await safe_send_message(
                    bot,
                    user_id,
                    f"{ce('check')} <b>To‘lov tasdiqlandi!</b>\n\n"
                    f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                    f"{ce('hourglass')} NFT buyurtmasi bajarilmoqda...",
                )
            except Exception:
                pass
            await order_service.execute_apilarim_order(bot, order)
        else:
            await user_repo.add_total_spent(user_id, float(amount_uzs))
            await order_repo.update_status(
                order_uid, "processing", processed_by=admin_id
            )
            try:
                await safe_send_message(
                    bot,
                    user_id,
                    f"{ce('check')} <b>To‘lov tasdiqlandi!</b>\n\n"
                    f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                    f"{ce('hourglass')} Adminlar buyurtmangizni bajarishga kirishdi.",
                )
            except Exception:
                pass
            fulfillment_text = (
                f"{ce('target')} <b>Qo‘lda bajarish uchun buyurtma (WebApp)</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{ce('bag')} Turi: <b>{html.escape(str(order_type))}</b>\n"
                f"{ce('user')} Qabul qiluvchi: <code>{html.escape(str(order['target']))}</code>\n"
                f"{ce('star')} Miqdor: <b>{order['quantity']}</b>\n"
                f"{ce('money')} Summa: <b>{amount_uzs:,} so‘m</b>"
            )
            kb = manual_fulfillment_keyboard(order_uid)
            for aid in await _admin_id_set(request.app):
                try:
                    await safe_send_message(bot, aid, fulfillment_text, reply_markup=kb)
                except Exception:
                    pass
    elif action == "reject":
        async with order_service.moderation_lock:
            claimed = await order_repo.claim_pending_order(order_uid, admin_id)
            if not claimed:
                raise ApiError(
                    "already_processed",
                    "Buyurtma allaqachon ko‘rib chiqilgan.",
                    status=409,
                )
            await order_repo.update_status(
                order_uid, "rejected", processed_by=admin_id
            )
            order = await order_repo.get_by_uid(order_uid) or order
        await audit_repo.log(admin_id, "webapp_reject_order", order_uid)
        try:
            await safe_send_message(
                bot,
                int(order["user_id"]),
                f"{ce('cross')} <b>To‘lov rad etildi</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                "Agar xatolik bo‘lsa, qo‘llab-quvvatlash xizmatiga murojaat qiling.",
            )
        except Exception:
            pass
    else:  # complete
        if not await order_repo.complete_processing_order(order_uid, admin_id):
            raise ApiError(
                "invalid_state",
                "Buyurtma ‘processing’ holatida emas yoki allaqachon yakunlangan.",
                status=409,
            )
        await audit_repo.log(admin_id, "webapp_complete_order", order_uid)
        await referral_service.award_bonus_for_order(
            bot, int(order["user_id"]), int(order["amount_uzs"])
        )
        try:
            await safe_send_message(
                bot,
                int(order["user_id"]),
                f"{ce('party')} <b>Buyurtmangiz bajarildi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
                f"{ce('target')} Manzil: <code>{html.escape(str(order['target']))}</code>\n"
                "Xaridingiz uchun rahmat!",
                message_effect_id=EFFECT_CELEBRATION,
            )
        except Exception:
            pass

    updated = await order_repo.get_by_uid(order_uid)
    return web.json_response(
        {"ok": True, "order": _serialize_admin_order(updated or order)}
    )


async def handle_admin_users(request: web.Request) -> web.Response:
    await _require_admin(request)
    user_repo: UserRepository = request.app[APP_USER_REPO]
    query = (request.query.get("q") or "").strip()[:64]
    users = await user_repo.search(query, limit=50)
    return web.json_response(
        {
            "ok": True,
            "users": [
                {
                    "user_id": int(u["user_id"]),
                    "username": u.get("username"),
                    "full_name": u.get("full_name"),
                    "balance": round(float(u.get("balance") or 0)),
                    "total_spent": round(float(u.get("total_spent") or 0)),
                    "referrals_count": int(u.get("referrals_count") or 0),
                    "created_at": u.get("created_at"),
                }
                for u in users
            ],
        }
    )


async def handle_admin_products(request: web.Request) -> web.Response:
    await _require_admin(request)
    product_repo: ProductRepository = request.app[APP_PRODUCT_REPO]
    products = await product_repo.get_all()
    return web.json_response(
        {
            "ok": True,
            "products": [
                {
                    "id": int(p["id"]),
                    "category": p["category"],
                    "api_code": p.get("api_code"),
                    "title": p["title"],
                    "price_uzs": int(p["price_uzs"]),
                    "is_active": bool(p["is_active"]),
                }
                for p in products
            ],
        }
    )


async def handle_admin_product_create(request: web.Request) -> web.Response:
    admin_user = await _require_admin(request)
    body = await _read_json_body(request)
    category = str(body.get("category") or "").strip()
    if category not in CATALOG_CATEGORIES:
        raise ApiError("invalid_category", "Noto‘g‘ri kategoriya.")
    title = str(body.get("title") or "").strip()
    if not (3 <= len(title) <= 80):
        raise ApiError("invalid_title", "Nomi 3–80 belgi bo‘lishi kerak.")
    api_code = str(body.get("api_code") or "").strip()[:64] or None
    if category in {"stars", "gift"}:
        count = await _product_stars(request, {"title": title, "api_code": api_code, "category": category})
        if not count:
            raise ApiError("PRICE_UNAVAILABLE", "Stars miqdori tasdiqlanmadi.")
        price_uzs = count * getStarsPrice(request.app[APP_TEXT_SERVICE])
    else:
        price_uzs = parse_positive_int(
            body.get("price_uzs"), "Narx", minimum=100, maximum=MAX_ORDER_UZS
        )

    product_repo: ProductRepository = request.app[APP_PRODUCT_REPO]
    audit_repo: AuditRepository = request.app[APP_AUDIT_REPO]
    product_id = await product_repo.create_product(
        category=category, title=title, price_uzs=price_uzs, api_code=api_code
    )
    await audit_repo.log(
        admin_user.user_id, "webapp_create_product", f"{product_id}:{title}"
    )
    product = await product_repo.get_by_id(product_id)
    return web.json_response({"ok": True, "product": product and {
        "id": int(product["id"]),
        "category": product["category"],
        "api_code": product.get("api_code"),
        "title": product["title"],
        "price_uzs": int(product["price_uzs"]),
        "is_active": bool(product["is_active"]),
    }})


async def handle_admin_product_toggle(request: web.Request) -> web.Response:
    admin_user = await _require_admin(request)
    product_id = parse_positive_int(request.match_info["product_id"], "Mahsulot ID")
    product_repo: ProductRepository = request.app[APP_PRODUCT_REPO]
    audit_repo: AuditRepository = request.app[APP_AUDIT_REPO]
    is_active = await product_repo.toggle_active(product_id)
    product = await product_repo.get_by_id(product_id)
    if product is None:
        raise ApiError("product_not_found", "Mahsulot topilmadi.", status=404)
    await audit_repo.log(
        admin_user.user_id,
        "webapp_toggle_product",
        f"{product_id}:{'on' if is_active else 'off'}",
    )
    return web.json_response(
        {
            "ok": True,
            "product": {
                "id": int(product["id"]),
                "category": product["category"],
                "api_code": product.get("api_code"),
                "title": product["title"],
                "price_uzs": int(product["price_uzs"]),
                "is_active": bool(product["is_active"]),
            },
        }
    )


async def handle_admin_product_price(request: web.Request) -> web.Response:
    admin_user = await _require_admin(request)
    product_id = parse_positive_int(request.match_info["product_id"], "Mahsulot ID")
    body = await _read_json_body(request)
    price_uzs = parse_positive_int(
        body.get("price_uzs"), "Narx", minimum=100, maximum=MAX_ORDER_UZS
    )
    product_repo: ProductRepository = request.app[APP_PRODUCT_REPO]
    audit_repo: AuditRepository = request.app[APP_AUDIT_REPO]
    product = await product_repo.get_by_id(product_id)
    if product is None:
        raise ApiError("product_not_found", "Mahsulot topilmadi.", status=404)
    if product["category"] in {"stars", "gift"}:
        raise ApiError(
            "derived_price",
            "Stars va Gift narxlari yagona Stars narxidan hisoblanadi.",
            status=400,
        )
    await product_repo.update_price(product_id, price_uzs)
    await audit_repo.log(
        admin_user.user_id, "webapp_update_price", f"{product_id}:{price_uzs}"
    )
    return web.json_response({"ok": True, "price_uzs": price_uzs})


ADMIN_SETTING_INT_RANGES: dict[str, tuple[int, int]] = {
    "stars_price": (1, 1_000_000),
    "min_post_stars": (1, 10_000),
    "ton_uzs_rate": (1, 10_000_000),
    "price_markup_percent": (0, 1_000),
    "nft_markup_percent": (0, 500),
    "ref_bonus_amount": (0, 1_000_000),
}

ADMIN_SETTING_BOOL_KEYS = frozenset(
    {
        "ref_enabled",
        "auto_price_enabled",
        "ton_auto_verify",
        "apilarim_stars_enabled",
        "apilarim_premium_enabled",
        "apilarim_gifts_enabled",
        "apilarim_rent_enabled",
        "apilarim_nft_enabled",
    }
)

ADMIN_SETTING_TEXT_KEYS = frozenset(
    {
        "card_holder",
        "support_username",
        "ton_wallet",
        "rent_ton_wallet",
        "required_channel",
        "required_channel_link",
        "required_channel_title",
        "logs_channel",
        "logs_channel_link",
        "logs_channel_title",
    }
)


def _validate_admin_setting(key: str, raw_value: Any) -> str:
    value = str(raw_value or "").strip()
    if key in ADMIN_SETTING_INT_RANGES:
        lo, hi = ADMIN_SETTING_INT_RANGES[key]
        num = parse_positive_int(value, key, minimum=lo, maximum=hi)
        return str(num)
    if key in ADMIN_SETTING_BOOL_KEYS:
        if value not in {"0", "1"}:
            raise ApiError("invalid_value", f"{key} faqat 0 yoki 1 bo‘lishi kerak.")
        return value
    if key == "ref_bonus_type":
        if value not in {"purchase", "register"}:
            raise ApiError("invalid_value", "ref_bonus_type: purchase yoki register.")
        return value
    if key == "card_number":
        digits = re.sub(r"\D", "", value)
        if not (12 <= len(digits) <= 19):
            raise ApiError("invalid_value", "Karta raqami 12–19 raqamdan iborat bo‘lsin.")
        return value[:32]
    if key in {"ton_wallet", "rent_ton_wallet"}:
        if value and not is_valid_ton_address(value):
            raise ApiError("invalid_value", f"{key}: TON manzili noto‘g‘ri.")
        return value[:128]
    if key in ADMIN_SETTING_TEXT_KEYS:
        if len(value) > 80:
            raise ApiError("invalid_value", f"{key} 80 belgidan oshmasin.")
        return value
    raise ApiError("unknown_setting", "Noma‘lum sozlama kaliti.", status=404)


async def handle_admin_settings_get(request: web.Request) -> web.Response:
    await _require_admin(request)
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    allowed = (
        set(ADMIN_SETTING_INT_RANGES)
        | ADMIN_SETTING_BOOL_KEYS
        | ADMIN_SETTING_TEXT_KEYS
        | {"ref_bonus_type", "card_number"}
    )
    return web.json_response(
        {
            "ok": True,
            "settings": {
                key: text_service.get_setting(key, "")
                for key in sorted(allowed)
            },
        }
    )


async def handle_admin_settings_set(request: web.Request) -> web.Response:
    admin_user = await _require_admin(request)
    body = await _read_json_body(request)
    values = body.get("values")
    if not isinstance(values, dict) or not values:
        raise ApiError("invalid_payload", "values ob’ekti bo‘lishi kerak.")
    if len(values) > 30:
        raise ApiError("invalid_payload", "Juda ko‘p sozlama yuborildi.")

    text_service: TextService = request.app[APP_TEXT_SERVICE]
    audit_repo: AuditRepository = request.app[APP_AUDIT_REPO]
    product_repo: ProductRepository = request.app[APP_PRODUCT_REPO]
    updated: dict[str, str] = {}
    try:
        for key, raw in values.items():
            clean = _validate_admin_setting(str(key), raw)
            await text_service.settings_repo.set_value(str(key), clean)
            updated[str(key)] = clean
    finally:
        await text_service.refresh()
    if "stars_price" in updated:
        if "auto_price_enabled" not in updated:
            await text_service.set_setting("auto_price_enabled", "0")
        await sync_star_prices(text_service, product_repo, _apilarim(request))
    await audit_repo.log(
        admin_user.user_id,
        "webapp_update_settings",
        ",".join(sorted(updated.keys())),
    )
    return web.json_response({"ok": True, "updated": updated})


# ---------- ApilarimBot API v2 (/api/v2/*) ----------


def _apilarim(request: web.Request) -> ApilarimService:
    return request.app[APP_APILARIM_SERVICE]


APILARIM_SERVICE_TOGGLES = {
    "stars": "apilarim_stars_enabled",
    "premium": "apilarim_premium_enabled",
    "gifts": "apilarim_gifts_enabled",
    "rent": "apilarim_rent_enabled",
    "nft": "apilarim_nft_enabled",
}


def _require_apilarim_service(request: web.Request, service: str) -> None:
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    key = APILARIM_SERVICE_TOGGLES[service]
    if text_service.get_setting(key, "1") != "1":
        raise ApiError(
            "SERVICE_DISABLED",
            "Bu xizmat admin tomonidan vaqtincha o‘chirilgan.",
            status=403,
        )


def _send_upstream_result(data: dict[str, Any]) -> web.Response:
    if data and data.get("ok"):
        return web.json_response(data)
    status = int(data.get("httpStatus") or 400)
    if not (400 <= status < 600):
        status = 400
    code = data.get("code") or "API_ERROR"
    message = data.get("message") or "API so‘rovida xatolik yuz berdi."
    payload: dict[str, Any] = {
        "ok": False,
        "code": code,
        "message": message,
        "error": {"code": code, "message": message},
    }
    if data.get("result") is not None:
        payload["result"] = data["result"]
    return web.json_response(payload, status=status)


def _clean_telegram_username(raw: Any) -> str:
    cleaned = str(raw or "").strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{4,32}", cleaned):
        raise ApiError(
            "INVALID_USERNAME",
            "Telegram @username 4–32 belgidan (lotin harf, raqam va _) iborat bo‘lishi kerak.",
        )
    return cleaned


def _pricing_payload(resp: dict[str, Any]) -> dict[str, Any] | None:
    if not resp.get("ok"):
        return None
    result = resp.get("result")
    if isinstance(result, dict) and (result.get("stars") or result.get("premium")):
        return result
    return resp


# ----- Bot settings-driven pricing (webapp <-> bot consistency) -----

PRICE_UZS_KEYS = frozenset(
    {
        "price_uzs",
        "price_per_day_uzs",
        "rent_floor_uzs",
        "min_rent_uzs",
        "gas_uzs",
        "extend_daily_uzs",
        "extend_gas_uzs",
        "extend_one_day_uzs",
        "unit_uzs",
        "daily_uzs",
        "rent_uzs",
        "cost_uzs",
        "floor_uzs",
        "min_price_uzs",
        "total_uzs",
        "sale_price_uzs",
    }
)


def _price_markup_factor(text_service: TextService) -> Decimal:
    markup = text_service.get_int_setting("price_markup_percent", 20)
    markup = max(0, min(500, markup))
    return (Decimal("100") + markup) / Decimal("100")


def _marked_price(value: Any, factor: Decimal | float) -> Any:
    if isinstance(value, str) and value.replace(",", "").replace(" ", "").isdecimal():
        value = int(value.replace(",", "").replace(" ", ""))
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return value
    amount = Decimal(str(value)) * Decimal(str(factor))
    return int(amount.to_integral_value(rounding=ROUND_CEILING))


def _scale_price_fields(node: Any, factor: Decimal | float) -> Any:
    if isinstance(node, dict):
        return {
            key: (
                _marked_price(val, factor)
                if key in PRICE_UZS_KEYS
                else _scale_price_fields(val, factor)
            )
            for key, val in node.items()
        }
    if isinstance(node, list):
        return [_scale_price_fields(item, factor) for item in node]
    return node


def _apply_bot_pricing(
    pricing_data: dict[str, Any] | None, text_service: TextService
) -> dict[str, Any]:
    """Merge bot admin price settings into the upstream pricing payload (with local fallback)."""
    factor = _price_markup_factor(text_service)
    star_price = getStarsPrice(text_service)
    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    markup_percent = text_service.get_int_setting("price_markup_percent", 20)
    nft_factor = nft_price_markup_factor(text_service)
    nft_markup_percent = float((nft_factor - Decimal("1")) * Decimal("100"))

    if not isinstance(pricing_data, dict):
        return {
            "stars": {
                "unit_uzs": star_price,
                "min_amount": 50,
                "max_amount": 1_000_000,
            },
            "premium": [
                {"months": 3, "price_uzs": _marked_price(125_000, factor)},
                {"months": 6, "price_uzs": _marked_price(200_000, factor)},
                {"months": 12, "price_uzs": _marked_price(350_000, factor)},
            ],
            "nft_rent": {
                "ton_rate_uzs": ton_rate if ton_rate > 0 else 35000,
                "markup_percent": nft_markup_percent,
            },
            "nft_buy": {
                "ton_rate_uzs": ton_rate if ton_rate > 0 else 35000,
                "markup_percent": nft_markup_percent,
            },
        }

    data = dict(pricing_data)
    stars = data.get("stars")
    if isinstance(stars, dict):
        stars = dict(stars)
        if star_price > 0:
            stars["unit_uzs"] = star_price
        data["stars"] = stars

    premium = data.get("premium")
    if isinstance(premium, list):
        data["premium"] = [_scale_price_fields(t, factor) for t in premium]

    for key in ("nft_rent", "nft_buy"):
        section = data.get(key)
        if isinstance(section, dict):
            section = dict(section)
            if ton_rate > 0:
                section["ton_rate_uzs"] = ton_rate
            section["markup_percent"] = nft_markup_percent
            data[key] = section
    return data


def _marked_upstream(
    resp: dict[str, Any],
    text_service: TextService,
    factor: float | None = None,
) -> dict[str, Any]:
    """Apply the bot markup to customer-facing UZS prices in an upstream payload."""
    if factor is None:
        factor = _price_markup_factor(text_service)
    if factor == 1.0 or not isinstance(resp, dict):
        return resp
    return _scale_price_fields(resp, factor)


def _marked_nft_upstream(
    resp: dict[str, Any], text_service: TextService
) -> dict[str, Any]:
    factor = nft_price_markup_factor(text_service)
    if not isinstance(resp, dict):
        return resp
    return _scale_price_fields(resp, factor)


def _without_ton_gas_fields(node: Any) -> Any:
    if isinstance(node, dict):
        return {
            key: _without_ton_gas_fields(value)
            for key, value in node.items()
            if "gas" not in str(key).casefold()
        }
    if isinstance(node, list):
        return [_without_ton_gas_fields(item) for item in node]
    return node


def _extract_rent_quote_cost(resp: dict[str, Any]) -> int | None:
    """Extract the rental amount without any TON network gas charges."""
    if not isinstance(resp, dict) or not resp.get("ok"):
        return None
    result = resp.get("result")
    if not isinstance(result, dict):
        return None
    quote = result.get("quote")
    if not isinstance(quote, dict):
        return None
    candidates = [quote.get("rent_uzs")]
    for value in candidates:
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and 0 < value < float("inf"):
            return value
        if isinstance(value, str) and value.replace(",", "").replace(" ", "").isdigit():
            return int(value.replace(",", "").replace(" ", ""))
    return None


def _priced_gift_catalog(
    response: dict[str, Any], text_service: TextService
) -> dict[str, Any]:
    if not response.get("ok"):
        return response
    result = response.get("result")
    if isinstance(result, list):
        source = result
        key = None
    elif isinstance(result, dict):
        key = next(
            (
                name
                for name in ("gifts", "items", "list")
                if isinstance(result.get(name), list)
            ),
            None,
        )
        if key is None:
            return response
        source = result[key]
    else:
        return response

    unit_price = getStarsPrice(text_service)
    gifts: list[dict[str, Any]] = []
    for gift in source:
        if not isinstance(gift, dict):
            continue
        stars = gift_units(gift)
        if not stars:
            continue
        priced_gift = dict(gift)
        priced_gift["stars"] = stars
        priced_gift["price_uzs"] = int(stars) * unit_price
        gifts.append(priced_gift)

    if key is None:
        return {**response, "result": gifts}
    return {**response, "result": {**result, key: gifts}}


def _purchase_confirmed(data: dict[str, Any]) -> bool:
    """An accepted request or payment does not itself prove fulfilment."""
    if not data.get("ok"):
        return False
    result = data.get("result")
    if not isinstance(result, dict):
        return False
    order = result.get("order")
    nested = order.get("status") if isinstance(order, dict) else None
    statuses = [str(s).strip().lower() for s in (result.get("status"), nested) if s]
    return bool(statuses) and all(
        s in {"active", "success", "completed", "done", "delivered", "rented", "extended"}
        for s in statuses
    )


async def _notify_v2_user(
    app: web.Application, user_id: int, title: str, summary: str
) -> None:
    bot: Bot = app[APP_BOT]
    config: Config = app[APP_CONFIG]
    if not config.bot_token or user_id <= 0:
        return
    text = f"✅ <b>{html.escape(title)}</b>\n{html.escape(summary)}"
    markup = None
    webapp_url = (config.webapp_url or "").strip()
    if webapp_url.startswith("https://"):
        app_url = (
            webapp_url if webapp_url.endswith("/app") else f"{webapp_url.rstrip('/')}/app"
        )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="👤 Kabinetda ko‘rish", web_app=WebAppInfo(url=app_url))]
            ]
        )
    try:
        await safe_send_message(bot, user_id, text, reply_markup=markup)
    except Exception:
        pass


async def _v2_bot_status(app: web.Application) -> dict[str, Any]:
    config: Config = app[APP_CONFIG]
    username = await _get_bot_username(app)
    webapp_url = (config.webapp_url or "").strip()
    return {
        "configured": bool(config.bot_token),
        "connected": bool(config.bot_token and username),
        "bot_username": username or None,
        "bot_name": None,
        "deep_link": f"https://t.me/{username}" if username else None,
        "webapp_deep_link": f"https://t.me/{username}?startapp=stars" if username else None,
        "webapp_url": webapp_url or None,
        "menu_synced": bool(webapp_url),
        "mode": "polling",
    }


_BOT_SERVICE_TOGGLE_MAP: dict[str, str] = {
    "stars": "apilarim_stars_enabled",
    "premium": "apilarim_premium_enabled",
    "gift": "apilarim_gifts_enabled",
    "nft_rent": "apilarim_rent_enabled",
    "nft_buy": "apilarim_nft_enabled",
}


def _merge_bot_service_toggles(
    services: dict[str, Any], text_service: TextService
) -> dict[str, Any]:
    merged = {k: (dict(v) if isinstance(v, dict) else v) for k, v in services.items()}
    for svc_key, setting_key in _BOT_SERVICE_TOGGLE_MAP.items():
        bot_enabled = text_service.get_setting(setting_key, "1") == "1"
        entry = merged.get(svc_key)
        if isinstance(entry, dict):
            if not bot_enabled:
                entry["enabled"] = False
                entry["available"] = False
                entry["reason"] = entry.get("reason") or "BOT_DISABLED"
            entry["bot_enabled"] = bot_enabled
        else:
            merged[svc_key] = {
                "enabled": bot_enabled,
                "available": bot_enabled,
                "bot_enabled": bot_enabled,
                "reason": None if bot_enabled else "BOT_DISABLED",
            }
    return merged


async def _resolve_v2_customer_id(request, auth_user, raw_customer_id=None):
    # A Telegram connection is always personal, including for administrators.
    return f"tg_{auth_user.user_id}"


def _wallet(user, text_service):
    balance = int(user["balance"])
    return {"balance_uzs": balance, "stars_afforded": balance // getStarsPrice(text_service)}


async def _product_stars(request, product, catalog=None):
    if product["category"] == "stars":
        return stars_product_count(product)
    return await catalog_gift_stars(_apilarim(request), product, catalog)


async def handle_v2_bootstrap(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    apilarim = _apilarim(request)
    user_repo: UserRepository = request.app[APP_USER_REPO]
    text_service: TextService = request.app[APP_TEXT_SERVICE]

    (user, _), pricing_resp, status_resp, bot_status = (
        await asyncio.gather(
            user_repo.get_or_create(
                user_id=auth_user.user_id,
                username=auth_user.username,
                full_name=auth_user.full_name,
            ),
            apilarim.get_pricing(),
            apilarim.get_services_status(),
            _v2_bot_status(request.app),
        )
    )
    pricing_data = _apply_bot_pricing(_pricing_payload(pricing_resp), text_service)

    services: dict[str, Any] = {}
    if status_resp.get("ok"):
        result = status_resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("services"), dict):
            services = result["services"]
    if not services and isinstance(pricing_data, dict):
        svc = pricing_data.get("services")
        services = svc if isinstance(svc, dict) else {}
    services = _merge_bot_service_toggles(services, text_service)

    theme = resolve_timezone_theme(request.query.get("tz"))
    config: Config = request.app[APP_CONFIG]
    return web.json_response(
        {
            "ok": True,
            "user": {
                "user_id": int(user["user_id"]),
                "username": user.get("username"),
                "full_name": user.get("full_name") or auth_user.full_name,
                "photo_url": auth_user.photo_url,
                "is_premium": bool(auth_user.is_premium),
                "is_admin": auth_user.user_id in await _admin_id_set(request.app),
                "customer_id": f"tg_{auth_user.user_id}",
                "local_balance": round(float(user.get("balance") or 0)),
            },
            "api_balance": _wallet(user, text_service),
            "pricing": pricing_data,
            "premium_price_verified": bool(pricing_resp.get("ok")),
            "services": services,
            "theme": theme,
            "bot": bot_status,
        }
    )


async def handle_v2_bot_status(request: web.Request) -> web.Response:
    _authenticate(request)
    return web.json_response({"ok": True, "bot": await _v2_bot_status(request.app)})


async def handle_v2_bot_sync(request: web.Request) -> web.Response:
    await _require_admin(request)
    config: Config = request.app[APP_CONFIG]
    bot: Bot = request.app[APP_BOT]
    app_url = ""
    webapp_url = (config.webapp_url or "").strip()
    if webapp_url.startswith("https://"):
        app_url = (
            webapp_url if webapp_url.endswith("/app") else f"{webapp_url.rstrip('/')}/app"
        )
    if app_url:
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Market", web_app=WebAppInfo(url=app_url)
                )
            )
        except Exception as exc:
            logger.warning("v2 bot sync menu button failed: %s", exc)
    return web.json_response({"ok": True, "bot": await _v2_bot_status(request.app)})


async def handle_v2_pricing(request: web.Request) -> web.Response:
    _authenticate(request)
    apilarim = _apilarim(request)
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    force = request.query.get("refresh") == "1"
    pricing_resp, status_resp = await asyncio.gather(
        apilarim.get_pricing(force), apilarim.get_services_status()
    )
    if not pricing_resp.get("ok"):
        return _send_upstream_result(pricing_resp)
    pricing_data = _apply_bot_pricing(_pricing_payload(pricing_resp), text_service)
    services: dict[str, Any] = {}
    if status_resp.get("ok"):
        result = status_resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("services"), dict):
            services = result["services"]
    if not services and isinstance(pricing_data, dict):
        svc = pricing_data.get("services")
        services = svc if isinstance(svc, dict) else {}
    services = _merge_bot_service_toggles(services, text_service)
    return web.json_response(
        {"ok": True, "pricing": pricing_data, "services": services}
    )


async def handle_v2_balance(request: web.Request) -> web.Response:
    user = _authenticate(request)
    account, _ = await request.app[APP_USER_REPO].get_or_create(
        user_id=user.user_id, username=user.username, full_name=user.full_name)
    return web.json_response({"ok": True, "result": _wallet(account, request.app[APP_TEXT_SERVICE])})


async def handle_v2_get_info(request: web.Request) -> web.Response:
    _authenticate(request)
    body = await _read_json_body(request)
    username = _clean_telegram_username(body.get("username"))
    return _send_upstream_result(await _apilarim(request).get_user_info(username))


def _idempotency_key(request: web.Request, body: dict[str, Any]) -> str | None:
    return (
        request.headers.get("X-Idempotency-Key")
        or str(body.get("idempotency_key") or "").strip()
        or None
    )


async def handle_v2_stars_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "stars")
    _enforce_rate_limit(request, auth_user.user_id, "v2_stars_buy")
    body = await _read_json_body(request)
    username = _clean_telegram_username(body.get("username"))
    amount = parse_positive_int(body.get("amount"), "Stars miqdori", 50, 1_000_000)
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    sale_price = amount * getStarsPrice(text_service)
    _check_expected_cost(body, sale_price)
    if auth_user.is_dev_fallback:
        raise ApiError("TELEGRAM_REQUIRED", "Telegram orqali kiring.", status=403)
    data = await checkout(
        request.app[APP_DB], auth_user.user_id, _idempotency_key(request, body),
        "stars", sale_price, _apilarim(request).buy_stars,
        username=username,
        amount=amount,
    )
    if not data.get("replayed") and _purchase_confirmed(data) and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "Stars yuborildi",
            f"${username} hisobiga {amount} ⭐ muvaffaqiyatli yuborildi.",
        )
    return _send_upstream_result(data)


async def handle_v2_premium_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "premium")
    _enforce_rate_limit(request, auth_user.user_id, "v2_premium_buy")
    body = await _read_json_body(request)
    username = _clean_telegram_username(body.get("username"))
    try:
        duration = int(body.get("duration"))
    except (TypeError, ValueError):
        duration = 0
    if duration not in {3, 6, 12}:
        raise ApiError(
            "INVALID_DURATION",
            "Premium muddati faqat 3, 6 yoki 12 oy bo‘lishi kerak.",
        )
    service = _apilarim(request)
    response = await service.get_pricing(force=True)
    payload = _pricing_payload(response)
    if payload is None:
        raise ApiError("PRICE_UNAVAILABLE", "Premium narxi tasdiqlanmadi.", status=503)
    pricing = _apply_bot_pricing(payload, request.app[APP_TEXT_SERVICE])
    tiers = pricing.get("premium")
    prices = [
        t.get("price_uzs") for t in (tiers if isinstance(tiers, list) else [])
        if isinstance(t, dict) and str(t.get("months")) == str(duration)
    ]
    if len(prices) != 1 or type(prices[0]) not in (int, float) or not 0 < prices[0] < float("inf") or int(prices[0]) != prices[0]:
        raise ApiError("PRICE_UNAVAILABLE", "Premium narxi tasdiqlanmadi.", status=503)
    sale_price = int(prices[0])
    _check_expected_cost(body, sale_price)
    if auth_user.is_dev_fallback:
        raise ApiError("TELEGRAM_REQUIRED", "Telegram orqali kiring.", status=403)
    data = await checkout(
        request.app[APP_DB], auth_user.user_id, _idempotency_key(request, body),
        "premium", sale_price, _apilarim(request).buy_premium,
        username=username,
        duration=duration,
    )
    if not data.get("replayed") and _purchase_confirmed(data) and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "Telegram Premium faollashtirildi",
            f"${username} uchun {duration} oylik Premium muvaffaqiyatli yuborildi.",
        )
    return _send_upstream_result(data)


async def handle_v2_gifts(request: web.Request) -> web.Response:
    _authenticate(request)
    _require_apilarim_service(request, "gifts")
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    data = await _apilarim(request).get_gifts(request.query.get("refresh") == "1")
    return _send_upstream_result(_priced_gift_catalog(data, text_service))


async def handle_v2_gift_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "gifts")
    _enforce_rate_limit(request, auth_user.user_id, "v2_gift_buy")
    body = await _read_json_body(request)
    username = _clean_telegram_username(body.get("username"))
    gift_id = str(body.get("gift_id") or "").strip()
    if not gift_id:
        raise ApiError("MISSING_GIFT_ID", "Gift ID tanlanmadi.")
    comment = str(body.get("comment") or "").strip()[:128]
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    catalog = await _apilarim(request).get_gifts(force=True)
    if not catalog.get("ok"):
        return _send_upstream_result(catalog)
    result = catalog.get("result") if isinstance(catalog, dict) else None
    items = (
        next(
            (
                result[key]
                for key in ("gifts", "items", "list")
                if isinstance(result.get(key), list)
            ),
            [],
        )
        if isinstance(result, dict)
        else result if isinstance(result, list) else []
    )
    selected_gift = next(
        (
            item
            for item in items
            if isinstance(item, dict)
            and str(item.get("id") or item.get("gift_id") or item.get("slug") or "").strip()
            == gift_id
            and item.get("purchasable") is not False
            and item.get("is_available") is not False
        ),
        None,
    )
    if selected_gift is None:
        raise ApiError("GIFT_NOT_FOUND", "Gift topilmadi.", status=404)
    gift_stars = gift_units(selected_gift)
    if not gift_stars:
        raise ApiError(
            "GIFT_PRICE_UNAVAILABLE",
            "Gift uchun Stars miqdori aniqlanmagan.",
            status=400,
        )
    sale_price = int(gift_stars) * getStarsPrice(text_service)
    _check_expected_cost(body, sale_price)
    if auth_user.is_dev_fallback:
        raise ApiError("TELEGRAM_REQUIRED", "Telegram orqali kiring.", status=403)
    data = await checkout(
        request.app[APP_DB], auth_user.user_id, _idempotency_key(request, body),
        "gift", sale_price, _apilarim(request).buy_gift,
        username=username,
        gift_id=gift_id,
        comment=comment,
        anonymous=bool(body.get("anonymous")),
        account="user",
    )
    if not data.get("replayed") and _purchase_confirmed(data) and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "Gift yuborildi",
            f"${username} ga sovg‘a muvaffaqiyatli yuborildi.",
        )
    return _send_upstream_result(data)


# NFT Gift Rental (/api/v2/rent/*)
async def handle_v2_rent_collections(request: web.Request) -> web.Response:
    _authenticate(request)
    _require_apilarim_service(request, "rent")
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    data = await _apilarim(request).get_rent_collections(
        request.query.get("refresh") == "1"
    )
    return _send_upstream_result(_marked_nft_upstream(data, text_service))


async def handle_v2_rent_attributes(request: web.Request) -> web.Response:
    _authenticate(request)
    _require_apilarim_service(request, "rent")
    collection_address = str(request.query.get("collection_address") or "").strip()
    if not collection_address:
        raise ApiError("VALIDATION_ERROR", "collection_address parametri kerak.")
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    data = await _apilarim(request).get_rent_attributes(collection_address)
    return _send_upstream_result(_marked_nft_upstream(data, text_service))


async def handle_v2_rent_gifts(request: web.Request) -> web.Response:
    _authenticate(request)
    _require_apilarim_service(request, "rent")
    q = request.query
    data = await _apilarim(request).get_rent_gifts(
        collection_address=str(q.get("collection_address") or "").strip(),
        model=str(q.get("model") or "").strip(),
        backdrop=str(q.get("backdrop") or "").strip(),
        symbol=str(q.get("symbol") or "").strip(),
        sort_by=str(q.get("sort_by") or "price_per_day").strip(),
        search=str(q.get("search") or "").strip()[:64],
        min_days=str(q.get("min_days") or "").strip(),
        max_days=str(q.get("max_days") or "").strip(),
        limit=int(q.get("limit") or 24) if str(q.get("limit") or "").isdigit() else 24,
        cursor=str(q.get("cursor") or "").strip(),
    )
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    return _send_upstream_result(
        _without_ton_gas_fields(_marked_nft_upstream(data, text_service))
    )


async def handle_v2_rent_quote(request: web.Request) -> web.Response:
    _authenticate(request)
    _require_apilarim_service(request, "rent")
    nft_address = str(request.query.get("nft_address") or "").strip()
    days = parse_positive_int(request.query.get("days"), "Ijara muddati", 1, 365)
    if not nft_address:
        raise ApiError("VALIDATION_ERROR", "nft_address parametri kerak.")
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    data = await _apilarim(request).get_rent_quote(nft_address=nft_address, days=days)
    marked_data = _marked_nft_upstream(data, text_service)
    if marked_data.get("ok"):
        result = marked_data.get("result")
        quote = result.get("quote") if isinstance(result, dict) else None
        if isinstance(quote, dict):
            rent_cost = _extract_rent_quote_cost(marked_data)
            if rent_cost is None:
                raise ApiError(
                    "PRICE_UNAVAILABLE",
                    "Ijara narxini tarmoq gazisiz aniqlab bo‘lmadi.",
                    status=502,
                )
            result = dict(result)
            quote = _without_ton_gas_fields(quote)
            quote["cost_uzs"] = rent_cost
            result["quote"] = quote
            marked_data = {**marked_data, "result": result}
    return _send_upstream_result(_without_ton_gas_fields(marked_data))


def _check_expected_cost(body: dict[str, Any], sale_price: int) -> None:
    """Keep previous clients compatible. Never use a client price for billing."""
    if "expected_cost_uzs" not in body:
        return
    expected = body["expected_cost_uzs"]
    if type(expected) is not int or expected != sale_price:
        raise ApiError(
            "PRICE_CHANGED",
            "Narx o‘zgardi. Yangi summani tekshirib, qayta tasdiqlang.",
            status=409,
        )


async def handle_v2_rent_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "rent")
    _enforce_rate_limit(request, auth_user.user_id, "v2_rent_buy")
    body = await _read_json_body(request)
    nft_address = str(body.get("nft_address") or "").strip()
    if not nft_address:
        raise ApiError("VALIDATION_ERROR", "nft_address kiritilmadi.")
    days = parse_positive_int(body.get("days"), "Ijara muddati", 1, 365)
    apilarim = _apilarim(request)
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    quote_resp = await apilarim.get_rent_quote(
        nft_address=nft_address, days=days
    )
    rent_cost = _extract_rent_quote_cost(quote_resp)
    if rent_cost is None:
        raise ApiError(
            "PRICE_UNAVAILABLE",
            "Ijara narxini tarmoq gazisiz aniqlab bo‘lmadi.",
            status=502,
        )
    sale_price = _marked_price(rent_cost, nft_price_markup_factor(text_service))
    _check_expected_cost(body, sale_price)
    if not await rental_display.linked(apilarim, auth_user.user_id):
        raise ApiError("TG_CONNECT_REQUIRED", "Avval Telegram hisobingizni tasdiqlang.", status=409)
    if auth_user.is_dev_fallback:
        raise ApiError("TELEGRAM_REQUIRED", "Telegram orqali kiring.", status=403)
    data = await checkout(
        request.app[APP_DB], auth_user.user_id, _idempotency_key(request, body),
        "nft_rent", sale_price, _apilarim(request).buy_rent,
        nft_address=nft_address,
        days=days,
        customer_id=f"tg_{auth_user.user_id}",
    )
    if not data.get("replayed") and _purchase_confirmed(data) and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "NFT Gift ijaraga olindi",
            f"{days} kunlik NFT ijara muvaffaqiyatli rasmiylashtirildi.",
        )
    return _send_upstream_result(_without_ton_gas_fields(data))


async def handle_v2_rent_extend(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "rent")
    _enforce_rate_limit(request, auth_user.user_id, "v2_rent_extend")
    body = await _read_json_body(request)
    nft_address = str(body.get("nft_address") or "").strip()
    order_id = str(body.get("order_id") or "").strip()
    if not nft_address and not order_id:
        raise ApiError("VALIDATION_ERROR", "nft_address yoki order_id kerak.")
    days = parse_positive_int(body.get("days"), "Uzaytirish kunlari", 1, 365)
    apilarim = _apilarim(request)
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    sale_price = None
    if nft_address:
        quote_resp = await apilarim.get_rent_quote(nft_address=nft_address, days=days)
        rent_cost = _extract_rent_quote_cost(quote_resp)
        if rent_cost is not None:
            sale_price = _marked_price(
                rent_cost, nft_price_markup_factor(text_service)
            )
    if sale_price is None:
        raise ApiError(
            "PRICE_UNAVAILABLE",
            "Ijara narxini tarmoq gazisiz aniqlash uchun NFT manzili kerak.",
            status=502,
        )
    _check_expected_cost(body, sale_price)
    rental = await rental_display.owned(apilarim, auth_user.user_id, nft_address, order_id)
    if not rental:
        raise ApiError("NOT_ACTIVE", "Sizga tegishli faol ijara topilmadi.", status=403)
    order_id = str(rental["order_id"])
    if auth_user.is_dev_fallback:
        raise ApiError("TELEGRAM_REQUIRED", "Telegram orqali kiring.", status=403)
    data = await checkout(
        request.app[APP_DB], auth_user.user_id, _idempotency_key(request, body),
        "rent_extend", sale_price, _apilarim(request).extend_rent,
        nft_address=nft_address,
        order_id=order_id,
        days=days,
    )
    if not data.get("replayed") and _purchase_confirmed(data) and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "NFT ijara uzaytirildi",
            f"Ijara muddati yana {days} kunga uzaytirildi.",
        )
    return _send_upstream_result(_without_ton_gas_fields(data))


async def _fetch_user_rentals(
    apilarim: ApilarimService,
    auth_user: TelegramAuthUser,
    is_admin: bool,
    customer_id: str,
) -> dict[str, Any]:
    is_admin = is_admin or auth_user.is_dev_fallback
    if not is_admin:
        return await apilarim.get_my_rentals(customer_id)

    cust_resp, all_resp = await asyncio.gather(
        apilarim.get_my_rentals(customer_id),
        apilarim.get_my_rentals(""),
    )
    if not cust_resp.get("ok"):
        return all_resp if all_resp.get("ok") else cust_resp

    cust_items = list((cust_resp.get("result") or {}).get("items") or [])
    if not all_resp.get("ok"):
        return cust_resp

    seen = {
        str(it.get("order_id") or it.get("nft_address") or "")
        for it in cust_items
        if isinstance(it, dict)
    }
    for item in (all_resp.get("result") or {}).get("items") or []:
        if not isinstance(item, dict):
            continue
        if item.get("customer_id"):
            continue
        key = str(item.get("order_id") or item.get("nft_address") or "")
        if key and key not in seen:
            seen.add(key)
            cust_items.append(item)
    merged_result = dict(cust_resp.get("result") or {})
    merged_result["items"] = cust_items
    return {**cust_resp, "result": merged_result}


async def handle_v2_rent_my(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "rent")
    customer_id = await _resolve_v2_customer_id(
        request, auth_user, request.query.get("customer_id")
    )
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    config: Config = request.app[APP_CONFIG]
    data = await _fetch_user_rentals(
        _apilarim(request),
        auth_user,
        auth_user.user_id in await _admin_id_set(request.app),
        customer_id,
    )
    data = _without_ton_gas_fields(_marked_nft_upstream(data, text_service))
    if data.get("ok"):
        data = await _retail_assets(request, auth_user.user_id, data)
    return _send_upstream_result(data)


async def _retail_assets(request, uid, data):
    result = data.get("result") or {}
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list):
        return data
    db = request.app[APP_DB].get_connection()
    rows = await (await db.execute(
        "SELECT external_order_id, amount_uzs FROM orders WHERE user_id=? AND external_order_id IS NOT NULL "
        "AND status IN ('processing','completed') AND order_type != 'rent_extend'", (uid,))).fetchall()
    prices = {str(r[0]): r[1] for r in rows}
    states = await (await db.execute(
        "SELECT order_id,nft_address,state FROM rental_display WHERE user_id=? AND expires>?",
        (uid, int(time.time())))).fetchall()
    display = {(r[0],r[1]): r[2] for r in states}
    output = []
    for source in items:
        if not isinstance(source, dict) or source.get("customer_id") not in ("", None, f"tg_{uid}"):
            continue
        item = dict(source)
        oid = str(item.get("order_id") or "")
        charge = prices.get(oid, item.get("customer_sale_price_uzs"))
        item.pop("cost_uzs", None)
        if charge:
            item["customer_sale_price_uzs"] = item["cost_uzs"] = charge
        item["display_state"] = display.get((oid,item.get("nft_address")))
        output.append(item)
    return {**data, "result": {**result, "items": output}}


async def handle_v2_rent_tg_connect(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "rent")
    body = await _read_optional_json_body(request)
    customer_id = await _resolve_v2_customer_id(
        request, auth_user, body.get("customer_id")
    )
    resp = await _apilarim(request).tg_connect(customer_id)
    if resp.get("ok") and isinstance(resp.get("result"), dict):
        result = dict(resp["result"])
        result["connected"] = rental_display.connected(result, auth_user.user_id)
        resp = {**resp, "result": result}
    return _send_upstream_result(resp)


async def handle_v2_rent_tg_status(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "rent")
    customer_id = await _resolve_v2_customer_id(
        request, auth_user, request.query.get("customer_id")
    )
    resp = await _apilarim(request).tg_status(customer_id)
    if not resp.get("ok"):
        msg = str(resp.get("message") or "").lower()
        code = str(resp.get("code") or "")
        if code == "VALIDATION_ERROR" and (
            "start telegram connection" in msg or "connection first" in msg
        ):
            return web.json_response(
                {
                    "ok": True,
                    "result": {
                        "connected": False,
                        "status": "not_connected",
                        "telegram": None,
                    },
                }
            )
        return _send_upstream_result(resp)

    result = dict(resp.get("result") or {}) if isinstance(resp.get("result"), dict) else {}
    result["connected"] = rental_display.connected(result, auth_user.user_id)
    for key in ("account_link", "tc_account_link", "bridge_url", "link", "tg_deep_link"):
        result.pop(key, None)
    return _send_upstream_result({**resp, "result": result})


async def handle_v2_rent_tg_account_link(request: web.Request) -> web.Response:
    user = _authenticate(request)
    # Legacy endpoint can only erase a previously saved link, never collect one.
    if (await _read_json_body(request)).get("account_link"):
        raise ApiError("TC_RETIRED", "Ilovani yangilang va Telegram orqali ulaning.", status=410)
    await request.app[APP_USER_REPO].set_tc_account_link(user.user_id, None)
    return web.json_response({"ok": True, "result": {"account_link_set": False}})


async def handle_v2_rent_tg_display(request: web.Request) -> web.Response:
    user = _authenticate(request)
    _require_apilarim_service(request, "rent")
    _enforce_rate_limit(request, user.user_id, "rent_tg_display")
    body = await _read_json_body(request)
    if body.get("account_link"):
        raise ApiError("TC_RETIRED", "Telegram orqali ulaning.", status=410)
    address = str(body.get("nft_address") or "").strip()
    if not address:
        raise ApiError("VALIDATION_ERROR", "NFT manzili kerak.")
    api = _apilarim(request)
    rental = await rental_display.owned(api, user.user_id, address, body.get("order_id"))
    if not rental:
        raise ApiError("NOT_ACTIVE", "Sizga tegishli faol ijara topilmadi.", status=403)
    state = await rental_display.display(request.app[APP_DB], api, user.user_id, rental)
    if state == "connect":
        raise ApiError("TG_CONNECT_REQUIRED", "Telegram hisobingizni ulang.", status=409)
    if state in {"failed", "expired"}:
        raise ApiError("DISPLAY_FAILED", "Profilga ulash tasdiqlanmadi.", status=409)
    return web.json_response({"ok": True, "result": {"displayed": state == "displayed", "state": state}})


async def handle_v2_rent_tg_disconnect(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "rent")
    body = await _read_optional_json_body(request)
    customer_id = await _resolve_v2_customer_id(
        request, auth_user, body.get("customer_id")
    )
    return _send_upstream_result(await _apilarim(request).tg_disconnect(customer_id))


# NFT Gift Sales (/api/v2/nft/*)
async def handle_v2_nft_collections(request: web.Request) -> web.Response:
    _authenticate(request)
    _require_apilarim_service(request, "nft")
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    data = await _apilarim(request).get_nft_collections(
        request.query.get("refresh") == "1"
    )
    return _send_upstream_result(_marked_nft_upstream(data, text_service))


async def handle_v2_nft_gifts(request: web.Request) -> web.Response:
    _authenticate(request)
    _require_apilarim_service(request, "nft")
    q = request.query
    collection_address = str(q.get("collection_address") or "").strip()
    search = str(q.get("search") or "").strip()[:64]
    sort_by = str(q.get("sort_by") or "min_bid_asc").strip()
    try:
        limit = min(60, max(1, int(q.get("limit") or 24)))
    except (TypeError, ValueError):
        limit = 24
    cursor = str(q.get("cursor") or "").strip()

    apilarim = _apilarim(request)
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    factor = nft_price_markup_factor(text_service)
    gifts_resp, pricing_resp, collections_resp = await asyncio.gather(
        apilarim.get_nft_gifts(
            collection_address=collection_address,
            sort_by=sort_by,
            search=search,
            limit=limit,
            cursor=cursor,
        ),
        apilarim.get_pricing(),
        apilarim.get_nft_collections(),
    )

    p_data = _apply_bot_pricing(_pricing_payload(pricing_resp), text_service)
    nft_buy = p_data.get("nft_buy") if isinstance(p_data, dict) else None
    if not isinstance(nft_buy, dict):
        nft_buy = {}
    ton_rate = float(nft_buy.get("ton_rate_uzs") or 9533.11)
    markup = float(nft_buy.get("markup_percent", 5))

    if gifts_resp.get("ok"):
        collections: list[Any] = []
        if collections_resp.get("ok"):
            result = collections_resp.get("result")
            if isinstance(result, dict) and isinstance(result.get("collections"), list):
                collections = _scale_price_fields(result["collections"], factor)
        return web.json_response(
            {
                "ok": True,
                "source": "apilarim",
                "paid_plan_required": False,
                "result": _scale_price_fields(gifts_resp.get("result"), factor),
                "collections": collections,
                "ton_rate_uzs": ton_rate,
                "markup_percent": markup,
            }
        )

    collections: list[Any] = []
    if collections_resp.get("ok"):
        result = collections_resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("collections"), list):
            collections = _scale_price_fields(result["collections"], factor)
    raw = gifts_resp.get("raw") if isinstance(gifts_resp.get("raw"), dict) else {}
    total_on_sale = (
        gifts_resp.get("total_on_sale")
        if gifts_resp.get("total_on_sale") is not None
        else raw.get("total_on_sale")
    )
    notice = gifts_resp.get("message") or "NFT katalogi hozircha mavjud emas."
    paid_plan_required = gifts_resp.get("code") == "PAID_PLAN_REQUIRED"
    payload = {
        "ok": paid_plan_required,
        "source": "apilarim",
        "paid_plan_required": paid_plan_required,
        "notice": notice,
        "code": gifts_resp.get("code") or "UPSTREAM_ERROR",
        "httpStatus": gifts_resp.get("httpStatus") or 502,
        "total_on_sale": total_on_sale,
        "provider": gifts_resp.get("provider") or raw.get("provider"),
        "delivery_mode": gifts_resp.get("delivery_mode") or raw.get("delivery_mode"),
        "collections": collections,
        "ton_rate_uzs": ton_rate,
        "markup_percent": markup,
        "result": {"items": [], "total": 0, "cursor": ""},
    }
    if paid_plan_required:
        return web.json_response(payload)

    status = int(gifts_resp.get("httpStatus") or 502)
    if not 400 <= status < 600:
        status = 502
    payload["ok"] = False
    payload["message"] = notice
    payload["error"] = {"code": payload["code"], "message": notice}
    return web.json_response(payload, status=status)


def _extract_quote_cost(resp: dict[str, Any]) -> int | float | None:
    """Read only positive provider amounts from a successful NFT quote."""
    result = resp.get("result") if resp.get("ok") else None
    if not isinstance(result, dict):
        return None
    quote = result.get("quote", result)
    if not isinstance(quote, dict):
        return None
    for key in ("cost_uzs", "total_uzs", "price_uzs"):
        value = quote.get(key)
        if isinstance(value, str) and value.strip().isdecimal():
            value = int(value.strip())
        if type(value) in (int, float) and 0 < value < float("inf"):
            return value
    return None


async def handle_v2_nft_quote(request: web.Request) -> web.Response:
    _authenticate(request)
    _require_apilarim_service(request, "nft")
    nft_address = str(request.query.get("nft_address") or "").strip()
    if not nft_address:
        raise ApiError("VALIDATION_ERROR", "nft_address parametri kerak.")
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    data = await _apilarim(request).get_nft_quote(nft_address)
    return _send_upstream_result(_marked_nft_upstream(data, text_service))


async def handle_v2_nft_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "nft")
    _enforce_rate_limit(request, auth_user.user_id, "v2_nft_buy")
    body = await _read_json_body(request)
    nft_address = str(body.get("nft_address") or "").strip()
    wallet_address = str(body.get("wallet_address") or "").strip()
    raw_username = str(body.get("username") or "").strip()
    if not nft_address:
        raise ApiError("VALIDATION_ERROR", "NFT manzili (nft_address) kiritilmadi.")
    if not wallet_address and not raw_username:
        raise ApiError(
            "VALIDATION_ERROR",
            "Qabul qiluvchi TON hamyon manzili yoki Telegram @username kiriting.",
        )
    if wallet_address and not is_valid_ton_address(wallet_address):
        raise ApiError("INVALID_WALLET", "TON hamyon manzili noto‘g‘ri formatda.")
    username = _clean_telegram_username(raw_username) if raw_username else ""
    apilarim = _apilarim(request)
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    quote_resp = await apilarim.get_nft_quote(nft_address)
    cost = _extract_quote_cost(quote_resp)
    if cost is None:
        raise ApiError(
            "PRICE_UNAVAILABLE", "NFT narxi tasdiqlanmadi.", status=502
        )
    sale_price = _marked_price(cost, nft_price_markup_factor(text_service))
    _check_expected_cost(body, sale_price)
    if auth_user.is_dev_fallback:
        raise ApiError("TELEGRAM_REQUIRED", "Telegram orqali kiring.", status=403)
    data = await checkout(
        request.app[APP_DB], auth_user.user_id, _idempotency_key(request, body),
        "nft", sale_price, _apilarim(request).buy_nft,
        nft_address=nft_address,
        wallet_address=wallet_address,
        username=username,
        customer_id=f"tg_{auth_user.user_id}",
    )
    if not data.get("replayed") and _purchase_confirmed(data) and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "NFT Gift sotib olindi",
            "NFT xaridi muvaffaqiyatli amalga oshirildi.",
        )
    return _send_upstream_result(data)


async def handle_v2_nft_my(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _require_apilarim_service(request, "nft")
    customer_id = await _resolve_v2_customer_id(
        request, auth_user, request.query.get("customer_id")
    )
    apilarim = _apilarim(request)
    is_admin = (
        auth_user.user_id in await _admin_id_set(request.app)
        or auth_user.is_dev_fallback
    )
    if is_admin:
        cust_resp, all_resp = await asyncio.gather(
            apilarim.get_my_nfts(customer_id), apilarim.get_my_nfts("")
        )
    else:
        cust_resp = await apilarim.get_my_nfts(customer_id)
        all_resp = {}
    cust_items = []
    if cust_resp.get("ok"):
        result = cust_resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("items"), list):
            cust_items = result["items"]
    all_items = []
    if all_resp.get("ok"):
        result = all_resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("items"), list):
            all_items = result["items"]
    assets = {"ok": True, "result": {"items": cust_items if cust_items else all_items}}
    return web.json_response(await _retail_assets(request, auth_user.user_id, assets))


async def handle_v2_orders(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    try:
        limit = min(100, max(1, int(request.query.get("limit") or 40)))
    except (TypeError, ValueError):
        limit = 40
    order_repo: OrderRepository = request.app[APP_ORDER_REPO]
    text_service: TextService = request.app[APP_TEXT_SERVICE]
    config: Config = request.app[APP_CONFIG]
    apilarim = _apilarim(request)
    customer_id = f"tg_{auth_user.user_id}"
    is_admin = (
        auth_user.user_id in await _admin_id_set(request.app)
        or auth_user.is_dev_fallback
    )
    orders_resp, rent_my_resp, nft_my_resp, local_orders = await asyncio.gather(
        apilarim.get_orders(limit),
        _fetch_user_rentals(apilarim, auth_user, is_admin, customer_id),
        apilarim.get_my_nfts("" if is_admin else customer_id),
        order_repo.get_user_orders(auth_user.user_id, limit=20),
    )
    orders: list[Any] = []
    if orders_resp.get("ok"):
        result = orders_resp.get("result")
        if isinstance(result, list):
            if is_admin:
                orders = result
            else:
                orders = [
                    o
                    for o in result
                    if isinstance(o, dict)
                    and isinstance(o.get("params"), dict)
                    and str(o["params"].get("customer_id") or "") == customer_id
                ]
    rentals: list[Any] = []
    if rent_my_resp.get("ok"):
        result = rent_my_resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("items"), list):
            rentals = result["items"]
    nfts: list[Any] = []
    if nft_my_resp.get("ok"):
        result = nft_my_resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("items"), list):
            nfts = result["items"]
    # The local order records the original retail charge, independent of future markup changes.
    external_ids = {str(o["external_order_id"]) for o in local_orders if o.get("external_order_id")}
    orders = [o for o in orders if isinstance(o, dict) and str(o.get("order_id")) not in external_ids
              and isinstance(o.get("params"), dict) and o["params"].get("customer_id") == customer_id]
    rentals = (await _retail_assets(request, auth_user.user_id, {"result": {"items": rentals}}))["result"]["items"]
    nfts = (await _retail_assets(request, auth_user.user_id, {"result": {"items": nfts}}))["result"]["items"]
    return web.json_response(
        {
            "ok": True,
            "orders": orders,
            "source_status": {
                "orders": bool(orders_resp.get("ok")),
                "rentals": bool(rent_my_resp.get("ok")),
            },
            "rentals": rentals,
            "nfts": nfts,
            "local_orders": [
                _serialize_order(o, text_service) for o in local_orders
            ],
        }
    )


def create_app(
    *,
    config: Config,
    db: DatabaseManager,
    user_repo: UserRepository,
    product_repo: ProductRepository,
    order_repo: OrderRepository,
    audit_repo: AuditRepository,
    text_service: TextService,
    gifter_service: GifterService,
    bot: Bot,
    order_service: OrderService,
    referral_service: ReferralService,
    ton_service: TonService,
    apilarim_service: ApilarimService | None = None,
    admin_service: AdminService | None = None,
) -> web.Application:
    app = web.Application(
        middlewares=[api_middleware],
        client_max_size=MAX_RECEIPT_BYTES + 1024 * 1024,
    )
    app[APP_CONFIG] = config
    app[APP_DB] = db
    app[APP_USER_REPO] = user_repo
    app[APP_PRODUCT_REPO] = product_repo
    app[APP_ORDER_REPO] = order_repo
    app[APP_AUDIT_REPO] = audit_repo
    app[APP_TEXT_SERVICE] = text_service
    app[APP_GIFTER_SERVICE] = gifter_service
    app[APP_BOT] = bot
    app[APP_ORDER_SERVICE] = order_service
    app[APP_REFERRAL_SERVICE] = referral_service
    app[APP_TON_SERVICE] = ton_service
    app[APP_APILARIM_SERVICE] = apilarim_service or ApilarimService()
    app[APP_ADMIN_SERVICE] = admin_service
    app[APP_STARTED_AT] = time.monotonic()
    app[APP_BOT_STATE] = {"username": None}
    app[APP_WRITE_LIMITER] = RateLimiter(max_requests=30, window_seconds=60)

    app.router.add_get("/", handle_index)
    app.router.add_get("/app", handle_index)
    app.router.add_get("/health", handle_health)

    app.router.add_get("/api/bootstrap", handle_bootstrap)
    app.router.add_get("/api/catalog", handle_catalog)
    app.router.add_get("/api/orders", handle_list_orders)
    app.router.add_post("/api/orders", handle_create_order)
    app.router.add_post("/api/orders/{order_uid}/pay-balance", handle_pay_order_balance)
    app.router.add_post("/api/orders/{order_uid}/stars-invoice", handle_order_stars_invoice)
    app.router.add_post("/api/orders/{order_uid}/verify-ton", handle_verify_order_ton)
    app.router.add_post("/api/orders/{order_uid}/receipt", handle_upload_receipt)
    app.router.add_post("/api/orders/{order_uid}/cancel", handle_cancel_order)

    app.router.add_get("/api/leaderboard", handle_leaderboard)

    app.router.add_get("/api/admin/overview", handle_admin_overview)
    app.router.add_get("/api/admin/orders", handle_admin_orders)
    app.router.add_post("/api/admin/orders/{order_uid}/{action}", handle_admin_order_action)
    app.router.add_get("/api/admin/users", handle_admin_users)
    app.router.add_get("/api/admin/products", handle_admin_products)
    app.router.add_post("/api/admin/products", handle_admin_product_create)
    app.router.add_post("/api/admin/products/{product_id}/toggle", handle_admin_product_toggle)
    app.router.add_post("/api/admin/products/{product_id}/price", handle_admin_product_price)
    app.router.add_get("/api/admin/settings", handle_admin_settings_get)
    app.router.add_post("/api/admin/settings", handle_admin_settings_set)

    # ApilarimBot API v2 (fstarsv2 webapp)
    app.router.add_get("/api/v2/bootstrap", handle_v2_bootstrap)
    app.router.add_get("/api/v2/bot/status", handle_v2_bot_status)
    app.router.add_post("/api/v2/bot/sync", handle_v2_bot_sync)
    app.router.add_get("/api/v2/pricing", handle_v2_pricing)
    app.router.add_get("/api/v2/balance", handle_v2_balance)
    app.router.add_post("/api/v2/getInfo", handle_v2_get_info)
    app.router.add_post("/api/v2/stars/buy", handle_v2_stars_buy)
    app.router.add_post("/api/v2/premium/buy", handle_v2_premium_buy)
    app.router.add_get("/api/v2/gifts", handle_v2_gifts)
    app.router.add_post("/api/v2/gift/buy", handle_v2_gift_buy)
    app.router.add_get("/api/v2/rent/collections", handle_v2_rent_collections)
    app.router.add_get("/api/v2/rent/attributes", handle_v2_rent_attributes)
    app.router.add_get("/api/v2/rent/gifts", handle_v2_rent_gifts)
    app.router.add_get("/api/v2/rent/quote", handle_v2_rent_quote)
    app.router.add_post("/api/v2/rent/buy", handle_v2_rent_buy)
    app.router.add_post("/api/v2/rent/extend", handle_v2_rent_extend)
    app.router.add_get("/api/v2/rent/my", handle_v2_rent_my)
    app.router.add_post("/api/v2/rent/tg/connect", handle_v2_rent_tg_connect)
    app.router.add_get("/api/v2/rent/tg/status", handle_v2_rent_tg_status)
    app.router.add_post("/api/v2/rent/tg/display", handle_v2_rent_tg_display)
    app.router.add_post("/api/v2/rent/tg/account-link", handle_v2_rent_tg_account_link)
    app.router.add_post("/api/v2/rent/tg/disconnect", handle_v2_rent_tg_disconnect)
    app.router.add_get("/api/v2/nft/collections", handle_v2_nft_collections)
    app.router.add_get("/api/v2/nft/gifts", handle_v2_nft_gifts)
    app.router.add_get("/api/v2/nft/quote", handle_v2_nft_quote)
    app.router.add_post("/api/v2/nft/buy", handle_v2_nft_buy)
    app.router.add_get("/api/v2/nft/my", handle_v2_nft_my)
    app.router.add_get("/api/v2/orders", handle_v2_orders)

    if STATIC_DIR.exists():
        app.router.add_static("/static", STATIC_DIR, show_index=False)

    return app


async def start_server(app: web.Application, config: Config) -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host=config.webapp_host, port=config.webapp_port)
    await site.start()
    logger.info(
        "WebApp server started on http://%s:%s",
        config.webapp_host,
        config.webapp_port,
    )
    return runner


async def stop_server(runner: web.AppRunner | None) -> None:
    if runner is not None:
        await runner.cleanup()
        logger.info("WebApp server stopped")
