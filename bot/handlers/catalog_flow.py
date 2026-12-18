import re
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from bot.filters import DynamicButtonFilter
from bot.handlers.moderation import submit_receipt_to_admins
from bot.keyboards.inline import payment_keyboard
from bot.keyboards.reply import (
    main_menu_keyboard,
    products_reply_keyboard,
    target_keyboard,
)
from bot.states import CatalogOrderState
from bot.ui.custom_emojis import ce, rich_ce
from bot.ui.rich_views import (
    build_invoice_rich_message,
    build_panel_rich_message,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer
from config import Config
from database.db import LEGACY_DEFAULT_BOT_TEXTS
from database.repositories import OrderRepository, ProductRepository, UserRepository
from services.admin_service import AdminService
from services.log_service import log_order_created
from services.order_service import OrderService
from services.pricing_service import getStarsPrice, stars_product_count
from services.text_service import TextService
from services.ton_service import uzs_to_stars


router = Router()
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{4,32}$")


async def _open_catalog(
    message: Message,
    state: FSMContext,
    category: str,
    prompt_key: str,
    product_repo: ProductRepository,
    text_service: TextService,
) -> None:
    products = await product_repo.get_by_category(category, active_only=True)
    if category == "stars":
        unit_price = getStarsPrice(text_service)
        products = [
            {
                **product,
                "price_uzs": stars_product_count(product) * unit_price,
            }
            for product in products
            if stars_product_count(product)
        ]
    prompt_html = text_service.get_text(prompt_key)
    titles = {
        "premium": "Telegram Premium tariflari",
        "stars": "Hisobga Stars paketlari",
        "gift": "Telegram Giftlar katalogi",
    }
    icons = {"premium": "diamond", "stars": "star", "gift": "gift"}
    title = titles.get(category, "Katalog")
    icon = icons.get(category, "gift")
    if not products:
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                title,
                "warning",
                paragraphs=["Hozircha ushbu bo‘limda faol mahsulotlar mavjud emas."],
                footer=[rich_ce("sparkle"), " Boshqa bo‘limni tanlang"],
            ),
            fallback_html=(
                f"{ce('warning')} Hozircha ushbu bo‘limda faol mahsulotlar mavjud emas."
            ),
            reply_markup=main_menu_keyboard(text_service),
        )
        return
    await state.update_data(category=category)
    await state.set_state(CatalogOrderState.choosing_product)
    kv = [
        (str(product["title"]), f"{int(product['price_uzs']):,} so‘m")
        for product in products
    ]
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            title,
            icon,
            kv=kv,
            paragraphs=["Kerakli mahsulotni pastdagi tugmalardan tanlang:"],
            footer=[rich_ce("hourglass"), " Tanlov kutilmoqda"],
        ),
        fallback_html=prompt_html,
        reply_markup=products_reply_keyboard(products, text_service),
    )


@router.message(DynamicButtonFilter("btn_premium"))
async def open_premium_catalog(
    message: Message,
    state: FSMContext,
    product_repo: ProductRepository,
    text_service: TextService,
) -> None:
    await _open_catalog(
        message, state, "premium", "catalog_choose_premium", product_repo, text_service
    )


@router.message(Command("smm"))
async def open_smm_catalog(
    message: Message,
    state: FSMContext,
    product_repo: ProductRepository,
    text_service: TextService,
) -> None:
    await _open_catalog(
        message, state, "smm", "catalog_choose_stars", product_repo, text_service
    )


@router.message(DynamicButtonFilter("btn_stars_account"))
async def open_stars_catalog(
    message: Message,
    state: FSMContext,
    product_repo: ProductRepository,
    text_service: TextService,
) -> None:
    await _open_catalog(
        message, state, "stars", "catalog_choose_stars", product_repo, text_service
    )


@router.message(CatalogOrderState.choosing_product, F.text, ~F.text.startswith("/"))
async def process_product_choice(
    message: Message,
    state: FSMContext,
    product_repo: ProductRepository,
    text_service: TextService,
) -> None:
    data = await state.get_data()
    category = data.get("category", "gift")
    products = await product_repo.get_by_category(category, active_only=True)
    selected = None
    for product in products:
        product_price = int(product["price_uzs"])
        if category == "stars":
            count = stars_product_count(product)
            if not count:
                continue
            product_price = count * getStarsPrice(text_service)
        expected = f"{product['title']} — {product_price:,} so‘m"
        if message.text.strip() == expected:
            selected = product
            selected["price_uzs"] = product_price
            break

    if not selected:
        await safe_answer(
            message, f"{ce('warning')} Iltimos, quyidagi tugmalardan birini tanlang."
        )
        return

    await state.update_data(
        product_id=selected["id"],
        product_title=selected["title"],
        price_uzs=int(selected["price_uzs"]),
    )
    await state.set_state(CatalogOrderState.waiting_for_target)
    target_html = text_service.get_text("catalog_ask_target")
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "Qabul qiluvchini kiriting",
            "user",
            kv=[("Mahsulot", str(selected["title"])), ("Summa", f"{int(selected['price_uzs']):,} so‘m")],
            paragraphs=[
                "Sovg‘a/xizmat yuboriladigan Telegram @username ni yuboring",
                "yoki o‘zingizga olish tugmasini bosing.",
            ],
            footer=[rich_ce("hourglass"), " Username kutilmoqda"],
        ),
        fallback_html=target_html,
        reply_markup=target_keyboard(text_service),
    )


