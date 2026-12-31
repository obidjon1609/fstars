"""Run the Flow UI separately while the running bot owns the only SQLite DB."""
import json
import os
import re
from pathlib import Path

import aiohttp
from aiohttp import web

STATIC = Path(__file__).resolve().parent / "static"
ASSETS = ("styles.css", "flow.css", "flow.js", "liquid-glass.js", "app.js")
CLIENT = web.AppKey("client", aiohttp.ClientSession)
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
API_HEADERS = ("X-Telegram-Init-Data", "Authorization", "X-Idempotency-Key")
READS = (
    "bootstrap", "bot/status", "pricing", "balance", "gifts", "orders",
    "rent/collections", "rent/attributes", "rent/gifts", "rent/quote", "rent/my",
    "rent/tg/status", "nft/collections", "nft/gifts", "nft/quote", "nft/my",
)
WRITES = (
    "getInfo", "stars/buy", "premium/buy", "gift/buy", "rent/buy", "rent/extend",
    "rent/tg/connect", "rent/tg/display", "rent/tg/account-link", "rent/tg/disconnect",
    "nft/buy",
)


def railway_origin(name):
    host = os.environ[name]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.up\.railway\.app", host):
        raise ValueError(f"Invalid Railway host in {name}")
    return "https://" + host


def error(status, code, message):
    return web.json_response({"ok": False, "code": code, "message": message},
                             status=status, headers=NO_STORE)


async def index(_request):
    return web.FileResponse(STATIC / "index.html", headers=NO_STORE)


async def asset(request):
    name = request.match_info["name"]
    if name not in ASSETS:
        raise web.HTTPNotFound()
    return web.FileResponse(STATIC / name, headers={
        "Cache-Control": "public, max-age=0, must-revalidate",
        "X-Content-Type-Options": "nosniff",
    })


async def health(request):
    try:
        async with request.app[CLIENT].get("/health", allow_redirects=False, timeout=6) as resp:
            data = await resp.json() if resp.status == 200 else {}
            if isinstance(data, dict) and data.get("ok") is True and data.get("db") == "ok":
                return web.json_response({"ok": True, "db": "ok"}, headers=NO_STORE)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        pass
    return error(503, "UNAVAILABLE", "Xizmat vaqtincha ishlamayapti.")


async def pricing(client, headers, refresh=False):
    path = "/api/v2/pricing" + ("?refresh=1" if refresh else "")
    try:
        async with client.get(path, headers=headers, allow_redirects=False, timeout=9) as resp:
            if refresh and resp.status == 401:
                raise web.HTTPUnauthorized(text=await resp.text(), content_type="application/json", headers=NO_STORE)
            data = await resp.json() if resp.status == 200 else {}
            if isinstance(data, dict) and data.get("ok") is True:
                prices = data.get("pricing")
                if isinstance(prices, dict) and isinstance(prices.get("premium"), list):
                    return prices["premium"]
    except (aiohttp.ClientError, TimeoutError, ValueError):
        pass
    return None


async def pin_premium(client, headers, body):
    """The legacy bot accepts sale_price_uzs. Only forward the verified price."""
    if not isinstance(body, dict) or type(body.get("duration")) is not int or body["duration"] not in (3, 6, 12):
        return error(400, "INVALID_DURATION", "Premium muddati noto‘g‘ri.")
    tiers = await pricing(client, headers, refresh=True)
    values = [tier.get("price_uzs") for tier in tiers or []
              if isinstance(tier, dict) and str(tier.get("months")) == str(body["duration"])]
    if (len(values) != 1 or type(values[0]) not in (int, float)
            or not 0 < values[0] < float("inf") or int(values[0]) != values[0]):
        return error(503, "PRICE_UNAVAILABLE", "Premium narxi tasdiqlanmadi.")
    if type(body.get("expected_cost_uzs")) is not int or body["expected_cost_uzs"] != values[0]:
        return error(409, "PRICE_CHANGED", "Narx o‘zgardi. Yangi summani tekshirib, qayta tasdiqlang.")
    body["sale_price_uzs"] = int(values[0])
    return None


async def forward(request):
    # The router accepts literal paths only. Do not accept a target URL or follow redirects.
    path = request.path
    client = request.app[CLIENT]
    headers = {k: request.headers[k] for k in API_HEADERS if k in request.headers}
    params = [(k, v) for k, v in request.query.items() if k != "initData"]
    payload = None
    try:
        if request.method == "POST":
            if request.content_type != "application/json":
                return error(415, "JSON_REQUIRED", "JSON kerak.")
            try:
                payload = await request.json()
            except (ValueError, RecursionError):
                payload = None
            if not isinstance(payload, dict):
                return error(400, "BAD_REQUEST", "Noto‘g‘ri so‘rov.")
            if path == "/api/v2/premium/buy":
                if not headers.get("X-Telegram-Init-Data") and not headers.get("Authorization"):
                    return error(401, "missing_init_data", "Ilovani Telegram botdan qayta oching.")
                failure = await pin_premium(client, headers, payload)
                if failure is not None:
                    return failure
        async with client.request(request.method, path, headers=headers, params=params,
                                  json=payload, allow_redirects=False) as resp:
            if 300 <= resp.status < 400 or resp.content_type != "application/json":
                return error(502, "UPSTREAM", "Serverdan javob olinmadi.")
            status = resp.status
            raw = await resp.read()
        if path == "/api/v2/bootstrap" and status == 200:
            data = json.loads(raw)
            if data.get("ok") and "premium_price_verified" not in data:
                # Old bootstrap can return fallback tiers during an upstream outage.
                tiers = await pricing(client, headers)
                data["premium_price_verified"] = tiers is not None
                if isinstance(data.get("pricing"), dict):
                    data["pricing"]["premium"] = tiers or []
                return web.json_response(data, headers=NO_STORE)
        return web.Response(body=raw, status=status, content_type="application/json", headers=NO_STORE)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return error(502, "UPSTREAM", "Javob olinmadi. Kabinetdagi holatni tekshiring.")


def create_app(origin):
    app = web.Application(client_max_size=128 * 1024)

    async def session(application):
        async with aiohttp.ClientSession(
            base_url=origin, cookie_jar=aiohttp.DummyCookieJar(), trust_env=False,
            timeout=aiohttp.ClientTimeout(total=32, connect=6),
        ) as client:
            application[CLIENT] = client
            yield

    app.cleanup_ctx.append(session)
    app.router.add_get("/", index)
    app.router.add_get("/app", index)
    app.router.add_get("/static/{name}", asset)
    app.router.add_get("/health", health)
    for name in READS:
        app.router.add_get("/api/v2/" + name, forward, allow_head=False)
    for name in WRITES:
        app.router.add_post("/api/v2/" + name, forward)
    return app


if __name__ == "__main__":
    os.environ.pop("FSTARS_MENU_TOKEN", None)
    web.run_app(create_app(railway_origin("FSTARS_API_HOST")), host="0.0.0.0",
                port=int(os.environ.get("PORT", "8080")), access_log=None)
