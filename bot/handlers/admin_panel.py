import asyncio
import html
import os
from typing import Any
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, Message
from bot.filters import IsAdminFilter
from bot.keyboards.inline import (
    admin_cms_item_keyboard,
    admin_cms_list_keyboard,
    admin_pricing_menu_keyboard,
    admin_product_item_keyboard,
    admin_products_manage_keyboard,
    admin_referral_keyboard,
    admin_settings_keyboard,
    admin_stats_keyboard,
)
from bot.keyboards.reply import admin_menu_keyboard, main_menu_keyboard
from bot.states import AdminState
from config import Config
from database.repositories import (
    AuditRepository,
    OrderRepository,
    ProductRepository,
    UserRepository,
)
from services.gifter_service import GifterService
from services.pricing_service import PricingService
from services.rent_utils import is_valid_ton_address
from services.text_service import TextService


router = Router()


def _pricing_menu_text(
    text_service: TextService, price_info: dict[str, Any]
) -> str:
    result = price_info.get("result")
    if price_info.get("ok") and isinstance(result, dict):
        api_price = html.escape(str(result.get("price_per_star", "Noma’lum")))
        currency = html.escape(str(result.get("currency", "UZS")))
        api_cost = f"{api_price} {currency} / ⭐"
    else:
        api_cost = "Olishda xatolik"

    auto_enabled = text_service.get_setting("auto_price_enabled", "1") == "1"
    auto_label = "yoqilgan" if auto_enabled else "o‘chirilgan"
    markup = text_service.get_int_setting("price_markup_percent", 20)
    sell_price = text_service.get_int_setting("post_star_price_uzs", 250)
    return (
        f"💰 <b>Tarif va narxlar</b>\n\n"
        f"⭐ Sotuv narxi: <b>{sell_price:,} so‘m / ⭐</b>\n"
        f"🌐 API tannarxi: <b>{api_cost}</b>\n"
        f"🤖 Avtonarx: <b>{auto_label}</b>\n"
        f"📈 Ustama: <b>{markup}%</b>\n\n"
        "Avtonarx API tannarxini ustama bilan hisoblab, har 5 daqiqada yangilaydi."
    )


def _pricing_menu_keyboard(text_service: TextService) -> InlineKeyboardMarkup:
    return admin_pricing_menu_keyboard(
        text_service.get_setting("auto_price_enabled", "1"),
        text_service.get_int_setting("price_markup_percent", 20),
    )


@router.message(Command("admin"), IsAdminFilter())
async def open_admin_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "🛠 <b>Admin boshqaruv paneli</b>\n\nKerakli bo‘limni tanlang:",
        reply_markup=admin_menu_keyboard(),
    )


