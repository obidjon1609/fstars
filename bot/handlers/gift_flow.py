import html
import re
from typing import Any

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.filters import DynamicButtonFilter
from bot.handlers.apilarim_flow import _send_payment
from bot.keyboards.inline import (
    apilarim_gift_error_keyboard,
    apilarim_gift_prompt_keyboard,
    apilarim_gifts_keyboard,
)
from bot.keyboards.reply import main_menu_keyboard
from bot.states import ApilarimGiftState
from bot.ui.custom_emojis import ce, rich_ce
from bot.ui.rich_views import (
    build_panel_rich_message,
    safe_edit_rich_or_fallback,
    send_rich_or_fallback,
)
from bot.ui.telegram_ui import safe_answer, safe_edit_reply_markup
from config import Config
from database.db import LEGACY_DEFAULT_BOT_TEXTS
from database.repositories import OrderRepository, UserRepository
from services.apilarim_service import ApilarimService
from services.pricing_service import getStarsPrice, gift_units
from services.text_service import TextService


router = Router()
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{4,32}$")


def _extract_gifts(resp: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(resp, dict) or not resp.get("ok"):
        return []
    result = resp.get("result")
    items: list[Any] = []
    if isinstance(result, dict):
        for key in ("items", "gifts", "list"):
            if isinstance(result.get(key), list):
                items = result[key]
                break
    elif isinstance(result, list):
        items = result
    return [g for g in items if isinstance(g, dict)]


def _gift_id(gift: dict[str, Any]) -> str:
    return str(gift.get("gift_id") or gift.get("id") or "").strip()


def _gift_title(gift: dict[str, Any]) -> str:
    return str(
        gift.get("title") or gift.get("name") or gift.get("slug") or "Gift"
    ).strip()


def _gift_emoji(gift: dict[str, Any]) -> str:
    return str(gift.get("emoji") or "").strip()


def _gift_stars(gift: dict[str, Any]) -> int:
    return gift_units(gift)


def _sell_price(gift: dict[str, Any], text_service: TextService) -> int:
    return _gift_stars(gift) * getStarsPrice(text_service)


def _gift_label(gift: dict[str, Any], text_service: TextService) -> str:
    emoji = _gift_emoji(gift) or "🎁"
    title = _gift_title(gift)[:28]
    parts = [f"{_sell_price(gift, text_service):,} so‘m"]
    stars = _gift_stars(gift)
    if stars > 0:
        parts.append(f"{stars:,} ⭐")
    return f"{emoji} {title}\n{' · '.join(parts)}"


def _catalog_items(
    gifts: list[dict[str, Any]], text_service: TextService
) -> list[dict[str, Any]]:
    return [
        {"idx": idx, "label": _gift_label(gift, text_service)}
        for idx, gift in enumerate(gifts)
    ]


def _selected_gift(gift: dict[str, Any], text_service: TextService) -> dict[str, Any]:
    return {
        "gift_id": _gift_id(gift),
        "title": _gift_title(gift),
        "emoji": _gift_emoji(gift),
        "stars": _gift_stars(gift),
        "price_uzs": _sell_price(gift, text_service),
    }


def _prompt_text(selected: dict[str, Any], anonymous: bool) -> str:
    emoji = selected.get("emoji") or "🎁"
    title = html.escape(str(selected.get("title") or "Gift"))
    price = int(selected.get("price_uzs") or 0)
    anon_note = (
        "\n\n<i>Anonim rejim yoqilgan — qabul qiluvchi sizni ko‘rmaydi.</i>"
        if anonymous
        else ""
    )
    return (
        f"{ce('gift')} <b>{emoji} {title}</b>\n\n"
        f"Narx: <b>{price:,} so‘m</b>{anon_note}\n\n"
        "Qabul qiluvchi <b>@username</b>’ni yuboring.\n"
        "O‘zingizga yuborish uchun <b>o‘zim</b> deb yozing."
    )


def _catalog_text(count: int) -> str:
    return (
        f"{ce('gift')} <b>Oddiy Giftlar</b>\n\n"
        f"{count} ta sovg‘a mavjud. Keraklisini tanlang:"
    )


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


def _catalog_rich(count: int) -> Any:
    return build_panel_rich_message(
        "Oddiy Giftlar",
        "gift",
        kv=[("Sovg‘alar", f"{count} ta")],
        paragraphs=["Kerakli sovg‘ani tanlang:"],
        footer=[rich_ce("hourglass"), " Tanlov kutilmoqda"],
    )


def _prompt_rich(selected: dict[str, Any], anonymous: bool) -> Any:
    emoji = selected.get("emoji") or "🎁"
    title = str(selected.get("title") or "Gift")
    price = int(selected.get("price_uzs") or 0)
    paragraphs = [
        "Qabul qiluvchi @username’ni yuboring.",
        "O‘zingizga yuborish uchun o‘zim deb yozing.",
    ]
    if anonymous:
        paragraphs.insert(0, "Anonim rejim yoqilgan — qabul qiluvchi sizni ko‘rmaydi.")
    return build_panel_rich_message(
        f"{emoji} {title}",
        "gift",
        kv=[("Narx", f"{price:,} so‘m")],
        paragraphs=paragraphs,
        footer=[rich_ce("hourglass"), " Username kutilmoqda"],
    )


async def _open_gift_catalog(
    target: Message | CallbackQuery,
    state: FSMContext,
    apilarim_service: ApilarimService,
    text_service: TextService,
) -> None:
    if text_service.get_setting("apilarim_gifts_enabled", "1") != "1":
        fallback = f"{ce('warning')} Oddiy giftlar xizmati hozircha o‘chirilgan."
        await _send_or_edit_rich(
            target,
            build_panel_rich_message(
                "Oddiy Giftlar o‘chirilgan",
                "warning",
                paragraphs=["Oddiy giftlar xizmati hozircha o‘chirilgan."],
                footer=[rich_ce("sparkle"), " Keyinroq qayta urinib ko‘ring"],
            ),
            fallback_html=fallback,
            reply_markup=(
                None
                if isinstance(target, CallbackQuery)
                else main_menu_keyboard(text_service)
            ),
        )
        return

    resp = await apilarim_service.get_gifts()
    if not resp.get("ok"):
        err = str(resp.get("message") or "Gift katalogini yuklab bo‘lmadi.")
        fallback = f"{ce('alert')} {html.escape(err)}"
        await _send_or_edit_rich(
            target,
            build_panel_rich_message(
                "Xatolik",
                "alert",
                paragraphs=[err],
                footer=[rich_ce("sparkle"), " Qayta urinib ko‘ring"],
            ),
            fallback_html=fallback,
            reply_markup=apilarim_gift_error_keyboard(),
        )
        return

    gifts = [
        gift
        for gift in _extract_gifts(resp)
        if _gift_id(gift)
        and _gift_stars(gift) > 0
        and gift.get("purchasable") is not False
    ]
    if not gifts:
        fallback = (
            f"{ce('gift')} <b>Oddiy Giftlar</b>\n\n"
            "Hozircha sotib olish mumkin bo‘lgan sovg‘alar topilmadi."
        )
        await _send_or_edit_rich(
            target,
            build_panel_rich_message(
                "Oddiy Giftlar",
                "gift",
                paragraphs=["Hozircha sotib olish mumkin bo‘lgan sovg‘alar topilmadi."],
                footer=[rich_ce("sparkle"), " Keyinroq qayta urinib ko‘ring"],
            ),
            fallback_html=fallback,
            reply_markup=apilarim_gift_error_keyboard(),
        )
        return

    await state.update_data(
        gift_items=gifts,
        gift_page=0,
        gift_anonymous=False,
        selected_gift=None,
    )
    await _send_or_edit_rich(
        target,
        _catalog_rich(len(gifts)),
        fallback_html=_catalog_text(len(gifts)),
        reply_markup=apilarim_gifts_keyboard(_catalog_items(gifts, text_service), 0),
    )


@router.message(DynamicButtonFilter("btn_gift"))
async def open_gifts_catalog(
    message: Message,
    state: FSMContext,
    apilarim_service: ApilarimService,
    text_service: TextService,
) -> None:
    await _open_gift_catalog(message, state, apilarim_service, text_service)


@router.callback_query(F.data == "gift_retry")
async def gift_retry_cb(
    callback: CallbackQuery,
    state: FSMContext,
    apilarim_service: ApilarimService,
    text_service: TextService,
) -> None:
    await callback.answer()
    await _open_gift_catalog(callback, state, apilarim_service, text_service)


@router.callback_query(F.data == "gift_noop")
async def gift_noop_cb(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data.startswith("gift_page:"))
async def gift_page_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
) -> None:
    data = await state.get_data()
    items = data.get("gift_items") or []
    try:
        page = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Noto‘g‘ri sahifa.", show_alert=True)
        return
    await state.update_data(gift_page=page)
    if callback.message is not None:
        await safe_edit_reply_markup(
            callback.message,
            reply_markup=apilarim_gifts_keyboard(
                _catalog_items(items, text_service), page
            ),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("gift_sel:"))
