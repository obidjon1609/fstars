from dataclasses import dataclass
import hashlib
import hmac
import json
import os
import time
from typing import Any
from urllib.parse import parse_qsl


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class TelegramAuthUser:
    user_id: int
    username: str | None
    full_name: str
    first_name: str
    last_name: str
    language_code: str
    is_premium: bool
    photo_url: str | None = None
    auth_date: int = 0
    is_dev_fallback: bool = False


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    max_age_seconds: int = 86400,
    now_ts: int | None = None,
) -> TelegramAuthUser:
    raw = (init_data or "").strip()
    if not raw:
        raise AuthError(
            "missing_init_data",
            "Telegram WebApp autentifikatsiya ma’lumoti topilmadi.",
            status=401,
        )
    if not bot_token:
        raise AuthError("server_misconfigured", "Bot token sozlanmagan.", status=500)

    pairs = parse_qsl(raw, keep_blank_values=True)
    data: dict[str, str] = {}
    received_hash = ""
    for key, val in pairs:
        if key == "hash":
            received_hash = val
        else:
            data[key] = val

    if not received_hash:
        raise AuthError(
            "invalid_init_data",
            "Telegram imzosi (hash) mavjud emas.",
            status=401,
        )

    data_check_string = "\n".join(
        f"{k}={data[k]}" for k in sorted(data.keys())
    )
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
    ).digest()
    expected_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        raise AuthError(
            "invalid_signature",
            "Telegram WebApp imzosi tasdiqlanmadi.",
            status=401,
        )

    raw_auth_date = data.get("auth_date", "")
    if not raw_auth_date.isdigit():
        raise AuthError(
            "invalid_auth_date",
            "Autentifikatsiya vaqti noto‘g‘ri.",
            status=401,
        )
    auth_date = int(raw_auth_date)
    now = int(time.time()) if now_ts is None else int(now_ts)
    if auth_date - now > 300:
        raise AuthError(
            "invalid_auth_date",
            "Autentifikatsiya vaqti kelajakda ko‘rsatilgan.",
            status=401,
        )
    if max_age_seconds > 0 and (now - auth_date) > max_age_seconds:
        raise AuthError(
            "expired_init_data",
            "Sessiya muddati tugagan. Iltimos, WebApp’ni qayta oching.",
            status=401,
        )

    raw_user = data.get("user")
    if not raw_user:
        raise AuthError(
            "missing_user",
            "Foydalanuvchi ma’lumotlari topilmadi.",
            status=401,
        )
    try:
        user_obj: dict[str, Any] = json.loads(raw_user)
    except json.JSONDecodeError as exc:
        raise AuthError(
            "invalid_user_json",
            "Foydalanuvchi JSON ma’lumotlari noto‘g‘ri.",
            status=401,
        ) from exc

    if not isinstance(user_obj, dict) or not str(user_obj.get("id", "")).isdigit():
        raise AuthError(
            "invalid_user_id",
            "Foydalanuvchi ID noto‘g‘ri.",
            status=401,
        )

    user_id = int(user_obj["id"])
    first_name = str(user_obj.get("first_name") or "").strip()
    last_name = str(user_obj.get("last_name") or "").strip()
    full_name = f"{first_name} {last_name}".strip() or str(
        user_obj.get("username") or f"User {user_id}"
    )
    username = user_obj.get("username")
    if username is not None:
        username = str(username).strip().lstrip("@") or None

    return TelegramAuthUser(
        user_id=user_id,
        username=username,
        full_name=full_name,
        first_name=first_name or full_name,
        last_name=last_name,
        language_code=str(user_obj.get("language_code") or "uz"),
        is_premium=bool(user_obj.get("is_premium")),
        photo_url=str(user_obj["photo_url"]) if user_obj.get("photo_url") else None,
        auth_date=auth_date,
        is_dev_fallback=False,
    )


def get_dev_fallback_user(remote: str | None) -> TelegramAuthUser | None:
    if os.getenv("WEBAPP_DEV_MODE", "").strip() != "1":
        return None
    if remote not in {"127.0.0.1", "::1", "localhost", None}:
        return None
    raw_uid = os.getenv("WEBAPP_DEV_USER_ID", "999999999").strip()
    uid = int(raw_uid) if raw_uid.isdigit() else 999999999
    return TelegramAuthUser(
        user_id=uid,
        username="dev_preview",
        full_name="FStars Preview",
        first_name="FStars",
        last_name="Preview",
        language_code="uz",
        is_premium=True,
        auth_date=int(time.time()),
        is_dev_fallback=True,
    )
