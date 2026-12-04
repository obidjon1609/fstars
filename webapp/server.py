from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram import Bot

from config import Config
from database.repositories import (
    AuditRepository,
    OrderRepository,
    ProductRepository,
    UserRepository,
)
from bot.keyboards.inline import payment_keyboard
from bot.ui.telegram_ui import safe_send_message
from services.order_service import OrderService
from services.referral_service import ReferralService
from services.text_service import TextService


logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).with_name("static")
ALLOWED_STATUSES = {
    "pending",
    "processing",
    "completed",
    "rejected",
    "cancelled",
    "review",
    "partial",
    "api_failed",
}


class WebAppAuthError(ValueError):
    pass


def validate_telegram_init_data(
    init_data: str, bot_token: str, max_age: int = 86_400
) -> dict[str, str]:
    """Validate Telegram.WebApp.initData using Telegram's HMAC protocol."""
    if not init_data or not bot_token:
        raise WebAppAuthError("Telegram init data is missing")

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", "")
    if not received_hash:
        raise WebAppAuthError("Telegram init data hash is missing")

    check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(pairs.items())
    )
    secret_key = hmac.new(
        bot_token.encode("utf-8"), b"WebAppData", hashlib.sha256
    ).digest()
    expected_hash = hmac.new(
        secret_key, check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_hash, received_hash):
        raise WebAppAuthError("Telegram init data signature is invalid")

    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError as exc:
        raise WebAppAuthError("Telegram auth date is invalid") from exc
    if auth_date <= 0 or time.time() - auth_date > max_age:
        raise WebAppAuthError("Telegram init data has expired")

    return pairs


def _json_error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"ok": False, "error": message}, status=status)


def _public_product(product: dict) -> dict:
    return {
        "id": int(product["id"]),
        "category": str(product["category"]),
        "title": str(product["title"]),
        "price_uzs": int(product["price_uzs"]),
        "api_code": product.get("api_code"),
    }


def _public_order(order: dict) -> dict:
    result = {
        "order_uid": str(order["order_uid"]),
        "order_type": str(order["order_type"]),
        "target": str(order["target"]),
        "quantity": int(order.get("quantity") or 1),
        "amount_uzs": int(order["amount_uzs"]),
        "payment_method": str(order["payment_method"]),
        "status": str(order["status"]),
        "created_at": str(order.get("created_at") or ""),
    }
    if "user_id" in order:
        result["user_id"] = int(order["user_id"])
    if "username" in order:
        result["username"] = order.get("username")
    if "full_name" in order:
        result["full_name"] = order.get("full_name")
    return result


