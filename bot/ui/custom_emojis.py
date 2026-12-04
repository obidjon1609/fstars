from dataclasses import dataclass
import re
from typing import Any
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    RichTextCustomEmoji,
)


@dataclass(frozen=True)
class CustomEmojiSpec:
    emoji_id: str
    fallback: str


CUSTOM_EMOJIS: dict[str, CustomEmojiSpec] = {
    "star": CustomEmojiSpec("5435957248314579621", "⭐"),
    "stars": CustomEmojiSpec("5458799228719472718", "🌟"),
    "gift": CustomEmojiSpec("5199749070830197566", "🎁"),
    "diamond": CustomEmojiSpec("5471952986970267163", "💎"),
    "money": CustomEmojiSpec("5375296873982604963", "💰"),
    "money_wings": CustomEmojiSpec("5472030678633684592", "💸"),
    "coin": CustomEmojiSpec("5379600444098093058", "🪙"),
    "card": CustomEmojiSpec("5418115271267197333", "🪪"),
    "user": CustomEmojiSpec("5373012449597335010", "👤"),
    "users": CustomEmojiSpec("5372926953978341366", "👥"),
    "handshake": CustomEmojiSpec("5357080225463149588", "🤝"),
    "trophy": CustomEmojiSpec("5409008750893734809", "🏆"),
    "crown": CustomEmojiSpec("5467406098367521267", "👑"),
    "cart": CustomEmojiSpec("5431499171045581032", "🛒"),
    "bag": CustomEmojiSpec("5373052667671093676", "🛍"),
    "folder": CustomEmojiSpec("5357315181649076022", "📁"),
    "check": CustomEmojiSpec("5427009714745517609", "✅"),
    "cross": CustomEmojiSpec("5465665476971471368", "❌"),
    "plus": CustomEmojiSpec("5226945370684140473", "➕"),
    "edit": CustomEmojiSpec("5334673106202010226", "✏️"),
    "memo": CustomEmojiSpec("5334882760735598374", "📝"),
    "chart": CustomEmojiSpec("5431577498364158238", "📊"),
    "chart_up": CustomEmojiSpec("5373001317042101552", "📈"),
    "chart_down": CustomEmojiSpec("5361748661640372834", "📉"),
    "refresh": CustomEmojiSpec("5264727218734524899", "🔄"),
    "search": CustomEmojiSpec("5188217332748527444", "🔍"),
    "hourglass": CustomEmojiSpec("5451732530048802485", "⏳"),
    "hourglass_done": CustomEmojiSpec("5451646226975955576", "⌛"),
    "sparkle": CustomEmojiSpec("5472164874886846699", "✨"),
    "party": CustomEmojiSpec("5436040291507247633", "🎉"),
    "fire": CustomEmojiSpec("5420315771991497307", "🔥"),
    "bolt": CustomEmojiSpec("5312016608254762256", "⚡"),
    "rocket": CustomEmojiSpec("5445284980978621387", "🚀"),
    "target": CustomEmojiSpec("5350460637182993292", "🎯"),
    "robot": CustomEmojiSpec("5372981976804366741", "🤖"),
    "home": CustomEmojiSpec("5312486108309757006", "🏠"),
    "briefcase": CustomEmojiSpec("5359785904535774578", "💼"),
    "laptop": CustomEmojiSpec("5350554349074391003", "💻"),
    "megaphone": CustomEmojiSpec("5309984423003823246", "📣"),
    "speech": CustomEmojiSpec("5465300082628763143", "💬"),
    "outbox": CustomEmojiSpec("5433614747381538714", "📤"),
    "inbox": CustomEmojiSpec("5433811242135331842", "📥"),
    "calendar": CustomEmojiSpec("5433614043006903194", "📆"),
    "lock": CustomEmojiSpec("5472308992514464048", "🔐"),
    "key": CustomEmojiSpec("5330115548900501467", "🔑"),
    "warning": CustomEmojiSpec("5379748062124056162", "❗"),
    "alert": CustomEmojiSpec("5377498341074542641", "‼️"),
    "question": CustomEmojiSpec("5377316857231450742", "❓"),
    "top": CustomEmojiSpec("5418085807791545980", "🔝"),
    "bear": CustomEmojiSpec("5397915559037785261", "🧸"),
    "heart_gift": CustomEmojiSpec("5465263910414195580", "💝"),
    "rose": CustomEmojiSpec("5440911110838425969", "🌹"),
    "cake": CustomEmojiSpec("5370999492914976897", "🎂"),
    "ring": CustomEmojiSpec("5402100905883488232", "💍"),
    "gold": CustomEmojiSpec("5280735858926822987", "🥇"),
    "silver": CustomEmojiSpec("5283195573812340110", "🥈"),
    "bronze": CustomEmojiSpec("5282750778409233531", "🥉"),
    "write": CustomEmojiSpec("5238156910363950406", "✍️"),
    "medal": CustomEmojiSpec("5238027455754680851", "🎖"),
    "phone": CustomEmojiSpec("5407025283456835913", "📱"),
}

