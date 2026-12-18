import logging
from typing import Any
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    InputRichBlockButtons,
    InputRichBlockDetails,
    InputRichBlockDivider,
    InputRichBlockFooter,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    Message,
    RichBlockTableCell,
    RichMessageButton,
    RichTextBold,
    RichTextCode,
    RichTextItalic,
    RichTextUnion,
)
from bot.ui.custom_emojis import EFFECT_CELEBRATION, ce, rich_ce
from bot.ui.telegram_ui import safe_answer, safe_edit_text, safe_send_message


logger = logging.getLogger(__name__)


def _cell(
    text: RichTextUnion,
    *,
    is_header: bool = False,
    align: str = "left",
    valign: str = "middle",
) -> RichBlockTableCell:
    return RichBlockTableCell(
        align=align,
        valign=valign,
        text=text,
        is_header=is_header,
    )


def _as_rich_list(value: RichTextUnion | list[Any]) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _kv_table(
    pairs: list[tuple[str, str]],
    *,
    left_header: str = "Ma'lumot",
    right_header: str = "Qiymat",
) -> InputRichBlockTable:
    cells: list[list[RichBlockTableCell]] = [
        [
            _cell(RichTextBold(text=left_header), is_header=True),
            _cell(RichTextBold(text=right_header), is_header=True),
        ]
    ]
    for key, val in pairs:
        cells.append([_cell(key), _cell(val)])
    return InputRichBlockTable(
        is_bordered=True, is_striped=True, is_compact=True, cells=cells
    )


def build_panel_rich_message(
    title: str,
    icon_key: str,
    *,
    kv: list[tuple[str, str]] | None = None,
    paragraphs: list[RichTextUnion | list[Any]] | None = None,
    details: tuple[RichTextUnion | list[Any], RichTextUnion | list[Any]] | None = None,
    buttons: list[RichMessageButton] | None = None,
    footer: RichTextUnion | list[Any] | None = None,
) -> InputRichMessage:
    blocks: list[Any] = [
        InputRichBlockSectionHeading(
            size=2,
            text=[rich_ce(icon_key), " ", RichTextBold(text=title)],
        )
    ]
    if kv:
        blocks.append(_kv_table(kv))
    for paragraph in paragraphs or []:
        blocks.append(InputRichBlockParagraph(text=_as_rich_list(paragraph)))
    if details is not None:
        summary, body = details
        blocks.append(
            InputRichBlockDetails(
                is_open=False,
                summary=_as_rich_list(summary),
                blocks=[InputRichBlockParagraph(text=_as_rich_list(body))],
            )
        )
    if buttons:
        blocks.append(InputRichBlockButtons(align="center", buttons=buttons))
    if footer is not None:
        blocks.append(InputRichBlockFooter(text=_as_rich_list(footer)))
    return InputRichMessage(blocks=blocks)


def _strip_rich_custom_emojis(rich_message: InputRichMessage) -> InputRichMessage:
    if not rich_message.blocks:
        return rich_message

    def _clean_rt(node: Any) -> Any:
        if isinstance(node, list):
            return [_clean_rt(item) for item in node]
        if getattr(node, "type", None) == "custom_emoji":
            return getattr(node, "alternative_text", "")
        if hasattr(node, "text"):
            return node.model_copy(update={"text": _clean_rt(node.text)})
        return node

    def _clean_block(block: Any) -> Any:
        updates: dict[str, Any] = {}
        if hasattr(block, "text") and block.text is not None:
            updates["text"] = _clean_rt(block.text)
        if hasattr(block, "summary") and block.summary is not None:
            updates["summary"] = _clean_rt(block.summary)
        if hasattr(block, "cells") and block.cells is not None:
            updates["cells"] = [
                [
                    cell.model_copy(update={"text": _clean_rt(cell.text)})
                    if cell.text is not None
                    else cell
                    for cell in row
                ]
                for row in block.cells
            ]
        if hasattr(block, "blocks") and block.blocks is not None:
            updates["blocks"] = [_clean_block(b) for b in block.blocks]
        if hasattr(block, "buttons") and block.buttons is not None:
            updates["buttons"] = [
                btn.model_copy(update={"text": _clean_rt(btn.text)})
                for btn in block.buttons
            ]
        return block.model_copy(update=updates) if updates else block

    return rich_message.model_copy(
        update={"blocks": [_clean_block(b) for b in rich_message.blocks]}
    )


