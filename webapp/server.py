import asyncio
import hashlib
import hmac
import json
import logging
import aiohttp
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from aiogram import Bot
from aiogram.types import LabeledPrice
from aiohttp import web

from config import Config
from database.repositories import (
    AuditRepository,
    NftRentRepository,
    OrderRepository,
    ProductRepository,
    UserRepository,
)
from services.fragment_service import FragmentItem, FragmentService
from services.order_service import OrderService
from services.referral_service import ReferralService
from services.rent_utils import format_ton, is_valid_tx_reference
from services.text_service import TextService
from services.ton_service import (
    TonService,
    build_ton_transfer_link,
    uzs_to_nano_ton,
    uzs_to_stars,
)


logger = logging.getLogger(__name__)
WEBAPP_DIR = Path(__file__).resolve().parent
STATIC_DIR = WEBAPP_DIR / "static"


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict[str, Any] | None:
    if not init_data or not bot_token:
        return None
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret_key = hmac.new(
            b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
        ).digest()
        computed_hash = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(computed_hash, received_hash):
            return None
        user_raw = parsed.get("user")
        if user_raw:
            parsed["user"] = json.loads(user_raw)
        return parsed
    except Exception:
        return None


@web.middleware
async def cors_middleware(
    request: web.Request, handler: Any
) -> web.StreamResponse:
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data"
    return resp


