"""Serverless runtime: builds services once per instance and serves the bot
webhook, cron endpoints and the Mini App (aiohttp) behind a single ASGI app."""

import asyncio
from datetime import datetime
import hashlib
import hmac
import json
import logging
import os
import tempfile
from typing import Any

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import (
    BotCommand,
    FSInputFile,
    MenuButtonWebApp,
    Update,
    WebAppInfo,
)
from aiohttp import web

from bot.fsm_storage import PostgresStorage
from bot.handlers import get_main_router
from bot.ui.custom_emojis import ce
from config import Config, load_config
from database import (
    AdminRepository,
    AuditRepository,
    ContestRepository,
    DatabaseManager,
    OrderRepository,
    PromotionRepository,
    ProductRepository,
    SettingsRepository,
    SupportTicketRepository,
    TextRepository,
    UserRepository,
)
from services import (
    AdminService,
    ApilarimService,
    GifterService,
    OrderService,
    PricingService,
    ReferralService,
    TextService,
    TonService,
)
from services.pricing_service import sync_star_prices
from webapp.server import create_app

logger = logging.getLogger(__name__)

WEBHOOK_PATH = "/telegram/webhook"
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "transfer-encoding",
    "content-length",
    "content-encoding",
    "host",
}


class Runtime:
    def __init__(self) -> None:
        self.config: Config | None = None
        self.db: DatabaseManager | None = None
        self.bot: Bot | None = None
        self.dp: Dispatcher | None = None
        self.order_service: OrderService | None = None
        self.pricing_service: PricingService | None = None
        self.web_runner: web.AppRunner | None = None
        self.web_port = 0
        self.http: aiohttp.ClientSession | None = None
        self.webhook_secret = ""
        self._lock = asyncio.Lock()

    async def ensure_started(self) -> None:
        if self.web_runner is not None:
            return
        async with self._lock:
            if self.web_runner is None:
                await self._start()

    async def _start(self) -> None:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        )
        config = load_config()
        if not config.bot_token:
            raise RuntimeError("BOT_TOKEN is missing in environment")
        self.config = config
        self.webhook_secret = config.webhook_secret or hashlib.sha256(
            f"fstars-webhook:{config.bot_token}".encode()
        ).hexdigest()[:48]

        db = DatabaseManager(config.database_url)
        await db.connect()
        self.db = db

        user_repo = UserRepository(db)
        product_repo = ProductRepository(db)
        order_repo = OrderRepository(db)
        text_repo = TextRepository(db)
        settings_repo = SettingsRepository(db)
        audit_repo = AuditRepository(db)
        contest_repo = ContestRepository(db)
        promotion_repo = PromotionRepository(db)
        support_ticket_repo = SupportTicketRepository(db)
        admin_repo = AdminRepository(db)

        text_service = TextService(text_repo, settings_repo)
        await text_service.refresh()
        await sync_star_prices(text_service, product_repo)

        admin_service = AdminService(admin_repo, config)
        await admin_service.bootstrap()

        gifter_service = GifterService(
            base_url=config.gifter_api_url, api_key=config.gifter_api_key
        )
        apilarim_service = ApilarimService(
            base_url=config.apilarim_api_url, api_key=config.apilarim_api_key
        )
        referral_service = ReferralService(
            user_repo=user_repo, order_repo=order_repo, text_service=text_service
        )
        order_service = OrderService(
            config=config,
            order_repo=order_repo,
            user_repo=user_repo,
            gifter_service=gifter_service,
            referral_service=referral_service,
            apilarim_service=apilarim_service,
            admin_service=admin_service,
        )
        pricing_service = PricingService(gifter_service, text_service, product_repo)
        ton_service = TonService(
            ton_api_url=config.ton_api_url, ton_api_key=config.ton_api_key
        )
        self.order_service = order_service
        self.pricing_service = pricing_service

        bot = Bot(
            token=config.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        self.bot = bot

        dp = Dispatcher(storage=PostgresStorage(db))
        dp.include_router(get_main_router())
        dp.workflow_data.update(
            {
                "config": config,
                "db": db,
                "user_repo": user_repo,
                "product_repo": product_repo,
                "order_repo": order_repo,
                "text_repo": text_repo,
                "settings_repo": settings_repo,
                "audit_repo": audit_repo,
                "contest_repo": contest_repo,
                "promotion_repo": promotion_repo,
                "support_ticket_repo": support_ticket_repo,
                "text_service": text_service,
                "gifter_service": gifter_service,
                "apilarim_service": apilarim_service,
                "ton_service": ton_service,
                "referral_service": referral_service,
                "order_service": order_service,
                "pricing_service": pricing_service,
                "admin_service": admin_service,
            }
        )
        self.dp = dp

        web_app = create_app(
            config=config,
            db=db,
            user_repo=user_repo,
            product_repo=product_repo,
            order_repo=order_repo,
            audit_repo=audit_repo,
            text_service=text_service,
            gifter_service=gifter_service,
            bot=bot,
            order_service=order_service,
            referral_service=referral_service,
            ton_service=ton_service,
            apilarim_service=apilarim_service,
            admin_service=admin_service,
        )
        runner = web.AppRunner(web_app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, host="127.0.0.1", port=0)
        await site.start()
        sockets = site._server.sockets  # type: ignore[union-attr]
        self.web_port = int(sockets[0].getsockname()[1])
        self.http = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=55), auto_decompress=False
        )

        await self._ensure_webhook()
        self.web_runner = runner

    async def _ensure_webhook(self) -> None:
        assert self.bot and self.config and self.dp
        base = self.config.webapp_url.rstrip("/")
        if not base.startswith("https://"):
            logger.warning("WEBAPP_URL is not https; webhook not configured")
            return
        if base.endswith("/app"):
            base = base[: -len("/app")]
        url = f"{base}{WEBHOOK_PATH}"
        try:
            info = await self.bot.get_webhook_info()
            if info.url == url:
                return
            await self.bot.set_webhook(
                url,
                secret_token=self.webhook_secret,
                allowed_updates=self.dp.resolve_used_update_types(),
            )
            await self.bot.set_my_commands(
                [
                    BotCommand(command="start", description="Botni ishga tushirish"),
                    BotCommand(command="shop", description="FStars WebApp do‘koni"),
                    BotCommand(command="app", description="FStars Mini App"),
                    BotCommand(command="orders", description="Buyurtmalarim"),
                    BotCommand(command="help", description="Yordam"),
                    BotCommand(command="support", description="Qo‘llab-quvvatlash"),
                    BotCommand(command="promo", description="Promo kod"),
                    BotCommand(command="loyalty", description="Sodiqlik darajasi"),
                ]
            )
            await self.bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Market", web_app=WebAppInfo(url=f"{base}/app")
                )
            )
            logger.info("Webhook configured: %s", url)
        except Exception as exc:
            logger.warning("Could not configure webhook: %s", exc)

    async def handle_webhook(self, headers: dict[str, str], body: bytes) -> int:
        provided = headers.get("x-telegram-bot-api-secret-token", "")
        if not hmac.compare_digest(provided, self.webhook_secret):
            return 403
        assert self.bot and self.dp
        try:
            update = Update.model_validate(json.loads(body), context={"bot": self.bot})
            await self.dp.feed_update(self.bot, update)
        except Exception:
            logger.exception("Webhook update failed")
        return 200

    async def handle_webhook_status(self, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
        assert self.config and self.bot
        secret = self.config.cron_secret
        provided = headers.get("authorization", "")
        if not secret or not hmac.compare_digest(provided, f"Bearer {secret}"):
            return 401, {"ok": False, "error": "unauthorized"}
        base = self.config.webapp_url.rstrip("/")
        if base.endswith("/app"):
            base = base[: -len("/app")]
        expected_url = f"{base}{WEBHOOK_PATH}"
        try:
            info = await self.bot.get_webhook_info()
        except Exception as exc:
            logger.warning("Webhook status failed: %s", exc)
            return 502, {"ok": False, "error": "telegram_unreachable"}
        last_error = (
            info.last_error_date.isoformat() if info.last_error_date else None
        )
        return 200, {
            "ok": True,
            "configured": bool(info.url),
            "url_matches": info.url == expected_url,
            "expected_url": expected_url,
            "current_url": info.url,
            "pending_update_count": info.pending_update_count,
            "last_error_date": last_error,
            "last_error_message": info.last_error_message,
            "max_connections": info.max_connections,
            "allowed_updates": info.allowed_updates,
        }

    async def handle_cron(self, path: str, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
        assert self.config and self.bot and self.order_service and self.pricing_service
        secret = self.config.cron_secret
        provided = headers.get("authorization", "")
        if not secret or not hmac.compare_digest(provided, f"Bearer {secret}"):
            return 401, {"ok": False, "error": "unauthorized"}
        if path.endswith("/tick"):
            finished = await self.order_service.check_pending_orders(self.bot)
            try:
                await self.pricing_service.sync_stars_price()
            except Exception:
                logger.exception("Stars price sync failed")
            return 200, {"ok": True, "finished_orders": finished}
        if path.endswith("/backup"):
            await self._send_backup()
            return 200, {"ok": True}
        return 404, {"ok": False, "error": "not_found"}

    async def _send_backup(self) -> None:
        assert self.db and self.bot and self.config
        if not self.config.primary_admin_id:
            return
        tmp_path = os.path.join(tempfile.gettempdir(), "fstars_daily.json")
        try:
            await self.db.create_backup_snapshot(tmp_path)
            await self.bot.send_document(
                self.config.primary_admin_id,
                FSInputFile(tmp_path, filename="bot_daily_backup.json"),
                caption=f"{ce('inbox')} Kunlik avtomatik baza nusxasi ({datetime.now().strftime('%Y-%m-%d')})",
            )
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    async def proxy(self, method: str, raw_path: str, query: str, headers: list[tuple[str, str]], body: bytes):
        assert self.http
        url = f"http://127.0.0.1:{self.web_port}{raw_path}" + (f"?{query}" if query else "")
        fwd = {k: v for k, v in headers if k.lower() not in HOP_BY_HOP}
        async with self.http.request(
            method, url, headers=fwd, data=body or None, allow_redirects=False
        ) as resp:
            payload = await resp.read()
            out = [
                (k, v) for k, v in resp.headers.items() if k.lower() not in HOP_BY_HOP
            ]
            return resp.status, out, payload


runtime = Runtime()