async def send_rich_or_fallback(
    message: Message,
    rich_message: InputRichMessage,
    fallback_html: str,
    reply_markup: Any = None,
    message_effect_id: str | None = None,
) -> Message:
    try:
        return await message.answer_rich(
            rich_message=rich_message,
            reply_markup=reply_markup,
            message_effect_id=message_effect_id,
        )
    except TelegramAPIError as exc:
        if "emoji" in str(exc).lower() or "premium" in str(exc).lower():
            try:
                return await message.answer_rich(
                    rich_message=_strip_rich_custom_emojis(rich_message),
                    reply_markup=reply_markup,
                    message_effect_id=message_effect_id,
                )
            except TelegramAPIError as inner_exc:
                logger.warning("Rich message retry failed, falling back to HTML: %s", inner_exc)
        else:
            logger.warning("Rich message failed, falling back to HTML: %s", exc)
    except Exception as exc:
        logger.warning("Unexpected rich message error, falling back to HTML: %s", exc)
    return await safe_answer(
        message,
        fallback_html,
        reply_markup=reply_markup,
        message_effect_id=message_effect_id,
    )


async def safe_edit_rich_or_fallback(
    message: Message,
    rich_message: InputRichMessage,
    fallback_html: str,
    reply_markup: Any = None,
    message_effect_id: str | None = None,
) -> Message | bool:
    try:
        return await message.edit_text(
            rich_message=rich_message,
            reply_markup=reply_markup,
        )
    except TelegramBadRequest as exc:
        msg = str(exc).lower()
        if "message is not modified" in msg:
            return False
        if "emoji" in msg or "premium" in msg:
            try:
                return await message.edit_text(
                    rich_message=_strip_rich_custom_emojis(rich_message),
                    reply_markup=reply_markup,
                )
            except TelegramBadRequest as inner_exc:
                if "message is not modified" in str(inner_exc).lower():
                    return False
                logger.warning("Rich edit retry failed, falling back to HTML: %s", inner_exc)
        else:
            logger.warning("Rich edit failed, falling back to HTML: %s", exc)
    except Exception as exc:
        logger.warning("Unexpected rich edit error, falling back to HTML: %s", exc)
    return await safe_edit_text(
        message,
        fallback_html,
        reply_markup=reply_markup,
    )


async def bot_send_rich_or_fallback(
    bot: Bot,
    chat_id: int | str,
    rich_message: InputRichMessage,
    fallback_html: str,
    reply_markup: Any = None,
    message_effect_id: str | None = None,
) -> Message:
    try:
        return await bot.send_rich_message(
            chat_id=chat_id,
            rich_message=rich_message,
            reply_markup=reply_markup,
            message_effect_id=message_effect_id,
        )
    except TelegramAPIError as exc:
        logger.warning("bot.send_rich_message fallback for chat %s: %s", chat_id, exc)
    return await safe_send_message(
        bot,
        chat_id,
        fallback_html,
        reply_markup=reply_markup,
        message_effect_id=message_effect_id,
    )