class MiniAppServer:
    def __init__(
        self,
        config: Config,
        user_repo: UserRepository,
        product_repo: ProductRepository,
        order_repo: OrderRepository,
        audit_repo: AuditRepository,
        text_service: TextService,
        bot: Bot,
        order_service: OrderService,
        referral_service: ReferralService,
    ) -> None:
        self.config = config
        self.user_repo = user_repo
        self.product_repo = product_repo
        self.order_repo = order_repo
        self.audit_repo = audit_repo
        self.text_service = text_service
        self.bot = bot
        self.order_service = order_service
        self.referral_service = referral_service

    async def authenticate(self, request: web.Request) -> tuple[dict, dict]:
        raw = request.headers.get("X-Telegram-Init-Data", "")
        try:
            values = validate_telegram_init_data(raw, self.config.bot_token)
            telegram_user = json.loads(values.get("user", "{}"))
            user_id = int(telegram_user["id"])
        except (WebAppAuthError, ValueError, TypeError, json.JSONDecodeError, KeyError) as exc:
            raise web.HTTPUnauthorized(
                text=json.dumps({"ok": False, "error": str(exc)}),
                content_type="application/json",
            ) from exc

        full_name = " ".join(
            part
            for part in (
                str(telegram_user.get("first_name", "")).strip(),
                str(telegram_user.get("last_name", "")).strip(),
            )
            if part
        ) or str(user_id)
        user, _ = await self.user_repo.get_or_create(
            user_id=user_id,
            username=telegram_user.get("username"),
            full_name=full_name,
        )
        return user, telegram_user

    async def _auth(self, request: web.Request) -> dict:
        user, _ = await self.authenticate(request)
        return user

    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "service": "fstars", "time": int(time.time())})

    async def index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def me(self, request: web.Request) -> web.Response:
        user = await self._auth(request)
        return web.json_response(
            {
                "ok": True,
                "user": {
                    "user_id": int(user["user_id"]),
                    "username": user.get("username"),
                    "full_name": user.get("full_name"),
                    "balance": round(float(user.get("balance", 0))),
                    "total_spent": round(float(user.get("total_spent", 0))),
                    "referrals_count": int(user.get("referrals_count", 0)),
                    "is_admin": int(user["user_id"]) in self.config.admin_ids,
                },
            }
        )

    async def catalog(self, request: web.Request) -> web.Response:
        await self._auth(request)
        products = await self.product_repo.get_active_catalog()
        return web.json_response({"ok": True, "products": [_public_product(p) for p in products]})

    async def orders(self, request: web.Request) -> web.Response:
        user = await self._auth(request)
        orders = await self.order_repo.get_user_orders(int(user["user_id"]), limit=50)
        return web.json_response({"ok": True, "orders": [_public_order(o) for o in orders]})

    async def create_order(self, request: web.Request) -> web.Response:
        user = await self._auth(request)
        try:
            payload = await request.json()
            product_id = int(payload.get("product_id"))
            target = str(payload.get("target", "")).strip()
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            return _json_error(f"Invalid request: {exc}")

        product = await self.product_repo.get_by_id(product_id)
        if not product or not int(product.get("is_active", 0)):
            return _json_error("Mahsulot topilmadi yoki faol emas", 404)
        if not target or len(target) > 100:
            return _json_error("Qabul qiluvchi username yoki ID kiriting")
        if target.startswith("@"):
            cleaned = target[1:]
            if not cleaned.replace("_", "").isalnum() or not 4 <= len(cleaned) <= 32:
                return _json_error("Telegram username noto'g'ri")

        order_uid = OrderService.generate_order_uid()
        order = await self.order_repo.create_order(
            order_uid=order_uid,
            user_id=int(user["user_id"]),
            order_type=str(product["category"]),
            target=target if target.startswith("@") or target.startswith("ID:") else f"@{target}",
            quantity=1,
            amount_uzs=int(product["price_uzs"]),
            payment_method="p2p_card",
            status="pending",
        )
        card_number = self.text_service.get_setting("card_number", "")
        card_holder = self.text_service.get_setting("card_holder", "")
        has_balance = float(user.get("balance", 0)) >= int(product["price_uzs"])
        await safe_send_message(
            self.bot,
            int(user["user_id"]),
            "🧾 <b>WebApp buyurtmangiz yaratildi</b>\n\n"
            f"Buyurtma: <code>{order_uid}</code>\n"
            f"Xizmat: <b>{product['title']}</b>\n"
            f"Qabul qiluvchi: <code>{order['target']}</code>\n"
            f"Summa: <b>{int(product['price_uzs']):,} so'm</b>\n\n"
            f"Karta: <code>{card_number}</code>\n"
            f"Karta egasi: {card_holder}\n\n"
            "To'lovdan keyin chekni shu chatga rasm yoki PDF qilib yuboring.",
            reply_markup=payment_keyboard(order_uid, card_number, has_balance),
        )
        return web.json_response(
            {
                "ok": True,
                "order": _public_order(order),
                "payment": {
                    "card_number": self.text_service.get_setting("card_number", ""),
                    "card_holder": self.text_service.get_setting("card_holder", ""),
                    "note": "To'lov chekini yuborish uchun botdagi buyurtma xabaridan foydalaning.",
                },
            },
            status=201,
        )

    async def cancel_order(self, request: web.Request) -> web.Response:
        user = await self._auth(request)
        order_uid = request.match_info["order_uid"]
        changed = await self.order_repo.cancel_pending_order(
            order_uid, int(user["user_id"])
        )
        if not changed:
            return _json_error("Buyurtmani bekor qilib bo'lmaydi", 409)
        return web.json_response({"ok": True})

    async def admin_overview(self, request: web.Request) -> web.Response:
        user = await self._auth(request)
        if int(user["user_id"]) not in self.config.admin_ids:
            return _json_error("Admin huquqi kerak", 403)
        stats = await self.order_repo.get_stats()
        return web.json_response(
            {
                "ok": True,
                "stats": stats,
                "users": await self.user_repo.count_users(),
                "statuses": await self.order_repo.get_status_counts(),
            }
        )

    async def admin_orders(self, request: web.Request) -> web.Response:
        user = await self._auth(request)
        if int(user["user_id"]) not in self.config.admin_ids:
            return _json_error("Admin huquqi kerak", 403)
        status = request.query.get("status") or None
        if status and status not in ALLOWED_STATUSES:
            return _json_error("Noto'g'ri status")
        orders = await self.order_repo.get_admin_orders(status=status, limit=100)
        return web.json_response({"ok": True, "orders": [_public_order(o) for o in orders]})

    async def admin_users(self, request: web.Request) -> web.Response:
        user = await self._auth(request)
        if int(user["user_id"]) not in self.config.admin_ids:
            return _json_error("Admin huquqi kerak", 403)
        users = await self.user_repo.search(request.query.get("q", ""), limit=50)
        return web.json_response(
            {
                "ok": True,
                "users": [
                    {
                        "user_id": int(item["user_id"]),
                        "username": item.get("username"),
                        "full_name": item.get("full_name"),
                        "balance": round(float(item.get("balance", 0))),
                        "total_spent": round(float(item.get("total_spent", 0))),
                        "created_at": str(item.get("created_at") or ""),
                    }
                    for item in users
                ],
            }
        )

    async def admin_update_order(self, request: web.Request) -> web.Response:
        user = await self._auth(request)
        admin_id = int(user["user_id"])
        if admin_id not in self.config.admin_ids:
            return _json_error("Admin huquqi kerak", 403)
        try:
            payload = await request.json()
            status = str(payload.get("status", ""))
        except (json.JSONDecodeError, TypeError) as exc:
            return _json_error(f"Invalid request: {exc}")
        if status not in ALLOWED_STATUSES:
            return _json_error("Noto'g'ri status")
        order_uid = request.match_info["order_uid"]
        order = await self.order_repo.get_by_uid(order_uid)
        if not order:
            return _json_error("Buyurtma topilmadi", 404)
        if status not in {"processing", "completed", "rejected"}:
            return _json_error("Bu status WebApp orqali o'zgartirilmaydi", 409)

        async with self.order_service.moderation_lock:
            if status == "rejected":
                if order["status"] not in {"pending", "processing", "review"}:
                    return _json_error("Bu buyurtmani rad etib bo'lmaydi", 409)
                await self.order_repo.update_status(
                    order_uid, "rejected", processed_by=admin_id
                )
                await safe_send_message(
                    self.bot,
                    int(order["user_id"]),
                    f"❌ <b>Buyurtma rad etildi</b>\n\nBuyurtma: <code>{order_uid}</code>",
                )
            elif status == "processing":
                if order["order_type"] in {"topup", "post_stars"}:
                    return _json_error(
                        "Top-up va Post Stars buyurtmalarini botdagi moderation oqimi orqali tasdiqlang",
                        409,
                    )
                if not await self.order_repo.claim_pending_order(order_uid, admin_id):
                    return _json_error("Buyurtma pending holatida emas", 409)
                await self.user_repo.add_total_spent(
                    int(order["user_id"]), float(order["amount_uzs"])
                )
                await safe_send_message(
                    self.bot,
                    int(order["user_id"]),
                    f"✅ <b>To'lov tasdiqlandi</b>\n\nBuyurtma: <code>{order_uid}</code>\n⏳ Buyurtma bajarilmoqda.",
                )
            else:
                if order["order_type"] == "post_stars":
                    return _json_error(
                        "Post Stars buyurtmasini botdagi moderation oqimi orqali yakunlang",
                        409,
                    )
                if order["order_type"] == "topup":
                    if order["status"] not in {"pending", "processing"}:
                        return _json_error("Top-up holatini o'zgartirib bo'lmaydi", 409)
                    await self.user_repo.credit_balance(
                        int(order["user_id"]), float(order["amount_uzs"])
                    )
                    await self.order_repo.update_status(
                        order_uid, "completed", processed_by=admin_id
                    )
                    await self.referral_service.award_bonus_for_order(
                        self.bot, int(order["user_id"]), int(order["amount_uzs"])
                    )
                else:
                    if not await self.order_repo.complete_processing_order(
                        order_uid, admin_id
                    ):
                        return _json_error("Buyurtma processing holatida emas", 409)
                    await self.referral_service.award_bonus_for_order(
                        self.bot, int(order["user_id"]), int(order["amount_uzs"])
                    )
                await safe_send_message(
                    self.bot,
                    int(order["user_id"]),
                    f"🎉 <b>Buyurtmangiz bajarildi!</b>\n\nBuyurtma: <code>{order_uid}</code>",
                )
        await self.audit_repo.log(admin_id, "webapp_update_order", f"{order_uid}:{status}")
        updated = await self.order_repo.get_by_uid(order_uid)
        return web.json_response({"ok": True, "order": _public_order(updated or order)})


