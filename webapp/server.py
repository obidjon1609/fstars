import asyncio
import hashlib
import html
import math
import logging
from pathlib import Path
import re
from sqlite3 import IntegrityError
import time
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
    rent_installation_keyboard,
    rent_payment_review_keyboard,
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
    NftRentRepository,
    OrderRepository,
    ProductRepository,
    UserRepository,
)
from services.apilarim_service import ApilarimService
from services.fragment_service import FragmentService
from services.gifter_service import GifterService
from services.order_service import OrderService
from services.referral_service import ReferralService
from services.rent_utils import (
    MAX_NANO_TON,
    format_ton,
    is_valid_tc_link,
    is_valid_ton_address,
    is_valid_tx_reference,
    parse_ton_amount,
)
from services.text_service import TextService
from services.ton_service import (
    NANO_TON,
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
    validate_rental_request,
    validate_topup_amount,
)
from webapp.timezone_theme import resolve_timezone_theme


logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_RECEIPT_BYTES = 8 * 1024 * 1024  # 8 MB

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

RENTAL_STATUS_LABELS: dict[str, str] = {
    "awaiting_payment": "TON to‘lov kutilmoqda",
    "awaiting_review": "To‘lov tekshirilmoqda",
    "awaiting_account_link": "tc:// havola kutilmoqda",
    "install_pending": "Fragment’da o‘rnatilmoqda",
    "active": "Faol ijara",
    "removal_pending": "Muddat tugagan (olib tashlanmoqda)",
    "completed": "Yakunlangan",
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


async def _get_bot_username(app: web.Application) -> str:
    cached = app.get("bot_username")
    if cached is not None:
        return str(cached)
    bot: Bot = app["bot"]
    try:
        me = await bot.get_me()
        username = me.username or ""
    except Exception:
        username = ""
    app["bot_username"] = username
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
    config: Config = request.app["config"]
    return verify_telegram_init_data(init_data, config.bot_token)


def _enforce_rate_limit(
    request: web.Request, user_id: int, scope: str, limiter_key: str = "write_limiter"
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


async def _fulfill_paid_order(
    app: web.Application,
    order: dict[str, Any],
    method_label: str,
) -> dict[str, Any]:
    bot: Bot = app["bot"]
    config: Config = app["config"]
    order_repo: OrderRepository = app["order_repo"]
    user_repo: UserRepository = app["user_repo"]
    order_service: OrderService = app["order_service"]
    referral_service: ReferralService = app["referral_service"]

    order_uid = str(order["order_uid"])
    order_type = str(order["order_type"])
    user_id = int(order["user_id"])
    amount_uzs = int(order["amount_uzs"])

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
    for aid in _admin_ids(config):
        try:
            await safe_send_message(bot, aid, fulfillment_text, reply_markup=kb)
        except Exception:
            pass
    return (await order_repo.get_by_uid(order_uid)) or order


def _serialize_order(order: dict[str, Any], text_service: TextService) -> dict[str, Any]:
    amount_uzs = int(order["amount_uzs"])
    stars_rate = text_service.get_int_setting("stars_uzs_rate", 250)
    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    wallet = _get_ton_wallet(text_service)
    amount_nano = uzs_to_nano_ton(amount_uzs, ton_rate) if wallet else 0
    order_uid = str(order["order_uid"])
    return {
        "order_uid": order_uid,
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


def _serialize_rental(rental: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(rental["id"]),
        "rental_uid": rental["rental_uid"],
        "nft_id": int(rental["nft_id"]),
        "nft_title": rental.get("nft_title") or f"NFT #{rental['nft_id']}",
        "nft_address": rental.get("nft_address") or "",
        "duration_days": int(rental["duration_days"]),
        "amount_nano": int(rental["amount_nano"]),
        "amount_ton": format_ton(int(rental["amount_nano"])),
        "wallet_address": rental["wallet_address"],
        "ton_url": build_ton_transfer_link(
            rental["wallet_address"], int(rental["amount_nano"]), rental["rental_uid"]
        ),
        "has_tx": bool(rental.get("payment_tx")),
        "has_account_link": bool(rental.get("account_link")),
        "status": rental["status"],
        "status_label": RENTAL_STATUS_LABELS.get(str(rental["status"]), str(rental["status"])),
        "created_at": rental.get("created_at"),
        "activated_at": rental.get("activated_at"),
        "expires_at": rental.get("expires_at"),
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
    db: DatabaseManager = request.app["db"]
    conn = db.get_connection()
    await conn.execute("SELECT 1")
    theme = resolve_timezone_theme(request.query.get("tz"))
    started_at = float(request.app["started_at"])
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
    user_repo: UserRepository = request.app["user_repo"]
    order_repo: OrderRepository = request.app["order_repo"]
    rent_repo: NftRentRepository = request.app["rent_repo"]
    text_service: TextService = request.app["text_service"]
    config: Config = request.app["config"]

    user, _ = await user_repo.get_or_create(
        user_id=auth_user.user_id,
        username=auth_user.username,
        full_name=auth_user.full_name,
    )
    pending_orders = await order_repo.count_user_pending_orders(auth_user.user_id)
    active_rentals = await rent_repo.count_user_active_rentals(auth_user.user_id)
    pending_rental = await rent_repo.get_user_pending_rental(auth_user.user_id)
    bot_username = await _get_bot_username(request.app)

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
                "is_admin": auth_user.user_id in _admin_ids(config),
                "balance": round(float(user.get("balance") or 0)),
                "total_spent": round(float(user.get("total_spent") or 0)),
                "referrals_count": int(user.get("referrals_count") or 0),
                "pending_orders": pending_orders,
                "active_rentals": active_rentals,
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
                "post_star_price_uzs": text_service.get_int_setting("post_star_price_uzs", 250),
                "min_post_stars": text_service.get_int_setting("min_post_stars", 1),
                "stars_uzs_rate": text_service.get_int_setting("stars_uzs_rate", 250),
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
            "pending_rental": _serialize_rental(pending_rental) if pending_rental else None,
            "support_username": text_service.get_setting("support_username", "@admin"),
            "theme": theme,
        }
    )


async def handle_catalog(request: web.Request) -> web.Response:
    _authenticate(request)
    product_repo: ProductRepository = request.app["product_repo"]
    rent_repo: NftRentRepository = request.app["rent_repo"]
    text_service: TextService = request.app["text_service"]

    stars_rate = text_service.get_int_setting("stars_uzs_rate", 250)
    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    post_star_price = text_service.get_int_setting("post_star_price_uzs", 250)
    min_post_stars = text_service.get_int_setting("min_post_stars", 1)

    raw_products = await product_repo.get_active_catalog()
    products: list[dict[str, Any]] = []
    counts: dict[str, int] = {"stars": 0, "premium": 0, "smm": 0, "gift": 0, "rent": 0}
    for row in raw_products:
        cat = str(row["category"])
        if cat in counts:
            counts[cat] += 1
        price_uzs = int(row["price_uzs"])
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

    raw_nfts = await rent_repo.get_nfts(active_only=True)
    counts["rent"] = len(raw_nfts)
    rent_nfts = []
    for nft in raw_nfts:
        daily_nano = int(nft["daily_price_nano"])
        daily_uzs = round((daily_nano / NANO_TON) * ton_rate)
        rent_nfts.append(
            {
                "id": int(nft["id"]),
                "title": nft["title"],
                "nft_address": nft["nft_address"],
                "daily_price_nano": daily_nano,
                "daily_price_ton": format_ton(daily_nano),
                "daily_price_uzs": daily_uzs,
            }
        )

    return web.json_response(
        {
            "ok": True,
            "counts": counts,
            "post_stars": {
                "price_uzs": post_star_price,
                "min_stars": min_post_stars,
                "presets": [50, 100, 250, 500, 1000],
            },
            "products": products,
            "rent_nfts": rent_nfts,
            "rent_ton_enabled": bool(text_service.get_setting("rent_ton_wallet").strip()),
        }
    )


async def handle_fragment(request: web.Request) -> web.Response:
    _authenticate(request)
    fragment_service: FragmentService = request.app["fragment_service"]
    category = request.query.get("category", "all").strip()
    if category not in {"all", "gifts", "usernames", "numbers"}:
        category = "all"
    collection = request.query.get("collection", "").strip() or None
    search = request.query.get("search", "").strip()[:64]
    sort = request.query.get("sort", "default").strip()
    if sort not in {"default", "price_asc", "price_desc"}:
        sort = "default"
    try:
        limit = min(60, max(1, int(request.query.get("limit", "24"))))
    except ValueError:
        limit = 24
    try:
        offset = max(0, int(request.query.get("offset", "0")))
    except ValueError:
        offset = 0

    data = await fragment_service.query_items(
        category=category,
        collection=collection,
        search=search,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return web.json_response(data)


async def handle_list_orders(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    order_repo: OrderRepository = request.app["order_repo"]
    rent_repo: NftRentRepository = request.app["rent_repo"]
    text_service: TextService = request.app["text_service"]

    orders = await order_repo.get_user_orders(auth_user.user_id, limit=30)
    rentals = await rent_repo.get_user_rentals(auth_user.user_id, limit=20)
    return web.json_response(
        {
            "ok": True,
            "orders": [_serialize_order(o, text_service) for o in orders],
            "rentals": [_serialize_rental(r) for r in rentals],
        }
    )


async def _build_payment_payload(
    app: web.Application,
    order: dict[str, Any],
    payment_method: str,
) -> dict[str, Any]:
    bot: Bot = app["bot"]
    text_service: TextService = app["text_service"]
    order_uid = str(order["order_uid"])
    amount_uzs = int(order["amount_uzs"])
    stars_rate = text_service.get_int_setting("stars_uzs_rate", 250)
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

    user_repo: UserRepository = request.app["user_repo"]
    product_repo: ProductRepository = request.app["product_repo"]
    order_repo: OrderRepository = request.app["order_repo"]
    text_service: TextService = request.app["text_service"]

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
        unit_price = text_service.get_int_setting("post_star_price_uzs", 250)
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
        updated_order = await _fulfill_paid_order(request.app, order, "Balans")
        fresh_user = await user_repo.get_by_id(auth_user.user_id)
        return web.json_response(
            {
                "ok": True,
                "order": _serialize_order(updated_order, text_service),
                "payment": {"method": "balance", "paid": True},
                "balance": round(float(fresh_user["balance"])) if fresh_user else 0,
            }
        )

    payment_info = await _build_payment_payload(request.app, order, payment_method)
    return web.json_response(
        {
            "ok": True,
            "order": _serialize_order(order, text_service),
            "payment": payment_info,
        }
    )


async def _load_user_order(request: web.Request, auth_user: TelegramAuthUser) -> dict[str, Any]:
    order_uid = request.match_info["order_uid"]
    order_repo: OrderRepository = request.app["order_repo"]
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

    user_repo: UserRepository = request.app["user_repo"]
    text_service: TextService = request.app["text_service"]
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

    text_service: TextService = request.app["text_service"]
    ton_service: TonService = request.app["ton_service"]
    order_repo: OrderRepository = request.app["order_repo"]
    user_repo: UserRepository = request.app["user_repo"]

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

    order_repo: OrderRepository = request.app["order_repo"]
    text_service: TextService = request.app["text_service"]
    config: Config = request.app["config"]
    bot: Bot = request.app["bot"]
    order_uid = str(order["order_uid"])

    digest = f"webapp_{hashlib.sha256(file_bytes).hexdigest()[:40]}"
    if await order_repo.receipt_exists(digest):
        raise ApiError(
            "duplicate_receipt",
            "Ushbu chek avval ishlatilgan! Yangi to‘lov chekini yuboring.",
            status=409,
        )

    user_mention = (
        f"@{html.escape(auth_user.username)}"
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

    admins = _admin_ids(config)
    admin_messages: dict[str, int] = {}
    kb = moderation_keyboard(order_uid)
    tg_file_id: str | None = None
    tg_unique_id: str | None = None

    for admin_id in admins:
        try:
            input_file = BufferedInputFile(file_bytes, filename=f"{order_uid}.{ext}")
            if is_photo:
                sent = await bot.send_photo(
                    admin_id, photo=input_file, caption=caption, reply_markup=kb
                )
                tg_file_id = sent.photo[-1].file_id if sent.photo else tg_file_id
                tg_unique_id = (
                    sent.photo[-1].file_unique_id if sent.photo else tg_unique_id
                )
            else:
                sent = await bot.send_document(
                    admin_id, document=input_file, caption=caption, reply_markup=kb
                )
                tg_file_id = sent.document.file_id if sent.document else tg_file_id
                tg_unique_id = (
                    sent.document.file_unique_id if sent.document else tg_unique_id
                )
            admin_messages[str(admin_id)] = sent.message_id
        except Exception as exc:
            if "emoji" in str(exc).lower() or "premium" in str(exc).lower():
                try:
                    clean_cap = strip_custom_emojis_html(caption)
                    clean_kb = strip_keyboard_custom_emojis(kb)
                    input_file = BufferedInputFile(file_bytes, filename=f"{order_uid}.{ext}")
                    if is_photo:
                        sent = await bot.send_photo(
                            admin_id, photo=input_file, caption=clean_cap, reply_markup=clean_kb
                        )
                        tg_file_id = sent.photo[-1].file_id if sent.photo else tg_file_id
                        tg_unique_id = (
                            sent.photo[-1].file_unique_id if sent.photo else tg_unique_id
                        )
                    else:
                        sent = await bot.send_document(
                            admin_id, document=input_file, caption=clean_cap, reply_markup=clean_kb
                        )
                        tg_file_id = sent.document.file_id if sent.document else tg_file_id
                        tg_unique_id = (
                            sent.document.file_unique_id if sent.document else tg_unique_id
                        )
                    admin_messages[str(admin_id)] = sent.message_id
                    continue
                except Exception:
                    pass
            logger.warning("Failed to send WebApp receipt to admin %s: %s", admin_id, exc)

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
    order_repo: OrderRepository = request.app["order_repo"]
    cancelled = await order_repo.cancel_pending_order(order["order_uid"], auth_user.user_id)
    if not cancelled:
        raise ApiError("invalid_state", "Buyurtmani bekor qilib bo‘lmaydi.")
    return web.json_response({"ok": True})


async def handle_list_rentals(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    rent_repo: NftRentRepository = request.app["rent_repo"]
    text_service: TextService = request.app["text_service"]
    rentals = await rent_repo.get_user_rentals(auth_user.user_id, limit=20)
    pending = await rent_repo.get_user_pending_rental(auth_user.user_id)
    return web.json_response(
        {
            "ok": True,
            "rentals": [_serialize_rental(r) for r in rentals],
            "pending_rental": _serialize_rental(pending) if pending else None,
            "rent_ton_wallet": text_service.get_setting("rent_ton_wallet").strip(),
            "ton_uzs_rate": text_service.get_int_setting("ton_uzs_rate", 35000),
        }
    )


async def handle_create_rental(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "create_rental")
    body = await _read_json_body(request)
    nft_id, days = validate_rental_request(body.get("nft_id"), body.get("duration_days"))

    rent_repo: NftRentRepository = request.app["rent_repo"]
    text_service: TextService = request.app["text_service"]

    wallet = text_service.get_setting("rent_ton_wallet").strip()
    if not wallet:
        raise ApiError("wallet_not_configured", "Ijara TON hamyoni sozlanmagan.")

    nft = await rent_repo.get_nft(nft_id)
    if not nft or not nft["is_active"]:
        raise ApiError("nft_not_found", "Tanlangan NFT hozir mavjud emas.", status=404)

    amount_nano = int(nft["daily_price_nano"]) * days
    if amount_nano <= 0 or amount_nano > MAX_NANO_TON:
        raise ApiError("out_of_range", "Hisoblangan summa limitdan oshdi.")

    rental = await rent_repo.create_rental(
        rental_uid=OrderService.generate_order_uid(),
        user_id=auth_user.user_id,
        nft_id=nft_id,
        duration_days=days,
        amount_nano=amount_nano,
        wallet_address=wallet,
    )
    if not rental:
        raise ApiError(
            "rental_conflict",
            "NFT band qilingan yoki sizda yakunlanmagan ijara buyurtmasi mavjud.",
            status=409,
        )
    return web.json_response({"ok": True, "rental": _serialize_rental(rental)})


async def _load_user_rental(request: web.Request, auth_user: TelegramAuthUser) -> dict[str, Any]:
    raw_id = request.match_info["rental_id"]
    if not raw_id.isdigit():
        raise ApiError("invalid_rental_id", "Ijara ID noto‘g‘ri.")
    rent_repo: NftRentRepository = request.app["rent_repo"]
    rental = await rent_repo.get_rental(int(raw_id))
    if not rental or int(rental["user_id"]) != auth_user.user_id:
        raise ApiError("rental_not_found", "Ijara buyurtmasi topilmadi.", status=404)
    return rental


async def _notify_admins_rent_tx(
    app: web.Application, rental: dict[str, Any]
) -> None:
    bot: Bot = app["bot"]
    config: Config = app["config"]
    text = (
        f"{ce('diamond')} <b>NFT ijara to‘lovi tekshiruvi (WebApp)</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
        f"{ce('user')} Foydalanuvchi: <code>{rental['user_id']}</code>\n"
        f"{ce('diamond')} NFT: <b>{html.escape(rental['nft_title'])}</b>\n"
        f"{ce('target')} NFT manzili: <code>{html.escape(rental['nft_address'])}</code>\n"
        f"{ce('calendar')} Muddat: <b>{rental['duration_days']} kun</b>\n"
        f"{ce('coin')} Summa: <b>{format_ton(rental['amount_nano'])} TON</b>\n"
        f"{ce('lock')} Hamyon: <code>{html.escape(rental['wallet_address'])}</code>\n"
        f"{ce('memo')} Tranzaksiya: <code>{html.escape(rental['payment_tx'] or '')}</code>"
    )
    kb = rent_payment_review_keyboard(int(rental["id"]))
    for admin_id in _admin_ids(config):
        try:
            await safe_send_message(bot, admin_id, text, reply_markup=kb)
        except Exception:
            pass


async def handle_submit_rental_tx(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "rental_tx")
    rental = await _load_user_rental(request, auth_user)
    body = await _read_json_body(request)
    tx = str(body.get("payment_tx") or "").strip()
    if not is_valid_tx_reference(tx):
        raise ApiError(
            "invalid_tx",
            "Tranzaksiya hashini yoki tonviewer.com / tonscan.org havolasini kiriting.",
        )

    rent_repo: NftRentRepository = request.app["rent_repo"]
    submitted = await rent_repo.submit_payment_tx(
        int(rental["id"]), auth_user.user_id, tx
    )
    if not submitted:
        raise ApiError(
            "tx_conflict",
            "Bu tranzaksiya allaqachon ishlatilgan yoki buyurtma holati o‘zgargan.",
            status=409,
        )
    updated = await rent_repo.get_rental(int(rental["id"]))
    if updated:
        await _notify_admins_rent_tx(request.app, updated)
    return web.json_response({"ok": True, "rental": _serialize_rental(updated or rental)})


async def handle_verify_rental_ton(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "rental_verify_ton")
    rental = await _load_user_rental(request, auth_user)
    if rental["status"] != "awaiting_payment":
        raise ApiError("invalid_state", "Bu ijara to‘lov kutish holatida emas.")

    ton_service: TonService = request.app["ton_service"]
    rent_repo: NftRentRepository = request.app["rent_repo"]
    tx_hash = await ton_service.find_matching_payment(
        str(rental["wallet_address"]),
        int(rental["amount_nano"]),
        str(rental["rental_uid"]),
    )
    if not tx_hash:
        return web.json_response(
            {
                "ok": False,
                "verified": False,
                "error": {
                    "code": "tx_not_found",
                    "message": "TON tranzaksiyasi hali tarmoqda ko‘rinmadi. 10–20 soniyadan keyin qayta urining.",
                },
            }
        )

    submitted = await rent_repo.submit_payment_tx(
        int(rental["id"]), auth_user.user_id, tx_hash
    )
    if not submitted:
        raise ApiError("tx_conflict", "Ushbu tranzaksiya allaqachon ishlatilgan.", status=409)
    updated = await rent_repo.get_rental(int(rental["id"]))
    if updated:
        await _notify_admins_rent_tx(request.app, updated)
    return web.json_response(
        {
            "ok": True,
            "verified": True,
            "tx_hash": tx_hash,
            "rental": _serialize_rental(updated or rental),
        }
    )


async def handle_submit_rental_account_link(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "rental_tc")
    rental = await _load_user_rental(request, auth_user)
    body = await _read_json_body(request)
    account_link = str(body.get("account_link") or "").strip()
    if not is_valid_tc_link(account_link):
        raise ApiError(
            "invalid_tc_link",
            "tc:// bilan boshlanadigan Telegram account havolasini kiriting. Parol yoki kod kiritmang.",
        )

    rent_repo: NftRentRepository = request.app["rent_repo"]
    submitted = await rent_repo.submit_account_link(
        int(rental["id"]), auth_user.user_id, account_link
    )
    if not submitted:
        raise ApiError("invalid_state", "Ijara holati o‘zgargan. Admin bilan bog‘laning.", status=409)

    updated = await rent_repo.get_rental(int(rental["id"]))
    if updated:
        bot: Bot = request.app["bot"]
        config: Config = request.app["config"]
        admin_text = (
            f"{ce('diamond')} <b>NFT’ni Fragment’da o‘rnatish (WebApp)</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(updated['rental_uid'])}</code>\n"
            f"{ce('user')} Foydalanuvchi: <code>{updated['user_id']}</code>\n"
            f"{ce('diamond')} NFT: <b>{html.escape(updated['nft_title'])}</b>\n"
            f"{ce('target')} NFT manzili: <code>{html.escape(updated['nft_address'])}</code>\n"
            f"{ce('key')} Account havolasi: <code>{html.escape(account_link)}</code>\n"
            f"{ce('calendar')} Muddat: <b>{updated['duration_days']} kun</b>"
        )
        kb = rent_installation_keyboard(int(updated["id"]), account_link=account_link)
        for admin_id in _admin_ids(config):
            try:
                await safe_send_message(bot, admin_id, admin_text, reply_markup=kb)
            except Exception:
                pass

    return web.json_response({"ok": True, "rental": _serialize_rental(updated or rental)})


async def handle_cancel_rental(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    rental = await _load_user_rental(request, auth_user)
    rent_repo: NftRentRepository = request.app["rent_repo"]
    cancelled = await rent_repo.cancel_unpaid_rental(int(rental["id"]), auth_user.user_id)
    if not cancelled:
        raise ApiError("invalid_state", "Ushbu ijarani bekor qilib bo‘lmaydi.")
    return web.json_response({"ok": True})


async def handle_leaderboard(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    user_repo: UserRepository = request.app["user_repo"]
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


def _require_admin(request: web.Request) -> TelegramAuthUser:
    auth_user = _authenticate(request)
    config: Config = request.app["config"]
    if auth_user.user_id not in _admin_ids(config):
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
    _require_admin(request)
    order_repo: OrderRepository = request.app["order_repo"]
    user_repo: UserRepository = request.app["user_repo"]
    product_repo: ProductRepository = request.app["product_repo"]
    rent_repo: NftRentRepository = request.app["rent_repo"]

    counts = await order_repo.get_status_counts()
    stats = await order_repo.get_stats()
    users_count = await user_repo.count_users()
    products = await product_repo.get_all()
    pending_rentals = await rent_repo.get_pending_rentals(limit=200)
    all_nfts = await rent_repo.get_nfts(active_only=False)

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
                "pending_rentals": len(pending_rentals),
                "nfts_total": len(all_nfts),
                "status_counts": counts,
            },
        }
    )


async def handle_admin_orders(request: web.Request) -> web.Response:
    _require_admin(request)
    order_repo: OrderRepository = request.app["order_repo"]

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
    admin_user = _require_admin(request)
    admin_id = admin_user.user_id
    order_uid = request.match_info["order_uid"]
    action = request.match_info["action"]
    if action not in {"approve", "reject", "complete"}:
        raise ApiError("invalid_action", "Noto‘g‘ri amal.", status=404)

    app = request.app
    bot: Bot = app["bot"]
    config: Config = app["config"]
    order_repo: OrderRepository = app["order_repo"]
    user_repo: UserRepository = app["user_repo"]
    audit_repo: AuditRepository = app["audit_repo"]
    order_service: OrderService = app["order_service"]
    referral_service: ReferralService = app["referral_service"]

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
            for aid in _admin_ids(config):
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
    _require_admin(request)
    user_repo: UserRepository = request.app["user_repo"]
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
    _require_admin(request)
    product_repo: ProductRepository = request.app["product_repo"]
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
    admin_user = _require_admin(request)
    body = await _read_json_body(request)
    category = str(body.get("category") or "").strip()
    if category not in CATALOG_CATEGORIES:
        raise ApiError("invalid_category", "Noto‘g‘ri kategoriya.")
    title = str(body.get("title") or "").strip()
    if not (3 <= len(title) <= 80):
        raise ApiError("invalid_title", "Nomi 3–80 belgi bo‘lishi kerak.")
    price_uzs = parse_positive_int(
        body.get("price_uzs"), "Narx", minimum=100, maximum=MAX_ORDER_UZS
    )
    api_code = str(body.get("api_code") or "").strip()[:64] or None

    product_repo: ProductRepository = request.app["product_repo"]
    audit_repo: AuditRepository = request.app["audit_repo"]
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
    admin_user = _require_admin(request)
    product_id = parse_positive_int(request.match_info["product_id"], "Mahsulot ID")
    product_repo: ProductRepository = request.app["product_repo"]
    audit_repo: AuditRepository = request.app["audit_repo"]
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
    admin_user = _require_admin(request)
    product_id = parse_positive_int(request.match_info["product_id"], "Mahsulot ID")
    body = await _read_json_body(request)
    price_uzs = parse_positive_int(
        body.get("price_uzs"), "Narx", minimum=100, maximum=MAX_ORDER_UZS
    )
    product_repo: ProductRepository = request.app["product_repo"]
    audit_repo: AuditRepository = request.app["audit_repo"]
    product = await product_repo.get_by_id(product_id)
    if product is None:
        raise ApiError("product_not_found", "Mahsulot topilmadi.", status=404)
    await product_repo.update_price(product_id, price_uzs)
    await audit_repo.log(
        admin_user.user_id, "webapp_update_price", f"{product_id}:{price_uzs}"
    )
    return web.json_response({"ok": True, "price_uzs": price_uzs})


async def handle_admin_rentals(request: web.Request) -> web.Response:
    _require_admin(request)
    rent_repo: NftRentRepository = request.app["rent_repo"]
    rentals = await rent_repo.get_pending_rentals(limit=50)
    return web.json_response(
        {"ok": True, "rentals": [_serialize_rental(r) for r in rentals]}
    )


def _serialize_admin_nft(
    nft: dict[str, Any], busy_ids: set[int], ton_rate: int
) -> dict[str, Any]:
    daily_nano = int(nft["daily_price_nano"])
    return {
        "id": int(nft["id"]),
        "title": nft["title"],
        "nft_address": nft["nft_address"],
        "daily_price_nano": daily_nano,
        "daily_price_ton": format_ton(daily_nano),
        "daily_price_uzs": round((daily_nano / NANO_TON) * ton_rate),
        "is_active": bool(nft["is_active"]),
        "busy": int(nft["id"]) in busy_ids,
    }


async def handle_admin_nfts(request: web.Request) -> web.Response:
    _require_admin(request)
    rent_repo: NftRentRepository = request.app["rent_repo"]
    text_service: TextService = request.app["text_service"]
    ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
    nfts = await rent_repo.get_nfts(active_only=False)
    busy_ids = await rent_repo.get_reserved_nft_ids()
    return web.json_response(
        {
            "ok": True,
            "nfts": [_serialize_admin_nft(n, busy_ids, ton_rate) for n in nfts],
        }
    )


async def handle_admin_nft_create(request: web.Request) -> web.Response:
    admin_user = _require_admin(request)
    body = await _read_json_body(request)
    title = str(body.get("title") or "").strip()
    if not (1 <= len(title) <= 80):
        raise ApiError("invalid_title", "NFT nomi 1–80 belgi bo‘lishi kerak.")
    address = str(body.get("nft_address") or "").strip()
    if not is_valid_ton_address(address):
        raise ApiError(
            "invalid_address", "TON friendly yoki raw manzilini to‘g‘ri kiriting."
        )
    price_nano = parse_ton_amount(str(body.get("daily_price_ton") or ""))
    if price_nano is None or price_nano > MAX_NANO_TON:
        raise ApiError(
            "invalid_price", "Kunlik ijara narxini TON’da kiriting (masalan, 0.5)."
        )

    rent_repo: NftRentRepository = request.app["rent_repo"]
    audit_repo: AuditRepository = request.app["audit_repo"]
    try:
        nft_id = await rent_repo.create_nft(title, address, price_nano)
    except IntegrityError as exc:
        raise ApiError(
            "duplicate_nft", "Bu TON manzili inventarda allaqachon bor.", status=409
        ) from exc
    await audit_repo.log(admin_user.user_id, "webapp_add_rent_nft", str(nft_id))
    return web.json_response({"ok": True, "nft_id": nft_id})


async def handle_admin_nft_toggle(request: web.Request) -> web.Response:
    admin_user = _require_admin(request)
    nft_id = parse_positive_int(request.match_info["nft_id"], "NFT ID")
    rent_repo: NftRentRepository = request.app["rent_repo"]
    audit_repo: AuditRepository = request.app["audit_repo"]
    status = await rent_repo.toggle_nft(nft_id)
    if status is None:
        raise ApiError("nft_not_found", "NFT topilmadi.", status=404)
    await audit_repo.log(
        admin_user.user_id, "webapp_toggle_rent_nft", f"{nft_id}:{status}"
    )
    return web.json_response({"ok": True, "is_active": bool(status)})


async def handle_admin_nft_price(request: web.Request) -> web.Response:
    admin_user = _require_admin(request)
    nft_id = parse_positive_int(request.match_info["nft_id"], "NFT ID")
    body = await _read_json_body(request)
    price_nano = parse_ton_amount(str(body.get("daily_price_ton") or ""))
    if price_nano is None or price_nano > MAX_NANO_TON:
        raise ApiError(
            "invalid_price", "Kunlik ijara narxini TON’da kiriting (masalan, 0.5)."
        )
    rent_repo: NftRentRepository = request.app["rent_repo"]
    audit_repo: AuditRepository = request.app["audit_repo"]
    if not await rent_repo.update_nft_price(nft_id, price_nano):
        raise ApiError("nft_not_found", "NFT topilmadi.", status=404)
    await audit_repo.log(
        admin_user.user_id, "webapp_update_rent_nft_price", f"{nft_id}:{price_nano}"
    )
    return web.json_response({"ok": True, "daily_price_ton": format_ton(price_nano)})


async def handle_admin_rental_action(request: web.Request) -> web.Response:
    admin_user = _require_admin(request)
    rental_id = parse_positive_int(request.match_info["rental_id"], "Ijara ID")
    action = request.match_info["action"]
    if action not in {"approve", "activate", "remove_done"}:
        raise ApiError("invalid_action", "Noto‘g‘ri amal.", status=404)

    app = request.app
    bot: Bot = app["bot"]
    rent_repo: NftRentRepository = app["rent_repo"]
    audit_repo: AuditRepository = app["audit_repo"]

    rental = await rent_repo.get_rental(rental_id)
    if not rental:
        raise ApiError("rental_not_found", "Ijara buyurtmasi topilmadi.", status=404)

    if action == "approve":
        if not await rent_repo.approve_payment(rental_id):
            raise ApiError(
                "invalid_state",
                "To‘lov allaqachon ko‘rib chiqilgan yoki holat noto‘g‘ri.",
                status=409,
            )
        await audit_repo.log(
            admin_user.user_id, "webapp_verify_rent_payment", rental["rental_uid"]
        )
        try:
            await safe_send_message(
                bot,
                int(rental["user_id"]),
                f"{ce('check')} To‘lov admin tomonidan tasdiqlandi. Endi <code>tc://</code> bilan boshlanadigan "
                "Telegram account havolangizni yuboring. Parol, SMS-kod yoki seed phrase "
                "yubormang.",
            )
        except Exception:
            pass
    elif action == "activate":
        if not await rent_repo.activate_rental(rental_id):
            raise ApiError(
                "invalid_state",
                "Ijara faollashtirilishi mumkin emas (holat noto‘g‘ri).",
                status=409,
            )
        await audit_repo.log(
            admin_user.user_id, "webapp_activate_nft_rental", rental["rental_uid"]
        )
        rental = await rent_repo.get_rental(rental_id) or rental
        try:
            await safe_send_message(
                bot,
                int(rental["user_id"]),
                f"{ce('party')} <b>NFT ijarangiz boshlandi!</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(str(rental['rental_uid']))}</code>\n"
                f"{ce('diamond')} NFT: <b>{html.escape(str(rental.get('nft_title') or ''))}</b>\n"
                f"{ce('calendar')} Muddat: <b>{rental['duration_days']} kun</b>\n"
                f"{ce('hourglass')} Tugash vaqti (UTC): <code>{rental.get('expires_at') or ''}</code>\n\n"
                "NFT’ni Fragment orqali Telegram accountingizga o‘rnating. Ijara muddati "
                "tugaganda bot sizga xabar beradi.",
                message_effect_id=EFFECT_CELEBRATION,
            )
        except Exception:
            pass
    else:  # remove_done
        if not await rent_repo.complete_rental_removal(rental_id):
            raise ApiError(
                "invalid_state",
                "Ijara olib tashlash jarayonida emas yoki allaqachon yakunlangan.",
                status=409,
            )
        await audit_repo.log(
            admin_user.user_id, "webapp_complete_rent_removal", rental["rental_uid"]
        )
        try:
            await safe_send_message(
                bot,
                int(rental["user_id"]),
                f"{ce('hourglass_done')} <b>NFT ijarasi yakunlandi</b>\n\n"
                f"{ce('card')} Buyurtma: <code>{html.escape(str(rental['rental_uid']))}</code>\n"
                f"{ce('diamond')} NFT: <b>{html.escape(str(rental.get('nft_title') or ''))}</b>\n"
                "Keyingi ijara uchun bot katalogidan tanlashingiz mumkin.",
            )
        except Exception:
            pass

    updated = await rent_repo.get_rental(rental_id)
    return web.json_response({"ok": True, "rental": _serialize_rental(updated or rental)})


ADMIN_SETTING_INT_RANGES: dict[str, tuple[int, int]] = {
    "post_star_price_uzs": (100, 1_000_000),
    "min_post_stars": (1, 10_000),
    "stars_uzs_rate": (1, 1_000_000),
    "ton_uzs_rate": (1, 10_000_000),
    "price_markup_percent": (0, 1_000),
    "ref_bonus_amount": (0, 1_000_000),
}

ADMIN_SETTING_BOOL_KEYS = frozenset(
    {"ref_enabled", "auto_price_enabled", "ton_auto_verify"}
)

ADMIN_SETTING_TEXT_KEYS = frozenset(
    {"card_holder", "support_username", "ton_wallet", "rent_ton_wallet"}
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
    _require_admin(request)
    text_service: TextService = request.app["text_service"]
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
    admin_user = _require_admin(request)
    body = await _read_json_body(request)
    values = body.get("values")
    if not isinstance(values, dict) or not values:
        raise ApiError("invalid_payload", "values ob’ekti bo‘lishi kerak.")
    if len(values) > 30:
        raise ApiError("invalid_payload", "Juda ko‘p sozlama yuborildi.")

    text_service: TextService = request.app["text_service"]
    audit_repo: AuditRepository = request.app["audit_repo"]
    updated: dict[str, str] = {}
    for key, raw in values.items():
        clean = _validate_admin_setting(str(key), raw)
        await text_service.set_setting(str(key), clean)
        updated[str(key)] = clean
    await audit_repo.log(
        admin_user.user_id,
        "webapp_update_settings",
        ",".join(sorted(updated.keys())),
    )
    return web.json_response({"ok": True, "updated": updated})


# ---------- ApilarimBot API v2 (/api/v2/*) ----------


def _apilarim(request: web.Request) -> ApilarimService:
    return request.app["apilarim_service"]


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
    if isinstance(result, dict) and result.get("stars"):
        return result
    return resp


# ----- Bot settings-driven pricing (webapp <-> bot consistency) -----

PRICE_UZS_KEYS = frozenset(
    {
        "price_uzs",
        "unit_uzs",
        "daily_uzs",
        "rent_uzs",
        "cost_uzs",
        "min_price_uzs",
        "total_uzs",
        "sale_price_uzs",
    }
)


def _price_markup_factor(text_service: TextService) -> float:
    markup = text_service.get_int_setting("price_markup_percent", 20)
    markup = max(0, min(500, markup))
    return 1.0 + markup / 100.0


def _marked_price(value: Any, factor: float) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    return int(math.ceil(float(value) * factor))


def _scale_price_fields(node: Any, factor: float) -> Any:
    if factor == 1.0:
        return node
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
) -> dict[str, Any] | None:
    """Merge bot admin price settings into the upstream pricing payload."""
    if not isinstance(pricing_data, dict):
        return pricing_data
    data = dict(pricing_data)
    factor = _price_markup_factor(text_service)

    stars = data.get("stars")
    if isinstance(stars, dict):
        stars = dict(stars)
        star_price = text_service.get_int_setting("post_star_price_uzs", 0)
        if star_price > 0:
            stars["unit_uzs"] = star_price
        data["stars"] = stars

    premium = data.get("premium")
    if isinstance(premium, list):
        data["premium"] = [_scale_price_fields(t, factor) for t in premium]

    ton_rate = text_service.get_int_setting("ton_uzs_rate", 0)
    markup_percent = text_service.get_int_setting("price_markup_percent", 20)
    for key in ("nft_rent", "nft_buy"):
        section = data.get(key)
        if isinstance(section, dict):
            section = dict(section)
            if ton_rate > 0:
                section["ton_rate_uzs"] = ton_rate
            section["markup_percent"] = markup_percent
            data[key] = section
    return data


def _marked_upstream(resp: dict[str, Any], text_service: TextService) -> dict[str, Any]:
    """Apply the bot markup to customer-facing UZS prices in an upstream payload."""
    factor = _price_markup_factor(text_service)
    if factor == 1.0 or not isinstance(resp, dict):
        return resp
    return _scale_price_fields(resp, factor)


def _extract_quote_cost(resp: dict[str, Any]) -> int | None:
    """Best-effort extraction of a UZS cost from an upstream quote response."""
    if not isinstance(resp, dict):
        return None
    result = resp.get("result")
    candidates: list[Any] = []
    if isinstance(result, dict):
        quote = result.get("quote")
        if isinstance(quote, dict):
            candidates.extend(
                [quote.get("cost_uzs"), quote.get("total_uzs"), quote.get("rent_uzs")]
            )
        candidates.extend(
            [result.get("cost_uzs"), result.get("total_uzs"), result.get("price_uzs")]
        )
    for value in candidates:
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
        if isinstance(value, str) and value.replace(",", "").replace(" ", "").isdigit():
            return int(value.replace(",", "").replace(" ", ""))
    return None


async def _notify_v2_user(
    app: web.Application, user_id: int, title: str, summary: str
) -> None:
    bot: Bot = app["bot"]
    config: Config = app["config"]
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
    config: Config = app["config"]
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


async def handle_v2_bootstrap(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    apilarim = _apilarim(request)
    user_repo: UserRepository = request.app["user_repo"]
    text_service: TextService = request.app["text_service"]

    user, _ = await user_repo.get_or_create(
        user_id=auth_user.user_id,
        username=auth_user.username,
        full_name=auth_user.full_name,
    )

    pricing_resp, balance_resp, status_resp = await asyncio.gather(
        apilarim.get_pricing(),
        apilarim.get_balance(),
        apilarim.get_services_status(),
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

    theme = resolve_timezone_theme(request.query.get("tz"))
    config: Config = request.app["config"]
    return web.json_response(
        {
            "ok": True,
            "user": {
                "user_id": int(user["user_id"]),
                "username": user.get("username"),
                "full_name": user.get("full_name") or auth_user.full_name,
                "photo_url": auth_user.photo_url,
                "is_premium": bool(auth_user.is_premium),
                "customer_id": f"tg_{auth_user.user_id}",
                "local_balance": round(float(user.get("balance") or 0)),
            },
            "api_balance": balance_resp.get("result") if balance_resp.get("ok") else None,
            "pricing": pricing_data,
            "services": services,
            "theme": theme,
            "bot": await _v2_bot_status(request.app),
        }
    )


async def handle_v2_bot_status(request: web.Request) -> web.Response:
    _authenticate(request)
    return web.json_response({"ok": True, "bot": await _v2_bot_status(request.app)})


async def handle_v2_bot_sync(request: web.Request) -> web.Response:
    _require_admin(request)
    config: Config = request.app["config"]
    bot: Bot = request.app["bot"]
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
                    text="FStars App", web_app=WebAppInfo(url=app_url)
                )
            )
        except Exception as exc:
            logger.warning("v2 bot sync menu button failed: %s", exc)
    return web.json_response({"ok": True, "bot": await _v2_bot_status(request.app)})


async def handle_v2_pricing(request: web.Request) -> web.Response:
    _authenticate(request)
    apilarim = _apilarim(request)
    text_service: TextService = request.app["text_service"]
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
    return web.json_response(
        {"ok": True, "pricing": pricing_data, "services": services}
    )


async def handle_v2_balance(request: web.Request) -> web.Response:
    _authenticate(request)
    return _send_upstream_result(await _apilarim(request).get_balance())


async def handle_v2_get_info(request: web.Request) -> web.Response:
    _authenticate(request)
    body = await _read_json_body(request)
    username = _clean_telegram_username(body.get("username"))
    return _send_upstream_result(await _apilarim(request).get_user_info(username))


def _sale_price_uzs(body: dict[str, Any]) -> float | None:
    raw = body.get("sale_price_uzs")
    if raw in (None, ""):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _idempotency_key(request: web.Request, body: dict[str, Any]) -> str | None:
    return (
        request.headers.get("X-Idempotency-Key")
        or str(body.get("idempotency_key") or "").strip()
        or None
    )


async def handle_v2_stars_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "v2_stars_buy")
    body = await _read_json_body(request)
    username = _clean_telegram_username(body.get("username"))
    amount = parse_positive_int(body.get("amount"), "Stars miqdori", 50, 1_000_000)
    text_service: TextService = request.app["text_service"]
    star_price = text_service.get_int_setting("post_star_price_uzs", 0)
    sale_price = (
        amount * star_price if star_price > 0 else _sale_price_uzs(body)
    )
    data = await _apilarim(request).buy_stars(
        username=username,
        amount=amount,
        sale_price_uzs=sale_price,
        idempotency_key=_idempotency_key(request, body),
    )
    if data.get("ok") and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "Stars yuborildi",
            f"@{username} hisobiga {amount} ⭐ muvaffaqiyatli yuborildi.",
        )
    return _send_upstream_result(data)


async def handle_v2_premium_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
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
    data = await _apilarim(request).buy_premium(
        username=username,
        duration=duration,
        sale_price_uzs=_sale_price_uzs(body),
        idempotency_key=_idempotency_key(request, body),
    )
    if data.get("ok") and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "Telegram Premium faollashtirildi",
            f"@{username} uchun {duration} oylik Premium muvaffaqiyatli yuborildi.",
        )
    return _send_upstream_result(data)


async def handle_v2_gifts(request: web.Request) -> web.Response:
    _authenticate(request)
    text_service: TextService = request.app["text_service"]
    data = await _apilarim(request).get_gifts(request.query.get("refresh") == "1")
    return _send_upstream_result(_marked_upstream(data, text_service))


async def handle_v2_gift_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "v2_gift_buy")
    body = await _read_json_body(request)
    username = _clean_telegram_username(body.get("username"))
    gift_id = str(body.get("gift_id") or "").strip()
    if not gift_id:
        raise ApiError("MISSING_GIFT_ID", "Gift ID tanlanmadi.")
    comment = str(body.get("comment") or "").strip()[:128]
    data = await _apilarim(request).buy_gift(
        username=username,
        gift_id=gift_id,
        comment=comment,
        anonymous=bool(body.get("anonymous")),
        account="user",
        sale_price_uzs=_sale_price_uzs(body),
        idempotency_key=_idempotency_key(request, body),
    )
    if data.get("ok") and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "Gift yuborildi",
            f"@{username} ga sovg‘a muvaffaqiyatli yuborildi.",
        )
    return _send_upstream_result(data)