def build_welcome_rich_message(
    full_name: str,
    welcome_html: str,
    stars_price: int,
    min_stars: int,
) -> InputRichMessage:
    blocks = [
        InputRichBlockSectionHeading(
            size=2,
            text=[rich_ce("sparkle"), " ", RichTextBold(text=f"Assalomu alaykum, {full_name}!")],
        ),
        InputRichBlockParagraph(
            text=[
                rich_ce("star"),
                " Telegram Stars, ",
                rich_ce("gift"),
                " Giftlar, ",
                rich_ce("diamond"),
                " Premium va NFT ijarasi xizmatlariga xush kelibsiz.",
            ]
        ),
        InputRichBlockDivider(),
        InputRichBlockTable(
            is_bordered=True,
            is_striped=True,
            is_compact=True,
            cells=[
                [
                    _cell([rich_ce("bag"), " ", RichTextBold(text="Xizmat")], is_header=True),
                    _cell([rich_ce("bolt"), " ", RichTextBold(text="Holat / Tarif")], is_header=True),
                ],
                [
                    _cell([rich_ce("star"), " Postga Stars"]),
                    _cell([RichTextCode(text=f"{stars_price:,} so‘m / ⭐"), f" (min {min_stars})"]),
                ],
                [
                    _cell([rich_ce("stars"), " Hisobga Stars"]),
                    _cell([rich_ce("check"), " Tezkor paketlar"]),
                ],
                [
                    _cell([rich_ce("gift"), " Gift & ", rich_ce("diamond"), " Premium"]),
                    _cell([rich_ce("rocket"), " Rasmiy xizmat"]),
                ],
                [
                    _cell([rich_ce("diamond"), " NFT Ijarasi"]),
                    _cell([rich_ce("coin"), " TON orqali kunlik"]),
                ],
            ],
        ),
        InputRichBlockDetails(
            is_open=False,
            summary=[rich_ce("question"), " ", RichTextBold(text="Botdan foydalanish qo‘llanmasi")],
            blocks=[
                InputRichBlockParagraph(
                    text=[
                        "1. Pastdagi menyudan kerakli xizmatni tanlang.\n",
                        "2. P2P karta yoki ichki balans orqali to‘lov qiling.\n",
                        "3. ",
                        rich_ce("handshake"),
                        " Do‘stlarni taklif qilib bonus ishlang!",
                    ]
                )
            ],
        ),
        InputRichBlockButtons(
            align="center",
            buttons=[
                RichMessageButton(
                    text=[rich_ce("chart"), " Jonli kabinet"],
                    callback_data="open_widget:cabinet",
                    style="primary",
                ),
                RichMessageButton(
                    text=[rich_ce("bag"), " Buyurtmalar"],
                    callback_data="open_widget:orders",
                ),
                RichMessageButton(
                    text=[rich_ce("star"), " Stars kalkulyator"],
                    callback_data="open_widget:stars_calc",
                    style="success",
                ),
            ],
        ),
        InputRichBlockFooter(
            text=[rich_ce("fire"), " Quyidagi menyudan bo‘limni tanlang"]
        ),
    ]
    return InputRichMessage(blocks=blocks)


def build_help_rich_message() -> InputRichMessage:
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                size=2,
                text=[rich_ce("question"), " ", RichTextBold(text="FStars yordam markazi")],
            ),
            InputRichBlockParagraph(
                text=[
                    "Kerakli xizmatni menyudan tanlang. Buyurtma holatini ",
                    RichTextCode(text="/orders"),
                    " orqali kuzatishingiz, promo kodni ",
                    RichTextCode(text="/promo"),
                    " orqali faollashtirishingiz mumkin. Sodiqlik darajangiz: ",
                    RichTextCode(text="/loyalty"),
                    ".",
                ]
            ),
            InputRichBlockTable(
                is_bordered=True,
                is_striped=True,
                is_compact=True,
                cells=[
                    [
                        _cell("Bo‘lim", is_header=True),
                        _cell("Qisqa yo‘riqnoma", is_header=True),
                    ],
                    [
                        _cell([rich_ce("gift"), " Xarid"]),
                        _cell("Mahsulotni tanlang, qabul qiluvchini kiriting va to‘lovni bajaring."),
                    ],
                    [
                        _cell([rich_ce("card"), " To‘lov"]),
                        _cell("Karta cheki, Telegram Stars, TON yoki mavjud balansdan foydalaning."),
                    ],
                    [
                        _cell([rich_ce("speech"), " Yordam"]),
                        _cell("Tugma orqali operatorga murojaat yuboring."),
                    ],
                ],
            ),
            InputRichBlockButtons(
                align="center",
                buttons=[
                    RichMessageButton(
                        text=[rich_ce("chart"), " Jonli kabinet"],
                        callback_data="open_widget:cabinet",
                        style="primary",
                    ),
                    RichMessageButton(
                        text=[rich_ce("bag"), " Buyurtmalarim"],
                        callback_data="open_widget:orders",
                    ),
                    RichMessageButton(
                        text=[rich_ce("star"), " Stars kalkulyator"],
                        callback_data="open_widget:stars_calc",
                        style="success",
                    ),
                    RichMessageButton(
                        text=[rich_ce("speech"), " Operatorga yozish"],
                        callback_data="support:new",
                    ),
                    RichMessageButton(
                        text=[rich_ce("gift"), " Promokod"],
                        callback_data="promo:enter",
                    ),
                ],
            ),
            InputRichBlockFooter(text=[rich_ce("sparkle"), " Yordam kerak bo‘lsa, tugmani bosing"]),
        ]
    )


