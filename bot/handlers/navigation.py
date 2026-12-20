from aiogram import Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.filters import DynamicButtonFilter
from bot.handlers.catalog_flow import _open_catalog
from bot.keyboards.inline import (
    admin_hub_keyboard,
    apilarim_nft_menu_keyboard,
    webapp_inline_keyboard,
)
from bot.keyboards.reply import (
    cancel_keyboard,
    main_menu_keyboard,
)
from bot.states import PostStarsState, TopupState
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce, rich_ce
from bot.ui.rich_views import (
    build_help_rich_message,
    build_panel_rich_message,
    build_welcome_rich_message,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer
from config import Config
from database.repositories import OrderRepository, ProductRepository, UserRepository
from services.admin_service import AdminService
from services.apilarim_service import ApilarimService
from services.channel_service import (
    CHECK_CALLBACK,
    get_required_channels,
    invalidate_member_cache,
    is_channel_member,
    normalize_channel_ref,
    take_deferred_update,
)
from services.pricing_service import getStarsPrice
from services.text_service import TextService

router = Router()

DEEP_LINK_SECTIONS: dict[str, tuple[str, str]] = {
    "premium": ("premium", "catalog_choose_premium"),
    "smm": ("smm", "catalog_choose_stars"),
    "stars": ("stars", "catalog_choose_stars"),
}


@router.callback_query(F.data == CHECK_CALLBACK)
async def handle_channel_check(
    callback: CallbackQuery,
    config: Config,
    text_service: TextService,
    dispatcher: Dispatcher,
) -> None:
    channels = get_required_channels(config, text_service)
    if not channels:
        await callback.answer("Kanal sozlanmagan.", show_alert=True)
        return
    invalidate_member_cache(callback.from_user.id)
    unjoined = []
    for channel in channels:
        channel_ref = normalize_channel_ref(channel["ref"])
        if channel_ref is None or not await is_channel_member(
            callback.bot, channel_ref, callback.from_user.id
        ):
            unjoined.append(channel["title"])
    if unjoined:
        await callback.answer(
            f"A'zo bo'lmagan kanallar: {', '.join(unjoined)[:180]}",
            show_alert=True,
        )
        return
    await callback.answer("✅ A'zolik tasdiqlandi!")
    if callback.message:
        fallback = (
            f"{ce('check')} <b>Kanal a'zoligi tasdiqlandi!</b>\n\n"
            "Endi botdan bemalol foydalanishingiz mumkin."
        )
        await send_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "Kanal a'zoligi tasdiqlandi",
                "check",
                paragraphs=[
                    "Tabriklaymiz! Endi botdan bemalol foydalanishingiz mumkin.",
                    "Kerakli xizmatni pastdagi menyudan tanlang.",
                ],
                footer=[rich_ce("sparkle"), " FStars jamoasi sizni kutmoqda"],
            ),
            fallback_html=fallback,
        )
    deferred_update = take_deferred_update(callback.from_user.id)
    if deferred_update is not None:
        await dispatcher.feed_update(callback.bot, deferred_update)


@router.message(Command("shop", "app"))
async def handle_open_webapp(message: Message, config: Config) -> None:
    if not config.webapp_url.startswith("https://"):
        await safe_answer(
            message,
            f"{ce('warning')} <code>WEBAPP_URL</code> sozlanmagan (HTTPS manzil kerak).\n"
            "Railway/server muhitida <code>WEBAPP_URL=https://your-domain</code> kiriting.",
        )
        return
    fallback = (
        f"{ce('rocket')} <b>FStars Ultimate WebApp</b>\n\n"
        f"{ce('star')} Stars • {ce('diamond')} Premium • {ce('chart_up')} SMM • {ce('gift')} Gift & NFT\n"
        "Quyidagi tugma orqali Mini App’ni oching:"
    )
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "FStars Ultimate WebApp",
            "rocket",
            kv=[
                ("Stars", "Postga va hisobga xarid"),
                ("Premium", "Rasmiy obuna paketlari"),
                ("SMM", "Katalog orqali buyurtmalar"),
                ("Gift & NFT", "Sovg‘alar va NFT ijarasi"),
            ],
            paragraphs=["Quyidagi tugma orqali Mini App’ni oching:"],
            footer=[rich_ce("sparkle"), " Tez, qulay va jonli narxlar"],
        ),
        fallback_html=fallback,
        reply_markup=webapp_inline_keyboard(config.webapp_url),
    )


@router.message(Command("help"))
async def handle_help(message: Message, text_service: TextService) -> None:
    fallback = (
        f"{ce('question')} <b>FStars yordam markazi</b>\n\n"
        "Menyu orqali xizmat tanlang. Buyurtmalar: /orders\n"
        "Promo kod: /promo\nSodiqlik: /loyalty\nQo‘llab-quvvatlash: /support"
    )
    await send_rich_or_fallback(
        message,
        build_help_rich_message(),
        fallback_html=fallback,
        reply_markup=main_menu_keyboard(text_service),
    )


