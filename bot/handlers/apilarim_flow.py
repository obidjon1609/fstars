import html
import re
from decimal import Decimal, ROUND_CEILING
from typing import Any

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.filters import DynamicButtonFilter
from bot.handlers.moderation import submit_receipt_to_admins
from bot.keyboards.inline import (
    apilarim_collections_keyboard,
    apilarim_items_keyboard,
    apilarim_nft_menu_keyboard,
    apilarim_profile_keyboard,
    apilarim_rent_profile_keyboard,
    apilarim_rentals_keyboard,
    payment_keyboard,
)
from bot.keyboards.reply import main_menu_keyboard
from bot.states import ApilarimNftState
from bot.ui.custom_emojis import ce, rich_ce
from bot.ui.rich_views import (
    build_invoice_rich_message,
    build_panel_rich_message,
    safe_edit_rich_or_fallback,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer, safe_edit_text, safe_send_message
from config import Config
from database.repositories import OrderRepository, UserRepository
from services.admin_service import AdminService
from services.apilarim_service import ApilarimService
from services.log_service import log_order_created
from services.order_service import OrderService
from services.pricing_service import getStarsPrice, nft_price_markup_factor
from services.rent_utils import is_valid_tc_link, is_valid_ton_address
from services.text_service import TextService
from services.ton_service import uzs_to_stars


router = Router()
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{4,32}$")
PAGE_SIZE = 20

APILARIM_TOGGLE_KEYS = {"rent": "apilarim_rent_enabled", "buy": "apilarim_nft_enabled"}


def _service_enabled(text_service: TextService, mode: str) -> bool:
    return text_service.get_setting(APILARIM_TOGGLE_KEYS[mode], "1") == "1"


def _markup_factor(text_service: TextService) -> float:
    return float(nft_price_markup_factor(text_service))


def _marked_price(cost: float, factor: float) -> int:
    amount = Decimal(str(cost)) * Decimal(str(factor))
    return int(amount.to_integral_value(rounding=ROUND_CEILING))


def _extract_quote_cost(resp: dict[str, Any]) -> int | None:
    if not isinstance(resp, dict):
        return None
    result = resp.get("result")
    candidates: list[Any] = []
    if isinstance(result, dict):
        quote = result.get("quote")
        if isinstance(quote, dict):
            candidates.extend(
                [quote.get("cost_uzs"), quote.get("total_uzs"), quote.get("rent_uzs")]
            )
        candidates.extend(
            [result.get("cost_uzs"), result.get("total_uzs"), result.get("price_uzs")]
        )
    for value in candidates:
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
        if isinstance(value, str) and value.replace(",", "").replace(" ", "").isdigit():
            return int(value.replace(",", "").replace(" ", ""))
    return None


def _extract_items(resp: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(resp, dict) or not resp.get("ok"):
        return []
    result = resp.get("result")
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        return [it for it in result["items"] if isinstance(it, dict)]
    if isinstance(result, list):
        return [it for it in result if isinstance(it, dict)]
    return []


def _extract_cursor(resp: dict[str, Any]) -> str:
    result = resp.get("result") if isinstance(resp, dict) else None
    if isinstance(result, dict):
        return str(result.get("cursor") or "")
    return ""


async def _fetch_collections(
    apilarim: ApilarimService, mode: str
) -> tuple[list[dict[str, Any]], str | None]:
    if mode == "rent":
        resp = await apilarim.get_rent_collections()
    else:
        resp = await apilarim.get_nft_collections()
    if not resp.get("ok"):
        return [], str(resp.get("message") or "Kolleksiyalarni yuklab bo‘lmadi.")
    result = resp.get("result")
    items: list[Any] = []
    if isinstance(result, dict) and isinstance(result.get("collections"), list):
        items = result["collections"]
    elif isinstance(result, list):
        items = result
    return [c for c in items if isinstance(c, dict)], None


async def _fetch_items(
    apilarim: ApilarimService,
    mode: str,
    collection_address: str,
    cursor: str,
) -> tuple[list[dict[str, Any]], str, str | None]:
    if mode == "rent":
        resp = await apilarim.get_rent_gifts(
            collection_address=collection_address,
            limit=PAGE_SIZE,
            cursor=cursor,
        )
    else:
        resp = await apilarim.get_nft_gifts(
            collection_address=collection_address,
            limit=PAGE_SIZE,
            cursor=cursor,
        )
    if not resp.get("ok"):
        return [], cursor, str(resp.get("message") or "NFT'larni yuklab bo‘lmadi.")
    return _extract_items(resp), _extract_cursor(resp), None


async def _send_or_edit_rich(
    target: Message | CallbackQuery,
    rich_message: Any,
    fallback_html: str,
    reply_markup: Any = None,
) -> None:
    if isinstance(target, CallbackQuery):
        if target.message is not None:
            await safe_edit_rich_or_fallback(
                target.message,
                rich_message,
                fallback_html=fallback_html,
                reply_markup=reply_markup,
            )
    else:
        await send_rich_or_fallback(
            target,
            rich_message,
            fallback_html=fallback_html,
            reply_markup=reply_markup,
        )


async def _send_items_view(
    target: Message | CallbackQuery,
    apilarim: ApilarimService,
    mode: str,
    collection_address: str,
    state: FSMContext,
) -> None:
    items, cursor, error = await _fetch_items(apilarim, mode, collection_address, "")
    if error:
        fallback = f"{ce('alert')} {html.escape(error)}"
        await _send_or_edit_rich(
            target,
            build_panel_rich_message(
                "Xatolik",
                "alert",
                paragraphs=[str(error)],
                footer=[rich_ce("sparkle"), " Bosh menyuga qayting"],
            ),
            fallback_html=fallback,
            reply_markup=apilarim_nft_menu_keyboard(),
        )
        return
    await state.update_data(
        nft_mode=mode,
        collection_address=collection_address,
        nft_items=items,
        nft_cursor=cursor,
    )
    is_rent = mode == "rent"
    title = "NFT ijarasi katalogi" if is_rent else "NFT sotib olish katalogi"
    icon = "diamond" if is_rent else "gift"
    fallback = (
        f"{ce('diamond')} <b>NFT ijarasi katalogi</b>\n\nKerakli NFT'ni tanlang:"
        if is_rent
        else f"{ce('gift')} <b>NFT sotib olish katalogi</b>\n\nKerakli NFT'ni tanlang:"
    )
    kb = apilarim_items_keyboard(items, mode, cursor)
    await _send_or_edit_rich(
        target,
        build_panel_rich_message(
            title,
            icon,
            kv=[("NFTlar", f"{len(items)} ta")],
            paragraphs=["Kerakli NFT'ni tanlang:"],
            footer=[rich_ce("hourglass"), " Tanlov kutilmoqda"],
        ),
        fallback_html=fallback,
        reply_markup=kb,
    )


async def _send_payment(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    text_service: TextService,
    *,
    order_type: str,
    target: str,
    quantity: int,
    amount_uzs: int,
    item_title: str,
    params: dict[str, Any],
    user_id: int | None = None,
    user_ref: Any = None,
) -> None:
    uid = user_id if user_id is not None else message.from_user.id
    actor = user_ref if user_ref is not None else message.from_user
    order_uid = OrderService.generate_order_uid()
    created = await order_repo.create_order(
        order_uid=order_uid,
        user_id=uid,
        order_type=order_type,
        target=target,
        quantity=quantity,
        amount_uzs=amount_uzs,
        payment_method="p2p_card",
        status="pending",
        item_title=item_title,
        params=params,
    )
    await log_order_created(bot, config, created, actor, text_service)
    await state.update_data(order_uid=order_uid)
    await state.set_state(ApilarimNftState.waiting_for_payment)

    user = await user_repo.get_by_id(uid)
    show_balance_btn = bool(user and float(user["balance"]) >= amount_uzs)
    card_number = text_service.get_setting("card_number", "8600 0000 0000 0000")
    card_holder = text_service.get_setting("card_holder", "Admin Name")

    invoice = text_service.get_text(
        "payment_invoice",
        order_uid=order_uid,
        item_title=item_title,
        target=target,
        amount=f"{amount_uzs:,}",
        card_number=card_number,
        card_holder=card_holder,
    )
    rich_inv = build_invoice_rich_message(
        order_uid=order_uid,
        item_title=item_title,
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


@router.message(DynamicButtonFilter("btn_nft_rent"))
async def open_apilarim_nft_menu(
    message: Message,
    state: FSMContext,
    text_service: TextService,
    user_repo: UserRepository,
) -> None:
    await state.clear()
    rent_on = _service_enabled(text_service, "rent")
    buy_on = _service_enabled(text_service, "buy")
    if not (rent_on or buy_on):
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                "NFT xizmatlari o‘chirilgan",
                "warning",
                paragraphs=["NFT ijarasi va sotib olish hozircha mavjud emas. Keyinroq qayta urinib ko‘ring."],
                footer=[rich_ce("sparkle"), " Boshqa xizmatlardan foydalaning"],
            ),
            fallback_html=(
                f"{ce('warning')} NFT xizmatlari hozircha o‘chirilgan. Keyinroq qayta urinib ko‘ring."
            ),
            reply_markup=main_menu_keyboard(text_service),
        )
        return
    tc_link = await user_repo.get_tc_account_link(message.from_user.id)
    text = (
        f"{ce('diamond')} <b>NFT bo‘limi</b>\n\n"
        "NFT'larni ijaraga oling yoki sotib oling. Ijaraga olingan NFT'ni "
        "<code>tc://</code> havola orqali profilingizga chiqarishingiz mumkin:"
    )
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "NFT bo‘limi",
            "diamond",
            kv=[
                ("Ijara", "tc:// ko‘rsatish bilan kunlik"),
                ("Sotib olish", "TON yoki username orqali"),
            ],
            paragraphs=[
                "NFT'larni ijaraga oling yoki sotib oling.",
                "Ijaraga olingan NFT'ni tc:// havola orqali profilingizga chiqarishingiz mumkin.",
            ],
            footer=[rich_ce("sparkle"), " Kerakli rejimni tanlang"],
        ),
        fallback_html=text,
        reply_markup=apilarim_nft_menu_keyboard(bool(tc_link)),
    )