def build_loyalty_rich_message(
    total_spent: float, thresholds: dict[str, int]
) -> InputRichMessage:
    tiers = [
        ("Bronza", 0, "bronze"),
        ("Kumush", thresholds["silver"], "silver"),
        ("Oltin", thresholds["gold"], "gold"),
        ("Platina", thresholds["platinum"], "diamond"),
    ]
    current_index = max(
        index for index, (_, threshold, _) in enumerate(tiers) if total_spent >= threshold
    )
    current_name, current_threshold, current_icon = tiers[current_index]
    next_tier = tiers[current_index + 1] if current_index + 1 < len(tiers) else None
    if next_tier:
        next_name, next_threshold, _ = next_tier
        progress = max(
            0,
            min(
                100,
                int(
                    (total_spent - current_threshold)
                    / max(1, next_threshold - current_threshold)
                    * 100
                ),
            ),
        )
        next_text = f"{next_name} darajasigacha yana {max(0, next_threshold - int(total_spent)):,} so‘m"
    else:
        progress = 100
        next_text = "Eng yuqori darajaga yetdingiz"

    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                size=2,
                text=[rich_ce(current_icon), " ", RichTextBold(text=f"{current_name} darajasi")],
            ),
            InputRichBlockTable(
                is_bordered=True,
                is_striped=True,
                is_compact=True,
                cells=[
                    [_cell("Jami xaridlar", is_header=True), _cell(f"{total_spent:,.0f} so‘m")],
                    [_cell("Keyingi bosqich", is_header=True), _cell(next_text)],
                    [_cell("Taraqqiyot", is_header=True), _cell(f"{progress}%")],
                ],
            ),
            InputRichBlockParagraph(
                text=["Darajangiz xaridlaringiz jami qiymatiga qarab yangilanadi."]
            ),
            InputRichBlockButtons(
                align="center",
                buttons=[
                    RichMessageButton(
                        text=[rich_ce("chart"), " Jonli kabinet"],
                        callback_data="open_widget:cabinet",
                        style="primary",
                    ),
                ],
            ),
            InputRichBlockFooter(text=[rich_ce("trophy"), " Xaridlar bilan keyingi darajaga chiqing"]),
        ]
    )


def build_support_ticket_rich_message(
    ticket_id: int, user_id: int, body: str
) -> InputRichMessage:
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                size=2,
                text=[rich_ce("speech"), " ", RichTextBold(text=f"Yangi murojaat #{ticket_id}")],
            ),
            InputRichBlockTable(
                is_bordered=True,
                is_striped=True,
                is_compact=True,
                cells=[
                    [_cell("Foydalanuvchi", is_header=True), _cell(RichTextCode(text=str(user_id)))],
                    [_cell("Holat", is_header=True), _cell([rich_ce("hourglass"), " Ochiq"])],
                ],
            ),
            InputRichBlockParagraph(text=[body]),
            InputRichBlockButtons(
                align="center",
                buttons=[
                    RichMessageButton(
                        text=[rich_ce("write"), " Javob yozish"],
                        callback_data=f"support_reply:{ticket_id}",
                        style="primary",
                    ),
                    RichMessageButton(
                        text=[rich_ce("check"), " Yopish"],
                        callback_data=f"support_close:{ticket_id}",
                        style="success",
                    ),
                ],
            ),
        ]
    )