@router.message(F.text == "🔙 Foydalanuvchi menyusi", IsAdminFilter())
async def back_to_user_menu(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.clear()
    await message.answer(
        "🏠 Foydalanuvchi menyusiga qaytdingiz.",
        reply_markup=main_menu_keyboard(text_service),
    )


@router.message(F.text == "📝 Matn va tugmalar (CMS)", IsAdminFilter())
async def open_cms_list(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.clear()
    texts = text_service.get_all_texts()
    await message.answer(
        "📝 <b>Matn va tugmalar (CMS)</b>\n\nTahrirlash uchun elementni tanlang:",
        reply_markup=admin_cms_list_keyboard(texts),
    )


@router.callback_query(F.data == "cms_back", IsAdminFilter())
async def cms_back_cb(
    callback: CallbackQuery, text_service: TextService
) -> None:
    texts = text_service.get_all_texts()
    await callback.message.edit_text(
        "📝 <b>Matn va tugmalar (CMS)</b>\n\nTahrirlash uchun elementni tanlang:",
        reply_markup=admin_cms_list_keyboard(texts),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cms_view:"), IsAdminFilter())
async def cms_view_cb(
    callback: CallbackQuery, text_service: TextService
) -> None:
    key = callback.data.split(":", 1)[1]
    entry = text_service.get_text_entry(key)
    if not entry:
        await callback.answer("Topilmadi.", show_alert=True)
        return
    emoji_info = entry.get("custom_emoji_id") or "Yo‘q"
    preview = html.escape(entry["value"])
    await callback.message.edit_text(
        f"📌 <b>{entry['label']}</b> (<code>{key}</code>)\n"
        f"📂 Turi: <b>{entry['category']}</b>\n"
        f"✨ Custom Emoji ID: <code>{emoji_info}</code>\n\n"
        f"<b>Joriy qiymat:</b>\n<pre>{preview}</pre>",
        reply_markup=admin_cms_item_keyboard(key),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cms_edit:"), IsAdminFilter())
async def cms_edit_cb(
    callback: CallbackQuery, state: FSMContext, text_service: TextService
) -> None:
    key = callback.data.split(":", 1)[1]
    entry = text_service.get_text_entry(key)
    if not entry:
        await callback.answer("Topilmadi.", show_alert=True)
        return
    await state.update_data(cms_key=key, cms_category=entry["category"])
    await state.set_state(AdminState.cms_waiting_value)
    await callback.message.answer(
        f"✏️ <b>{entry['label']}</b> uchun yangi matn yuboring.\n"
        "<i>Matnni formatlashing va premium custom emoji ishlatishingiz mumkin.</i>"
    )
    await callback.answer()


@router.message(AdminState.cms_waiting_value, F.text, IsAdminFilter())
async def cms_save_value(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    data = await state.get_data()
    key = data["cms_key"]
    category = data["cms_category"]

    custom_emoji_id: str | None = None
    if message.entities:
        for ent in message.entities:
            if ent.type == "custom_emoji" and ent.custom_emoji_id:
                custom_emoji_id = ent.custom_emoji_id
                break

    if category == "message":
        new_value = message.html_text
    else:
        raw_text = message.text
        if custom_emoji_id and message.entities:
            ent = next(
                (e for e in message.entities if e.type == "custom_emoji"), None
            )
            if ent is not None:
                stripped = (
                    raw_text[: ent.offset] + raw_text[ent.offset + ent.length :]
                ).strip()
                new_value = stripped if stripped else raw_text.strip()
            else:
                new_value = raw_text.strip()
        else:
            new_value = raw_text.strip()

    await text_service.update_text(key, new_value, custom_emoji_id)
    await audit_repo.log(message.from_user.id, "cms_update", key)
    await state.clear()
    await message.answer(
        f"✅ <code>{key}</code> muvaffaqiyatli yangilandi!",
        reply_markup=admin_menu_keyboard(),
    )


@router.callback_query(F.data.startswith("cms_reset:"), IsAdminFilter())
async def cms_reset_cb(
    callback: CallbackQuery,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    key = callback.data.split(":", 1)[1]
    await text_service.reset_text(key)
    await audit_repo.log(callback.from_user.id, "cms_reset", key)
    await callback.answer("Asliga qaytarildi!", show_alert=True)
    await cms_view_cb(callback, text_service)


@router.message(F.text == "💰 Tarif va narxlar", IsAdminFilter())
async def open_pricing_menu(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
) -> None:
    await state.clear()
    price_info = await gifter_service.get_price_info()
    await message.answer(
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )


@router.callback_query(F.data == "price_menu_back", IsAdminFilter())
async def price_menu_back_cb(
    callback: CallbackQuery,
    text_service: TextService,
    gifter_service: GifterService,
) -> None:
    price_info = await gifter_service.get_price_info()
    await callback.message.edit_text(
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )
    await callback.answer()


@router.callback_query(F.data == "auto_price_toggle", IsAdminFilter())
async def auto_price_toggle_cb(
    callback: CallbackQuery,
    text_service: TextService,
    gifter_service: GifterService,
    pricing_service: PricingService,
) -> None:
    enabled = text_service.get_setting("auto_price_enabled", "1") == "1"
    new_value = "0" if enabled else "1"
    await text_service.set_setting("auto_price_enabled", new_value)
    if new_value == "1":
        await pricing_service.sync_post_star_price()

    price_info = await gifter_service.get_price_info()
    await callback.message.edit_text(
        _pricing_menu_text(text_service, price_info),
        reply_markup=_pricing_menu_keyboard(text_service),
    )
    await callback.answer("Avtonarx sozlamasi yangilandi.")


@router.callback_query(F.data == "auto_price_markup", IsAdminFilter())
async def auto_price_markup_cb(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminState.price_waiting_markup)
    await callback.message.answer(
        "📈 API tannarxiga qo‘shiladigan ustamani foizda kiriting (0–500):"
    )
    await callback.answer()


@router.message(AdminState.price_waiting_markup, F.text, IsAdminFilter())
async def save_auto_price_markup(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
    pricing_service: PricingService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or not 0 <= int(raw) <= 500:
        await message.answer("⚠️ Ustama 0 dan 500 gacha butun son bo‘lishi kerak.")
        return

    await text_service.set_setting("price_markup_percent", raw)
    await audit_repo.log(message.from_user.id, "update_price_markup", raw)
    synced = await pricing_service.sync_post_star_price()
    await state.clear()
    price_info = await gifter_service.get_price_info()
    await message.answer(
        _pricing_menu_text(text_service, price_info)
        + ("\n\n✅ Narx API asosida yangilandi." if synced else ""),
        reply_markup=_pricing_menu_keyboard(text_service),
    )


@router.callback_query(F.data == "price_edit_post_star", IsAdminFilter())
async def price_edit_post_star_cb(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminState.price_waiting_post_star)
    await callback.message.answer(
        "⭐ 1 ta Post Star uchun yangi sotish narxini so‘mda kiriting (masalan: 250):"
    )
    await callback.answer()


@router.message(AdminState.price_waiting_post_star, F.text, IsAdminFilter())
async def save_post_star_price(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer("⚠️ Iltimos, musbat butun son kiriting.")
        return
    await text_service.set_setting("post_star_price_uzs", raw)
    await text_service.set_setting("auto_price_enabled", "0")
    await audit_repo.log(message.from_user.id, "update_post_star_price", raw)
    await state.clear()
    await message.answer(
        f"✅ Post Star narxi <b>{int(raw):,} so‘m</b> ga yangilandi. Avtonarx o‘chirildi.",
        reply_markup=admin_menu_keyboard(),
    )


@router.callback_query(F.data.startswith("prod_cat:"), IsAdminFilter())
async def prod_cat_cb(
    callback: CallbackQuery, product_repo: ProductRepository
) -> None:
    category = callback.data.split(":", 1)[1]
    products = await product_repo.get_by_category(category, active_only=False)
    await callback.message.edit_text(
        f"📦 <b>{category.upper()} mahsulotlari</b>\n\nTahrirlash uchun tanlang:",
        reply_markup=admin_products_manage_keyboard(products, category),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod_item:"), IsAdminFilter())
async def prod_item_cb(
    callback: CallbackQuery, product_repo: ProductRepository
) -> None:
    product_id = int(callback.data.split(":", 1)[1])
    product = await product_repo.get_by_id(product_id)
    if not product:
        await callback.answer("Mahsulot topilmadi.", show_alert=True)
        return
    status_label = "🟢 Faol" if int(product["is_active"]) == 1 else "🔴 O‘chirilgan"
    await callback.message.edit_text(
        f"📦 <b>{product['title']}</b>\n"
        f"📂 Bo‘lim: <b>{product['category']}</b>\n"
        f"💰 Narx: <b>{int(product['price_uzs']):,} so‘m</b>\n"
        f"⚙️ Holat: {status_label}",
        reply_markup=admin_product_item_keyboard(
            product_id, int(product["is_active"]), product["category"]
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("prod_toggle:"), IsAdminFilter())
async def prod_toggle_cb(
    callback: CallbackQuery,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    product_id = int(callback.data.split(":", 1)[1])
    new_state = await product_repo.toggle_active(product_id)
    await audit_repo.log(
        callback.from_user.id, "toggle_product", f"{product_id}:{new_state}"
    )
    await callback.answer("Holat o‘zgartirildi!")
    await prod_item_cb(callback, product_repo)


@router.callback_query(F.data.startswith("prod_delete:"), IsAdminFilter())
async def prod_delete_cb(
    callback: CallbackQuery,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    product_id = int(callback.data.split(":", 1)[1])
    product = await product_repo.get_by_id(product_id)
    if not product:
        await callback.answer("Topilmadi.", show_alert=True)
        return
    category = product["category"]
    await product_repo.delete_product(product_id)
    await audit_repo.log(
        callback.from_user.id, "delete_product", f"{product_id}:{product['title']}"
    )
    products = await product_repo.get_by_category(category, active_only=False)
    await callback.message.edit_text(
        f"📦 <b>{category.upper()} mahsulotlari</b>\n\nMahsulot o‘chirildi:",
        reply_markup=admin_products_manage_keyboard(products, category),
    )
    await callback.answer("O‘chirildi!")


@router.callback_query(F.data.startswith("prod_edit_price:"), IsAdminFilter())
async def prod_edit_price_cb(
    callback: CallbackQuery, state: FSMContext
) -> None:
    product_id = int(callback.data.split(":", 1)[1])
    await state.update_data(edit_product_id=product_id)
    await state.set_state(AdminState.product_edit_price)
    await callback.message.answer("💰 Yangi narxni so‘mda kiriting:")
    await callback.answer()


@router.message(AdminState.product_edit_price, F.text, IsAdminFilter())
async def prod_save_new_price(
    message: Message,
    state: FSMContext,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer("⚠️ Iltimos, musbat butun son kiriting.")
        return
    data = await state.get_data()
    product_id = int(data["edit_product_id"])
    await product_repo.update_price(product_id, int(raw))
    await audit_repo.log(
        message.from_user.id, "update_product_price", f"{product_id}:{raw}"
    )
    await state.clear()
    await message.answer(
        f"✅ Narx <b>{int(raw):,} so‘m</b> ga yangilandi!",
        reply_markup=admin_menu_keyboard(),
    )


@router.callback_query(F.data.startswith("prod_add:"), IsAdminFilter())
async def prod_add_cb(callback: CallbackQuery, state: FSMContext) -> None:
    category = callback.data.split(":", 1)[1]
    await state.update_data(add_category=category)
    await state.set_state(AdminState.product_add_title)
    await callback.message.answer(
        f"➕ <b>{category}</b> bo‘limiga yangi mahsulot nomini kiriting:"
    )
    await callback.answer()


@router.message(AdminState.product_add_title, F.text, IsAdminFilter())
async def prod_add_title(message: Message, state: FSMContext) -> None:
    await state.update_data(add_title=message.text.strip())
    await state.set_state(AdminState.product_add_price)
    await message.answer("💰 Mahsulot narxini so‘mda kiriting:")


@router.message(AdminState.product_add_price, F.text, IsAdminFilter())
async def prod_add_price(
    message: Message,
    state: FSMContext,
    product_repo: ProductRepository,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer("⚠️ Iltimos, musbat butun son kiriting.")
        return
    data = await state.get_data()
    category = data["add_category"]
    title = data["add_title"]
    product_id = await product_repo.create_product(category, title, int(raw))
    await audit_repo.log(
        message.from_user.id, "add_product", f"{product_id}:{category}:{title}:{raw}"
    )
    await state.clear()
    await message.answer(
        f"✅ <b>{title}</b> ({int(raw):,} so‘m) qo‘shildi!",
        reply_markup=admin_menu_keyboard(),
    )


def _format_referral_status(text_service: TextService) -> str:
    enabled = text_service.get_setting("ref_enabled", "1")
    bonus_type = text_service.get_setting("ref_bonus_type", "purchase")
    bonus_amount = text_service.get_setting("ref_bonus_amount", "5")
    status_str = "🟢 Yoqilgan" if enabled == "1" else "🔴 O‘chirilgan"
    type_str = (
        "Xariddan foiz (%)" if bonus_type == "purchase" else "Ro‘yxatdan o‘tish (so‘m)"
    )
    return (
        f"🤝 <b>Referal tizimi boshqaruvi</b>\n\n"
        f"⚙️ Holat: <b>{status_str}</b>\n"
        f"🔄 Bonus turi: <b>{type_str}</b>\n"
        f"🎁 Bonus miqdori: <b>{bonus_amount}</b>"
    )


@router.message(F.text == "🤝 Referal boshqaruvi", IsAdminFilter())
async def open_referral_admin(
    message: Message, state: FSMContext, text_service: TextService
) -> None:
    await state.clear()
    await message.answer(
        _format_referral_status(text_service),
        reply_markup=admin_referral_keyboard(
            text_service.get_setting("ref_enabled", "1"),
            text_service.get_setting("ref_bonus_type", "purchase"),
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
    )


@router.callback_query(F.data == "ref_toggle", IsAdminFilter())
async def ref_toggle_cb(
    callback: CallbackQuery,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    current = text_service.get_setting("ref_enabled", "1")
    new_val = "0" if current == "1" else "1"
    await text_service.set_setting("ref_enabled", new_val)
    await audit_repo.log(callback.from_user.id, "ref_toggle", new_val)
    await callback.message.edit_text(
        _format_referral_status(text_service),
        reply_markup=admin_referral_keyboard(
            new_val,
            text_service.get_setting("ref_bonus_type", "purchase"),
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
    )
    await callback.answer("Yangilandi!")


@router.callback_query(F.data == "ref_switch_type", IsAdminFilter())
async def ref_switch_type_cb(
    callback: CallbackQuery,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    current = text_service.get_setting("ref_bonus_type", "purchase")
    new_val = "register" if current == "purchase" else "purchase"
    await text_service.set_setting("ref_bonus_type", new_val)
    await audit_repo.log(callback.from_user.id, "ref_switch_type", new_val)
    await callback.message.edit_text(
        _format_referral_status(text_service),
        reply_markup=admin_referral_keyboard(
            text_service.get_setting("ref_enabled", "1"),
            new_val,
            text_service.get_setting("ref_bonus_amount", "5"),
        ),
    )
    await callback.answer("Bonus turi almashtirildi!")


@router.callback_query(F.data == "ref_edit_amount", IsAdminFilter())
async def ref_edit_amount_cb(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminState.ref_waiting_amount)
    await callback.message.answer(
        "🎁 Yangi bonus miqdorini kiriting (foiz uchun masalan 5, fiks uchun masalan 500):"
    )
    await callback.answer()


@router.message(AdminState.ref_waiting_amount, F.text, IsAdminFilter())
async def ref_save_amount(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or int(raw) < 0:
        await message.answer("⚠️ Iltimos, musbat butun son kiriting.")
        return
    await text_service.set_setting("ref_bonus_amount", raw)
    await audit_repo.log(message.from_user.id, "ref_edit_amount", raw)
    await state.clear()
    await message.answer(
        f"✅ Referal bonus miqdori <b>{raw}</b> ga o‘zgartirildi!",
        reply_markup=admin_menu_keyboard(),
    )


@router.message(F.text == "💳 Karta va sozlamalar", IsAdminFilter())
async def open_settings_admin(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    gifter_service: GifterService,
) -> None:
    await state.clear()
    bal_resp = await gifter_service.get_balance()
    if bal_resp.get("ok"):
        res = bal_resp.get("result") or {}
        api_bal = f"{res.get('balance', 0)} {res.get('currency', '')} (≈ {res.get('affordable_stars', 0)} ⭐)"
    else:
        api_bal = "Olishda xatolik"

    await message.answer(
        f"💳 <b>Karta va tizim sozlamalari</b>\n\n"
        f"💳 Karta: <code>{text_service.get_setting('card_number')}</code>\n"
        f"👤 Karta egasi: <b>{text_service.get_setting('card_holder')}</b>\n"
        f"🆘 Support: {text_service.get_setting('support_username')}\n"
        f"🔢 Min Post Stars: <b>{text_service.get_setting('min_post_stars')}</b>\n\n"
        f"💎 Ijara TON hamyoni: <code>{html.escape(text_service.get_setting('rent_ton_wallet') or 'O‘rnatilmagan')}</code>\n\n"
        f"🌐 <b>Gifterbot API balansi:</b> {api_bal}",
        reply_markup=admin_settings_keyboard(),
    )


@router.callback_query(F.data.startswith("set_edit:"), IsAdminFilter())
async def set_edit_cb(callback: CallbackQuery, state: FSMContext) -> None:
    key = callback.data.split(":", 1)[1]
    await state.update_data(setting_key=key)
    await state.set_state(AdminState.settings_waiting_value)
    prompt = (
        "TON hamyon manzilini kiriting:"
        if key == "rent_ton_wallet"
        else f"✏️ <code>{key}</code> uchun yangi qiymat kiriting:"
    )
    await callback.message.answer(prompt)
    await callback.answer()


@router.message(AdminState.settings_waiting_value, F.text, IsAdminFilter())
async def set_save_value(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    audit_repo: AuditRepository,
) -> None:
    data = await state.get_data()
    key = data["setting_key"]
    val = message.text.strip()
    if key == "min_post_stars" and (not val.isdigit() or int(val) < 1):
        await message.answer("⚠️ Kamida 1 bo‘lishi kerak.")
        return
    if key == "rent_ton_wallet" and not is_valid_ton_address(val):
        await message.answer("⚠️ To‘g‘ri TON wallet manzilini kiriting.")
        return
    await text_service.set_setting(key, val)
    await audit_repo.log(message.from_user.id, f"update_setting:{key}", val)
    await state.clear()
    await message.answer(
        f"✅ <code>{key}</code> yangilandi!",
        reply_markup=admin_menu_keyboard(),
    )


@router.message(F.text == "📊 Statistika & Backup", IsAdminFilter())
async def open_stats_admin(
    message: Message,
    state: FSMContext,
    user_repo: UserRepository,
    order_repo: OrderRepository,
) -> None:
    await state.clear()
    total_users = await user_repo.count_users()
    stats = await order_repo.get_stats()
    await message.answer(
        f"📊 <b>Bot statistikasi</b>\n\n"
        f"👥 Jami foydalanuvchilar: <b>{total_users:,}</b>\n"
        f"📦 Jami buyurtmalar: <b>{stats['total_orders']:,}</b>\n"
        f"💰 Jami tushum: <b>{stats['total_revenue']:,} so‘m</b>\n\n"
        f"📅 Bugungi buyurtmalar: <b>{stats['today_orders']:,}</b>\n"
        f"💵 Bugungi tushum: <b>{stats['today_revenue']:,} so‘m</b>",
        reply_markup=admin_stats_keyboard(),
    )


@router.callback_query(F.data == "admin_backup_db", IsAdminFilter())
async def send_db_backup_cb(callback: CallbackQuery, config: Config) -> None:
    if not os.path.exists(config.db_path):
        await callback.answer("Baza fayli topilmadi.", show_alert=True)
        return
    await callback.message.answer_document(
        FSInputFile(config.db_path),
        caption="🗄 <b>Ma‘lumotlar bazasi zaxira nusxasi</b>",
    )
    await callback.answer()


@router.message(F.text == "📢 Rassilka", IsAdminFilter())
async def start_broadcast(message: Message, state: FSMContext) -> None:
    await state.set_state(AdminState.broadcast_waiting_message)
    await message.answer(
        "📢 Barcha foydalanuvchilarga yuboriladigan xabarni (matn, rasm yoki video) yuboring:"
    )


@router.message(AdminState.broadcast_waiting_message, IsAdminFilter())
async def execute_broadcast(
    message: Message,
    bot: Bot,
    state: FSMContext,
    user_repo: UserRepository,
    audit_repo: AuditRepository,
) -> None:
    await state.clear()
    user_ids = await user_repo.get_all_user_ids()
    status_msg = await message.answer(
        f"⏳ Rassilka boshlandi ({len(user_ids)} ta foydalanuvchi)..."
    )
    sent_count = 0
    failed_count = 0

    for uid in user_ids:
        try:
            await bot.copy_message(
                chat_id=uid,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
            )
            sent_count += 1
        except Exception:
            failed_count += 1
        await asyncio.sleep(0.05)

    await audit_repo.log(
        message.from_user.id, "broadcast", f"sent={sent_count},failed={failed_count}"
    )
    await status_msg.edit_text(
        f"✅ <b>Rassilka yakunlandi!</b>\n\n"
        f"📤 Yuborildi: <b>{sent_count}</b>\n"
        f"❌ Yuborilmadi: <b>{failed_count}</b>"
    )