def create_app(
    config: Config,
    user_repo: UserRepository,
    product_repo: ProductRepository,
    order_repo: OrderRepository,
    audit_repo: AuditRepository,
    text_service: TextService,
    bot: Bot,
    order_service: OrderService,
    referral_service: ReferralService,
) -> web.Application:
    server = MiniAppServer(
        config,
        user_repo,
        product_repo,
        order_repo,
        audit_repo,
        text_service,
        bot,
        order_service,
        referral_service,
    )
    app = web.Application()
    app["server"] = server
    app.router.add_get("/", server.index)
    app.router.add_get("/webapp", server.index)
    app.router.add_get("/health", server.health)
    app.router.add_get("/api/health", server.health)
    app.router.add_get("/api/me", server.me)
    app.router.add_get("/api/catalog", server.catalog)
    app.router.add_get("/api/orders", server.orders)
    app.router.add_post("/api/orders", server.create_order)
    app.router.add_post("/api/orders/{order_uid}/cancel", server.cancel_order)
    app.router.add_get("/api/admin/overview", server.admin_overview)
    app.router.add_get("/api/admin/orders", server.admin_orders)
    app.router.add_get("/api/admin/users", server.admin_users)
    app.router.add_post("/api/admin/orders/{order_uid}/status", server.admin_update_order)
    app.router.add_static("/assets/", STATIC_DIR, show_index=False)
    return app


async def start_server(app: web.Application, config: Config) -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, config.webapp_host, config.webapp_port)
    await site.start()
    logger.info("Mini App server listening on %s:%s", config.webapp_host, config.webapp_port)
    return runner


async def stop_server(runner: web.AppRunner | None) -> None:
    if runner is not None:
        await runner.cleanup()
