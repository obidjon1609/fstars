import asyncio
from datetime import datetime, timedelta
import html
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
from bot.keyboards.inline import rent_removal_keyboard
from bot.ui.custom_emojis import ce
from bot.ui.telegram_ui import safe_send_message
from config import Config, load_config
from database import (
    AuditRepository,
    DatabaseManager,
    NftRentRepository,
    OrderRepository,
    ProductRepository,
    SettingsRepository,
    TextRepository,
    UserRepository,
)
from services import (
    ApilarimService,
    FragmentService,
    GifterService,
    OrderService,
    PricingService,
    ReferralService,
    TextService,
    TonService,
)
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

    db = DatabaseManager(config.db_path)
    await db.connect()

    user_repo = UserRepository(db)
    rent_repo = NftRentRepository(db)
    product_repo = ProductRepository(db)
    order_repo = OrderRepository(db)
    text_repo = TextRepository(db)
    settings_repo = SettingsRepository(db)
    audit_repo = AuditRepository(db)

    text_service = TextService(text_repo, settings_repo)
    await text_service.refresh()

    gifter_service = GifterService(
        base_url=config.gifter_api_url,
        api_key=config.gifter_api_key,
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
    )
    pricing_service = PricingService(gifter_service, text_service)
    fragment_service = FragmentService()
    ton_service = TonService(
        ton_api_url=config.ton_api_url,
        ton_api_key=config.ton_api_key,
    )
    apilarim_service = ApilarimService(
        base_url=config.apilarim_api_url,
        api_key=config.apilarim_api_key,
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
        ]
    )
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
            fragment_service=fragment_service,
            rent_repo=rent_repo,
            ton_service=ton_service,
            apilarim_service=apilarim_service,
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
                    text="FStars App",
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
            "rent_repo": rent_repo,
            "product_repo": product_repo,
            "order_repo": order_repo,
            "text_repo": text_repo,
            "settings_repo": settings_repo,
            "audit_repo": audit_repo,
            "text_service": text_service,
            "gifter_service": gifter_service,
            "fragment_service": fragment_service,
            "ton_service": ton_service,
            "referral_service": referral_service,
            "order_service": order_service,
            "pricing_service": pricing_service,
        }
    )

    await order_service.resume_pending_polls(bot)
    backup_task = asyncio.create_task(daily_backup_loop(bot, db, config))
    pricing_task = asyncio.create_task(pricing_service.run())
    rent_expiry_task = asyncio.create_task(
        rent_expiry_loop(bot, rent_repo, config)
    )
    try:
        await dp.start_polling(bot)
    finally:
        backup_task.cancel()
        pricing_task.cancel()
        rent_expiry_task.cancel()
        await asyncio.gather(
            backup_task, pricing_task, rent_expiry_task, return_exceptions=True
        )
        await order_service.close()
        await apilarim_service.close()
        await fragment_service.close()
        await ton_service.close()
        await gifter_service.close()
        await stop_server(web_runner)
        await db.close()
        await bot.session.close()


async def rent_expiry_loop(
    bot: Bot, rent_repo: NftRentRepository, config: Config
) -> None:
    logger = logging.getLogger(__name__)
    admin_ids = config.admin_ids or (
        (config.primary_admin_id,) if config.primary_admin_id else ()
    )
    while True:
        await asyncio.sleep(60)
        try:
            due_rentals = await rent_repo.mark_due_rentals_for_removal()
            for rental in due_rentals:
                text = (
                    f"{ce('hourglass_done')} <b>NFT ijara muddati tugadi — Fragment’dan olib tashlang</b>\n\n"
                    f"{ce('card')} Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
                    f"{ce('user')} Foydalanuvchi: <code>{rental['user_id']}</code>\n"
                    f"{ce('diamond')} NFT: <b>{html.escape(rental['nft_title'])}</b>\n"
                    f"{ce('target')} NFT manzili: <code>{html.escape(rental['nft_address'])}</code>\n"
                    f"{ce('key')} Account havolasi: <code>{html.escape(rental['account_link'] or '')}</code>\n"
                    "NFT’ni account’dan olib tashlagach, quyidagi tugmani bosing."
                )
                for admin_id in admin_ids:
                    try:
                        await safe_send_message(
                            bot,
                            admin_id,
                            text,
                            reply_markup=rent_removal_keyboard(int(rental["id"])),
                        )
                    except Exception as exc:
                        logger.warning(
                            "Could not notify admin %s about expired rental %s: %s",
                            admin_id,
                            rental["rental_uid"],
                            exc,
                        )
        except Exception:
            logger.exception("NFT rental expiration processing failed")


if __name__ == "__main__":
    asyncio.run(main())