def create_app(
    *,
    config: Config,
    user_repo: UserRepository,
    product_repo: ProductRepository,
    order_repo: OrderRepository,
    audit_repo: AuditRepository,
    text_service: TextService,
    bot: Bot,
    order_service: OrderService,
    referral_service: ReferralService,
    fragment_service: FragmentService | None = None,
    rent_repo: NftRentRepository | None = None,
    ton_service: TonService | None = None,
) -> web.Application:
    app = web.Application(middlewares=[cors_middleware])
    frag = fragment_service or FragmentService()
    ton = ton_service or TonService()

    def _auth_user(request: web.Request) -> dict[str, Any] | None:
        init_data = request.headers.get("X-Telegram-Init-Data", "")
        verified = verify_telegram_init_data(init_data, config.bot_token)
        if verified and isinstance(verified.get("user"), dict):
            return verified["user"]
        return None

    async def index_handler(_request: web.Request) -> web.Response:
        target = STATIC_DIR / "index.html"
        if target.exists():
            resp = web.FileResponse(target)
        else:
            resp = web.FileResponse(WEBAPP_DIR / "index.html")
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return resp

    async def fragment_page_handler(_request: web.Request) -> web.Response:
        return await index_handler(_request)

    async def health_handler(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def me_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        uid = int(tg_user["id"])
        full_name = " ".join(
            part for part in (tg_user.get("first_name"), tg_user.get("last_name")) if part
        ) or f"User {uid}"
        user, _ = await user_repo.get_or_create(
            user_id=uid, username=tg_user.get("username"), full_name=full_name
        )
        return web.json_response(
            {
                "ok": True,
                "user": {
                    **user,
                    "is_admin": uid in config.admin_ids,
                },
            }
        )

    async def catalog_handler(_request: web.Request) -> web.Response:
        products: list[dict[str, Any]] = []
        for cat in ("gift", "premium", "stars", "smm"):
            products.extend(await product_repo.get_by_category(cat, active_only=True))
        return web.json_response(
            {
                "ok": True,
                "products": products,
                "settings": {
                    "post_star_price_uzs": text_service.get_int_setting("post_star_price_uzs", 250),
                    "min_post_stars": text_service.get_int_setting("min_post_stars", 1),
                    "stars_uzs_rate": text_service.get_int_setting("stars_uzs_rate", 250),
                    "ton_uzs_rate": text_service.get_int_setting("ton_uzs_rate", 35000),
                    "card_number": text_service.get_setting("card_number"),
                    "card_holder": text_service.get_setting("card_holder"),
                    "ton_wallet": text_service.get_setting("ton_wallet")
                    or text_service.get_setting("rent_ton_wallet"),
                },
            }
        )

    async def orders_list_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        orders = await order_repo.get_user_orders(int(tg_user["id"]), limit=30)
        return web.json_response({"ok": True, "orders": orders})

    async def create_order_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        uid = int(tg_user["id"])
        body = await request.json()
        order_type = str(body.get("order_type") or "").strip()
        payment_method = str(body.get("payment_method") or "p2p_card").strip()
        if payment_method == "telegram_stars":
            payment_method = "stars"
        if payment_method not in {"p2p_card", "balance", "stars", "ton"}:
            return web.json_response({"ok": False, "error": "To'lov usuli noto'g'ri"}, status=400)

        quantity = 1
        target = str(body.get("target", "")).strip()
        if order_type == "post_stars":
            quantity = int(body.get("quantity", 0))
            min_stars = text_service.get_int_setting("min_post_stars", 1)
            if quantity < min_stars or quantity > 1_000_000:
                return web.json_response({"ok": False, "error": "Stars miqdori noto‘g‘ri"}, status=400)
            if not target.startswith("http"):
                return web.json_response({"ok": False, "error": "Post havolasi noto‘g‘ri"}, status=400)
            amount_uzs = quantity * text_service.get_int_setting("post_star_price_uzs", 250)
        elif order_type == "topup":
            amount_uzs = int(body.get("amount_uzs", 0))
            if amount_uzs < 1000 or amount_uzs > 1_000_000_000:
                return web.json_response({"ok": False, "error": "Minimal summa 1 000 so‘m"}, status=400)
            target = "balance"
            if payment_method == "balance":
                payment_method = "p2p_card"
        else:
            product_id = int(body.get("product_id", 0))
            product = await product_repo.get_by_id(product_id)
            if not product or not int(product["is_active"]):
                return web.json_response({"ok": False, "error": "Mahsulot topilmadi"}, status=404)
            if not target:
                return web.json_response({"ok": False, "error": "Manzilni kiriting"}, status=400)
            order_type = str(product["category"])
            amount_uzs = int(product["price_uzs"])

        order_uid = OrderService.generate_order_uid()
        order = await order_repo.create_order(
            order_uid=order_uid,
            user_id=uid,
            order_type=order_type,
            target=target,
            quantity=quantity,
            amount_uzs=amount_uzs,
            payment_method=payment_method,
            status="pending",
        )

        if payment_method == "balance":
            paid = await user_repo.pay_order_from_balance(order_uid, uid, amount_uzs)
            if not paid:
                await order_repo.update_status(order_uid, "cancelled")
                return web.json_response(
                    {"ok": False, "error": "Balansingizda mablag‘ yetarli emas"}, status=400
                )
            if order_type == "post_stars":
                await order_service.execute_post_stars_order(bot, order)
            order = await order_repo.get_by_uid(order_uid) or order
            return web.json_response({"ok": True, "order": order, "paid": True})

        if payment_method == "stars":
            rate = text_service.get_int_setting("stars_uzs_rate", 250)
            stars_amount = uzs_to_stars(amount_uzs, rate)
            invoice_link = await bot.create_invoice_link(
                title=f"Buyurtma {order_uid}",
                description=f"{order_type} | {amount_uzs:,} so‘m",
                payload=f"order:{order_uid}",
                provider_token="",
                currency="XTR",
                prices=[LabeledPrice(label="Telegram Stars", amount=stars_amount)],
            )
            return web.json_response(
                {"ok": True, "order": order, "stars_amount": stars_amount, "invoice_link": invoice_link}
            )

        if payment_method == "ton":
            wallet = (
                text_service.get_setting("ton_wallet")
                or text_service.get_setting("rent_ton_wallet")
                or ""
            ).strip()
            if not wallet:
                return web.json_response({"ok": False, "error": "TON hamyon sozlanmagan"}, status=400)
            ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
            amount_nano = uzs_to_nano_ton(amount_uzs, ton_rate)
            ton_url = build_ton_transfer_link(wallet, amount_nano, order_uid)
            return web.json_response(
                {
                    "ok": True,
                    "order": order,
                    "ton": {
                        "wallet": wallet,
                        "amount_nano": amount_nano,
                        "amount_ton": format_ton(amount_nano),
                        "comment": order_uid,
                        "url": ton_url,
                    },
                }
            )

        return web.json_response(
            {
                "ok": True,
                "order": order,
                "payment": {
                    "method": "p2p_card",
                    "card_number": text_service.get_setting("card_number"),
                    "card_holder": text_service.get_setting("card_holder"),
                },
            }
        )

    async def verify_ton_order_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        uid = int(tg_user["id"])
        order_uid = request.match_info["uid"]
        order = await order_repo.get_by_uid(order_uid)
        if not order or int(order["user_id"]) != uid:
            return web.json_response({"ok": False, "error": "Buyurtma topilmadi"}, status=404)
        if order["status"] != "pending":
            return web.json_response({"ok": True, "paid": True, "order": order})
        wallet = (
            text_service.get_setting("ton_wallet")
            or text_service.get_setting("rent_ton_wallet")
            or ""
        ).strip()
        if not wallet:
            return web.json_response({"ok": False, "error": "TON hamyon sozlanmagan"}, status=400)
        ton_rate = text_service.get_int_setting("ton_uzs_rate", 35000)
        amount_nano = uzs_to_nano_ton(int(order["amount_uzs"]), ton_rate)
        tx_hash = await ton.find_matching_payment(wallet, amount_nano, order_uid)
        if not tx_hash:
            return web.json_response(
                {"ok": False, "error": "Tranzaksiya hali tarmoqda ko‘rinmadi"}
            )
        new_status = "completed" if order["order_type"] == "topup" else "processing"
        ok = await order_repo.mark_paid_external(order_uid, "ton", tx_hash, new_status=new_status)
        if not ok:
            return web.json_response({"ok": False, "error": "Tranzaksiya allaqachon ishlatilgan"}, status=409)
        if order["order_type"] == "topup":
            await user_repo.credit_balance(uid, float(order["amount_uzs"]))
            await referral_service.award_bonus_for_order(bot, uid, int(order["amount_uzs"]))
        else:
            await user_repo.add_total_spent(uid, float(order["amount_uzs"]))
            if order["order_type"] == "post_stars":
                await order_service.execute_post_stars_order(bot, order)
        updated = await order_repo.get_by_uid(order_uid) or order
        return web.json_response({"ok": True, "paid": True, "order": updated})

    async def cancel_order_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        order_uid = request.match_info["uid"]
        ok = await order_repo.cancel_pending_order(order_uid, int(tg_user["id"]))
        if not ok:
            return web.json_response(
                {"ok": False, "error": "Buyurtmani bekor qilib bo'lmaydi"}, status=400
            )
        return web.json_response({"ok": True})

    async def ton_verify_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        order_uid = request.match_info["uid"]
        order = await order_repo.get_by_uid(order_uid)
        if not order or int(order["user_id"]) != int(tg_user["id"]):
            return web.json_response({"ok": False, "error": "Buyurtma topilmadi"}, status=404)
        if order["payment_method"] != "ton":
            return web.json_response({"ok": False, "error": "Bu TON buyurtmasi emas"}, status=400)
        if order["status"] in {"processing", "completed"}:
            return web.json_response({"ok": True, "status": order["status"]})
        wallet = text_service.get_setting("ton_wallet").strip()
        if not wallet:
            return web.json_response({"ok": False, "error": "TON wallet hali sozlanmagan"}, status=503)
        rate = max(1, text_service.get_int_setting("ton_uzs_rate", 35000))
        expected_nano = int(round(int(order["amount_uzs"]) / rate * 1_000_000_000))
        headers = {"Accept": "application/json"}
        if config.ton_api_key:
            headers["Authorization"] = f"Bearer {config.ton_api_key}"
        url = f"{config.ton_api_url}/blockchain/accounts/{wallet}/transactions?limit=100"
        try:
            timeout = aiohttp.ClientTimeout(total=12)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, headers=headers) as response:
                    if response.status != 200:
                        return web.json_response({"ok": False, "error": "TON provider javob bermadi"}, status=502)
                    payload = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return web.json_response({"ok": False, "error": "TON tekshiruv vaqtincha ishlamadi"}, status=502)
        for tx in payload.get("transactions", []):
            incoming = tx.get("in_msg") or {}
            comment = str(incoming.get("message") or "")
            decoded = incoming.get("decoded_body") or {}
            comment = comment or str(decoded.get("comment") or decoded.get("text") or "")
            if order_uid not in comment:
                continue
            try:
                value = int(incoming.get("value") or 0)
            except (TypeError, ValueError):
                value = 0
            if value < expected_nano:
                continue
            tx_hash = str(tx.get("hash") or tx.get("transaction_id", {}).get("hash") or "")
            if not tx_hash:
                continue
            if await order_repo.mark_paid_external(order_uid, "ton", tx_hash):
                await audit_repo.log(int(tg_user["id"]), "ton_payment_verified", order_uid)
            return web.json_response({"ok": True, "status": "processing", "tx": tx_hash})
        return web.json_response({"ok": True, "status": "pending"})

    async def admin_overview_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user or int(tg_user["id"]) not in config.admin_ids:
            return web.json_response({"ok": False, "error": "Forbidden"}, status=403)
        users = await user_repo.count_users()
        stats = await order_repo.get_stats()
        return web.json_response({"ok": True, "users": users, "stats": stats})

    async def admin_orders_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user or int(tg_user["id"]) not in config.admin_ids:
            return web.json_response({"ok": False, "error": "Forbidden"}, status=403)
        status_filter = request.query.get("status", "").strip()
        conn = order_repo.db.get_connection()
        if status_filter:
            cursor = await conn.execute(
                """
                SELECT o.*, u.full_name FROM orders o
                LEFT JOIN users u ON u.user_id = o.user_id
                WHERE o.status = ? ORDER BY o.rowid DESC LIMIT 50
                """,
                (status_filter,),
            )
        else:
            cursor = await conn.execute(
                """
                SELECT o.*, u.full_name FROM orders o
                LEFT JOIN users u ON u.user_id = o.user_id
                ORDER BY o.rowid DESC LIMIT 50
                """
            )
        rows = [dict(r) for r in await cursor.fetchall()]
        return web.json_response({"ok": True, "orders": rows})

    async def admin_order_status_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user or int(tg_user["id"]) not in config.admin_ids:
            return web.json_response({"ok": False, "error": "Forbidden"}, status=403)
        order_uid = request.match_info["uid"]
        body = await request.json()
        new_status = str(body.get("status", "")).strip()
        if new_status not in {"processing", "completed", "rejected"}:
            return web.json_response({"ok": False, "error": "Invalid status"}, status=400)
        admin_id = int(tg_user["id"])
        await order_repo.update_status(order_uid, new_status, processed_by=admin_id)
        await audit_repo.log(admin_id, f"webapp_order_{new_status}", order_uid)
        if new_status == "completed":
            order = await order_repo.get_by_uid(order_uid)
            if order:
                await referral_service.award_bonus_for_order(
                    bot, int(order["user_id"]), int(order["amount_uzs"])
                )
        return web.json_response({"ok": True})

    async def admin_products_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user or int(tg_user["id"]) not in config.admin_ids:
            return web.json_response({"ok": False, "error": "Forbidden"}, status=403)
        return web.json_response({"ok": True, "products": await product_repo.get_active_catalog()})

    async def admin_product_toggle_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user or int(tg_user["id"]) not in config.admin_ids:
            return web.json_response({"ok": False, "error": "Forbidden"}, status=403)
        product_id = int(request.match_info["id"])
        active = await product_repo.toggle_active(product_id)
        await audit_repo.log(int(tg_user["id"]), "webapp_product_toggle", f"{product_id}:{active}")
        return web.json_response({"ok": True, "is_active": active})

    async def admin_settings_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user or int(tg_user["id"]) not in config.admin_ids:
            return web.json_response({"ok": False, "error": "Forbidden"}, status=403)
        if request.method == "GET":
            return web.json_response({"ok": True, "settings": await text_service.settings_repo.get_all()})
        body = await request.json()
        key, value = str(body.get("key", "")), str(body.get("value", ""))
        allowed = {"card_number", "card_holder", "support_username", "ton_wallet", "ton_uzs_rate", "stars_uzs_rate", "ton_auto_verify"}
        if key not in allowed or not value.strip():
            return web.json_response({"ok": False, "error": "Sozlama ruxsat etilmagan"}, status=400)
        await text_service.set_setting(key, value.strip())
        await audit_repo.log(int(tg_user["id"]), "webapp_setting_update", key)
        return web.json_response({"ok": True})

    async def fragment_nfts_handler(request: web.Request) -> web.Response:
        category = request.query.get("category", "all")
        collection = request.query.get("collection", "all")
        search = request.query.get("q", "")
        sort = request.query.get("sort", "default")
        try:
            limit = min(100, max(1, int(request.query.get("limit", "40"))))
            offset = max(0, int(request.query.get("offset", "0")))
        except ValueError:
            limit, offset = 40, 0

        extra_items: list[FragmentItem] = []
        if rent_repo is not None:
            rent_rows = await rent_repo.get_nfts(active_only=True)
            extra_items = [
                FragmentItem(
                    id=f"rent:{row['id']}",
                    category="rent",
                    title=str(row["title"]),
                    subtitle="Botda kunlik ijara",
                    price_ton=float(row["daily_price_nano"]) / 1_000_000_000,
                    price_label=f"{format_ton(int(row['daily_price_nano']))} TON/kun",
                    url=f"https://tonviewer.com/{row['nft_address']}",
                )
                for row in rent_rows
            ]
        data = await frag.query_items(
            category=category,
            collection=collection,
            search=search,
            sort=sort,
            limit=limit,
            offset=offset,
            extra_items=extra_items,
        )
        return web.json_response(data)

    async def fragment_collections_handler(_request: web.Request) -> web.Response:
        cols = await frag.get_collections()
        return web.json_response({"ok": True, "collections": cols})

    async def create_rental_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user or rent_repo is None:
            return web.json_response({"ok": False, "error": "Ijara mavjud emas"}, status=401)
        body = await request.json()
        try:
            nft_id = int(body.get("nft_id", 0))
            days = int(body.get("days", 1))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "NFT yoki muddat noto'g'ri"}, status=400)
        if not 1 <= days <= 365:
            return web.json_response({"ok": False, "error": "Muddat 1–365 kun bo'lishi kerak"}, status=400)
        wallet = (
            text_service.get_setting("rent_ton_wallet")
            or text_service.get_setting("ton_wallet")
            or ""
        ).strip()
        nft = await rent_repo.get_nft(nft_id)
        if not nft or not int(nft["is_active"]):
            return web.json_response({"ok": False, "error": "NFT hozir mavjud emas"}, status=404)
        amount_nano = int(nft["daily_price_nano"]) * days
        rental = await rent_repo.create_rental(
            rental_uid=OrderService.generate_order_uid(),
            user_id=int(tg_user["id"]),
            nft_id=nft_id,
            duration_days=days,
            amount_nano=amount_nano,
            wallet_address=wallet,
        )
        if not rental:
            return web.json_response({"ok": False, "error": "NFT band yoki sizda yakunlanmagan ijara bor"}, status=409)
        comment = str(rental["rental_uid"])
        return web.json_response({
            "ok": True,
            "rental": rental,
            "payment": {
                "wallet": wallet,
                "comment": comment,
                "amount_ton": format_ton(amount_nano),
                "url": build_ton_transfer_link(wallet, amount_nano, comment),
            },
        })

    async def submit_rental_payment_handler(request: web.Request) -> web.Response:
        tg_user = _auth_user(request)
        if not tg_user or rent_repo is None:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        body = await request.json()
        tx = str(body.get("tx", "")).strip()
        if not is_valid_tx_reference(tx):
            return web.json_response({"ok": False, "error": "TON tranzaksiya havolasi yoki hash noto'g'ri"}, status=400)
        try:
            rental_id = int(request.match_info["id"])
        except ValueError:
            return web.json_response({"ok": False, "error": "Ijara topilmadi"}, status=404)
        rental = await rent_repo.get_rental(rental_id)
        if not rental or int(rental["user_id"]) != int(tg_user["id"]):
            return web.json_response({"ok": False, "error": "Ijara topilmadi"}, status=404)
        if not await rent_repo.submit_payment_tx(rental_id, int(tg_user["id"]), tx):
            return web.json_response({"ok": False, "error": "Ijara holati o'zgargan yoki tranzaksiya ishlatilgan"}, status=409)
        return web.json_response({"ok": True, "status": "awaiting_review"})

    app.router.add_get("/", index_handler)
    app.router.add_get("/app", index_handler)
    app.router.add_get("/webapp", fragment_page_handler)
    app.router.add_get("/fragment", fragment_page_handler)
    app.router.add_get("/api/health", health_handler)
    app.router.add_get("/api/me", me_handler)
    app.router.add_get("/api/catalog", catalog_handler)
    app.router.add_get("/api/orders", orders_list_handler)
    app.router.add_post("/api/orders", create_order_handler)
    app.router.add_post("/api/orders/{uid}/verify-ton", verify_ton_order_handler)
    app.router.add_post("/api/orders/{uid}/cancel", cancel_order_handler)
    app.router.add_post("/api/orders/{uid}/ton-verify", ton_verify_handler)
    app.router.add_get("/api/admin/overview", admin_overview_handler)
    app.router.add_get("/api/admin/orders", admin_orders_handler)
    app.router.add_post("/api/admin/orders/{uid}/status", admin_order_status_handler)
    app.router.add_get("/api/admin/products", admin_products_handler)
    app.router.add_post("/api/admin/products/{id}/toggle", admin_product_toggle_handler)
    app.router.add_get("/api/admin/settings", admin_settings_handler)
    app.router.add_post("/api/admin/settings", admin_settings_handler)
    app.router.add_get("/api/fragment/nfts", fragment_nfts_handler)
    app.router.add_get("/api/fragment/collections", fragment_collections_handler)
    app.router.add_post("/api/rentals", create_rental_handler)
    app.router.add_post("/api/rentals/{id}/payment", submit_rental_payment_handler)
    if STATIC_DIR.exists():
        app.router.add_static("/assets", STATIC_DIR)
    return app


async def start_server(app: web.Application, config: Config) -> web.AppRunner:
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, config.webapp_host, config.webapp_port)
    await site.start()
    logger.info(
        "WebApp server listening on http://%s:%s", config.webapp_host, config.webapp_port
    )
    return runner


async def stop_server(runner: web.AppRunner | None) -> None:
    if runner is not None:
        await runner.cleanup()
