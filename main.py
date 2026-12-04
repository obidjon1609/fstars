import asyncio
from datetime import datetime, timedelta
import html
import logging
from logging.handlers import RotatingFileHandler
import os
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import FSInputFile
from bot.handlers import get_main_router
from bot.keyboards.inline import rent_removal_keyboard
from config import Config, load_config
from database import (
    AuditRepository,
    DatabaseManager,
    OrderRepository,
    NftRentRepository,
    ProductRepository,
    SettingsRepository,
    TextRepository,
    UserRepository,
)
from services import (
    GifterService,
    OrderService,
    PricingService,
    ReferralService,
    TextService,
)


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


async def daily_backup_loop(bot: Bot, config: Config) -> None:
    logger = logging.getLogger(__name__)
    while True:
        now = datetime.now()
        next_midnight = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        sleep_seconds = max(1.0, (next_midnight - now).total_seconds())
        await asyncio.sleep(sleep_seconds)
        try:
            if os.path.exists(config.db_path):
                await bot.send_document(
                    config.primary_admin_id,
                    FSInputFile(config.db_path),
                    caption=f"🗄 Kunlik avtomatik baza nusxasi ({datetime.now().strftime('%Y-%m-%d')})",
                )
        except Exception as exc:
            logger.error("Daily backup failed: %s", exc)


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

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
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
            "referral_service": referral_service,
            "order_service": order_service,
            "pricing_service": pricing_service,
        }
    )

    backup_task = asyncio.create_task(daily_backup_loop(bot, config))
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
        await gifter_service.close()
        await db.close()
        await bot.session.close()


async def rent_expiry_loop(
    bot: Bot, rent_repo: NftRentRepository, config: Config
) -> None:
    logger = logging.getLogger(__name__)
    while True:
        await asyncio.sleep(60)
        try:
            due_rentals = await rent_repo.mark_due_rentals_for_removal()
            for rental in due_rentals:
                text = (
                    "⌛ <b>NFT ijara muddati tugadi — Fragment’dan olib tashlang</b>\n\n"
                    f"Buyurtma: <code>{html.escape(rental['rental_uid'])}</code>\n"
                    f"Foydalanuvchi: <code>{rental['user_id']}</code>\n"
                    f"NFT: <b>{html.escape(rental['nft_title'])}</b>\n"
                    f"NFT manzili: <code>{html.escape(rental['nft_address'])}</code>\n"
                    f"Account havolasi: <code>{html.escape(rental['account_link'] or '')}</code>\n"
                    "NFT’ni account’dan olib tashlagach, quyidagi tugmani bosing."
                )
                for admin_id in config.admin_ids or (config.primary_admin_id,):
                    try:
                        await bot.send_message(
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
