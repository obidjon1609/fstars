import re
from typing import Any


class ApiError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{4,32}$")
POST_LINK_PATTERN = re.compile(
    r"^https?://(?:t\.me|telegram\.me)/[A-Za-z0-9_]{4,}/\d+(?:\?.*)?$"
)
SMM_LINK_PATTERN = re.compile(
    r"^https?://(?:t\.me|telegram\.me)/(?:\+[A-Za-z0-9_-]{6,}|[A-Za-z0-9_]{4,}(?:/\d+)?)(?:\?.*)?$"
)

MAX_POST_STARS = 1_000_000
MAX_ORDER_UZS = 1_000_000_000
MIN_TOPUP_UZS = 1_000

CATALOG_CATEGORIES = frozenset({"stars", "premium", "smm", "gift"})
PAYMENT_METHODS = frozenset({"balance", "telegram_stars", "ton", "p2p_card"})


def parse_positive_int(raw: Any, field: str, minimum: int = 1, maximum: int = 10**9) -> int:
    if isinstance(raw, bool):
        raise ApiError("invalid_number", f"{field} butun son bo‘lishi kerak.")
    try:
        value = int(str(raw).strip().replace(" ", ""))
    except (ValueError, TypeError) as exc:
        raise ApiError("invalid_number", f"{field} noto‘g‘ri formatda.") from exc
    if value < minimum or value > maximum:
        raise ApiError(
            "out_of_range",
            f"{field} {minimum:,} dan {maximum:,} gacha bo‘lishi kerak.",
        )
    return value


def validate_catalog_target(
    category: str,
    raw_target: str,
    user_id: int,
    username: str | None,
) -> str:
    target = (raw_target or "").strip()
    if target.lower() in {"self", "me", "o'zim", "ozim"}:
        return f"@{username}" if username else f"ID:{user_id}"

    if category == "smm":
        if SMM_LINK_PATTERN.match(target):
            return target
        cleaned = target.lstrip("@")
        if USERNAME_PATTERN.fullmatch(cleaned):
            return f"@{cleaned}"
        raise ApiError(
            "invalid_target",
            "SMM uchun @username yoki https://t.me/... kanal/post havolasini kiriting.",
        )

    cleaned = target.lstrip("@")
    if not USERNAME_PATTERN.fullmatch(cleaned):
        raise ApiError(
            "invalid_target",
            "To‘g‘ri Telegram @username kiriting (4–32 belgi) yoki «O‘zimga» ni tanlang.",
        )
    return f"@{cleaned}"


def validate_post_stars_input(
    raw_link: str, raw_quantity: Any, min_stars: int
) -> tuple[str, int]:
    link = (raw_link or "").strip()
    if not POST_LINK_PATTERN.match(link):
        raise ApiError(
            "invalid_link",
            "Ommaviy Telegram post havolasini kiriting (masalan: https://t.me/channel/123).",
        )
    qty = parse_positive_int(
        raw_quantity,
        "Stars miqdori",
        minimum=max(1, min_stars),
        maximum=MAX_POST_STARS,
    )
    return link, qty


def validate_topup_amount(raw_amount: Any) -> int:
    return parse_positive_int(
        raw_amount,
        "To‘ldirish summasi",
        minimum=MIN_TOPUP_UZS,
        maximum=MAX_ORDER_UZS,
    )


def validate_rental_request(raw_nft_id: Any, raw_days: Any) -> tuple[int, int]:
    nft_id = parse_positive_int(raw_nft_id, "NFT ID", minimum=1, maximum=10**9)
    days = parse_positive_int(raw_days, "Ijara muddati", minimum=1, maximum=365)
    return nft_id, days