@router.callback_query(F.data == "apirm_back")
async def apirm_back_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
    user_repo: UserRepository,
) -> None:
    await state.clear()
    tc_link = await user_repo.get_tc_account_link(callback.from_user.id)
    if callback.message:
        fallback = (
            f"{ce('diamond')} <b>NFT bo‘limi</b>\n\nNFT'larni ijaraga oling yoki sotib oling:"
        )
        await safe_edit_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "NFT bo‘limi",
                "diamond",
                kv=[
                    ("Ijara", "tc:// ko‘rsatish bilan kunlik"),
                    ("Sotib olish", "TON yoki username orqali"),
                ],
                paragraphs=["Kerakli rejimni tanlang:"],
                footer=[rich_ce("sparkle"), " NFT katalogi"],
            ),
            fallback_html=fallback,
            reply_markup=apilarim_nft_menu_keyboard(bool(tc_link)),
        )
    await callback.answer()


def _profile_menu_text(tc_link: str | None) -> str:
    if tc_link:
        return (
            f"{ce('check')} <b>Profil ulangan</b>\n\n"
            f"{ce('key')} tc:// havola:\n<code>{html.escape(tc_link)}</code>\n\n"
            "Ijaraga olingan NFT'ni «Mening ijaralarim» bo‘limidan profilga chiqarishingiz mumkin."
        )
    return (
        f"{ce('key')} <b>Profilni ulash (tc://)</b>\n\n"
        "Ijaraga olingan NFT Gift'ni Telegram profilingizda ko‘rsatish uchun shaxsiy "
        "<code>tc://</code> havolangizni ulang.\n\n"
        "Namuna: <code>tc://account?id=123456789</code>"
    )