# NFT Gift Rental (/api/v2/rent/*)
async def handle_v2_rent_collections(request: web.Request) -> web.Response:
    _authenticate(request)
    text_service: TextService = request.app["text_service"]
    data = await _apilarim(request).get_rent_collections(
        request.query.get("refresh") == "1"
    )
    return _send_upstream_result(_marked_upstream(data, text_service))


async def handle_v2_rent_attributes(request: web.Request) -> web.Response:
    _authenticate(request)
    collection_address = str(request.query.get("collection_address") or "").strip()
    if not collection_address:
        raise ApiError("VALIDATION_ERROR", "collection_address parametri kerak.")
    text_service: TextService = request.app["text_service"]
    data = await _apilarim(request).get_rent_attributes(collection_address)
    return _send_upstream_result(_marked_upstream(data, text_service))


async def handle_v2_rent_gifts(request: web.Request) -> web.Response:
    _authenticate(request)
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
    text_service: TextService = request.app["text_service"]
    return _send_upstream_result(_marked_upstream(data, text_service))


async def handle_v2_rent_quote(request: web.Request) -> web.Response:
    _authenticate(request)
    nft_address = str(request.query.get("nft_address") or "").strip()
    days = parse_positive_int(request.query.get("days"), "Ijara muddati", 1, 365)
    if not nft_address:
        raise ApiError("VALIDATION_ERROR", "nft_address parametri kerak.")
    text_service: TextService = request.app["text_service"]
    data = await _apilarim(request).get_rent_quote(nft_address=nft_address, days=days)
    return _send_upstream_result(_marked_upstream(data, text_service))