async def gift_select_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
) -> None:
    data = await state.get_data()
    items = data.get("gift_items") or []
    try:
        idx = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Noto‘g‘ri tanlov.", show_alert=True)
        return
    if not (0 <= idx < len(items)):
        await callback.answer("Gift topilmadi. Ro‘yxatni yangilang.", show_alert=True)
        return
    gift = items[idx]
    if _gift_stars(gift) <= 0 or not _gift_id(gift):
        await callback.answer("Bu gift hozir sotib bo‘lmaydi.", show_alert=True)
        return
    anonymous = bool(data.get("gift_anonymous"))
    await state.update_data(selected_gift=_selected_gift(gift, text_service))
    await state.set_state(ApilarimGiftState.waiting_for_recipient)
    selected = _selected_gift(gift, text_service)
    if callback.message is not None:
        await safe_edit_rich_or_fallback(
            callback.message,
            _prompt_rich(selected, anonymous),
            fallback_html=_prompt_text(selected, anonymous),
            reply_markup=apilarim_gift_prompt_keyboard(anonymous),
        )
    await callback.answer()


@router.callback_query(F.data == "gift_anon")
async def gift_anon_cb(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    selected = data.get("selected_gift")
    if not selected:
        await callback.answer("Avval sovg‘ani tanlang.", show_alert=True)
        return
    anonymous = not bool(data.get("gift_anonymous"))
    await state.update_data(gift_anonymous=anonymous)
    if callback.message is not None:
        await safe_edit_rich_or_fallback(
            callback.message,
            _prompt_rich(selected, anonymous),
            fallback_html=_prompt_text(selected, anonymous),
            reply_markup=apilarim_gift_prompt_keyboard(anonymous),
        )
    await callback.answer()


@router.callback_query(F.data == "gift_back")
async def gift_back_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
) -> None:
    data = await state.get_data()
    items = data.get("gift_items") or []
    page = int(data.get("gift_page") or 0)
    await state.set_state(None)
    await state.update_data(selected_gift=None)
    if callback.message is not None:
        await safe_edit_rich_or_fallback(
            callback.message,
            _catalog_rich(len(items)),
            fallback_html=_catalog_text(len(items)),
            reply_markup=apilarim_gifts_keyboard(
                _catalog_items(items, text_service), page
            ),
        )
    await callback.answer()