@router.callback_query(F.data == "apirm_tc_panel")
async def apirm_tc_panel_cb(
    callback: CallbackQuery,
    state: FSMContext,
    user_repo: UserRepository,
) -> None:
    await state.clear()
    tc_link = await user_repo.get_tc_account_link(callback.from_user.id)
    if callback.message:
        if tc_link:
            rich = build_panel_rich_message(
                "Profil ulangan",
                "check",
                kv=[("tc:// havola", tc_link)],
                paragraphs=["Ijaraga olingan NFT'ni «Mening ijaralarim» bo‘limidan profilga chiqarishingiz mumkin."],
                footer=[rich_ce("key"), " Profil ulangan"],
            )
        else:
            rich = build_panel_rich_message(
                "Profilni ulash (tc://)",
                "key",
                paragraphs=[
                    "Ijaraga olingan NFT Gift'ni Telegram profilingizda ko‘rsatish uchun shaxsiy tc:// havolangizni ulang.",
                    "Namuna: tc://account?id=123456789",
                ],
                footer=[rich_ce("key"), " tc:// havola kutilmoqda"],
            )
        await safe_edit_rich_or_fallback(
            callback.message,
            rich,
            fallback_html=_profile_menu_text(tc_link),
            reply_markup=apilarim_profile_keyboard(bool(tc_link)),
        )
    await callback.answer()


@router.callback_query(F.data == "apirm_tc_set")
async def apirm_tc_set_cb(
    callback: CallbackQuery,
    state: FSMContext,
    user_repo: UserRepository,
) -> None:
    current = await user_repo.get_tc_account_link(callback.from_user.id)
    await state.set_state(ApilarimNftState.tg_link)
    if callback.message:
        fallback = (
            f"{ce('key')} <b>tc:// havolani kiriting</b>\n\n"
            "Telegram profilingizdagi NFT Gift'ni ulash uchun shaxsiy "
            "<code>tc://</code> havolangizni yuboring.\n\n"
            + (
                f"Hozirgi havola:\n<code>{html.escape(current)}</code>\n\n"
                if current
                else ""
            )
            + "Namuna: <code>tc://account?id=123456789</code>"
        )
        kv = [("Hozirgi havola", current)] if current else None
        await safe_edit_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "tc:// havolani kiriting",
                "key",
                kv=kv,
                paragraphs=[
                    "Telegram profilingizdagi NFT Gift'ni ulash uchun shaxsiy tc:// havolangizni yuboring.",
                    "Namuna: tc://account?id=123456789",
                ],
                footer=[rich_ce("hourglass"), " tc:// havola kutilmoqda"],
            ),
            fallback_html=fallback,
        )
    await callback.answer()


@router.callback_query(F.data == "apirm_tc_remove")
async def apirm_tc_remove_cb(
    callback: CallbackQuery,
    state: FSMContext,
    user_repo: UserRepository,
) -> None:
    await user_repo.get_or_create(
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
    )
    await user_repo.set_tc_account_link(callback.from_user.id, None)
    await state.clear()
    if callback.message:
        await safe_edit_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "Profilni ulash (tc://)",
                "key",
                paragraphs=[
                    "Ijaraga olingan NFT Gift'ni Telegram profilingizda ko‘rsatish uchun shaxsiy tc:// havolangizni ulang.",
                    "Namuna: tc://account?id=123456789",
                ],
                footer=[rich_ce("key"), " tc:// havola kutilmoqda"],
            ),
            fallback_html=_profile_menu_text(None),
            reply_markup=apilarim_profile_keyboard(False),
        )
    await callback.answer("Ulanish o‘chirildi.")


