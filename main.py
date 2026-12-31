import asyncio
from datetime import datetime, timedelta
import logging
from logging.handlers import RotatingFileHandler
import os
import tempfile
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, FSInputFile, MenuButtonWebApp, WebAppInfo
from bot.handlers import get_main_router
from bot.ui.custom_emojis import ce
from config import Config, load_config
from database.volume_start import protect_volume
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
from services import rental_display
from webapp.server import create_app, start_server, stop_server


def setup_logging() -> None:
    os.makedirs("logs", exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    file_handler = RotatingFileHandler(
        "logs/bot.log", maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if not root_logger.handlers:
        root_logger.addHandler(file_handler)
        root_logger.addHandler(stream_handler)


async def daily_backup_loop(
    bot: Bot, db: DatabaseManager, config: Config
) -> None:
    logger = logging.getLogger(__name__)
    while True:
        now = datetime.now()
        next_midnight = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        sleep_seconds = max(1.0, (next_midnight - now).total_seconds())
        await asyncio.sleep(sleep_seconds)
        if not config.primary_admin_id:
            continue
        tmp_path = os.path.join(
            tempfile.gettempdir(), f"fstars_daily_{os.getpid()}.db"
        )
        try:
            await db.create_backup_snapshot(tmp_path)
            await bot.send_document(
                config.primary_admin_id,
                FSInputFile(tmp_path, filename="bot_daily_backup.db"),
                caption=f"{ce('inbox')} Kunlik avtomatik baza nusxasi ({datetime.now().strftime('%Y-%m-%d')})",
            )
        except Exception as exc:
            logger.error("Daily backup failed: %s", exc)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


async def main() -> None:
    setup_logging()
    config = load_config()
    if not config.bot_token:
        raise RuntimeError("BOT_TOKEN is missing in environment")

    await protect_volume(config)
    db = DatabaseManager(config.db_path)
    await db.connect()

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
        base_url=config.gifter_api_url,
        api_key=config.gifter_api_key,
    )
    apilarim_service = ApilarimService(
        base_url=config.apilarim_api_url,
        api_key=config.apilarim_api_key,
    )
    referral_service = ReferralService(
        user_repo=user_repo,
        order_repo=order_repo,
        text_service=text_service,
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
    pricing_service = PricingService(gifter_service, text_service, product_repo, apilarim_service)
    ton_service = TonService(
        ton_api_url=config.ton_api_url,
        ton_api_key=config.ton_api_key,
    )

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    await bot.set_my_commands(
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
    if await user_repo.count_users() == 0:
        fresh_notice = (
            f"{ce('warning')} <b>Diqqat: baza bo‘sh ko‘rinadi.</b>\n\n"
            "So‘nggi yangilanishdan keyin eski ma‘lumotlar tiklanmagan bo‘lishi mumkin.\n"
            "Tiklash uchun menga oxirgi <code>bot_daily_backup.db</code> faylini yuboring — "
            "baza avtomatik tiklanadi."
        )
        for admin_id in await admin_service.admin_ids():
            try:
                await bot.send_message(admin_id, fresh_notice)
            except Exception:
                pass
    web_runner = await start_server(
        create_app(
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
        ),
        config,
    )
    if config.webapp_url.startswith("https://"):
        try:
            app_url = (
                config.webapp_url
                if config.webapp_url.endswith("/app")
                else f"{config.webapp_url.rstrip('/')}/app"
            )
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Market",
                    web_app=WebAppInfo(url=app_url),
                )
            )
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Could not set Mini App menu button: %s", exc
            )
    dp = Dispatcher(storage=MemoryStorage())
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

    await order_service.resume_pending_polls(bot)
    rental_task = asyncio.create_task(rental_display.run(db, apilarim_service))
    backup_task = asyncio.create_task(daily_backup_loop(bot, db, config))
    pricing_task = asyncio.create_task(pricing_service.run())
    try:
        await bot.delete_webhook()
        await dp.start_polling(bot)
    finally:
        rental_task.cancel()
        backup_task.cancel()
        pricing_task.cancel()
        await asyncio.gather(backup_task, pricing_task, rental_task, return_exceptions=True)
        await order_service.close()
        await apilarim_service.close()
        await ton_service.close()
        await gifter_service.close()
        await stop_server(web_runner)
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
