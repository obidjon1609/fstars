import json
import logging
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, WidgetQuery
from bot.filters import IsAdminFilter
from bot.keyboards.inline import payment_keyboard
from bot.states import PostStarsState
from bot.ui.custom_emojis import ce
from bot.ui.rich_views import build_invoice_rich_message, send_rich_or_fallback
from bot.ui.telegram_ui import safe_send_message
from bot.ui.widgets import (
    send_admin_stats_widget,
    send_cabinet_widget,
    send_orders_widget,
    send_stars_calculator_widget,
)
from config import Config
from database.repositories import (
    AuditRepository,
    OrderRepository,
    UserRepository,
)
from services.log_service import log_order_created
from services.order_service import OrderService
from services.pricing_service import PricingService
from services.text_service import TextService


logger = logging.getLogger(__name__)
router = Router()


@router.message(Command("widget"))
async def cmd_open_widget(
    message: Message,
    user_repo: UserRepository,
    order_repo: OrderRepository,
) -> None:
    user, _ = await user_repo.get_or_create(
        user_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
    )
    pending = await order_repo.count_user_pending_orders(message.from_user.id)
    await send_cabinet_widget(message, user, pending)


@router.callback_query(F.data == "open_widget:cabinet")
async def cb_open_cabinet_widget(
    callback: CallbackQuery,
    user_repo: UserRepository,
    order_repo: OrderRepository,
) -> None:
    if not callback.message:
        await callback.answer()
        return
    user, _ = await user_repo.get_or_create(
        user_id=callback.from_user.id,
        username=callback.from_user.username,
        full_name=callback.from_user.full_name,
    )
    pending = await order_repo.count_user_pending_orders(callback.from_user.id)
    await callback.answer()
    await send_cabinet_widget(callback.message, user, pending)


@router.callback_query(F.data == "open_widget:orders")
async def cb_open_orders_widget(
    callback: CallbackQuery, order_repo: OrderRepository
) -> None:
    if not callback.message:
        await callback.answer()
        return
    orders = await order_repo.get_user_orders(callback.from_user.id, limit=10)
    await callback.answer()
    await send_orders_widget(callback.message, orders)