@router.message(ApilarimNftState.tg_link, F.text, ~F.text.startswith("/"))
async def process_tc_link(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    apilarim_service: ApilarimService,
    user_repo: UserRepository,
    admin_service: AdminService,
) -> None:
    link = message.text.strip()
    if not is_valid_tc_link(link):
        await safe_answer(
            message,
            f"{ce('warning')} tc:// havola noto‘g‘ri. "
            "Namuna: <code>tc://account?id=123456789</code>",
        )
        return
    await user_repo.get_or_create(
        message.from_user.id, message.from_user.username, message.from_user.full_name
    )
    await user_repo.set_tc_account_link(message.from_user.id, link)
    data = await state.get_data()
    pending_nft = str(data.get("pending_display_nft") or "").strip()
    await state.clear()
    if pending_nft:
        resp = await apilarim_service.tg_display(
            nft_address=pending_nft, customer_id=f"tg_{message.from_user.id}"
        )
        await _notify_admins_profile_display(
            bot, admin_service, message.from_user, pending_nft, link
        )
        if isinstance(resp, dict) and resp.get("ok"):
            notice = "So‘rov yuborildi. NFT profilingizga chiqarilmoqda!"
        else:
            notice = "So‘rov adminlarga yuborildi. Tez orada profilga chiqariladi."
        await send_rich_or_fallback(
            message,
            build_panel_rich_message(
                "tc:// havola saqlandi",
                "check",
                kv=[("tc://", link)],
                paragraphs=[notice],
                footer=[rich_ce("sparkle"), " Profil tayyor"],
            ),
            fallback_html=f"{ce('check')} <b>tc:// havola saqlandi.</b>\n\n{notice}",
            reply_markup=apilarim_nft_menu_keyboard(True),
        )
        return
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            "tc:// havola saqlandi",
            "check",
            kv=[("tc://", link)],
            paragraphs=["Endi «Mening ijaralarim» bo‘limidan NFT'ni profilga chiqarishingiz mumkin."],
            footer=[rich_ce("sparkle"), " Profil ulandi"],
        ),
        fallback_html=(
            f"{ce('check')} <b>tc:// havola saqlandi.</b>\n\n"
            f"<code>{html.escape(link)}</code>\n\n"
            "Endi «Mening ijaralarim» bo‘limidan NFT'ni profilga chiqarishingiz mumkin."
        ),
        reply_markup=apilarim_nft_menu_keyboard(True),
    )


@router.callback_query(F.data == "apirm_my_rentals")
async def apirm_my_rentals_cb(
    callback: CallbackQuery,
    state: FSMContext,
    apilarim_service: ApilarimService,
    user_repo: UserRepository,
) -> None:
    user_id = callback.from_user.id
    tc_link = await user_repo.get_tc_account_link(user_id)
    resp = await apilarim_service.get_my_rentals(customer_id=f"tg_{user_id}")
    items: list[dict[str, Any]] = []
    if isinstance(resp, dict) and resp.get("ok"):
        result = resp.get("result")
        if isinstance(result, dict) and isinstance(result.get("items"), list):
            items = [it for it in result["items"] if isinstance(it, dict)]
    await state.update_data(my_rentals=items)
    if items:
        text = (
            f"{ce('diamond')} <b>Mening ijaralarim</b>\n\n"
            "Profilga chiqarmoqchi bo‘lgan NFT'ni tanlang:"
        )
        rich = build_panel_rich_message(
            "Mening ijaralarim",
            "diamond",
            kv=[("Faol ijaralar", f"{len(items)} ta")],
            paragraphs=["Profilga chiqarmoqchi bo‘lgan NFT'ni tanlang:"],
            footer=[rich_ce("hourglass"), " Tanlov kutilmoqda"],
        )
    elif isinstance(resp, dict) and not resp.get("ok"):
        err = str(resp.get("message") or "Ijaralarni yuklab bo‘lmadi.")
        text = f"{ce('alert')} {html.escape(err)}"
        rich = build_panel_rich_message(
            "Xatolik", "alert", paragraphs=[err],
            footer=[rich_ce("sparkle"), " Qayta urinib ko‘ring"],
        )
    else:
        text = (
            f"{ce('hourglass')} <b>Faol ijaralar yo‘q</b>\n\n"
            "Hozircha profilga chiqarish uchun faol NFT ijarangiz topilmadi."
        )
        rich = build_panel_rich_message(
            "Faol ijaralar yo‘q",
            "hourglass",
            paragraphs=["Hozircha profilga chiqarish uchun faol NFT ijarangiz topilmadi."],
            footer=[rich_ce("sparkle"), " NFT ijaraga oling"],
        )
    if callback.message:
        await safe_edit_rich_or_fallback(
            callback.message,
            rich,
            fallback_html=text,
            reply_markup=apilarim_rentals_keyboard(items, bool(tc_link)),
        )
    await callback.answer()