def build_promo_redeemed_rich_message(code: str, amount: int) -> InputRichMessage:
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                size=2,
                text=[rich_ce("gift"), " ", RichTextBold(text="Promokod faollashtirildi")],
            ),
            InputRichBlockTable(
                is_bordered=True,
                is_striped=True,
                is_compact=True,
                cells=[
                    [_cell("Kod", is_header=True), _cell(RichTextCode(text=code))],
                    [
                        _cell("Balansga qo‘shildi", is_header=True),
                        _cell(RichTextBold(text=f"{amount:,} so‘m")),
                    ],
                ],
            ),
            InputRichBlockFooter(text=[rich_ce("sparkle"), " Mablag‘ keyingi xaridlarda ishlatiladi"]),
        ]
    )


def build_cabinet_rich_message(
    user: dict[str, Any],
    pending_orders: int,
    support_username: str,
) -> InputRichMessage:
    balance = f"{float(user.get('balance', 0)):,.0f} so‘m"
    spent = f"{float(user.get('total_spent', 0)):,.0f} so‘m"
    refs = f"{int(user.get('referrals_count', 0))} ta"
    blocks = [
        InputRichBlockSectionHeading(
            size=2,
            text=[rich_ce("user"), " ", RichTextBold(text="Shaxsiy kabinet")],
        ),
        InputRichBlockTable(
            is_bordered=True,
            is_striped=True,
            is_compact=True,
            cells=[
                [
                    _cell([rich_ce("card"), " ID"], is_header=True),
                    _cell(RichTextCode(text=str(user["user_id"]))),
                ],
                [
                    _cell([rich_ce("money"), " Balans"], is_header=True),
                    _cell(RichTextBold(text=balance)),
                ],
                [
                    _cell([rich_ce("money_wings"), " Jami xarajat"], is_header=True),
                    _cell(RichTextBold(text=spent)),
                ],
                [
                    _cell([rich_ce("users"), " Takliflar"], is_header=True),
                    _cell(refs),
                ],
                [
                    _cell([rich_ce("hourglass"), " Faol buyurtmalar"], is_header=True),
                    _cell(f"{pending_orders} ta"),
                ],
                [
                    _cell([rich_ce("speech"), " Qo‘llab-quvvatlash"], is_header=True),
                    _cell(support_username),
                ],
            ],
        ),
        InputRichBlockButtons(
            align="center",
            buttons=[
                RichMessageButton(
                    text=[rich_ce("chart"), " Jonli Vidjet"],
                    callback_data="open_widget:cabinet",
                    style="primary",
                ),
                RichMessageButton(
                    text=[rich_ce("star"), " Stars Kalkulyator"],
                    callback_data="open_widget:stars_calc",
                    style="success",
                ),
                RichMessageButton(
                    text=[rich_ce("bag"), " Buyurtmalar vidjeti"],
                    callback_data="open_widget:orders",
                ),
                RichMessageButton(
                    text=[rich_ce("trophy"), " Sodiqlik darajasi"],
                    callback_data="open_loyalty",
                ),
                RichMessageButton(
                    text=[rich_ce("gift"), " Promokod"],
                    callback_data="promo:enter",
                ),
            ],
        ),
        InputRichBlockFooter(
            text=[rich_ce("sparkle"), " Balansingiz barcha xizmatlar uchun avtomatik qo‘llanadi"]
        ),
    ]
    return InputRichMessage(blocks=blocks)


