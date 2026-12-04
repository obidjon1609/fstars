from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from bot.filters import DynamicButtonFilter
from bot.keyboards.inline import manual_fulfillment_keyboard, referral_keyboard
from bot.keyboards.reply import main_menu_keyboard
from config import Config
from database.repositories import OrderRepository, UserRepository
from services.order_service import OrderService
from services.text_service import TextService


router = Router()


@router.message(CommandStart())
async def handle_start(
    message: Message,
    state: FSMContext,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    await state.clear()
    referrer_id: int | None = None
    if message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) > 1 and parts[1].startswith("ref_"):
            raw_ref = parts[1][4:].strip()
            if raw_ref.isdigit():
                referrer_id = int(raw_ref)

    user, _ = await user_repo.get_or_create(
        user_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
        referrer_id=referrer_id,
    )
    welcome = text_service.get_text(
        "welcome_message",
        full_name=user.get("full_name", message.from_user.full_name),
    )
    await message.answer(
        welcome, reply_markup=main_menu_keyboard(text_service)
    )


@router.message(DynamicButtonFilter("btn_cancel"))
async def handle_cancel(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.clear()
    await message.answer(
        "❌ Amal bekor qilindi.",
        reply_markup=main_menu_keyboard(text_service),
    )


@router.message(DynamicButtonFilter("btn_cabinet"))
async def handle_cabinet(
    message: Message,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    user, _ = await user_repo.get_or_create(
        user_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
    )
    text = text_service.get_text(
        "cabinet_text",
        user_id=user["user_id"],
        balance=f"{float(user['balance']):,.0f}",
        total_spent=f"{float(user['total_spent']):,.0f}",
        referrals_count=user["referrals_count"],
        support_username=text_service.get_setting("support_username", "@admin"),
    )
    await message.answer(text, reply_markup=main_menu_keyboard(text_service))


@router.message(DynamicButtonFilter("btn_orders"))
async def handle_orders(
    message: Message,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    orders = await order_repo.get_user_orders(message.from_user.id, limit=15)
    if not orders:
        await message.answer(
            "📦 Sizda hozircha buyurtmalar mavjud emas.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return

    status_labels = {
        "pending": "⏳ Kutilmoqda",
        "processing": "⚙️ Jarayonda",
        "completed": "✅ Bajarildi",
        "partial": "⚠️ Qisman",
        "rejected": "❌ Rad etildi",
        "api_failed": "🚫 Xatolik",
        "review": "🔍 Tekshiruvda",
        "cancelled": "🚫 Bekor qilindi",
    }
    lines = ["📦 <b>Oxirgi buyurtmalaringiz:</b>\n"]
    for order in orders:
        st = status_labels.get(order["status"], order["status"])
        lines.append(
            f"• <code>{order['order_uid']}</code> | {order['order_type']} | "
            f"<b>{int(order['amount_uzs']):,} so‘m</b> | {st}"
        )
    await message.answer(
        "\n".join(lines), reply_markup=main_menu_keyboard(text_service)
    )


@router.message(DynamicButtonFilter("btn_top"))
async def handle_top(
    message: Message,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    top_users = await user_repo.get_top_spenders(limit=10)
    if not top_users:
        await message.answer(
            "🏆 Hozircha reyting bo‘sh.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return

    lines = ["🏆 <b>Eng faol xaridorlar (Top 10):</b>\n"]
    for idx, usr in enumerate(top_users, start=1):
        name = usr.get("full_name") or f"User {usr['user_id']}"
        spent = float(usr.get("total_spent", 0))
        lines.append(f"{idx}. <b>{name}</b> — {spent:,.0f} so‘m")
    await message.answer(
        "\n".join(lines), reply_markup=main_menu_keyboard(text_service)
    )


@router.message(DynamicButtonFilter("btn_referral"))
async def handle_referral(
    message: Message,
    bot: Bot,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    if text_service.get_setting("ref_enabled", "1") != "1":
        await message.answer(
            "🤝 Hamkorlik dasturi hozircha faol emas.",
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
    await message.answer(
        text, reply_markup=referral_keyboard(bot_username, int(user["user_id"]))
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
    if order and int(order["user_id"]) == callback.from_user.id and order["status"] == "pending":
        await order_repo.update_status(order_uid, "cancelled")
    await state.clear()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(
        "❌ Buyurtma bekor qilindi.",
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
) -> None:
    order_uid = callback.data.split(":", 1)[1]
    order = await order_repo.get_by_uid(order_uid)
    if not order or int(order["user_id"]) != callback.from_user.id:
        await callback.answer("Buyurtma topilmadi.", show_alert=True)
        return
    if order["status"] != "pending" or order["order_type"] == "topup":
        await callback.answer("Bu buyurtmani balansdan to‘lab bo‘lmaydi.", show_alert=True)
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
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    if order["order_type"] == "post_stars":
        await callback.message.answer(
            f"✅ <b>Balansdan to‘landi!</b>\n\n🆔 Buyurtma: <code>{order_uid}</code>\n⏳ Postga stars yuborilmoqda...",
            reply_markup=main_menu_keyboard(text_service),
        )
        await callback.answer()
        await order_service.execute_post_stars_order(bot, order)
        return

    await callback.message.answer(
        f"✅ <b>Balansdan to‘landi!</b>\n\n🆔 Buyurtma: <code>{order_uid}</code>\n⏳ Buyurtma adminlarga yuborildi.",
        reply_markup=main_menu_keyboard(text_service),
    )
    await callback.answer()

    fulfillment_text = (
        f"🎯 <b>Balansdan to‘langan buyurtma (Qo‘lda bajarish)</b>\n\n"
        f"🆔 Buyurtma: <code>{order_uid}</code>\n"
        f"📦 Turi: <b>{order['order_type']}</b>\n"
        f"👤 Qabul qiluvchi: <code>{order['target']}</code>\n"
        f"🔢 Miqdor: <b>{order['quantity']}</b>\n"
        f"💰 Summa: <b>{amount_uzs:,} so‘m</b>"
    )
    kb = manual_fulfillment_keyboard(order_uid)
    for aid in config.admin_ids:
        try:
            await bot.send_message(aid, fulfillment_text, reply_markup=kb)
        except Exception:
            pass