async def _notify_admins_profile_display(
    bot: Bot,
    admin_service: AdminService,
    user: Any,
    nft_address: str,
    tc_link: str,
) -> None:
    user_ref = f"<code>{getattr(user, 'id', '')}</code>"
    username = getattr(user, "username", None)
    if username:
        user_ref += f" (@{html.escape(str(username))})"
    text = (
        f"{ce('gift')} <b>NFT profilga chiqarish so‘rovi</b>\n\n"
        f"{ce('user')} Foydalanuvchi: {user_ref}\n"
        f"{ce('card')} NFT manzil: <code>{html.escape(nft_address)}</code>\n"
        f"tc havola: <code>{html.escape(tc_link)}</code>"
    )
    for admin_id in await admin_service.admin_ids():
        try:
            await safe_send_message(bot, admin_id, text)
        except Exception:
            pass


@router.callback_query(F.data.startswith("apirm_display:"))
async def apirm_display_cb(
    callback: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    config: Config,
    apilarim_service: ApilarimService,
    user_repo: UserRepository,
    admin_service: AdminService,
) -> None:
    _, raw_idx = callback.data.split(":", 1)
    data = await state.get_data()
    items = data.get("my_rentals") or []
    try:
        idx = int(raw_idx)
    except ValueError:
        await callback.answer("Noto‘g‘ri tanlov.", show_alert=True)
        return
    if not (0 <= idx < len(items)):
        await callback.answer("Ijara topilmadi. Ro‘yxatni yangilang.", show_alert=True)
        return
    nft = items[idx]
    nft_address = str(nft.get("nft_address") or "").strip()
    if not nft_address:
        await callback.answer("NFT manzili mavjud emas.", show_alert=True)
        return
    tc_link = await user_repo.get_tc_account_link(callback.from_user.id)
    if not tc_link:
        await callback.answer("Avval tc:// havolani kiriting.", show_alert=True)
        await state.update_data(pending_display_nft=nft_address)
        await state.set_state(ApilarimNftState.tg_link)
        if callback.message:
            await safe_edit_text(
                callback.message,
                f"{ce('key')} <b>tc:// havolani kiriting</b>\n\n"
                "NFT'ni profilga chiqarish uchun shaxsiy <code>tc://</code> "
                "havolangizni yuboring.\n\n"
                "Namuna: <code>tc://account?id=123456789</code>",
            )
        return
    resp = await apilarim_service.tg_display(
        nft_address=nft_address, customer_id=f"tg_{callback.from_user.id}"
    )
    await _notify_admins_profile_display(
        bot, admin_service, callback.from_user, nft_address, tc_link
    )
    if isinstance(resp, dict) and resp.get("ok"):
        await callback.answer(
            "So‘rov yuborildi. NFT profilingizga chiqarilmoqda!", show_alert=True
        )
    else:
        await callback.answer(
            "So‘rov adminlarga yuborildi. Tez orada profilga chiqariladi.",
            show_alert=True,
        )


@router.callback_query(F.data.startswith("apirm_mode:"))
async def apirm_mode_cb(
    callback: CallbackQuery,
    state: FSMContext,
    apilarim_service: ApilarimService,
    text_service: TextService,
) -> None:
    mode = callback.data.split(":", 1)[1]
    if mode not in APILARIM_TOGGLE_KEYS:
        await callback.answer("Noto‘g‘ri bo‘lim.", show_alert=True)
        return
    if not _service_enabled(text_service, mode):
        await callback.answer("Bu xizmat o‘chirilgan.", show_alert=True)
        return
    await state.update_data(nft_mode=mode)
    collections, error = await _fetch_collections(apilarim_service, mode)
    is_rent = mode == "rent"
    rich_title = "NFT ijarasi" if is_rent else "NFT sotib olish"
    rich_icon = "diamond" if is_rent else "gift"
    if error:
        fallback = f"{ce('alert')} {html.escape(error)}"
        if callback.message:
            await safe_edit_rich_or_fallback(
                callback.message,
                build_panel_rich_message(
                    "Xatolik", "alert", paragraphs=[str(error)],
                    footer=[rich_ce("sparkle"), " Qayta urinib ko‘ring"],
                ),
                fallback_html=fallback,
                reply_markup=apilarim_nft_menu_keyboard(),
            )
        await callback.answer()
        return
    await state.update_data(collections=collections)
    title = (
        f"{ce('diamond')} <b>NFT ijarasi</b> — kolleksiya tanlang:"
        if is_rent
        else f"{ce('gift')} <b>NFT sotib olish</b> — kolleksiya tanlang:"
    )
    if collections:
        if callback.message:
            await safe_edit_rich_or_fallback(
                callback.message,
                build_panel_rich_message(
                    f"{rich_title} — kolleksiya",
                    rich_icon,
                    kv=[("Kolleksiyalar", f"{len(collections)} ta")],
                    paragraphs=["Kerakli kolleksiyani tanlang:"],
                    footer=[rich_ce("hourglass"), " Tanlov kutilmoqda"],
                ),
                fallback_html=title,
                reply_markup=apilarim_collections_keyboard(collections, mode),
            )
    else:
        await _send_items_view(
            callback, apilarim_service, mode, "", state
        )
        return
    await callback.answer()


