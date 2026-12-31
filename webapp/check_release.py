"""One-shot release check. No bot polling, messages, transactions or database writes."""
import asyncio
import os
import sys

import aiohttp

if __package__:
    from .live_frontend import ASSETS, STATIC, railway_origin
else:
    from live_frontend import ASSETS, STATIC, railway_origin


async def verify(session, site):
    async def check(path, status, filename=None):
        async with session.get(site + path, allow_redirects=False) as reply:
            if reply.status != status:
                raise RuntimeError("Unexpected release status")
            if filename:
                if await reply.read() != (STATIC / filename).read_bytes():
                    raise RuntimeError("Unexpected asset bytes")
            elif path == "/health":
                health = await reply.json()
                if health.get("ok") is not True or health.get("db") != "ok":
                    raise RuntimeError("Backend unavailable")
            else:
                body = await reply.json()
                if body.get("ok") is not False or body.get("error", {}).get("code") != "missing_init_data":
                    raise RuntimeError("Unexpected authentication response")

    await asyncio.gather(check("/health", 200), check("/app", 200, "index.html"),
                         check("/api/v2/bootstrap", 401),
                         *(check("/static/" + item, 200, item) for item in ASSETS))
    print("Release verified: 6 matching files, live database health, Telegram auth required", flush=True)


async def activate(call, previous, site):
    current = await call("getChatMenuButton", {})
    new = {"type": "web_app", "text": "Market", "web_app": {"url": site + "/app"}}

    def matches(button, target):
        return (button.get("type") == "web_app" and button.get("text") == "Market"
                and button.get("web_app", {}).get("url") == target)

    if matches(current, site + "/app"):
        return
    if not matches(current, previous + "/app"):
        raise RuntimeError("Unexpected menu")
    if await call("setChatMenuButton", {"menu_button": new}) is not True:
        raise RuntimeError("Menu update failed")
    if not matches(await call("getChatMenuButton", {}), site + "/app"):
        raise RuntimeError("Menu verification failed")


async def main(change_menu):
    stage = "release check"
    try:
        site = railway_origin("RAILWAY_PUBLIC_DOMAIN")
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                         timeout=aiohttp.ClientTimeout(total=18)) as session:
            await verify(session, site)
            if not change_menu:
                return
            stage = "menu settings"
            previous = railway_origin("FSTARS_API_HOST")
            token = os.environ.pop("FSTARS_MENU_TOKEN", "")
            if not token or ":" not in token or "/" in token or site == previous:
                raise RuntimeError("Missing configuration")

            async def telegram(method, payload):
                nonlocal stage
                stage = method
                async with session.post("https://api.telegram.org/bot" + token + "/" + method,
                                        json=payload, allow_redirects=False) as resp:
                    data = await resp.json()
                    if resp.status != 200 or not data.get("ok"):
                        raise RuntimeError("Bot API request failed")
                    stage = "menu comparison"
                    return data["result"]

            await activate(telegram, previous, site)
            print("Verified Telegram default Market menu for " + site + "/app", flush=True)
    except Exception:
        # Never include URLs, raw exceptions or credentials from Telegram in logs.
        raise SystemExit("Release stopped at " + stage) from None


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] == ["--activate-menu"]))
