from dataclasses import dataclass
import os
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: tuple[int, ...]
    primary_admin_id: int | None
    gifter_api_url: str
    gifter_api_key: str
    db_path: str
    database_url: str = ""
    webhook_secret: str = ""
    cron_secret: str = ""
    apilarim_api_url: str = "https://69544e6345d5c.xvest5.ru/ApilarimBot/api/v2"
    apilarim_api_key: str = ""
    webapp_host: str = "0.0.0.0"
    webapp_port: int = 8080
    webapp_url: str = ""
    ton_api_url: str = "https://tonapi.io/v2"
    ton_api_key: str = ""
    required_channel: str = ""
    required_channel_link: str = ""
    logs_channel: str = ""


def load_config() -> Config:
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    raw_admins = os.getenv("ADMIN_IDS", "")
    admin_ids = tuple(
        int(item.strip())
        for item in raw_admins.split(",")
        if item.strip().isdigit() and int(item.strip()) > 0
    )
    primary_admin_id = admin_ids[0] if admin_ids else None
    gifter_api_url = os.getenv("GIFTER_API_URL", "").strip().rstrip("/")
    gifter_api_key = os.getenv("GIFTER_API_KEY", "").strip()
    db_path = os.getenv("DB_PATH", "database/bot.db").strip()
    database_url = (
        os.getenv("DATABASE_URL", "").strip()
        or os.getenv("POSTGRES_URL", "").strip()
    )
    webapp_host = os.getenv("WEBAPP_HOST", "0.0.0.0").strip() or "0.0.0.0"
    try:
        webapp_port = int(os.getenv("PORT", os.getenv("WEBAPP_PORT", "8080")))
    except ValueError:
        webapp_port = 8080
    webapp_url = os.getenv("WEBAPP_URL", "").strip().strip('"').strip("'").rstrip("/")
    if webapp_url and not webapp_url.startswith(("http://", "https://")):
        webapp_url = f"https://{webapp_url}"
    ton_api_url = (
        os.getenv("TON_API_URL", "https://tonapi.io/v2").strip().rstrip("/")
        or "https://tonapi.io/v2"
    )
    ton_api_key = os.getenv("TON_API_KEY", "").strip()
    apilarim_api_url = (
        os.getenv("APILARIM_API_URL", "").strip()
        or os.getenv("APILARIM_BASE_URL", "").strip()
        or "https://69544e6345d5c.xvest5.ru/ApilarimBot/api/v2"
    ).rstrip("/")
    apilarim_api_key = os.getenv("APILARIM_API_KEY", "").strip()
    return Config(
        bot_token=bot_token,
        admin_ids=admin_ids,
        primary_admin_id=primary_admin_id,
        gifter_api_url=gifter_api_url,
        gifter_api_key=gifter_api_key,
        db_path=db_path,
        database_url=database_url,
        webhook_secret=os.getenv("WEBHOOK_SECRET", "").strip(),
        cron_secret=os.getenv("CRON_SECRET", "").strip(),
        webapp_host=webapp_host,
        webapp_port=webapp_port,
        webapp_url=webapp_url,
        ton_api_url=ton_api_url,
        ton_api_key=ton_api_key,
        apilarim_api_url=apilarim_api_url,
        apilarim_api_key=apilarim_api_key,
        required_channel=os.getenv("REQUIRED_CHANNEL", "").strip(),
        required_channel_link=os.getenv("REQUIRED_CHANNEL_LINK", "").strip(),
        logs_channel=os.getenv("LOGS_CHANNEL", "").strip(),
    )