@router.message(CatalogOrderState.waiting_for_target, F.text, ~F.text.startswith("/"))
async def process_target_input(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    user_repo: UserRepository,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    self_label, _ = text_service.get_button("btn_self")
    legacy_self = LEGACY_DEFAULT_BOT_TEXTS.get("btn_self", "")
    raw_text = message.text.strip()

    if raw_text == self_label.strip() or (legacy_self and raw_text == legacy_self.strip()):
        if message.from_user.username:
            target = f"@{message.from_user.username}"
        else:
            target = f"ID:{message.from_user.id}"
    else:
        cleaned = raw_text.lstrip("@")
        if not USERNAME_PATTERN.fullmatch(cleaned):
            await safe_answer(
                message,
                f"{ce('warning')} Iltimos, to‘g‘ri @username kiriting yoki <b>O‘zimga olish</b> tugmasini bosing.",
            )
            return
        target = f"@{cleaned}"

    data = await state.get_data()
    category = data.get("category", "gift")
    product_title = str(data.get("product_title", "Mahsulot"))
    amount_uzs = int(data.get("price_uzs", 0))
    quantity = 1
    if category == "stars":
        product = await product_repo.get_by_id(int(data["product_id"]))
        count = stars_product_count(product) if product else None
        if not count:
            await state.clear()
            await safe_answer(message, f"{ce('warning')} Stars paketi topilmadi.")
            return
        quantity = count
        amount_uzs = count * getStarsPrice(text_service)
    order_uid = OrderService.generate_order_uid()

    created = await order_repo.create_order(
        order_uid=order_uid,
        user_id=message.from_user.id,
        order_type=category,
        target=target,
        quantity=quantity,
        amount_uzs=amount_uzs,
        payment_method="p2p_card",
        status="pending",
        item_title=product_title,
    )
    await log_order_created(bot, config, created, message.from_user, text_service)
    await state.update_data(order_uid=order_uid)
    await state.set_state(CatalogOrderState.waiting_for_payment)

    user = await user_repo.get_by_id(message.from_user.id)
    show_balance_btn = bool(user and float(user["balance"]) >= amount_uzs)
    card_number = text_service.get_setting("card_number", "8600 0000 0000 0000")
    card_holder = text_service.get_setting("card_holder", "Admin Name")

    invoice = text_service.get_text(
        "payment_invoice",
        order_uid=order_uid,
        item_title=product_title,
        target=target,
        amount=f"{amount_uzs:,}",
        card_number=card_number,
        card_holder=card_holder,
    )
    rich_inv = build_invoice_rich_message(
        order_uid=order_uid,
        item_title=product_title,
        target=target,
        amount_str=f"{amount_uzs:,}",
        card_number=card_number,
        card_holder=card_holder,
    )
    stars_amount = uzs_to_stars(
        amount_uzs, getStarsPrice(text_service)
    )
    show_ton_btn = bool(
        text_service.get_setting("ton_wallet")
        or text_service.get_setting("rent_ton_wallet")
    )
    await send_rich_or_fallback(
        message,
        rich_inv,
        fallback_html=invoice,
        reply_markup=payment_keyboard(
            order_uid,
            card_number,
            show_balance_btn,
            stars_amount=stars_amount,
            show_ton_btn=show_ton_btn,
        ),
    )


@router.message(CatalogOrderState.waiting_for_payment, ~(F.text & F.text.startswith("/")))
async def process_catalog_receipt(
    message: Message,
    bot: Bot,
    state: FSMContext,
    config: Config,
    order_repo: OrderRepository,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    data = await state.get_data()
    order_uid = data.get("order_uid")
    if not order_uid:
        await state.clear()
        return
    await submit_receipt_to_admins(
        bot, message, state, order_uid, order_repo, text_service, admin_service
    )