@router.callback_query(F.data == "gift_close")
async def gift_close_cb(
    callback: CallbackQuery,
    state: FSMContext,
    text_service: TextService,
) -> None:
    await state.clear()
    if callback.message is not None:
        await safe_edit_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "Oddiy Giftlar yopildi",
                "cross",
                paragraphs=["Bo‘lim yopildi."],
                footer=[rich_ce("sparkle"), " Asosiy menyu"],
            ),
            fallback_html=f"{ce('cross')} Oddiy Giftlar bo‘limi yopildi.",
        )
        await send_rich_or_fallback(
            callback.message,
            build_panel_rich_message(
                "Asosiy menyu",
                "check",
                paragraphs=["Kerakli bo‘limni tanlang."],
                footer=[rich_ce("sparkle"), " Menyu tayyor"],
            ),
            fallback_html=f"{ce('check')} Asosiy menyu",
            reply_markup=main_menu_keyboard(text_service),
        )
    await callback.answer()


@router.message(
    ApilarimGiftState.waiting_for_recipient, F.text, ~F.text.startswith("/")
)
async def process_gift_recipient(
    message: Message,
    state: FSMContext,
    bot: Bot,
    config: Config,
    order_repo: OrderRepository,
    user_repo: UserRepository,
    text_service: TextService,
    apilarim_service: ApilarimService,
) -> None:
    data = await state.get_data()
    selected = data.get("selected_gift") or {}
    gift_id = str(selected.get("gift_id") or "")
    latest = await apilarim_service.get_gifts(force=True)
    matches = [g for g in _extract_gifts(latest) if _gift_id(g) == gift_id
               and g.get("purchasable") is not False and g.get("is_available") is not False]
    stars = gift_units(matches[0]) if latest.get("ok") and len(matches) == 1 else 0
    price_uzs = stars * getStarsPrice(text_service)
    if price_uzs != selected.get("price_uzs"):
        await state.clear()
        await safe_answer(message, "Gift narxi o‘zgardi yoki tasdiqlanmadi. Sovg‘ani qayta tanlang.",
                          reply_markup=main_menu_keyboard(text_service))
        return
    if not gift_id or price_uzs <= 0:
        await state.clear()
        await safe_answer(
            message,
            f"{ce('warning')} Sovg‘a tanlovi topilmadi. Qaytadan urinib ko‘ring.",
            reply_markup=main_menu_keyboard(text_service),
        )
        return

    raw_text = message.text.strip()
    self_label, _ = text_service.get_button("btn_self")
    legacy_self = LEGACY_DEFAULT_BOT_TEXTS.get("btn_self", "")
    username = ""
    lowered = raw_text.lower().lstrip("@")
    is_self = (
        raw_text == self_label.strip()
        or (legacy_self and raw_text == legacy_self.strip())
        or lowered in {"me", "self", "men", "o‘zim", "ozim"}
    )
    if is_self:
        username = str(message.from_user.username or "").strip()
        if not username:
            await safe_answer(
                message,
                f"{ce('warning')} Sizda Telegram username yo‘q. Iltimos, qabul qiluvchi "
                "<b>@username</b>’ni yuboring.",
            )
            return
    else:
        cleaned = raw_text.lstrip("@")
        if not USERNAME_PATTERN.fullmatch(cleaned):
            await safe_answer(
                message,
                f"{ce('warning')} Iltimos, to‘g‘ri <b>@username</b> kiriting "
                "(4–32 belgi: lotin harf, raqam, _).",
            )
            return
        username = cleaned

    anonymous = bool(data.get("gift_anonymous"))
    title = str(selected.get("title") or "Gift")[:60]
    await _send_payment(
        message,
        state,
        bot,
        config,
        order_repo,
        user_repo,
        text_service,
        order_type="apilarim_gift",
        target=f"@{username}",
        quantity=1,
        amount_uzs=price_uzs,
        item_title=f"Oddiy Gift: {title}",
        params={
            "gift_id": gift_id,
            "gift_title": title,
            "gift_emoji": str(selected.get("emoji") or ""),
            "anonymous": anonymous,
            "kind": "gift",
        },
    )
