import hashlib
import hmac
import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from aiogram import Bot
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
from services.rent_utils import format_ton
from services.text_service import TextService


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
) -> web.Application:
    app = web.Application(middlewares=[cors_middleware])
    frag = fragment_service or FragmentService()

    def _auth_user(request: web.Request) -> dict[str, Any] | None:
        init_data = request.headers.get("X-Telegram-Init-Data", "")
        verified = verify_telegram_init_data(init_data, config.bot_token)
        if verified and isinstance(verified.get("user"), dict):
            return verified["user"]
        return None

    async def index_handler(_request: web.Request) -> web.Response:
        target = STATIC_DIR / "index.html"
        if target.exists():
            return web.FileResponse(target)
        return web.FileResponse(WEBAPP_DIR / "index.html")

    async def fragment_page_handler(_request: web.Request) -> web.Response:
        return web.FileResponse(WEBAPP_DIR / "index.html")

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
        for cat in ("gift", "premium", "stars"):
            products.extend(await product_repo.get_by_category(cat, active_only=True))
        return web.json_response({"ok": True, "products": products})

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
        body = await request.json()
        product_id = int(body.get("product_id", 0))
        target = str(body.get("target", "")).strip()
        product = await product_repo.get_by_id(product_id)
        if not product or not int(product["is_active"]):
            return web.json_response({"ok": False, "error": "Mahsulot topilmadi"}, status=404)
        if not target:
            return web.json_response({"ok": False, "error": "Manzilni kiriting"}, status=400)
        order_uid = OrderService.generate_order_uid()
        order = await order_repo.create_order(
            order_uid=order_uid,
            user_id=int(tg_user["id"]),
            order_type=str(product["category"]),
            target=target,
            quantity=1,
            amount_uzs=int(product["price_uzs"]),
            payment_method="p2p_card",
            status="pending",
        )
        return web.json_response(
            {
                "ok": True,
                "order": order,
                "payment": {
                    "card_number": text_service.get_setting("card_number"),
                    "card_holder": text_service.get_setting("card_holder"),
                },
            }
        )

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

    app.router.add_get("/", index_handler)
    app.router.add_get("/webapp", fragment_page_handler)
    app.router.add_get("/fragment", fragment_page_handler)
    app.router.add_get("/api/health", health_handler)
    app.router.add_get("/api/me", me_handler)
    app.router.add_get("/api/catalog", catalog_handler)
    app.router.add_get("/api/orders", orders_list_handler)
    app.router.add_post("/api/orders", create_order_handler)
    app.router.add_post("/api/orders/{uid}/cancel", cancel_order_handler)
    app.router.add_get("/api/admin/overview", admin_overview_handler)
    app.router.add_get("/api/admin/orders", admin_orders_handler)
    app.router.add_post("/api/admin/orders/{uid}/status", admin_order_status_handler)
    app.router.add_get("/api/fragment/nfts", fragment_nfts_handler)
    app.router.add_get("/api/fragment/collections", fragment_collections_handler)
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