@router.callback_query(F.data.startswith("apirm_collections:"))
async def apirm_collections_cb(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    mode = callback.data.split(":", 1)[1]
    data = await state.get_data()
    collections = data.get("collections") or []
    is_rent = mode == "rent"
    rich_title = "NFT ijarasi" if is_rent else "NFT sotib olish"
    rich_icon = "diamond" if is_rent else "gift"
    title = (
        f"{ce('diamond')} <b>NFT ijarasi</b> — kolleksiya tanlang:"
        if is_rent
        else f"{ce('gift')} <b>NFT sotib olish</b> — kolleksiya tanlang:"
    )
    if callback.message:
        await safe_edit_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                f"{rich_title} — kolleksiya",
                rich_icon,
                kv=[("Kolleksiyalar", f"{len(collections)} ta")],
                paragraphs=["Kerakli kolleksiyani tanlang:"],
                footer=[rich_ce("hourglass"), " Tanlov kutilmoqda"],
            ),
            fallback_html=title,
            reply_markup=apilarim_collections_keyboard(collections, mode),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("apirm_col:"))
async def apirm_col_cb(
    callback: CallbackQuery,
    state: FSMContext,
    apilarim_service: ApilarimService,
) -> None:
    _, mode, raw_idx = callback.data.split(":", 2)
    data = await state.get_data()
    collections = data.get("collections") or []
    collection_address = ""
    if raw_idx != "all":
        try:
            idx = int(raw_idx)
        except ValueError:
            await callback.answer("Noto‘g‘ri tanlov.", show_alert=True)
            return
        if 0 <= idx < len(collections):
            collection_address = str(collections[idx].get("address") or "")
    await _send_items_view(
        callback, apilarim_service, mode, collection_address, state
    )
    await callback.answer()


@router.callback_query(F.data.startswith("apirm_more:"))
async def apirm_more_cb(
    callback: CallbackQuery,
    state: FSMContext,
    apilarim_service: ApilarimService,
) -> None:
    mode = callback.data.split(":", 1)[1]
    data = await state.get_data()
    cursor = str(data.get("nft_cursor") or "")
    collection_address = str(data.get("collection_address") or "")
    items = list(data.get("nft_items") or [])
    if not cursor:
        await callback.answer("Boshqa NFT yo‘q.", show_alert=True)
        return
    new_items, new_cursor, error = await _fetch_items(
        apilarim_service, mode, collection_address, cursor
    )
    if error:
        await callback.answer(error, show_alert=True)
        return
    items.extend(new_items)
    await state.update_data(nft_items=items, nft_cursor=new_cursor)
    if callback.message:
        is_rent = mode == "rent"
        title = "NFT ijarasi katalogi" if is_rent else "NFT sotib olish katalogi"
        icon = "diamond" if is_rent else "gift"
        fallback = (
            f"{ce('diamond')} <b>NFT ijarasi katalogi</b>"
            if is_rent
            else f"{ce('gift')} <b>NFT sotib olish katalogi</b>"
        ) + "\n\nKerakli NFT'ni tanlang:"
        await safe_edit_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                title,
                icon,
                kv=[("NFTlar", f"{len(items)} ta")],
                paragraphs=["Kerakli NFT'ni tanlang:"],
                footer=[rich_ce("hourglass"), " Tanlov kutilmoqda"],
            ),
            fallback_html=fallback,
            reply_markup=apilarim_items_keyboard(items, mode, new_cursor),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("apirm_item:"))
