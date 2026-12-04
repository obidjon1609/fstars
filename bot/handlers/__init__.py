from aiogram import Router
from bot.handlers.admin_panel import router as admin_router
from bot.handlers.catalog_flow import router as catalog_router
from bot.handlers.moderation import router as moderation_router
from bot.handlers.post_stars_flow import router as post_stars_router
from bot.handlers.rent_admin import router as rent_admin_router
from bot.handlers.rent_flow import router as rent_router
from bot.handlers.topup_flow import router as topup_router
from bot.handlers.user_menu import router as user_menu_router


def get_main_router() -> Router:
    root = Router()
    root.include_router(admin_router)
    root.include_router(rent_admin_router)
    root.include_router(moderation_router)
    root.include_router(post_stars_router)
    root.include_router(catalog_router)
    root.include_router(topup_router)
    root.include_router(rent_router)
    root.include_router(user_menu_router)
    return root