EFFECT_FIRE = "5104841245755180586"
EFFECT_HEART = "5044134455711629726"
EFFECT_THUMBS_UP = "5107584321108051014"
EFFECT_CELEBRATION = "5046509860389126442"

_TG_EMOJI_RE = re.compile(
    r'<tg-emoji\s+emoji-id="[^"]+">(.*?)</tg-emoji>',
    re.DOTALL,
)


def ce_id(key: str) -> str | None:
    spec = CUSTOM_EMOJIS.get(key)
    return spec.emoji_id if spec else None


def ce(key: str, fallback: str | None = None) -> str:
    spec = CUSTOM_EMOJIS.get(key)
    if spec is None:
        return fallback or ""
    alt = fallback if fallback is not None else spec.fallback
    return f'<tg-emoji emoji-id="{spec.emoji_id}">{alt}</tg-emoji>'


def rich_ce(key: str, fallback: str | None = None) -> RichTextCustomEmoji:
    spec = CUSTOM_EMOJIS[key]
    return RichTextCustomEmoji(
        custom_emoji_id=spec.emoji_id,
        alternative_text=fallback if fallback is not None else spec.fallback,
    )


def product_emoji_key(api_code: str | None, category: str, title: str = "") -> str:
    code = (api_code or "").lower()
    mapping = {
        "bear": "bear",
        "heart": "heart_gift",
        "rose": "rose",
        "cake": "cake",
        "rocket": "rocket",
        "trophy": "trophy",
        "ring": "ring",
        "diamond": "diamond",
    }
    if code in mapping:
        return mapping[code]
    if category == "premium" or code.startswith("prem_"):
        return "diamond"
    if category == "stars" or code.startswith("stars_"):
        return "stars"
    if "🧸" in title:
        return "bear"
    if "💝" in title:
        return "heart_gift"
    if "🌹" in title:
        return "rose"
    if "🎂" in title:
        return "cake"
    if "🚀" in title:
        return "rocket"
    if "🏆" in title:
        return "trophy"
    if "💍" in title:
        return "ring"
    if "💎" in title:
        return "diamond"
    return "gift"


def strip_custom_emojis_html(text: str) -> str:
    return _TG_EMOJI_RE.sub(r"\1", text)


def strip_keyboard_custom_emojis(
    markup: InlineKeyboardMarkup | ReplyKeyboardMarkup | Any,
) -> Any:
    if isinstance(markup, InlineKeyboardMarkup):
        rows = [
            [
                btn.model_copy(update={"icon_custom_emoji_id": None})
                if isinstance(btn, InlineKeyboardButton)
                else btn
                for btn in row
            ]
            for row in markup.inline_keyboard
        ]
        return markup.model_copy(update={"inline_keyboard": rows})
    if isinstance(markup, ReplyKeyboardMarkup):
        rows = [
            [
                btn.model_copy(update={"icon_custom_emoji_id": None})
                if isinstance(btn, KeyboardButton)
                else btn
                for btn in row
            ]
            for row in markup.keyboard
        ]
        return markup.model_copy(update={"keyboard": rows})
    return markup
