from aiogram import Router
from services.channel_service import RequiredChannelMiddleware
from bot.handlers.admin_managers import router as admin_managers_router
from bot.handlers.admin_panel import router as admin_router
from bot.handlers.apilarim_flow import router as apilarim_router
from bot.handlers.catalog_flow import router as catalog_router
from bot.handlers.contest import router as contest_router
from bot.handlers.db_restore import router as db_restore_router
from bot.handlers.gift_flow import router as gift_router
from bot.handlers.moderation import router as moderation_router
from bot.handlers.navigation import router as navigation_router
from bot.handlers.payment_handlers import router as payment_router
from bot.handlers.post_stars_flow import router as post_stars_router
from bot.handlers.promotions import router as promotions_router
from bot.handlers.topup_flow import router as topup_router
from bot.handlers.user_menu import router as user_menu_router
from bot.handlers.widget_handlers import router as widget_router
from bot.handlers.receipt_handlers import router as receipt_router
from bot.handlers.support import router as support_router


def get_main_router() -> Router:
    root = Router()
    root.include_router(navigation_router)
    root.include_router(widget_router)
    root.include_router(payment_router)
    root.include_router(db_restore_router)
    root.include_router(receipt_router)
    root.include_router(admin_managers_router)
    root.include_router(admin_router)
    root.include_router(moderation_router)
    root.include_router(post_stars_router)
    root.include_router(catalog_router)
    root.include_router(gift_router)
    root.include_router(topup_router)
    root.include_router(apilarim_router)
    root.include_router(user_menu_router)
    root.include_router(contest_router)
    root.include_router(support_router)
    root.include_router(promotions_router)
    channel_middleware = RequiredChannelMiddleware()
    root.message.middleware(channel_middleware)
    root.callback_query.middleware(channel_middleware)
    return root
