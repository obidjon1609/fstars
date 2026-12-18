import html
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from bot.filters import DynamicButtonFilter
from bot.keyboards.inline import manual_fulfillment_keyboard, referral_keyboard
from bot.keyboards.reply import main_menu_keyboard
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce, rich_ce
from bot.ui.rich_views import (
    build_cabinet_rich_message,
    build_loyalty_rich_message,
    build_orders_rich_message,
    build_panel_rich_message,
    build_top_rich_message,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer, safe_edit_reply_markup, safe_send_message
from config import Config
from database.repositories import OrderRepository, UserRepository
from services.admin_service import AdminService
from services.log_service import log_order_paid
from services.order_service import APILARIM_ORDER_TYPES, OrderService
from services.text_service import TextService


router = Router()


@router.message(DynamicButtonFilter("btn_cabinet"))
async def handle_cabinet(
    message: Message,
    user_repo: UserRepository,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    user, _ = await user_repo.get_or_create(
        user_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
    )
    support_username = text_service.get_setting("support_username", "@admin")
    fallback_text = text_service.get_text(
        "cabinet_text",
        user_id=user["user_id"],
        balance=f"{float(user['balance']):,.0f}",
        total_spent=f"{float(user['total_spent']):,.0f}",
        referrals_count=user["referrals_count"],
        support_username=support_username,
    )
    pending_orders = await order_repo.count_user_pending_orders(message.from_user.id)
    rich_msg = build_cabinet_rich_message(
        user=user,
        pending_orders=pending_orders,
        support_username=support_username,
    )
    await send_rich_or_fallback(
        message,
        rich_msg,
        fallback_html=fallback_text,
        reply_markup=main_menu_keyboard(text_service),
    )


@router.message(Command("orders"))
@router.message(DynamicButtonFilter("btn_orders"))
async def handle_orders(
    message: Message,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    orders = await order_repo.get_user_orders(message.from_user.id, limit=15)
    status_labels = {
        "pending": f"{ce('hourglass')} Kutilmoqda",
        "processing": f"{ce('bolt')} Jarayonda",
        "completed": f"{ce('check')} Bajarildi",
        "partial": f"{ce('warning')} Qisman",
        "rejected": f"{ce('cross')} Rad etildi",
        "api_failed": f"{ce('alert')} Xatolik",
        "review": f"{ce('search')} Tekshiruvda",
        "cancelled": f"{ce('cross')} Bekor qilindi",
    }
    lines = (
        [f"{ce('bag')} Sizda hozircha buyurtmalar mavjud emas."]
        if not orders
        else [f"{ce('bag')} <b>Oxirgi buyurtmalaringiz:</b>\n"]
    )
    for order in orders:
        st = status_labels.get(order["status"], html.escape(str(order["status"])))
        lines.append(
            f"• <code>{html.escape(str(order['order_uid']))}</code> | "
            f"{html.escape(str(order['order_type']))} | "
            f"<b>{int(order['amount_uzs']):,} so‘m</b> | {st}"
        )
    rich_msg = build_orders_rich_message(orders)
    await send_rich_or_fallback(
        message,
        rich_msg,
        fallback_html="\n".join(lines),
        reply_markup=main_menu_keyboard(text_service),
    )


async def _show_loyalty(
    message: Message,
    user_id: int,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    user = await user_repo.get_by_id(user_id)
    if not user:
        await safe_answer(message, "Kabinet ma’lumotlari topilmadi.")
        return
    thresholds = {
        "silver": text_service.get_int_setting("loyalty_silver_threshold", 100_000),
        "gold": text_service.get_int_setting("loyalty_gold_threshold", 500_000),
        "platinum": text_service.get_int_setting("loyalty_platinum_threshold", 2_000_000),
    }
    rich_msg = build_loyalty_rich_message(float(user.get("total_spent", 0)), thresholds)
    await send_rich_or_fallback(
        message,
        rich_msg,
        fallback_html=(
            f"{ce('trophy')} <b>Sodiqlik darajasi</b>\n\n"
            f"Jami xaridlar: <b>{float(user.get('total_spent', 0)):,.0f} so‘m</b>"
        ),
        reply_markup=main_menu_keyboard(text_service),
    )


@router.message(Command("loyalty"))
async def handle_loyalty_command(
    message: Message, user_repo: UserRepository, text_service: TextService
) -> None:
    await _show_loyalty(message, message.from_user.id, user_repo, text_service)


@router.callback_query(F.data == "open_loyalty")
async def handle_loyalty_callback(
    callback: CallbackQuery, user_repo: UserRepository, text_service: TextService
) -> None:
    if callback.message:
        await callback.answer()
        await _show_loyalty(
            callback.message, callback.from_user.id, user_repo, text_service
        )
    else:
        await callback.answer()


@router.message(DynamicButtonFilter("btn_top"))
async def handle_top(
    message: Message,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    top_users = await user_repo.get_top_spenders(limit=10)
    if not top_users:
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                "Top reyting",
                "trophy",
                paragraphs=["Hozircha reyting bo‘sh. Birinchi bo‘lish uchun xarid qiling."],
                footer=[rich_ce("crown"), " Eng faol xaridorlar ro‘yxati"],
            ),
            fallback_html=f"{ce('trophy')} Hozircha reyting bo‘sh.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return

    medal_map = {1: ce("gold"), 2: ce("silver"), 3: ce("bronze")}
    lines = [f"{ce('trophy')} <b>Eng faol xaridorlar (Top 10):</b>\n"]
    for idx, usr in enumerate(top_users, start=1):
        name = html.escape(str(usr.get("full_name") or f"User {usr['user_id']}"))
        spent = float(usr.get("total_spent", 0))
        prefix = medal_map.get(idx, f"{idx}.")
        lines.append(f"{prefix} <b>{name}</b> — {spent:,.0f} so‘m")
    rich_msg = build_top_rich_message(top_users)
    await send_rich_or_fallback(
        message,
        rich_msg,
        fallback_html="\n".join(lines),
        reply_markup=main_menu_keyboard(text_service),
        message_effect_id=EFFECT_CELEBRATION,
    )


@router.message(DynamicButtonFilter("btn_referral"))
async def handle_referral(
    message: Message,
    bot: Bot,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    if text_service.get_setting("ref_enabled", "1") != "1":
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                "Hamkorlik dasturi",
                "warning",
                paragraphs=["Hamkorlik dasturi hozircha faol emas."],
                footer=[rich_ce("sparkle"), " Keyinroq qayta urinib ko‘ring"],
            ),
            fallback_html=f"{ce('handshake')} Hamkorlik dasturi hozircha faol emas.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return

    user, _ = await user_repo.get_or_create(
        user_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
    )
    me = await bot.get_me()
    bot_username = me.username or ""
    ref_link = f"https://t.me/{bot_username}?start=ref_{user['user_id']}"

    bonus_type = text_service.get_setting("ref_bonus_type", "purchase")
    bonus_amount = text_service.get_int_setting("ref_bonus_amount", 5)
    bonus_desc = (
        f"har bir xariddan {bonus_amount}%"
        if bonus_type == "purchase"
        else f"har bir taklif uchun {bonus_amount:,} so‘m"
    )
    text = text_service.get_text(
        "referral_text",
        bonus_desc=bonus_desc,
        referrals_count=user["referrals_count"],
        ref_link=ref_link,
    )
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "Hamkorlik dasturi",
            "handshake",
            kv=[
                ("Bonus", bonus_desc),
                ("Takliflar", f"{int(user['referrals_count'])} ta"),
                ("Referal havola", ref_link),
            ],
            paragraphs=["Do‘stlaringizni taklif qiling va bonus oling."],
            footer=[rich_ce("sparkle"), " Havolani ulashing"],
        ),
        fallback_html=text,
        reply_markup=referral_keyboard(bot_username, int(user["user_id"])),
    )


@router.callback_query(F.data.startswith("cancel_order:"))
async def handle_cancel_order_cb(
    callback: CallbackQuery,
    state: FSMContext,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order or int(order["user_id"]) != callback.from_user.id:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    if order.get("receipt_file_id"):
        await callback.answer(
            "Chek yuborilgan buyurtmani bekor qilib bo‘lmaydi.", show_alert=True
        )
        return

    cancelled = await order_repo.cancel_pending_order(order_uid, callback.from_user.id)
    if not cancelled:
        await callback.answer(
            "Buyurtma allaqachon ko‘rib chiqilgan.", show_alert=True
        )
        return

    await state.clear()
    await safe_edit_reply_markup(callback.message, reply_markup=None)
    await send_rich_or_fallback(
        callback.message,
        build_panel_rich_message(
            "Buyurtma bekor qilindi",
            "cross",
            kv=[("Buyurtma", order_uid)],
            paragraphs=["Buyurtma bekor qilindi. Mablag‘ yechilmadi."],
            footer=[rich_ce("sparkle"), " Menyu tayyor"],
        ),
        fallback_html=f"{ce('cross')} Buyurtma bekor qilindi.",
        reply_markup=main_menu_keyboard(text_service),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("pay_balance:"))
async def handle_pay_balance_cb(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    config: Config,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    order_service: OrderService,
    text_service: TextService,
    admin_service: AdminService,
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order or int(order["user_id"]) != callback.from_user.id:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    if order["status"] != "pending" or order["order_type"] == "topup":
        await callback.answer("Bu buyurtmani balansdan to‘lab bo‘lmaydi.", show_alert=True)
        return
    if order.get("receipt_file_id"):
        await callback.answer(
            "Chek allaqachon yuborilgan. Moderator javobini kuting.", show_alert=True
        )
        return

    amount_uzs = int(order["amount_uzs"])
    paid = await user_repo.pay_order_from_balance(
        order_uid, callback.from_user.id, amount_uzs
    )
    if not paid:
        current_order = await order_repo.get_by_uid(order_uid)
        if not current_order or current_order["status"] != "pending":
            await callback.answer("Buyurtma allaqachon ko‘rib chiqilgan.", show_alert=True)
            return
        await callback.answer("Balansingizda mablag‘ yetarli emas!", show_alert=True)
        return

    await state.clear()
    await safe_edit_reply_markup(callback.message, reply_markup=None)

    payer = await user_repo.get_by_id(callback.from_user.id)
    await log_order_paid(bot, config, order, "Balans", payer, text_service)

    if order["order_type"] == "post_stars":
        fallback = (
            f"{ce('check')} <b>Balansdan to‘landi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('hourglass')} Postga stars yuborilmoqda..."
        )
        await send_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "Balansdan to‘landi",
                "check",
                kv=[("To‘lov", "Balans"), ("Buyurtma", order_uid), ("Summa", f"{amount_uzs:,} so‘m")],
                paragraphs=["Postga stars yuborilmoqda..."],
                footer=[rich_ce("hourglass"), " Buyurtma bajarilmoqda"],
            ),
            fallback_html=fallback,
            reply_markup=main_menu_keyboard(text_service),
        )
        await callback.answer()
        await order_service.execute_post_stars_order(bot, order)
        return

    if order["order_type"] in APILARIM_ORDER_TYPES:
        fallback = (
            f"{ce('check')} <b>Balansdan to‘landi!</b>\n\n"
            f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
            f"{ce('hourglass')} NFT buyurtmasi bajarilmoqda..."
        )
        await send_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "Balansdan to‘landi",
                "check",
                kv=[("To‘lov", "Balans"), ("Buyurtma", order_uid), ("Summa", f"{amount_uzs:,} so‘m")],
                paragraphs=["NFT buyurtmasi bajarilmoqda..."],
                footer=[rich_ce("hourglass"), " Buyurtma bajarilmoqda"],
            ),
            fallback_html=fallback,
            reply_markup=main_menu_keyboard(text_service),
        )
        await callback.answer()
        await order_service.execute_apilarim_order(bot, order)
        return

    fallback = (
        f"{ce('check')} <b>Balansdan to‘landi!</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('hourglass')} Buyurtma adminlarga yuborildi."
    )
    await send_rich_or_fallback(
        callback.message,
        build_panel_rich_message(
            "Balansdan to‘landi",
            "check",
            kv=[("To‘lov", "Balans"), ("Buyurtma", order_uid), ("Summa", f"{amount_uzs:,} so‘m")],
            paragraphs=["Buyurtma adminlarga yuborildi."],
            footer=[rich_ce("hourglass"), " Natija tez orada keladi"],
        ),
        fallback_html=fallback,
        reply_markup=main_menu_keyboard(text_service),
    )
    await callback.answer()

    fulfillment_text = (
        f"{ce('target')} <b>Balansdan to‘langan buyurtma (Qo‘lda bajarish)</b>\n\n"
        f"{ce('card')} Buyurtma: <code>{html.escape(order_uid)}</code>\n"
        f"{ce('bag')} Turi: <b>{html.escape(str(order['order_type']))}</b>\n"
        f"{ce('user')} Qabul qiluvchi: <code>{html.escape(str(order['target']))}</code>\n"
        f"{ce('star')} Miqdor: <b>{order['quantity']}</b>\n"
        f"{ce('money')} Summa: <b>{amount_uzs:,} so‘m</b>"
    )
    kb = manual_fulfillment_keyboard(order_uid)
    for aid in await admin_service.admin_ids():
        try:
            await safe_send_message(bot, aid, fulfillment_text, reply_markup=kb)
        except Exception:
            pass