def build_orders_rich_message(orders: list[dict[str, Any]]) -> InputRichMessage:
    status_map: dict[str, tuple[str, str]] = {
        "pending": ("hourglass", "Kutilmoqda"),
        "processing": ("bolt", "Jarayonda"),
        "completed": ("check", "Bajarildi"),
        "partial": ("warning", "Qisman"),
        "rejected": ("cross", "Rad etildi"),
        "api_failed": ("alert", "Xatolik"),
        "review": ("search", "Tekshiruvda"),
        "cancelled": ("cross", "Bekor"),
    }
    type_map = {
        "post_stars": "Post Stars",
        "gift": "Gift",
        "apilarim_gift": "Gift",
        "apilarim_rent": "NFT Ijara",
        "apilarim_nft": "NFT Sotuv",
        "premium": "Premium",
        "stars": "Stars",
        "topup": "To‘ldirish",
    }
    rows: list[list[RichBlockTableCell]] = [
        [
            _cell(RichTextBold(text="ID"), is_header=True),
            _cell(RichTextBold(text="Turi"), is_header=True),
            _cell(RichTextBold(text="Summa"), is_header=True, align="right"),
            _cell(RichTextBold(text="Holat"), is_header=True),
        ]
    ]
    for order in orders:
        ekey, st_label = status_map.get(order["status"], ("memo", str(order["status"])))
        short_uid = str(order["order_uid"])[-8:]
        rows.append(
            [
                _cell(RichTextCode(text=short_uid)),
                _cell(type_map.get(order["order_type"], str(order["order_type"]))),
                _cell(f"{int(order['amount_uzs']):,}", align="right"),
                _cell([rich_ce(ekey), " ", st_label]),
            ]
        )
    blocks = [
        InputRichBlockSectionHeading(
            size=2,
            text=[rich_ce("bag"), " ", RichTextBold(text="Oxirgi buyurtmalaringiz")],
        ),
    ]
    if not orders:
        blocks.append(
            InputRichBlockParagraph(
                text=["Hozircha buyurtmalar yo‘q. Yangi xizmatni menyudan tanlang."]
            )
        )
    blocks.extend(
        [
            InputRichBlockTable(
                is_bordered=True,
                is_striped=True,
                is_compact=True,
                cells=rows,
            ),
            InputRichBlockFooter(
                text=[rich_ce("memo"), f" Jami ko‘rsatildi: {len(orders)} ta buyurtma"]
            ),
            InputRichBlockButtons(
                align="center",
                buttons=[
                    RichMessageButton(
                        text=[rich_ce("refresh"), " Jonli kuzatish"],
                        callback_data="open_widget:orders",
                        style="primary",
                    )
                ],
            ),
        ]
    )
    return InputRichMessage(blocks=blocks)


def build_top_rich_message(top_users: list[dict[str, Any]]) -> InputRichMessage:
    medal_keys = {1: "gold", 2: "silver", 3: "bronze"}
    rows: list[list[RichBlockTableCell]] = [
        [
            _cell(RichTextBold(text="#"), is_header=True, align="center"),
            _cell(RichTextBold(text="Xaridor"), is_header=True),
            _cell(RichTextBold(text="Xarajat"), is_header=True, align="right"),
        ]
    ]
    for idx, usr in enumerate(top_users, start=1):
        name = str(usr.get("full_name") or f"User {usr['user_id']}")[:28]
        spent = f"{float(usr.get('total_spent', 0)):,.0f} so‘m"
        rank_cell: RichTextUnion = (
            [rich_ce(medal_keys[idx])] if idx in medal_keys else RichTextBold(text=str(idx))
        )
        rows.append(
            [
                _cell(rank_cell, align="center"),
                _cell(RichTextBold(text=name) if idx <= 3 else name),
                _cell(spent, align="right"),
            ]
        )
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                size=2,
                text=[rich_ce("trophy"), " ", RichTextBold(text="Eng faol xaridorlar (Top 10)")],
            ),
            InputRichBlockTable(is_bordered=True, is_striped=True, is_compact=True, cells=rows),
            InputRichBlockButtons(
                align="center",
                buttons=[
                    RichMessageButton(
                        text=[rich_ce("chart"), " Jonli kabinet"],
                        callback_data="open_widget:cabinet",
                        style="primary",
                    ),
                ],
            ),
            InputRichBlockFooter(
                text=[rich_ce("crown"), " Ko‘proq xarid qiling va Top reytingdan joy oling!"]
            ),
        ]
    )


