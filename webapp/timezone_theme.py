from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DEFAULT_TZ_NAME = "Asia/Tashkent"
UZ_FALLBACK_TZ = timezone(timedelta(hours=5), name="Asia/Tashkent")

SEASON_META: dict[str, dict[str, str]] = {
    "winter": {
        "label": "Qish",
        "emoji": "❄️",
        "tagline": "Muz kristallari va qishki premium muhit",
        "atmosphere": "frost",
    },
    "spring": {
        "label": "Bahor",
        "emoji": "🌸",
        "tagline": "Navro‘z nafasi va yangilanish fasli",
        "atmosphere": "blossom",
    },
    "summer": {
        "label": "Yoz",
        "emoji": "☀️",
        "tagline": "Quyoshli yorqin voha kayfiyati",
        "atmosphere": "sunlit",
    },
    "autumn": {
        "label": "Kuz",
        "emoji": "🍂",
        "tagline": "Oltin kuz va iliq za’faron ohanglar",
        "atmosphere": "amber",
    },
}

DAY_PHASE_META: dict[str, dict[str, str]] = {
    "dawn": {"label": "Tong", "scheme": "light"},
    "day": {"label": "Kunduz", "scheme": "light"},
    "dusk": {"label": "Oqshom", "scheme": "dark"},
    "night": {"label": "Tun", "scheme": "dark"},
}


def _safe_tz(tz_name: str | None) -> tuple[str, tzinfo]:
    candidate = (tz_name or "").strip()
    if candidate and len(candidate) <= 64 and "/" in candidate:
        try:
            return candidate, ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    try:
        return DEFAULT_TZ_NAME, ZoneInfo(DEFAULT_TZ_NAME)
    except ZoneInfoNotFoundError:
        return DEFAULT_TZ_NAME, UZ_FALLBACK_TZ


def season_for_month(month: int) -> str:
    if month in (12, 1, 2):
        return "winter"
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    return "autumn"


def day_phase_for_hour(hour: int) -> str:
    if 5 <= hour < 10:
        return "dawn"
    if 10 <= hour < 17:
        return "day"
    if 17 <= hour < 21:
        return "dusk"
    return "night"


def resolve_timezone_theme(
    tz_name: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    resolved_name, tz = _safe_tz(tz_name)
    base_utc = now_utc or datetime.now(timezone.utc)
    if base_utc.tzinfo is None:
        base_utc = base_utc.replace(tzinfo=timezone.utc)
    local_dt = base_utc.astimezone(tz)

    season = season_for_month(local_dt.month)
    day_phase = day_phase_for_hour(local_dt.hour)
    s_meta = SEASON_META[season]
    p_meta = DAY_PHASE_META[day_phase]

    offset = local_dt.utcoffset() or timedelta(hours=5)
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    abs_min = abs(total_minutes)
    utc_offset = f"UTC{sign}{abs_min // 60:02d}:{abs_min % 60:02d}"

    return {
        "timezone": resolved_name,
        "country": "O‘zbekiston",
        "utc_offset": utc_offset,
        "local_iso": local_dt.isoformat(timespec="seconds"),
        "local_time": local_dt.strftime("%H:%M"),
        "local_date": local_dt.strftime("%d.%m.%Y"),
        "month": local_dt.month,
        "hour": local_dt.hour,
        "season": season,
        "season_label": s_meta["label"],
        "season_emoji": s_meta["emoji"],
        "season_tagline": s_meta["tagline"],
        "atmosphere": s_meta["atmosphere"],
        "day_phase": day_phase,
        "day_phase_label": p_meta["label"],
        "suggested_scheme": p_meta["scheme"],
        "available_seasons": [
            {"id": key, **val} for key, val in SEASON_META.items()
        ],
    }