async def apirm_item_cb(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    _, mode, raw_idx = callback.data.split(":", 2)
    data = await state.get_data()
    items = data.get("nft_items") or []
    try:
        idx = int(raw_idx)
    except ValueError:
        await callback.answer("Noto‘g‘ri tanlov.", show_alert=True)
        return
    if not (0 <= idx < len(items)):
        await callback.answer("NFT topilmadi.", show_alert=True)
        return
    item = items[idx]
    nft_address = str(item.get("nft_address") or "").strip()
    if not nft_address:
        await callback.answer("NFT manzili mavjud emas.", show_alert=True)
        return
    name = str(item.get("nft_name") or item.get("title") or "NFT")[:60]

    if mode == "rent":
        min_days = int(item.get("min_days") or 1)
        max_days = int(item.get("max_days") or 30)
        await state.update_data(selected_item=item)
        await state.set_state(ApilarimNftState.rent_asking_days)
        if callback.message:
            fallback = (
                f"{ce('diamond')} <b>{html.escape(name)}</b>\n\n"
                f"Ijara muddatini kunlarda kiriting ({min_days}–{max_days}):"
            )
            await safe_edit_rich_or_fallback(
                callback.message,
                build_panel_rich_message(
                    name,
                    "diamond",
                    kv=[("Min kun", str(min_days)), ("Max kun", str(max_days))],
                    paragraphs=["Ijara muddatini kunlarda kiriting:"],
                    footer=[rich_ce("hourglass"), " Kunlar kutilmoqda"],
                ),
                fallback_html=fallback,
            )
    else:
        await state.update_data(selected_item=item)
        await state.set_state(ApilarimNftState.buy_asking_recipient)
        if callback.message:
            fallback = (
                f"{ce('gift')} <b>{html.escape(name)}</b>\n\n"
                "NFT'ni qayerga yuborishni kiriting:\n"
                "• TON hamyon manzili (EQ.../UQ.../0:...)\n"
                "• yoki <b>@username</b> (4–32 belgi)"
            )
            await safe_edit_rich_or_fallback(
                callback.message,
                build_panel_rich_message(
                    name,
                    "gift",
                    paragraphs=[
                        "NFT'ni qayerga yuborishni kiriting:",
                        "• TON hamyon manzili (EQ.../UQ.../0:...)",
                        "• yoki @username (4–32 belgi)",
                    ],
                    footer=[rich_ce("hourglass"), " Manzil kutilmoqda"],
                ),
                fallback_html=fallback,
            )
    await callback.answer()


@router.message(
    ApilarimNftState.rent_asking_days, F.text, ~F.text.startswith("/")
)
async def process_rent_days(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    apilarim_service: ApilarimService,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    raw = message.text.strip()
    if not raw.isdigit():
        await safe_answer(message, f"{ce('warning')} Iltimos, kunlar sonini kiriting.")
        return
    days = int(raw)
    data = await state.get_data()
    item = data.get("selected_item") or {}
    min_days = int(item.get("min_days") or 1)
    max_days = int(item.get("max_days") or 30)
    if not (min_days <= days <= max_days):
        await safe_answer(
            message,
            f"{ce('warning')} Muddat {min_days}–{max_days} kun oralig‘ida bo‘lishi kerak.",
        )
        return
    nft_address = str(item.get("nft_address") or "")
    quote_resp = await apilarim_service.get_rent_quote(
        nft_address=nft_address, days=days
    )
    cost = _extract_quote_cost(quote_resp)
    if cost is None:
        await safe_answer(
            message,
            f"{ce('alert')} {html.escape(str(quote_resp.get('message') or 'Narxni hisoblab bo‘lmadi.'))}",
            reply_markup=main_menu_keyboard(text_service),
        )
        await state.clear()
        return
    amount_uzs = _marked_price(cost, _markup_factor(text_service))
    name = str(item.get("nft_name") or item.get("title") or "NFT")[:60]
    tc_link = await user_repo.get_tc_account_link(message.from_user.id)
    await state.update_data(
        rent_days=days,
        rent_amount_uzs=amount_uzs,
        rent_name=name,
    )
    await state.set_state(ApilarimNftState.rent_asking_profile)
    fallback = (
        f"{ce('diamond')} <b>{html.escape(name)}</b>\n\n"
        f"{ce('calendar')} Muddat: <b>{days}</b> kun\n"
        f"{ce('money')} Narx: <b>{amount_uzs:,} so‘m</b>\n\n"
        "Ijaraga olingan NFT'ni <code>tc://</code> havola orqali profilingizga "
        "chiqarishni xohlaysizmi?"
    )
    await send_rich_or_fallback(
        message,
        build_panel_rich_message(
            name,
            "diamond",
            kv=[("Muddat", f"{days} kun"), ("Narx", f"{amount_uzs:,} so‘m")],
            paragraphs=["Ijaraga olingan NFT'ni tc:// havola orqali profilingizga chiqarishni xohlaysizmi?"],
            footer=[rich_ce("hourglass"), " Tanlov kutilmoqda"],
        ),
        fallback_html=fallback,
        reply_markup=apilarim_rent_profile_keyboard(bool(tc_link)),
    )


@router.callback_query(F.data.startswith("apirm_rent_profile:"))
async def apirm_rent_profile_cb(
    callback: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    config: Config,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    choice = callback.data.split(":", 1)[1]
    data = await state.get_data()
    item = data.get("selected_item") or {}
    nft_address = str(item.get("nft_address") or "")
    days = int(data.get("rent_days") or 0)
    amount_uzs = int(data.get("rent_amount_uzs") or 0)
    name = str(data.get("rent_name") or item.get("nft_name") or "NFT")[:60]
    if not nft_address or days <= 0 or amount_uzs <= 0 or callback.message is None:
        await callback.answer("Ma’lumot eskirgan. Qaytadan urinib ko‘ring.", show_alert=True)
        await state.clear()
        return

    params = {
        "nft_address": nft_address,
        "days": days,
        "nft_name": name,
        "kind": "rent",
        "display_to_profile": False,
    }
    if choice == "yes":
        tc_link = await user_repo.get_tc_account_link(callback.from_user.id)
        if not tc_link:
            await state.set_state(ApilarimNftState.rent_asking_profile_link)
            fallback = (
                f"{ce('key')} <b>tc:// havolani kiriting</b>\n\n"
                "NFT profilingizga chiqarilishi uchun shaxsiy <code>tc://</code> "
                "havolangizni yuboring.\n\n"
                "Namuna: <code>tc://account?id=123456789</code>"
            )
            await safe_edit_rich_or_fallback(
                callback.message,
                build_panel_rich_message(
                    "tc:// havolani kiriting",
                    "key",
                    paragraphs=[
                        "NFT profilingizga chiqarilishi uchun shaxsiy tc:// havolangizni yuboring.",
                        "Namuna: tc://account?id=123456789",
                    ],
                    footer=[rich_ce("hourglass"), " tc:// havola kutilmoqda"],
                ),
                fallback_html=fallback,
            )
            await callback.answer()
            return
        params["display_to_profile"] = True
        params["tc_account_link"] = tc_link
    elif choice != "no":
        await callback.answer("Noto‘g‘ri tanlov.", show_alert=True)
        return

    await _send_payment(
        callback.message,
        state,
        bot,
        config,
        order_repo,
        user_repo,
        text_service,
        order_type="apilarim_rent",
        target=nft_address,
        quantity=days,
        amount_uzs=amount_uzs,
        item_title=f"NFT ijara: {name} ({days} kun)",
        params=params,
        user_id=callback.from_user.id,
        user_ref=callback.from_user,
    )
    await callback.answer()


@router.message(
    ApilarimNftState.rent_asking_profile_link, F.text, ~F.text.startswith("/")
)
async def process_rent_profile_link(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    link = message.text.strip()
    if not is_valid_tc_link(link):
        await safe_answer(
            message,
            f"{ce('warning')} tc:// havola noto‘g‘ri. "
            "Namuna: <code>tc://account?id=123456789</code>",
        )
        return
    data = await state.get_data()
    item = data.get("selected_item") or {}
    nft_address = str(item.get("nft_address") or "")
    days = int(data.get("rent_days") or 0)
    amount_uzs = int(data.get("rent_amount_uzs") or 0)
    name = str(data.get("rent_name") or item.get("nft_name") or "NFT")[:60]
    if not nft_address or days <= 0 or amount_uzs <= 0:
        await safe_answer(
            message,
            f"{ce('warning')} Ma’lumot eskirgan. Qaytadan urinib ko‘ring.",
            reply_markup=main_menu_keyboard(text_service),
        )
        await state.clear()
        return
    await user_repo.get_or_create(
        message.from_user.id, message.from_user.username, message.from_user.full_name
    )
    await user_repo.set_tc_account_link(message.from_user.id, link)
    await _send_payment(
        message,
        state,
        bot,
        config,
        order_repo,
        user_repo,
        text_service,
        order_type="apilarim_rent",
        target=nft_address,
        quantity=days,
        amount_uzs=amount_uzs,
        item_title=f"NFT ijara: {name} ({days} kun)",
        params={
            "nft_address": nft_address,
            "days": days,
            "nft_name": name,
            "kind": "rent",
            "display_to_profile": True,
            "tc_account_link": link,
        },
    )


@router.message(
    ApilarimNftState.buy_asking_recipient, F.text, ~F.text.startswith("/")
)
async def process_buy_recipient(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    apilarim_service: ApilarimService,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    text_service: TextService,
) -> None:
    raw = message.text.strip()
    wallet_address = ""
    username = ""
    if raw.startswith("@") or USERNAME_PATTERN.fullmatch(raw.lstrip("@")):
        username = raw.lstrip("@")
    elif is_valid_ton_address(raw):
        wallet_address = raw
    else:
        await safe_answer(
            message,
            f"{ce('warning')} TON hamyon manzili yoki @username kiriting.",
        )
        return

    data = await state.get_data()
    item = data.get("selected_item") or {}
    nft_address = str(item.get("nft_address") or "")
    quote_resp = await apilarim_service.get_nft_quote(nft_address)
    cost = _extract_quote_cost(quote_resp)
    if cost is None:
        # fallback: item narxidan foydalanamiz
        for key in ("price_uzs", "cost_uzs", "min_price_uzs"):
            val = item.get(key)
            if isinstance(val, (int, float)) and val > 0:
                cost = int(val)
                break
    if cost is None:
        await safe_answer(
            message,
            f"{ce('alert')} {html.escape(str(quote_resp.get('message') or 'Narxni hisoblab bo‘lmadi.'))}",
            reply_markup=main_menu_keyboard(text_service),
        )
        await state.clear()
        return
    amount_uzs = _marked_price(cost, _markup_factor(text_service))
    name = str(item.get("nft_name") or item.get("title") or "NFT")[:60]
    recipient = wallet_address or f"@{username}"
    await _send_payment(
        message,
        state,
        bot,
        config,
        order_repo,
        user_repo,
        text_service,
        order_type="apilarim_nft",
        target=recipient,
        quantity=1,
        amount_uzs=amount_uzs,
        item_title=f"NFT sotib olish: {name}",
        params={
            "nft_address": nft_address,
            "wallet_address": wallet_address,
            "username": username,
            "nft_name": name,
            "kind": "buy",
        },
    )


@router.message(
    ApilarimNftState.waiting_for_payment, ~(F.text & F.text.startswith("/"))
)
async def process_apilarim_receipt(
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
        bot, message, state, str(order_uid), order_repo, text_service, admin_service
    )