async def handle_v2_rent_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "v2_rent_buy")
    body = await _read_json_body(request)
    nft_address = str(body.get("nft_address") or "").strip()
    if not nft_address:
        raise ApiError("VALIDATION_ERROR", "nft_address kiritilmadi.")
    days = parse_positive_int(body.get("days"), "Ijara muddati", 1, 365)
    apilarim = _apilarim(request)
    text_service: TextService = request.app["text_service"]
    sale_price = _sale_price_uzs(body)
    if sale_price is None:
        quote_resp = await apilarim.get_rent_quote(
            nft_address=nft_address, days=days
        )
        cost = _extract_quote_cost(quote_resp)
        if cost:
            sale_price = _marked_price(cost, _price_markup_factor(text_service))
    data = await apilarim.buy_rent(
        nft_address=nft_address,
        days=days,
        sale_price_uzs=sale_price,
        idempotency_key=_idempotency_key(request, body),
    )
    if data.get("ok") and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "NFT Gift ijaraga olindi",
            f"{days} kunlik NFT ijara muvaffaqiyatli rasmiylashtirildi.",
        )
    return _send_upstream_result(data)


async def handle_v2_rent_extend(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    _enforce_rate_limit(request, auth_user.user_id, "v2_rent_extend")
    body = await _read_json_body(request)
    nft_address = str(body.get("nft_address") or "").strip()
    order_id = str(body.get("order_id") or "").strip()
    if not nft_address and not order_id:
        raise ApiError("VALIDATION_ERROR", "nft_address yoki order_id kerak.")
    days = parse_positive_int(body.get("days"), "Uzaytirish kunlari", 1, 365)
    data = await _apilarim(request).extend_rent(
        nft_address=nft_address,
        order_id=order_id,
        days=days,
        idempotency_key=_idempotency_key(request, body),
    )
    return _send_upstream_result(data)


async def handle_v2_rent_my(request: web.Request) -> web.Response:
    _authenticate(request)
    return _send_upstream_result(await _apilarim(request).get_my_rentals())


async def handle_v2_rent_tg_connect(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    body = await _read_json_body(request)
    customer_id = str(body.get("customer_id") or f"tg_{auth_user.user_id}").strip()
    return _send_upstream_result(await _apilarim(request).tg_connect(customer_id))


async def handle_v2_rent_tg_status(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    customer_id = str(
        request.query.get("customer_id") or f"tg_{auth_user.user_id}"
    ).strip()
    return _send_upstream_result(await _apilarim(request).tg_status(customer_id))


async def handle_v2_rent_tg_display(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    body = await _read_json_body(request)
    nft_address = str(body.get("nft_address") or "").strip()
    if not nft_address:
        raise ApiError("VALIDATION_ERROR", "nft_address kerak.")
    customer_id = str(body.get("customer_id") or f"tg_{auth_user.user_id}").strip()
    return _send_upstream_result(
        await _apilarim(request).tg_display(nft_address=nft_address, customer_id=customer_id)
    )


async def handle_v2_rent_tg_disconnect(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    body = await _read_json_body(request)
    customer_id = str(body.get("customer_id") or f"tg_{auth_user.user_id}").strip()
    return _send_upstream_result(await _apilarim(request).tg_disconnect(customer_id))


# NFT Gift Sales (/api/v2/nft/*)
async def handle_v2_nft_collections(request: web.Request) -> web.Response:
    _authenticate(request)
    text_service: TextService = request.app["text_service"]
    data = await _apilarim(request).get_nft_collections(
        request.query.get("refresh") == "1"
    )
    return _send_upstream_result(_marked_upstream(data, text_service))


async def handle_v2_nft_gifts(request: web.Request) -> web.Response:
    _authenticate(request)
    q = request.query
    collection_address = str(q.get("collection_address") or "").strip()
    collection_slug = str(q.get("collection_slug") or "").strip()
    search = str(q.get("search") or "").strip()[:64]
    sort_by = str(q.get("sort_by") or "min_bid_asc").strip()
    try:
        limit = min(60, max(1, int(q.get("limit") or 24)))
    except (TypeError, ValueError):
        limit = 24
    cursor = str(q.get("cursor") or "").strip()
    offset_raw = q.get("offset")
    try:
        offset = max(0, int(offset_raw if offset_raw not in (None, "") else (cursor or 0)) or 0)
    except (TypeError, ValueError):
        offset = 0

    apilarim = _apilarim(request)
    text_service: TextService = request.app["text_service"]
    factor = _price_markup_factor(text_service)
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
    markup = float(nft_buy.get("markup_percent") or 5)

    if gifts_resp.get("ok"):
        collections: list[Any] = []
        if collections_resp.get("ok"):
            result = collections_resp.get("result")
            if isinstance(result, dict) and isinstance(result.get("collections"), list):
                collections = result["collections"]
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

    # Graceful fallback when Marketapp Paid Plan is required (402):
    # return live API collections + live Fragment on-sale gift items
    frag_sort = (
        "price_desc"
        if sort_by == "min_bid_desc"
        else "price_asc"
        if sort_by == "min_bid_asc"
        else "default"
    )
    fragment_service: FragmentService = request.app["fragment_service"]
    frag_data = await fragment_service.query_items(
        category="gifts",
        collection=collection_slug or None,
        search=search,
        sort=frag_sort,
        limit=limit,
        offset=offset,
    )
    mapped_items = []
    for it in frag_data.get("items") or []:
        price_uzs = round(float(it.get("price_ton") or 0) * ton_rate * (1 + markup / 100))
        mapped_items.append(
            {
                "id": it.get("id"),
                "nft_name": it.get("title"),
                "collection": it.get("collection"),
                "preview_url": it.get("image_url"),
                "price_ton": it.get("price_ton"),
                "price_uzs": price_uzs,
                "fragment_url": it.get("url"),
                "source": "fragment_preview",
            }
        )
    total = int(frag_data.get("total") or 0)
    next_offset = offset + len(mapped_items)
    next_cursor = str(next_offset) if mapped_items and next_offset < total else ""

    collections = []
    if collections_resp.get("ok"):
        result = collections_resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("collections"), list):
            collections = result["collections"]
    raw = gifts_resp.get("raw") if isinstance(gifts_resp.get("raw"), dict) else {}
    return web.json_response(
        {
            "ok": True,
            "source": "collections_and_fragment",
            "paid_plan_required": gifts_resp.get("code") == "PAID_PLAN_REQUIRED",
            "notice": gifts_resp.get("message") or "",
            "total_on_sale": raw.get("total_on_sale"),
            "collections": collections,
            "fragment_collections": frag_data.get("collections") or [],
            "ton_rate_uzs": ton_rate,
            "markup_percent": markup,
            "result": {
                "items": mapped_items,
                "total": total,
                "cursor": next_cursor,
            },
        }
    )


async def handle_v2_nft_quote(request: web.Request) -> web.Response:
    _authenticate(request)
    nft_address = str(request.query.get("nft_address") or "").strip()
    if not nft_address:
        raise ApiError("VALIDATION_ERROR", "nft_address parametri kerak.")
    text_service: TextService = request.app["text_service"]
    data = await _apilarim(request).get_nft_quote(nft_address)
    return _send_upstream_result(_marked_upstream(data, text_service))


async def handle_v2_nft_buy(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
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
    text_service: TextService = request.app["text_service"]
    sale_price = _sale_price_uzs(body)
    if sale_price is None:
        quote_resp = await apilarim.get_nft_quote(nft_address)
        cost = _extract_quote_cost(quote_resp)
        if cost:
            sale_price = _marked_price(cost, _price_markup_factor(text_service))
    data = await apilarim.buy_nft(
        nft_address=nft_address,
        wallet_address=wallet_address,
        username=username,
        customer_id=f"tg_{auth_user.user_id}",
        sale_price_uzs=sale_price,
        idempotency_key=_idempotency_key(request, body),
    )
    if data.get("ok") and not auth_user.is_dev_fallback:
        await _notify_v2_user(
            request.app,
            auth_user.user_id,
            "NFT Gift sotib olindi",
            "NFT xaridi muvaffaqiyatli amalga oshirildi.",
        )
    return _send_upstream_result(data)


async def handle_v2_nft_my(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    customer_id = str(
        request.query.get("customer_id") or f"tg_{auth_user.user_id}"
    ).strip()
    apilarim = _apilarim(request)
    cust_resp, all_resp = await asyncio.gather(
        apilarim.get_my_nfts(customer_id), apilarim.get_my_nfts("")
    )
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
    return web.json_response(
        {"ok": True, "result": {"items": cust_items if cust_items else all_items}}
    )


async def handle_v2_orders(request: web.Request) -> web.Response:
    auth_user = _authenticate(request)
    try:
        limit = min(100, max(1, int(request.query.get("limit") or 40)))
    except (TypeError, ValueError):
        limit = 40
    apilarim = _apilarim(request)
    orders_resp, rent_my_resp, nft_my_resp = await asyncio.gather(
        apilarim.get_orders(limit),
        apilarim.get_my_rentals(),
        apilarim.get_my_nfts(""),
    )
    orders: list[Any] = []
    if orders_resp.get("ok"):
        result = orders_resp.get("result")
        if isinstance(result, list):
            orders = result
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

    order_repo: OrderRepository = request.app["order_repo"]
    text_service: TextService = request.app["text_service"]
    local_orders = await order_repo.get_user_orders(auth_user.user_id, limit=20)
    return web.json_response(
        {
            "ok": True,
            "orders": orders,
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
    fragment_service: FragmentService,
    rent_repo: NftRentRepository,
    ton_service: TonService,
    apilarim_service: ApilarimService | None = None,
) -> web.Application:
    app = web.Application(
        middlewares=[api_middleware],
        client_max_size=MAX_RECEIPT_BYTES + 1024 * 1024,
    )
    app["config"] = config
    app["db"] = db
    app["user_repo"] = user_repo
    app["product_repo"] = product_repo
    app["order_repo"] = order_repo
    app["audit_repo"] = audit_repo
    app["text_service"] = text_service
    app["gifter_service"] = gifter_service
    app["bot"] = bot
    app["order_service"] = order_service
    app["referral_service"] = referral_service
    app["fragment_service"] = fragment_service
    app["rent_repo"] = rent_repo
    app["ton_service"] = ton_service
    app["apilarim_service"] = apilarim_service or ApilarimService()
    app["started_at"] = time.monotonic()
    app["write_limiter"] = RateLimiter(max_requests=30, window_seconds=60)

    app.router.add_get("/", handle_index)
    app.router.add_get("/app", handle_index)
    app.router.add_get("/health", handle_health)

    app.router.add_get("/api/bootstrap", handle_bootstrap)
    app.router.add_get("/api/catalog", handle_catalog)
    app.router.add_get("/api/fragment", handle_fragment)
    app.router.add_get("/api/orders", handle_list_orders)
    app.router.add_post("/api/orders", handle_create_order)
    app.router.add_post("/api/orders/{order_uid}/pay-balance", handle_pay_order_balance)
    app.router.add_post("/api/orders/{order_uid}/stars-invoice", handle_order_stars_invoice)
    app.router.add_post("/api/orders/{order_uid}/verify-ton", handle_verify_order_ton)
    app.router.add_post("/api/orders/{order_uid}/receipt", handle_upload_receipt)
    app.router.add_post("/api/orders/{order_uid}/cancel", handle_cancel_order)

    app.router.add_get("/api/rentals", handle_list_rentals)
    app.router.add_post("/api/rentals", handle_create_rental)
    app.router.add_post("/api/rentals/{rental_id}/submit-tx", handle_submit_rental_tx)
    app.router.add_post("/api/rentals/{rental_id}/verify-ton", handle_verify_rental_ton)
    app.router.add_post(
        "/api/rentals/{rental_id}/account-link", handle_submit_rental_account_link
    )
    app.router.add_post("/api/rentals/{rental_id}/cancel", handle_cancel_rental)

    app.router.add_get("/api/leaderboard", handle_leaderboard)

    app.router.add_get("/api/admin/overview", handle_admin_overview)
    app.router.add_get("/api/admin/orders", handle_admin_orders)
    app.router.add_post("/api/admin/orders/{order_uid}/{action}", handle_admin_order_action)
    app.router.add_get("/api/admin/users", handle_admin_users)
    app.router.add_get("/api/admin/products", handle_admin_products)
    app.router.add_post("/api/admin/products", handle_admin_product_create)
    app.router.add_post("/api/admin/products/{product_id}/toggle", handle_admin_product_toggle)
    app.router.add_post("/api/admin/products/{product_id}/price", handle_admin_product_price)
    app.router.add_get("/api/admin/rentals", handle_admin_rentals)
    app.router.add_post("/api/admin/rentals/{rental_id}/{action}", handle_admin_rental_action)
    app.router.add_get("/api/admin/nfts", handle_admin_nfts)
    app.router.add_post("/api/admin/nfts", handle_admin_nft_create)
    app.router.add_post("/api/admin/nfts/{nft_id}/toggle", handle_admin_nft_toggle)
    app.router.add_post("/api/admin/nfts/{nft_id}/price", handle_admin_nft_price)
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
