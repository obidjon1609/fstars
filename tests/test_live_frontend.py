"""Exercise the actual frontend and a loopback upstream. No production credentials."""
import unittest
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from webapp.check_release import activate, verify
from webapp.live_frontend import create_app


class LiveFrontend(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.tiers = [{"months": 3, "price_uzs": 100}]
        self.auth = {"X-Telegram-Init-Data": "unit-test"}
        self.healthy = True

        async def upstream(req):
            if req.path == "/health":
                return web.json_response({"ok": self.healthy, "db": "ok" if self.healthy else "error"})
            if req.headers.get("X-Telegram-Init-Data") != "unit-test":
                return web.json_response({"ok": False, "error": {"code": "missing_init_data"}}, status=401)
            if req.path.endswith("/bootstrap"):
                return web.json_response({"ok": True, "pricing": {"premium": [{"price_uzs": 1}]}})
            if req.path.endswith("/pricing"):
                if self.tiers is None:
                    return web.json_response({"ok": False}, status=503)
                return web.json_response({"ok": True, "pricing": {"premium": self.tiers}})
            if req.path.endswith("/balance"):
                raise web.HTTPFound("/api/v2/orders")
            body = await req.json() if req.method == "POST" else None
            self.calls.append((req.path_qs, body, req.headers.get("X-Idempotency-Key"),
                               req.headers.get("Cookie"), req.headers.get("X-Forwarded-Host")))
            return web.json_response({"ok": True})

        origin = web.Application()
        origin.router.add_route("*", "/{tail:.*}", upstream)
        self.backend = TestServer(origin)
        await self.backend.start_server()
        self.addAsyncCleanup(self.backend.close)
        app = create_app(str(self.backend.make_url("/")).rstrip("/"))
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_release_files_db_and_auth(self):
        await verify(self.client.session, str(self.client.make_url("/")).rstrip("/"))
        self.healthy = False
        self.assertEqual((await self.client.get("/health")).status, 503)

    async def test_only_app_routes_no_redirects_or_bot_control(self):
        for path in ["/static/check_release.py", "/api/admin/users", "/api/v2/elsewhere"]:
            self.assertEqual((await self.client.get(path)).status, 404)
        self.assertEqual((await self.client.post("/api/v2/bot/sync")).status, 404)
        resp = await self.client.get("/api/v2/balance", headers=self.auth)
        self.assertEqual(resp.status, 502)
        self.assertFalse(self.calls)

    async def test_bootstrap_prices_require_live_source(self):
        for value in (self.tiers, None):
            self.tiers = value
            resp = await self.client.get("/api/v2/bootstrap", headers=self.auth)
            body = await resp.json()
            self.assertIs(body["premium_price_verified"], value is not None)
            self.assertEqual(body["pricing"]["premium"], value or [])
            self.assertEqual(resp.headers["Cache-Control"], "no-store")

    async def test_forwarding_only_once_and_header_isolation(self):
        payload = {"amount": 123, "idempotency_key": "one"}
        headers = {**self.auth, "X-Idempotency-Key": "one", "Cookie": "local-only=1",
                   "X-Forwarded-Host": "invalid"}
        resp = await self.client.post("/api/v2/stars/buy", headers=headers, json=payload)
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.calls, [("/api/v2/stars/buy", payload, "one", None, None)])
        await self.client.get("/api/v2/rent/gifts?limit=24&cursor=abc%2B123", headers=self.auth)
        self.assertEqual(self.calls[1][0], "/api/v2/rent/gifts?limit=24&cursor=abc%2B123")

    async def test_premium_only_after_price_check(self):
        async def buy(cost):
            return await self.client.post("/api/v2/premium/buy", headers=self.auth, json={
                "duration": 3, "sale_price_uzs": 1, "expected_cost_uzs": cost, "idempotency_key": "once"})
        for cost in (None, 99, True, "100"):
            self.assertEqual((await buy(cost)).status, 409)
        self.assertFalse(self.calls)
        self.assertEqual((await buy(100)).status, 200)
        self.assertEqual(self.calls[0][1]["sale_price_uzs"], 100)
        self.tiers *= 2
        self.assertEqual((await buy(100)).status, 503)
        self.tiers = None
        self.assertEqual((await buy(100)).status, 503)
        self.assertEqual(len(self.calls), 1)

    async def test_no_unauthenticated_purchase(self):
        for headers in ({}, {"X-Telegram-Init-Data": "invalid"}):
            resp = await self.client.post("/api/v2/premium/buy", headers=headers,
                                          json={"duration": 3, "expected_cost_uzs": 100})
            self.assertEqual(resp.status, 401)
        self.assertFalse(self.calls)


class Menu(unittest.IsolatedAsyncioTestCase):
    async def test_compare_before_update_then_confirm(self):
        old = {"type": "web_app", "text": "Market", "web_app": {"url": "https://old/app"}}
        new = {**old, "web_app": {"url": "https://new/app"}}
        call = AsyncMock(side_effect=[old, True, new])
        await activate(call, "https://old", "https://new")
        self.assertEqual([c.args[0] for c in call.await_args_list],
                         ["getChatMenuButton", "setChatMenuButton", "getChatMenuButton"])
        self.assertEqual(call.await_args_list[1].args[1], {"menu_button": new})
        for current in (new, {"type": "commands"}):
            call = AsyncMock(return_value=current)
            if current == new:
                await activate(call, "https://old", "https://new")
            else:
                with self.assertRaises(RuntimeError):
                    await activate(call, "https://old", "https://new")
            call.assert_awaited_once_with("getChatMenuButton", {})