@router.message(CommandStart())
async def handle_start(
    message: Message,
    state: FSMContext,
    config: Config,
    user_repo: UserRepository,
    product_repo: ProductRepository,
    text_service: TextService,
    apilarim_service: ApilarimService,
) -> None:
    await state.clear()
    referrer_id = None
    deep_link = ""
    if message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) > 1:
            arg = parts[1].strip()
            if arg.startswith("ref_") and arg[4:].isdigit():
                referrer_id = int(arg[4:])
            else:
                deep_link = arg
    user, _ = await user_repo.get_or_create(
        user_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
        referrer_id=referrer_id,
    )

    if deep_link:
        handled = await _dispatch_deep_link(
            message, state, deep_link, product_repo, text_service, apilarim_service
        )
        if handled:
            return

    full_name = str(user.get("full_name") or message.from_user.full_name)
    welcome = text_service.get_text("welcome_message", full_name=full_name)
    rich_msg = build_welcome_rich_message(
        full_name=full_name,
        welcome_html=welcome,
        stars_price=getStarsPrice(text_service),
        min_stars=text_service.get_int_setting("min_post_stars", 1),
    )
    await send_rich_or_fallback(
        message,
        rich_msg,
        fallback_html=welcome,
        reply_markup=main_menu_keyboard(text_service),
        message_effect_id=EFFECT_CELEBRATION,
    )


async def _dispatch_deep_link(
    message: Message,
    state: FSMContext,
    deep_link: str,
    product_repo: ProductRepository,
    text_service: TextService,
    apilarim_service: ApilarimService,
) -> bool:
    if deep_link == "gift":
        from bot.handlers.gift_flow import _open_gift_catalog

        await _open_gift_catalog(message, state, apilarim_service, text_service)
        return True
    if deep_link in DEEP_LINK_SECTIONS:
        category, prompt_key = DEEP_LINK_SECTIONS[deep_link]
        await _open_catalog(
            message, state, category, prompt_key, product_repo, text_service
        )
        return True
    if deep_link == "poststars":
        await state.set_state(PostStarsState.waiting_for_link)
        prompt_html = text_service.get_text("post_stars_ask_link")
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                "Postga stars yuborish",
                "star",
                paragraphs=[
                    "Ommaviy Telegram kanal yoki guruh postining havolasini yuboring:",
                    "Masalan: https://t.me/channel/123",
                ],
                footer=[rich_ce("hourglass"), " Havola qabul qilinmoqda"],
            ),
            fallback_html=prompt_html,
            reply_markup=cancel_keyboard(text_service),
        )
        return True
    if deep_link in {"topup", "pay", "balance"}:
        await state.set_state(TopupState.waiting_for_amount)
        prompt_html = text_service.get_text("topup_ask_amount")
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                "Hisobni to‘ldirish",
                "card",
                paragraphs=[
                    "To‘ldirmoqchi bo‘lgan summani so‘mda kiriting (minimal 1 000 so‘m):",
                ],
                footer=[rich_ce("hourglass"), " Summa kutilmoqda"],
            ),
            fallback_html=prompt_html,
            reply_markup=cancel_keyboard(text_service),
        )
        return True
    if deep_link == "nft":
        rent_on = text_service.get_setting("apilarim_rent_enabled", "1") == "1"
        buy_on = text_service.get_setting("apilarim_nft_enabled", "1") == "1"
        if not (rent_on or buy_on):
            await send_rich_or_fallback(
                message,
                build_panel_rich_message(
                    "NFT xizmatlari o‘chirilgan",
                    "warning",
                    paragraphs=["NFT ijarasi va sotib olish hozircha mavjud emas."],
                    footer=[rich_ce("sparkle"), " Boshqa xizmatlardan foydalaning"],
                ),
                fallback_html=f"{ce('warning')} NFT xizmatlari hozircha o‘chirilgan.",
                reply_markup=main_menu_keyboard(text_service),
            )
            return True
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                "NFT bo‘limi",
                "diamond",
                kv=[
                    ("Ijara", "tc:// ko‘rsatish bilan kunlik"),
                    ("Sotib olish", "TON yoki username orqali"),
                ],
                paragraphs=["Kerakli rejimni tanlang:"],
                footer=[rich_ce("sparkle"), " NFT katalogi ochilmoqda"],
            ),
            fallback_html=(
                f"{ce('diamond')} <b>NFT bo‘limi</b>\n\n"
                "NFT'larni ijaraga oling yoki sotib oling:"
            ),
            reply_markup=apilarim_nft_menu_keyboard(),
        )
        return True
    return False


@router.message(DynamicButtonFilter("btn_cancel"))
async def handle_cancel(
    message: Message,
    state: FSMContext,
    config: Config,
    order_repo: OrderRepository,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    current_state = await state.get_state()
    data = await state.get_data()
    is_admin_state = bool(
        current_state
        and current_state.startswith("AdminState:")
        and message.from_user
        and await admin_service.is_admin(message.from_user.id)
    )
    order_uid = data.get("order_uid")
    if order_uid and message.from_user:
        await order_repo.cancel_pending_order(str(order_uid), message.from_user.id)
    await state.clear()
    markup = admin_hub_keyboard() if is_admin_state else main_menu_keyboard(text_service)
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "Amal bekor qilindi",
            "cross",
            paragraphs=["Joriy amaliyot to‘xtatildi. Kerakli bo‘limni qayta tanlang."],
            footer=[rich_ce("sparkle"), " Menyu tayyor"],
        ),
        fallback_html=f"{ce('cross')} Amal bekor qilindi.",
        reply_markup=markup,
    )