@router.callback_query(F.data == "open_widget:stars_calc")
async def cb_open_stars_calc_widget(
    callback: CallbackQuery,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    if not callback.message:
        await callback.answer()
        return
    user = await user_repo.get_by_id(callback.from_user.id)
    balance = float(user["balance"]) if user else 0.0
    price = text_service.get_int_setting("post_star_price_uzs", 250)
    min_stars = text_service.get_int_setting("min_post_stars", 1)
    await callback.answer()
    await send_stars_calculator_widget(callback.message, price, min_stars, balance)


@router.callback_query(F.data == "open_widget:admin_stats", IsAdminFilter())
async def cb_open_admin_stats_widget(
    callback: CallbackQuery,
    user_repo: UserRepository,
    order_repo: OrderRepository,
    text_service: TextService,
) -> None:
    if not callback.message:
        await callback.answer()
        return
    total_users = await user_repo.count_users()
    stats = await order_repo.get_stats()
    price = text_service.get_int_setting("post_star_price_uzs", 250)
    auto_price = text_service.get_setting("auto_price_enabled", "1") == "1"
    await callback.answer()
    await send_admin_stats_widget(
        callback.message, total_users, stats, price, auto_price
    )


async def _update_widget_chat_data(
    bot: Bot, query: WidgetQuery, payload: dict
) -> None:
    if query.chat and query.message_id:
        await bot.edit_message_widget_data(
            chat_id=query.chat.id,
            message_id=query.message_id,
            chat_data=json.dumps(payload, separators=(",", ":")),
        )


@router.widget_query()
async def handle_widget_query(
    query: WidgetQuery,
    bot: Bot,
    state: FSMContext,
    config: Config,
    user_repo: UserRepository,
    order_repo: OrderRepository,
    text_service: TextService,
    pricing_service: PricingService,
    audit_repo: AuditRepository,
) -> None:
    data = query.data.strip()
    user_id = query.from_user.id

    if data == "orders_refresh":
        orders = await order_repo.get_user_orders(user_id, limit=10)
        payload = {
            "orders": [
                {
                    "order_uid": str(order["order_uid"]),
                    "order_type": str(order["order_type"]),
                    "item_title": str(order.get("item_title") or order["order_type"]),
                    "amount_uzs": int(order["amount_uzs"]),
                    "status": str(order["status"]),
                }
                for order in orders
            ]
        }
        await query.answer(json.dumps({"ok": True}))
        await _update_widget_chat_data(bot, query, payload)
        return

    if data == "stars_refresh":
        user = await user_repo.get_by_id(user_id)
        payload = {
            "price": text_service.get_int_setting("post_star_price_uzs", 250),
            "min": text_service.get_int_setting("min_post_stars", 1),
            "balance": round(float(user["balance"])) if user else 0,
        }
        await query.answer(json.dumps({"ok": True}))
        await _update_widget_chat_data(bot, query, payload)
        return

    if data.startswith("stars_pick:"):
        raw_qty = data.split(":", 1)[1]
        if not raw_qty.isdigit():
            await query.answer(json.dumps({"msg": "Noto‘g‘ri miqdor"}))
            return
        stars = int(raw_qty)
        min_stars = text_service.get_int_setting("min_post_stars", 1)
        if stars < min_stars or stars > 1_000_000:
            await query.answer(
                json.dumps({"msg": f"Miqdor {min_stars}–1 000 000 oralig‘ida bo‘lsin"})
            )
            return

        unit_price = text_service.get_int_setting("post_star_price_uzs", 250)
        amount_uzs = stars * unit_price
        current_state = await state.get_state()
        fsm_data = await state.get_data()

        if (
            current_state == PostStarsState.waiting_for_amount.state
            and fsm_data.get("post_link")
            and query.chat
        ):
            link = str(fsm_data["post_link"])
            order_uid = OrderService.generate_order_uid()
            created_order = await order_repo.create_order(
                order_uid=order_uid,
                user_id=user_id,
                order_type="post_stars",
                target=link,
                quantity=stars,
                amount_uzs=amount_uzs,
                payment_method="p2p_card",
                status="pending",
                item_title=f"{stars} ta Post Stars",
            )
            await log_order_created(bot, config, created_order, query.from_user, text_service)
            await state.update_data(order_uid=order_uid)
            await state.set_state(PostStarsState.waiting_for_payment)
            await query.answer(
                json.dumps({"msg": f"✅ {stars} ⭐ buyurtma yaratildi!"})
            )
            user = await user_repo.get_by_id(user_id)
            show_balance_btn = bool(user and float(user["balance"]) >= amount_uzs)
            card_number = text_service.get_setting("card_number", "8600 0000 0000 0000")
            card_holder = text_service.get_setting("card_holder", "Admin Name")
            invoice = text_service.get_text(
                "payment_invoice",
                order_uid=order_uid,
                item_title=f"{stars} ta Post Stars",
                target=link,
                amount=f"{amount_uzs:,}",
                card_number=card_number,
                card_holder=card_holder,
            )
            rich_inv = build_invoice_rich_message(
                order_uid=order_uid,
                item_title=f"{stars} ta Post Stars",
                target=link,
                amount_str=f"{amount_uzs:,}",
                card_number=card_number,
                card_holder=card_holder,
            )
            kb = payment_keyboard(order_uid, card_number, show_balance_btn)
            try:
                await bot.send_rich_message(
                    chat_id=query.chat.id,
                    rich_message=rich_inv,
                    reply_markup=kb,
                )
            except Exception:
                await safe_send_message(bot, query.chat.id, invoice, reply_markup=kb)
            return

        await query.answer(
            json.dumps(
                {
                    "msg": f"{stars} ⭐ = {amount_uzs:,} so‘m. Buyurtma uchun «Postga stars» bo‘limini oching."
                }
            )
        )
        return

    if data == "cab_refresh":
        user = await user_repo.get_by_id(user_id)
        if not user:
            await query.answer(json.dumps({"ok": False}))
            return
        pending = await order_repo.count_user_pending_orders(user_id)
        payload = {
            "user_id": user_id,
            "balance": round(float(user.get("balance", 0))),
            "spent": round(float(user.get("total_spent", 0))),
            "refs": int(user.get("referrals_count", 0)),
            "pending": pending,
        }
        await query.answer(json.dumps({"ok": True}))
        await _update_widget_chat_data(bot, query, payload)
        return

    if data in {"adm_refresh", "adm_toggle_auto"}:
        if user_id not in config.admin_ids:
            await query.answer(json.dumps({"error": "forbidden"}))
            return
        if data == "adm_toggle_auto":
            cur = text_service.get_setting("auto_price_enabled", "1")
            nxt = "0" if cur == "1" else "1"
            await text_service.set_setting("auto_price_enabled", nxt)
            await audit_repo.log(user_id, "widget_auto_price_toggle", nxt)
            if nxt == "1":
                await pricing_service.sync_post_star_price()
        total_users = await user_repo.count_users()
        stats = await order_repo.get_stats()
        payload = {
            "users": total_users,
            "today_orders": stats["today_orders"],
            "total_orders": stats["total_orders"],
            "today_rev": stats["today_revenue"],
            "star_price": text_service.get_int_setting("post_star_price_uzs", 250),
            "auto_price": text_service.get_setting("auto_price_enabled", "1") == "1",
        }
        await query.answer(json.dumps({"ok": True}))
        await _update_widget_chat_data(bot, query, payload)
        return

    await query.answer()