def build_invoice_rich_message(
    order_uid: str,
    item_title: str,
    target: str,
    amount_str: str,
    card_number: str,
    card_holder: str,
) -> InputRichMessage:
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                size=2,
                text=[rich_ce("memo"), " ", RichTextBold(text="To‘lov hisob-fakturasi")],
            ),
            InputRichBlockTable(
                is_bordered=True,
                is_striped=True,
                is_compact=True,
                cells=[
                    [_cell("Buyurtma", is_header=True), _cell(RichTextCode(text=order_uid))],
                    [_cell("Xizmat", is_header=True), _cell(RichTextBold(text=item_title))],
                    [_cell("Manzil", is_header=True), _cell(RichTextCode(text=target))],
                    [_cell("Summa", is_header=True), _cell(RichTextBold(text=f"{amount_str} so‘m"))],
                    [_cell("Karta", is_header=True), _cell(RichTextCode(text=card_number))],
                    [_cell("Karta egasi", is_header=True), _cell(card_holder)],
                ],
            ),
            InputRichBlockDetails(
                is_open=False,
                summary=[rich_ce("question"), " ", RichTextBold(text="To‘lov yo‘riqnomasi")],
                blocks=[
                    InputRichBlockParagraph(
                        text=[
                            "1. Yuqoridagi karta raqamini nusxalang.\n",
                            "2. Belgilangan summani to‘liq o‘tkazing.\n",
                            "3. To‘lov chekini (rasm yoki PDF) shu chatga yuboring.",
                        ]
                    )
                ],
            ),
            InputRichBlockFooter(
                text=[
                    rich_ce("hourglass"),
                    " Chek yuborilgach moderatorlar tezda tasdiqlaydi.",
                ]
            ),
        ]
    )


def build_admin_stats_rich_message(
    total_users: int,
    stats: dict[str, int],
    stars_price: int,
) -> InputRichMessage:
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                size=2,
                text=[rich_ce("chart"), " ", RichTextBold(text="Bot statistikasi")],
            ),
            InputRichBlockTable(
                is_bordered=True,
                is_striped=True,
                is_compact=True,
                cells=[
                    [
                        _cell([rich_ce("users"), " Jami foydalanuvchilar"], is_header=True),
                        _cell(RichTextBold(text=f"{total_users:,}")),
                    ],
                    [
                        _cell([rich_ce("bag"), " Jami buyurtmalar"], is_header=True),
                        _cell(RichTextBold(text=f"{stats['total_orders']:,}")),
                    ],
                    [
                        _cell([rich_ce("money"), " Jami tushum"], is_header=True),
                        _cell(RichTextBold(text=f"{stats['total_revenue']:,} so‘m")),
                    ],
                    [
                        _cell([rich_ce("calendar"), " Bugungi buyurtmalar"], is_header=True),
                        _cell(RichTextBold(text=f"{stats['today_orders']:,}")),
                    ],
                    [
                        _cell([rich_ce("chart_up"), " Bugungi tushum"], is_header=True),
                        _cell(RichTextBold(text=f"{stats['today_revenue']:,} so‘m")),
                    ],
                    [
                        _cell([rich_ce("star"), " Post Star narxi"], is_header=True),
                        _cell(RichTextBold(text=f"{stars_price:,} so‘m")),
                    ],
                ],
            ),
            InputRichBlockButtons(
                align="center",
                buttons=[
                    RichMessageButton(
                        text=[rich_ce("chart"), " Admin Jonli Vidjet"],
                        callback_data="open_widget:admin_stats",
                        style="primary",
                    ),
                ],
            ),
            InputRichBlockFooter(
                text=[rich_ce("inbox"), " Baza nusxasini pastdagi tugma orqali yuklab oling"]
            ),
        ]
    )
