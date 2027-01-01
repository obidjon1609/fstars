from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.parse import urlencode

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from config import Config
from database import (
    AuditRepository,
    ContestRepository,
    DatabaseManager,
    OrderRepository,
    ProductRepository,
    SettingsRepository,
    TextRepository,
    UserRepository,
)
from services.order_service import OrderService
from services.referral_service import ReferralService
from services.text_service import TextService
from webapp.auth import AuthError, verify_telegram_init_data
from webapp.server import (
    APP_APILARIM_SERVICE,
    _purchase_confirmed,
    _scale_price_fields,
    create_app,
)
from webapp.timezone_theme import resolve_timezone_theme


BOT_TOKEN = "123456:TEST_BOT_TOKEN_FOR_WEBAPP"


class NftMarkupScalingTests(unittest.TestCase):
    def test_scales_sale_floor_and_daily_rent_prices(self) -> None:
        scaled = _scale_price_fields(
            {
                "floor_uzs": 100,
                "price_per_day_uzs": 101,
                "price_uzs": 200,
            },
            Decimal("1.5"),
        )

        self.assertEqual(scaled["floor_uzs"], 150)
        self.assertEqual(scaled["price_per_day_uzs"], 152)
        self.assertEqual(scaled["price_uzs"], 300)


def build_init_data(
    user_id: int = 1001,
    username: str = "uz_user",
    first_name: str = "Azizbek",
    auth_date: int | None = None,
    bot_token: str = BOT_TOKEN,
) -> str:
    ts = int(time.time()) if auth_date is None else int(auth_date)
    user_json = json.dumps(
        {
            "id": user_id,
            "first_name": first_name,
            "username": username,
            "language_code": "uz",
            "is_premium": True,
        },
        separators=(",", ":"),
    )
    fields = {
        "auth_date": str(ts),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": user_json,
    }
    data_check_string = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
    ).digest()
    sig = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    fields["hash"] = sig
    return urlencode(fields)


class FakeMsg:
    def __init__(self, msg_id: int = 55, file_id: str = "tg_fid_1", unique_id: str = "tg_uid_1") -> None:
        self.message_id = msg_id
        self.photo = [type("P", (), {"file_id": file_id, "file_unique_id": unique_id})()]
        self.document = type("D", (), {"file_id": file_id, "file_unique_id": unique_id})()


class FakeBot:
    def __init__(self) -> None:
        self.sent_messages: list[dict] = []
        self.invoice_links: list[dict] = []

    async def get_me(self):
        return type("Me", (), {"username": "fstars_uz_bot"})()

    async def send_message(self, chat_id: int, text: str, **kwargs):
        self.sent_messages.append({"chat_id": chat_id, "text": text, **kwargs})
        return FakeMsg()

    async def send_photo(self, chat_id: int, photo, caption: str = "", **kwargs):
        self.sent_messages.append({"chat_id": chat_id, "caption": caption, "kind": "photo"})
        return FakeMsg()

    async def send_document(self, chat_id: int, document, caption: str = "", **kwargs):
        self.sent_messages.append({"chat_id": chat_id, "caption": caption, "kind": "document"})
        return FakeMsg()

    async def create_invoice_link(self, **kwargs) -> str:
        self.invoice_links.append(kwargs)
        return "https://t.me/$test_invoice_link"


class FakeGifterService:
    async def create_post_stars_order(self, link: str, stars: int, client_ref: str) -> dict:
        return {"ok": True, "result": {"id": 999, "status": "done"}}

    async def get_price_info(self) -> dict:
        return {"ok": True, "result": {"price_per_star": "200", "currency": "UZS"}}


class FakeApilarimService:
    def __init__(self, gifts_response: dict) -> None:
        self.gifts_response = gifts_response
        self.calls: list[tuple[str, dict]] = []
        self.rent_my_by_customer: dict[str, list[dict]] = {}
        self.rent_quote_response: dict | None = None
        self.tg_status_response: dict = {
            "ok": False,
            "httpStatus": 400,
            "code": "VALIDATION_ERROR",
            "message": "Start Telegram connection first",
        }
        self.tg_connect_response: dict = {
            "ok": True,
            "result": {
                "status": "waiting",
                "link": "https://t.me/oauth?startapp=test123",
                "tg_deep_link": "tg://resolve?domain=oauth&startapp=test123",
                "bridge_url": "https://example.com/bridge",
            },
        }
        self.tg_display_response: dict = {"ok": True, "result": {"displayed": True}}

    async def get_nft_quote(self, nft_address: str) -> dict:
        return self.gifts_response

    async def buy_nft(self, **kwargs) -> dict:
        self.calls.append(("buy_nft", dict(kwargs)))
        return {"ok": True, "result": {"status": "success"}}

    async def get_nft_gifts(self, **kwargs) -> dict:
        return self.gifts_response

    async def get_pricing(self, force: bool = False) -> dict:
        return {"ok": False, "httpStatus": 502}

    async def get_services_status(self) -> dict:
        return {"ok": True, "result": {"services": {}}}

    async def get_balance(self) -> dict:
        return {"ok": True, "result": {"balance_uzs": 100000}}

    async def get_nft_collections(self, *args, **kwargs) -> dict:
        return {"ok": True, "result": {"collections": []}}

    async def get_rent_quote(self, *, nft_address: str, days: int) -> dict:
        if self.rent_quote_response is not None:
            return self.rent_quote_response
        rent_uzs = 1000 * days
        return {
            "ok": True,
            "result": {"quote": {"rent_uzs": rent_uzs, "cost_uzs": rent_uzs}},
        }

    async def buy_rent(self, **kwargs) -> dict:
        self.calls.append(("buy_rent", kwargs))
        return {"ok": True, "result": {"order_id": "rent-1"}}

    async def extend_rent(self, **kwargs) -> dict:
        self.calls.append(("extend_rent", kwargs))
        return {"ok": True, "result": {"order_id": "rent-1"}}

    async def get_my_rentals(self, customer_id: str = "") -> dict:
        self.calls.append(("get_my_rentals", {"customer_id": customer_id}))
        return {"ok": True, "result": {"items": self.rent_my_by_customer.get(customer_id, [])}}

    async def tg_connect(self, customer_id: str) -> dict:
        self.calls.append(("tg_connect", {"customer_id": customer_id}))
        return self.tg_connect_response

    async def tg_status(self, customer_id: str) -> dict:
        self.calls.append(("tg_status", {"customer_id": customer_id}))
        return self.tg_status_response

    async def tg_display(self, *, nft_address: str, customer_id: str) -> dict:
        self.calls.append(("tg_display", {"nft_address": nft_address, "customer_id": customer_id}))
        return self.tg_display_response

    async def tg_disconnect(self, customer_id: str) -> dict:
        self.calls.append(("tg_disconnect", {"customer_id": customer_id}))
        return {"ok": True, "result": {"status": "disconnected"}}

    async def get_gifts(self, force: bool = False) -> dict:
        self.calls.append(("get_gifts", {"force": force}))
        return {
            "ok": True,
            "result": {
                "gifts": [
                    {
                        "id": "gift-rose-1",
                        "title": "Atirgul",
                        "stars": 25,
                        "price_uzs": 10000,
                        "is_available": True,
                    }
                ]
            },
        }

    async def buy_gift(self, **kwargs) -> dict:
        self.calls.append(("buy_gift", kwargs))
        return {"ok": True, "result": {"order_id": "gift-ord-1", "balance_uzs": 88000}}

    async def buy_stars(self, **kwargs) -> dict:
        self.calls.append(("buy_stars", kwargs))
        return {"ok": True, "result": {"order_id": "stars-" + kwargs["idempotency_key"]}}


class FakeTonService:
    def __init__(self) -> None:
        self.match_tx: str | None = "tx_hash_" + "a" * 56

    async def find_matching_payment(
        self, wallet: str, expected_nano: int, expected_comment: str, max_age_seconds: int = 86400
    ) -> str | None:
        return self.match_tx


class AuthAndTimezoneTests(unittest.TestCase):
    def test_init_data_verification(self) -> None:
        init_data = build_init_data(user_id=777, username="samarkand")
        user = verify_telegram_init_data(init_data, BOT_TOKEN)
        self.assertEqual(user.user_id, 777)
        self.assertEqual(user.username, "samarkand")

        tampered = init_data.replace("samarkand", "attacker")
        with self.assertRaises(AuthError):
            verify_telegram_init_data(tampered, BOT_TOKEN)

        expired = build_init_data(auth_date=int(time.time()) - 200_000)
        with self.assertRaises(AuthError):
            verify_telegram_init_data(expired, BOT_TOKEN, max_age_seconds=86400)

    def test_uzbekistan_seasonal_themes(self) -> None:
        winter = resolve_timezone_theme("Asia/Tashkent", datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(winter["season"], "winter")
        self.assertEqual(winter["season_label"], "Qish")
        self.assertEqual(winter["day_phase"], "day")  # 15:00 Tashkent

        spring = resolve_timezone_theme("Asia/Tashkent", datetime(2026, 3, 21, 3, 0, tzinfo=timezone.utc))
        self.assertEqual(spring["season"], "spring")
        self.assertEqual(spring["day_phase"], "dawn")  # 08:00 Tashkent

        summer = resolve_timezone_theme("Asia/Tashkent", datetime(2026, 7, 15, 13, 0, tzinfo=timezone.utc))
        self.assertEqual(summer["season"], "summer")
        self.assertEqual(summer["day_phase"], "dusk")  # 18:00 Tashkent

        autumn = resolve_timezone_theme("Asia/Tashkent", datetime(2026, 10, 10, 20, 0, tzinfo=timezone.utc))
        self.assertEqual(autumn["season"], "autumn")
        self.assertEqual(autumn["day_phase"], "night")  # 01:00 Tashkent


class WebAppApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        db_path = str(Path(self._tmp.name) / "webapp_test.db")
        self.db = DatabaseManager(db_path)
        await self.db.connect()

        self.user_repo = UserRepository(self.db)
        self.product_repo = ProductRepository(self.db)
        self.order_repo = OrderRepository(self.db)
        self.audit_repo = AuditRepository(self.db)
        self.text_repo = TextRepository(self.db)
        self.settings_repo = SettingsRepository(self.db)
        self.text_service = TextService(self.text_repo, self.settings_repo)
        await self.text_service.refresh()
        await self.text_service.set_setting("ton_wallet", "0:" + "b" * 64)
        await self.text_service.set_setting("rent_ton_wallet", "0:" + "c" * 64)

        self.config = Config(
            bot_token=BOT_TOKEN,
            admin_ids=(9001,),
            primary_admin_id=9001,
            gifter_api_url="https://gifter.example",
            gifter_api_key="key",
            db_path=db_path,
            webapp_url="https://fstars.example",
        )
        self.bot = FakeBot()
        self.gifter = FakeGifterService()
        self.referral_service = ReferralService(
            self.user_repo, self.order_repo, self.text_service
        )
        self.order_service = OrderService(
            self.config,
            self.order_repo,
            self.user_repo,
            self.gifter,
            self.referral_service,
        )
        self.ton_service = FakeTonService()

        app = create_app(
            config=self.config,
            db=self.db,
            user_repo=self.user_repo,
            product_repo=self.product_repo,
            order_repo=self.order_repo,
            audit_repo=self.audit_repo,
            text_service=self.text_service,
            gifter_service=self.gifter,
            bot=self.bot,
            order_service=self.order_service,
            referral_service=self.referral_service,
            ton_service=self.ton_service,
        )
        self.app = app
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self) -> None:
        await self.client.close()
        await self.order_service.close()
        await self.db.close()
        self._tmp.cleanup()

    def _headers(self, user_id: int = 1001) -> dict[str, str]:
        return {"X-Telegram-Init-Data": build_init_data(user_id=user_id)}

    async def test_health_static_bootstrap_and_catalog(self) -> None:
        health = await self.client.get("/health")
        self.assertEqual(health.status, 200)
        h_json = await health.json()
        self.assertTrue(h_json["ok"])
        self.assertEqual(h_json["db"], "ok")

        page = await self.client.get("/app")
        self.assertEqual(page.status, 200)
        html_body = await page.text()
        self.assertIn("FStars", html_body)
        self.assertIn("icon-sprite", html_body)
        self.assertIn("Onest", html_body)

        v2_boot = await self.client.get("/api/v2/bootstrap?tz=Asia/Tashkent", headers=self._headers())
        self.assertEqual(v2_boot.status, 200)
        v2_json = await v2_boot.json()
        self.assertTrue(v2_json["ok"])
        self.assertIsInstance(v2_json["pricing"], dict)
        self.assertGreater(v2_json["pricing"]["stars"]["unit_uzs"], 0)
        self.assertTrue(v2_json["bot"]["connected"])
        self.assertEqual(v2_json["bot"]["bot_username"], "fstars_uz_bot")

        unauth = await self.client.get("/api/bootstrap")
        self.assertEqual(unauth.status, 401)

        boot = await self.client.get("/api/bootstrap?tz=Asia/Tashkent", headers=self._headers())
        self.assertEqual(boot.status, 200)
        b_json = await boot.json()
        self.assertTrue(b_json["ok"])
        self.assertEqual(b_json["user"]["user_id"], 1001)
        self.assertEqual(b_json["theme"]["timezone"], "Asia/Tashkent")

        cat = await self.client.get("/api/catalog", headers=self._headers())
        c_json = await cat.json()
        self.assertGreater(c_json["counts"]["stars"], 0)
        self.assertGreater(c_json["counts"]["premium"], 0)
        self.assertGreater(c_json["counts"]["smm"], 0)

        # Removed legacy endpoints must not exist anymore
        frag = await self.client.get("/api/fragment?category=gifts", headers=self._headers())
        self.assertEqual(frag.status, 404)
        rentals = await self.client.get("/api/rentals", headers=self._headers())
        self.assertEqual(rentals.status, 404)

    async def test_orders_balance_stars_ton_and_receipt_upload(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.user_repo.credit_balance(1001, 100_000)

        # 1. Post stars paid from balance (server computes price, ignoring client amount_uzs)
        resp = await self.client.post(
            "/api/orders",
            headers=self._headers(),
            json={
                "order_type": "post_stars",
                "link": "https://t.me/fstars_channel/42",
                "quantity": 10,
                "amount_uzs": 1,  # tampered amount must be ignored
                "payment_method": "balance",
            },
        )
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertEqual(data["order"]["amount_uzs"], 2500)
        self.assertEqual(data["order"]["status"], "completed")
        self.assertEqual(data["balance"], 97500)

        # 2. SMM order with channel link via Telegram Stars invoice
        smm_products = await self.product_repo.get_by_category("smm")
        smm_resp = await self.client.post(
            "/api/orders",
            headers=self._headers(),
            json={
                "order_type": "smm",
                "product_id": smm_products[0]["id"],
                "target": "https://t.me/my_uz_channel",
                "payment_method": "telegram_stars",
            },
        )
        self.assertEqual(smm_resp.status, 200)
        smm_data = await smm_resp.json()
        self.assertEqual(smm_data["payment"]["method"], "telegram_stars")
        self.assertTrue(smm_data["payment"]["invoice_link"].startswith("https://t.me/"))

        # 3. Topup via TON + auto-verify
        topup_resp = await self.client.post(
            "/api/orders",
            headers=self._headers(),
            json={
                "order_type": "topup",
                "amount_uzs": 35000,
                "payment_method": "ton",
            },
        )
        self.assertEqual(topup_resp.status, 200)
        topup_uid = (await topup_resp.json())["order"]["order_uid"]
        verify = await self.client.post(
            f"/api/orders/{topup_uid}/verify-ton",
            headers=self._headers(),
        )
        self.assertEqual(verify.status, 200)
        v_json = await verify.json()
        self.assertTrue(v_json["verified"])
        self.assertEqual(v_json["order"]["status"], "completed")
        self.assertEqual(v_json["balance"], 97500 + 35000)

        # 4. Card P2P order + valid PNG receipt upload
        prem_products = await self.product_repo.get_by_category("premium")
        prem_resp = await self.client.post(
            "/api/orders",
            headers=self._headers(),
            json={
                "order_type": "premium",
                "product_id": prem_products[0]["id"],
                "target": "self",
                "payment_method": "p2p_card",
            },
        )
        self.assertEqual(prem_resp.status, 200)
        prem_uid = (await prem_resp.json())["order"]["order_uid"]

        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        form = FormData()
        form.add_field("receipt", png_bytes, filename="chek.png", content_type="image/png")
        rec_resp = await self.client.post(
            f"/api/orders/{prem_uid}/receipt",
            headers=self._headers(),
            data=form,
        )
        self.assertEqual(rec_resp.status, 200)
        rec_json = await rec_resp.json()
        self.assertTrue(rec_json["order"]["has_receipt"])

    async def test_v2_service_toggles(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.text_service.set_setting("apilarim_stars_enabled", "0")

        disabled = await self.client.post(
            "/api/v2/stars/buy",
            headers=self._headers(),
            json={"username": "someone", "amount": 100},
        )
        self.assertEqual(disabled.status, 403)
        d_json = await disabled.json()
        self.assertEqual((d_json.get("error") or {}).get("code"), "SERVICE_DISABLED")

        # NFT buy also guarded
        await self.text_service.set_setting("apilarim_nft_enabled", "0")
        nft_disabled = await self.client.post(
            "/api/v2/nft/buy",
            headers=self._headers(),
            json={"nft_address": "0:" + "a" * 64, "wallet_address": "0:" + "b" * 64},
        )
        self.assertEqual(nft_disabled.status, 403)

    async def test_v2_stars_buy_uses_current_shared_price(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.user_repo.credit_balance(1001, 1_000_000)
        fake_api = FakeApilarimService({"ok": True, "result": {"items": []}})
        self.app[APP_APILARIM_SERVICE] = fake_api
        await self.text_service.set_setting("stars_price", "200")

        for price, expected in (("200", 10_000), ("250", 12_500)):
            await self.text_service.set_setting("stars_price", price)
            response = await self.client.post(
                "/api/v2/stars/buy",
                headers=self._headers(1001),
                json={
                    "username": "uz_user",
                    "amount": 50,
                    "sale_price_uzs": 1,
                },
            )
            self.assertEqual(response.status, 200)
            buy_call = [call for name, call in fake_api.calls if name == "buy_stars"][-1]
            self.assertEqual(buy_call["sale_price_uzs"], expected)
            from services.flow_checkout import reconcile
            from unittest.mock import AsyncMock
            external = (await response.json())["result"]["order_id"]
            fake_api.get_order = AsyncMock(return_value={"ok":True,"result":{"order_id":external,"status":"completed"}})
            await reconcile(self.db, fake_api)
        self.assertEqual((await self.user_repo.get_by_id(1001))["total_spent"], 22500)

    async def test_nft_marketplace_returns_upstream_failure_status(self) -> None:
        self.app[APP_APILARIM_SERVICE] = FakeApilarimService(
            {
                "ok": False,
                "code": "UPSTREAM_ERROR",
                "httpStatus": 200,
                "message": "Provider error",
            }
        )

        response = await self.client.get(
            "/api/v2/nft/gifts", headers=self._headers()
        )

        self.assertEqual(response.status, 502)
        payload = await response.json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["message"], "Provider error")

    async def test_nft_paid_plan_uses_fallback_state(self) -> None:
        self.app[APP_APILARIM_SERVICE] = FakeApilarimService(
            {
                "ok": False,
                "code": "PAID_PLAN_REQUIRED",
                "httpStatus": 402,
                "total_on_sale": 14683,
                "provider": "marketapp",
                "message": "Paid plan required",
            }
        )

        response = await self.client.get(
            "/api/v2/nft/gifts", headers=self._headers()
        )

        self.assertEqual(response.status, 200)
        payload = await response.json()
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["paid_plan_required"])
        self.assertEqual(payload["total_on_sale"], 14683)
        self.assertEqual(payload["provider"], "marketapp")

    async def test_flow_premium_matches_fresh_provider_price_and_keeps_legacy_payload(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.user_repo.credit_balance(1001, 1_000_000)
        class PricedService(FakeApilarimService):
            price = 100_000

            async def get_pricing(self, force: bool = False) -> dict:
                self.calls.append(("get_pricing", {"force": force}))
                return {"ok": True, "result": {"premium": [{"months": 3, "price_uzs": self.price}]}}

            async def buy_premium(self, **kwargs) -> dict:
                self.calls.append(("buy_premium", kwargs))
                return {"ok": True, "result": {"status": "pending", "order_id": kwargs["idempotency_key"]}}

        service = PricedService({})
        self.app[APP_APILARIM_SERVICE] = service
        await self.text_service.set_setting("price_markup_percent", "20")
        headers = self._headers(1001)
        url = "/api/v2/premium/buy"
        payload = {"username": "uz_user", "duration": 3, "sale_price_uzs": 1}
        body = {**payload, "expected_cost_uzs": 120000}
        first = await self.client.post(url, headers=headers, json=body)
        self.assertEqual(first.status, 200)
        self.assertEqual(service.calls[0], ("get_pricing", {"force": True}))
        self.assertEqual(service.calls[-1][1]["sale_price_uzs"], 120000)
        self.assertFalse(self.bot.sent_messages)
        service.price = 110_000
        mismatch = await self.client.post(url, headers=headers, json=body)
        self.assertEqual(mismatch.status, 409)
        self.assertEqual((await mismatch.json())["error"]["code"], "PRICE_CHANGED")
        missing = await self.client.post(url, headers=headers, json={**body, "duration": 6})
        self.assertEqual(missing.status, 503)
        self.assertEqual(sum(key == "buy_premium" for key, _ in service.calls), 1)
        # Changing the price must not bypass the duplicate guard for an unresolved order.
        blocked = await self.client.post(url, headers=headers, json=payload)
        self.assertEqual(blocked.status,409)
        self.assertEqual((await blocked.json())["error"]["code"], "STILL_PENDING")
        from services.flow_checkout import reconcile
        from unittest.mock import AsyncMock
        external = (await first.json())["result"]["order_id"]
        service.get_order = AsyncMock(return_value={"ok":True,"result":{"order_id":external,"status":"completed"}})
        await reconcile(self.db, service)
        legacy = await self.client.post(url, headers=headers, json={**payload, "sale_price_uzs": 132000})
        self.assertEqual(legacy.status, 200)
        self.assertEqual(service.calls[-1][1]["sale_price_uzs"], 132000)

    async def test_flow_unavailable_premium_is_not_a_real_offer(self) -> None:
        service = FakeApilarimService({})
        self.app[APP_APILARIM_SERVICE] = service
        headers = self._headers(1001)
        bootstrap = await self.client.get("/api/v2/bootstrap", headers=headers)
        self.assertFalse((await bootstrap.json())["premium_price_verified"])
        resp = await self.client.post(
            "/api/v2/premium/buy", headers=headers,
            json={"username": "uz_user", "duration": 3, "expected_cost_uzs": 150000},
        )
        self.assertEqual(resp.status, 503)
        self.assertFalse(any(key == "buy_premium" for key, _ in service.calls))

    def test_flow_delivery_notice_requires_confirmed_fulfilment(self) -> None:
        for item in (None, {}, {"order_id": "a"}, {"status": "paid"}, {"status": "queued"},
                     {"status": "success", "order": {"status": "failed"}}):
            self.assertFalse(_purchase_confirmed({"ok": True, "result": item}))
        self.assertFalse(_purchase_confirmed({"ok": False, "result": {"status": "active"}}))
        self.assertTrue(_purchase_confirmed({"ok": True, "result": {"order": {"status": "completed"}}}))

    async def test_flow_price_drift_blocks_stars_and_gifts(self) -> None:
        service = FakeApilarimService({"ok": True, "result": {"items": []}})
        self.app[APP_APILARIM_SERVICE] = service
        await self.text_service.set_setting("stars_price", "200")
        for action, payload in (("stars", {"amount": 50}), ("gift", {"gift_id": "gift-rose-1"})):
            response = await self.client.post(
                f"/api/v2/{action}/buy", headers=self._headers(1001),
                json={**payload, "username": "uz_user", "expected_cost_uzs": 1},
            )
            self.assertEqual(response.status, 409)
        self.assertFalse(any(key.startswith("buy_") for key, _ in service.calls))

    async def test_flow_nft_purchase_uses_quote_and_stops_on_drift(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.user_repo.credit_balance(1001, 1_000_000)
        service = FakeApilarimService({"ok": True, "result": {"quote": {"cost_uzs": 3000}}})
        self.app[APP_APILARIM_SERVICE] = service
        address = "0:" + "a" * 64
        payload = {"nft_address": address, "username": "user1001"}
        headers = self._headers(1001)
        url = "/api/v2/nft/buy"
        resp = await self.client.get(
            "/api/v2/nft/quote?nft_address=" + address, headers=headers
        )
        total = (await resp.json())["result"]["quote"]["cost_uzs"]
        mismatch = await self.client.post(
            url, headers=headers, json={**payload, "expected_cost_uzs": total - 1}
        )
        self.assertEqual(mismatch.status, 409)
        self.assertFalse(service.calls)
        for extra in ({}, {"expected_cost_uzs": total, "sale_price_uzs": 1}):
            success = await self.client.post(url, headers=headers, json={**payload, **extra})
            self.assertEqual(success.status, 200)
            self.assertEqual(service.calls[-1][1]["sale_price_uzs"], total)
        service.gifts_response = {"ok": False, "result": {"cost_uzs": 3000}}
        missing = await self.client.post(url, headers=headers, json=payload)
        self.assertEqual(missing.status, 502)
        self.assertEqual(len(service.calls), 2)

    async def test_flow_rejects_changed_rental_price_before_provider_write(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.user_repo.credit_balance(1001, 1_000_000)
        service = FakeApilarimService({"ok": True, "result": {"items": []}})
        service.rent_quote_response = {
            "ok": True,
            "result": {"quote": {"days": 3, "rent_uzs": 3000, "gas_uzs": 700}},
        }
        self.app[APP_APILARIM_SERVICE] = service
        service.tg_status_response = {"ok": True, "result": {"connected": True}}
        address = "0:" + "a" * 64
        service.rent_my_by_customer["tg_1001"] = [{"customer_id":"tg_1001", "nft_address":address,
            "order_id":"r-user", "end_date":"2099-01-02T10:00:00Z"}]
        headers = self._headers(1001)
        resp = await self.client.get(
            "/api/v2/rent/quote?nft_address=" + address + "&days=3", headers=headers
        )
        total = (await resp.json())["result"]["quote"]["cost_uzs"]
        for endpoint in ("buy", "extend"):
            payload = {"nft_address": address, "days": 3, "order_id": "r-user"}
            url = "/api/v2/rent/" + endpoint
            for wrong in (total - 1, str(total), True, None):
                response = await self.client.post(
                    url, headers=headers, json={**payload, "expected_cost_uzs": wrong}
                )
                self.assertEqual(response.status, 409)
                self.assertEqual((await response.json())["error"]["code"], "PRICE_CHANGED")
            self.assertFalse(any(name == endpoint + "_rent" for name, _ in service.calls))
            accepted = await self.client.post(
                url, headers=headers, json={**payload, "expected_cost_uzs": total}
            )
            self.assertEqual(accepted.status, 200)
            calls = [p for name, p in service.calls if name == endpoint + "_rent"]
            self.assertEqual([p["sale_price_uzs"] for p in calls], [total])

    async def test_rent_quotes_and_charges_exclude_ton_gas(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.user_repo.credit_balance(1001, 1_000_000)
        fake_api = FakeApilarimService({"ok": True, "result": {"items": []}})
        fake_api.rent_quote_response = {
            "ok": True,
            "result": {
                "quote": {
                    "days": 3,
                    "daily_uzs": 1000,
                    "rent_uzs": 3000,
                    "gas_ton": 0.02,
                    "gas_uzs": 700,
                    "cost_uzs": 3700,
                }
            },
        }
        fake_api.rent_my_by_customer["tg_1001"] = [
            {
                "customer_id": "tg_1001",
                "end_date": "2099-01-02T10:00:00Z",
                "order_id": "r-user",
                "nft_address": "0:" + "a" * 64,
                "nft_name": "User NFT",
                "extend_daily_uzs": 1000,
                "extend_gas_uzs": 500,
            }
        ]
        fake_api.tg_status_response = {"ok": True, "result": {"connected": True, "telegram": {"id": 1001}}}
        self.app[APP_APILARIM_SERVICE] = fake_api

        quote_resp = await self.client.get(
            "/api/v2/rent/quote?nft_address=0%3A" + "a" * 64 + "&days=3",
            headers=self._headers(1001),
        )
        self.assertEqual(quote_resp.status, 200)
        quote = (await quote_resp.json())["result"]["quote"]
        self.assertEqual(quote["cost_uzs"], quote["rent_uzs"])
        self.assertNotIn("gas_ton", quote)
        self.assertNotIn("gas_uzs", quote)

        buy_resp = await self.client.post(
            "/api/v2/rent/buy",
            headers=self._headers(1001),
            json={"nft_address": "0:" + "a" * 64, "days": 3},
        )
        self.assertEqual(buy_resp.status, 200)
        buy_call = next(c for name, c in fake_api.calls if name == "buy_rent")
        self.assertEqual(buy_call["sale_price_uzs"], quote["rent_uzs"])

        extend_resp = await self.client.post(
            "/api/v2/rent/extend",
            headers=self._headers(1001),
            json={
                "nft_address": "0:" + "a" * 64,
                "order_id": "r-user",
                "days": 3,
            },
        )
        self.assertEqual(extend_resp.status, 200)
        extend_call = next(c for name, c in fake_api.calls if name == "extend_rent")
        self.assertEqual(extend_call["sale_price_uzs"], quote["rent_uzs"])

        my_resp = await self.client.get("/api/v2/rent/my", headers=self._headers(1001))
        self.assertEqual(my_resp.status, 200)
        rental = (await my_resp.json())["result"]["items"][0]
        self.assertNotIn("extend_gas_uzs", rental)

    async def test_rent_customer_binding_and_tg_connect_display_flow(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.user_repo.credit_balance(1001, 1_000_000)
        fake_api = FakeApilarimService({"ok": True, "result": {"items": []}})
        fake_api.rent_my_by_customer["tg_1001"] = [
            {
                "end_date": "2099-01-02T10:00:00Z",
                "order_id": "r-user",
                "nft_address": "0:" + "a" * 64,
                "nft_name": "User NFT",
                "customer_id": "tg_1001",
                "cost_uzs": 1000,
                "extend_daily_uzs": 100,
                "extend_gas_uzs": 500,
            }
        ]
        fake_api.rent_my_by_customer[""] = [
            *fake_api.rent_my_by_customer["tg_1001"],
            {
                "order_id": "r-legacy",
                "nft_address": "0:" + "d" * 64,
                "nft_name": "Legacy NFT",
                "customer_id": "",
                "cost_uzs": 2000,
                "extend_daily_uzs": 200,
                "extend_gas_uzs": 500,
            },
        ]
        self.app[APP_APILARIM_SERVICE] = fake_api

        # 1. Buying rental attaches tg_<user_id> customer_id
        initial_status = fake_api.tg_status_response
        fake_api.tg_status_response = {"ok": True, "result": {"connected": True, "telegram": {"id": 1001}}}
        buy_resp = await self.client.post(
            "/api/v2/rent/buy",
            headers=self._headers(1001),
            json={"nft_address": "0:" + "a" * 64, "days": 3},
        )
        self.assertEqual(buy_resp.status, 200)
        buy_call = next(c for name, c in fake_api.calls if name == "buy_rent")
        self.assertEqual(buy_call["customer_id"], "tg_1001")
        self.assertEqual(buy_call["sale_price_uzs"], 3000)

        # 2. Non-admin gets only their own rentals (and markup applied to extend fields)
        my_resp = await self.client.get("/api/v2/rent/my", headers=self._headers(1001))
        self.assertEqual(my_resp.status, 200)
        my_items = (await my_resp.json())["result"]["items"]
        self.assertEqual([it["order_id"] for it in my_items], ["r-user"])
        self.assertEqual(my_items[0]["extend_daily_uzs"], 100)

        # 3. Admin sees legacy customer_id="" rentals merged with their own
        admin_my = await self.client.get("/api/v2/rent/my", headers=self._headers(9001))
        self.assertEqual(admin_my.status, 200)
        admin_ids = [it["order_id"] for it in (await admin_my.json())["result"]["items"]]
        self.assertIn("r-legacy", admin_ids)

        fake_api.tg_status_response = initial_status
        # 4. tg/status returns 200 not_connected instead of 400 when not started
        st_resp = await self.client.get("/api/v2/rent/tg/status", headers=self._headers(1001))
        self.assertEqual(st_resp.status, 200)
        st_json = await st_resp.json()
        self.assertFalse(st_json["result"]["connected"])
        self.assertEqual(st_json["result"]["status"], "not_connected")

        # 5. tg/status normalizes connected=True when telegram object or connected status arrives
        fake_api.tg_status_response = {
            "ok": True,
            "result": {"status": "connected", "telegram": {"username": "uz_user"}},
        }
        st_ok = await self.client.get("/api/v2/rent/tg/status", headers=self._headers(1001))
        self.assertEqual(st_ok.status, 200)
        self.assertTrue((await st_ok.json())["result"]["connected"])

        # 6. tg/connect allows empty body and prevents customer_id spoofing by non-admin
        conn_resp = await self.client.post(
            "/api/v2/rent/tg/connect",
            headers=self._headers(1001),
            json={"customer_id": "tg_999999"},
        )
        self.assertEqual(conn_resp.status, 200)
        conn_call = [c for name, c in fake_api.calls if name == "tg_connect"][-1]
        self.assertEqual(conn_call["customer_id"], "tg_1001")

        # Display is scoped to the connected renter, never to a TON Connect link.
        disp_resp = await self.client.post(
            "/api/v2/rent/tg/display",
            headers=self._headers(1001),
            json={"nft_address": "0:" + "a" * 64},
        )
        self.assertEqual(disp_resp.status, 200)
        disp_call = [c for name, c in fake_api.calls if name == "tg_display"][-1]
        self.assertEqual(disp_call["customer_id"], "tg_1001")

    async def test_bot_rental_waits_for_confirmation_then_schedules_once(self):
        from unittest.mock import AsyncMock
        api = FakeApilarimService({})
        service = self.order_service
        service.apilarim_service = api
        await self.user_repo.get_or_create(1001,"uz_user","Ali")
        await self.user_repo.credit_balance(1001,20000)
        order = await self.order_repo.create_order("bot-r",1001,"apilarim_rent","asset",3,3900,
            "balance","pending",params={"nft_address":"asset","display_to_profile":True})
        self.assertTrue(await self.user_repo.pay_order_from_balance("bot-r",1001,3900))
        self.assertEqual(await service.execute_apilarim_order(self.bot,order), (True,"processing"))
        await service.execute_apilarim_order(self.bot,order)
        self.assertEqual(len(api.calls),1)
        self.assertEqual(api.calls[0][1]["sale_price_uzs"],3900)
        self.assertFalse(await self.order_repo.complete_processing_order("bot-r",9001))
        self.assertFalse(self.bot.sent_messages)
        api.get_order = AsyncMock(return_value={"ok":True,"result":{"order_id":"rent-1","status":"active"}})
        for _ in range(2):
            await service.reconcile_apilarim(self.bot)
        self.assertEqual((await self.order_repo.get_by_uid("bot-r"))["status"],"completed")
        rows = await (await self.db.get_connection().execute("SELECT * FROM rental_display")).fetchall()
        self.assertEqual([(x["order_id"],x["user_id"],x["state"]) for x in rows],[("rent-1",1001,"pending")])
        self.assertEqual((await self.user_repo.get_by_id(1001))["balance"],16100)

    async def test_bot_gift_timeout_reconciles_only_its_own_refund(self):
        from unittest.mock import AsyncMock
        api = FakeApilarimService({})
        service = self.order_service
        service.apilarim_service = api
        await self.user_repo.get_or_create(1001,"uz_user","Ali")
        await self.user_repo.credit_balance(1001,10000)
        order = await self.order_repo.create_order("bot-g",1001,"apilarim_gift","uz_user",1,5250,
            "balance","pending",params={"gift_id":"gift-rose-1"})
        self.assertTrue(await self.user_repo.pay_order_from_balance("bot-g",1001,5250))
        api.buy_gift = AsyncMock(return_value={"ok":False,"httpStatus":504})
        await service.execute_apilarim_order(self.bot,order)
        self.assertEqual(api.buy_gift.await_args.kwargs["sale_price_uzs"],5250)
        self.assertEqual((await self.user_repo.get_by_id(1001))["balance"],4750)
        await self.db.get_connection().execute("UPDATE bot_provider_pending SET submitted_at=0")
        api.get_orders = AsyncMock(return_value={"ok":True,"result":[{"order_id":"gift-2","idempotency_key":"bot-bot-g"}]})
        api.get_order = AsyncMock(return_value={"ok":True,"result":{"order_id":"gift-2","status":"failed"}})
        for _ in range(2):
            await service.reconcile_apilarim(self.bot)
        self.assertEqual((await self.order_repo.get_by_uid("bot-g"))["status"],"api_failed")
        user = await self.user_repo.get_by_id(1001)
        self.assertEqual((user["balance"],user["total_spent"]),(10000,0))
        api.get_order.assert_awaited_once_with("gift-2")

    async def test_order_params_json_roundtrip(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        order = await self.order_repo.create_order(
            order_uid="ap-1",
            user_id=1001,
            order_type="apilarim_nft",
            target="0:" + "a" * 64,
            quantity=1,
            amount_uzs=50000,
            payment_method="p2p_card",
            status="pending",
            item_title="NFT",
            params={"nft_address": "0:" + "a" * 64, "username": "buyer", "kind": "buy"},
        )
        self.assertIsNotNone(order.get("params_json"))
        fetched = await self.order_repo.get_by_uid("ap-1")
        params = json.loads(fetched["params_json"])
        self.assertEqual(params["username"], "buyer")

    async def test_contest_repository_flow(self) -> None:
        repo = ContestRepository(self.db)
        cid = await repo.create(9001, "@testchan", "Test konkurs", "1000 so'm")
        self.assertTrue(await repo.add_participant(cid, 1001, "user1"))
        self.assertFalse(await repo.add_participant(cid, 1001, "user1"))
        self.assertTrue(await repo.add_participant(cid, 1002, None))
        active = await repo.list_active()
        self.assertEqual(active[0]["participants_count"], 2)
        participants = await repo.get_participants(cid)
        self.assertEqual(len(participants), 2)
        await repo.finish(cid, 1001)
        self.assertEqual(await repo.list_active(), [])
        done = await repo.get(cid)
        self.assertEqual(done["status"], "finished")
        self.assertEqual(done["winner_id"], 1001)

    async def test_v2_gift_buy_uses_shared_stars_price(self) -> None:
        await self.user_repo.get_or_create(1001, "uz_user", "Azizbek")
        await self.user_repo.credit_balance(1001, 1_000_000)
        fake_api = FakeApilarimService({"ok": True, "result": {"items": []}})
        await self.text_service.set_setting("stars_price", "200")
        self.app[APP_APILARIM_SERVICE] = fake_api

        cat_resp = await self.client.get("/api/v2/gifts", headers=self._headers(1001))
        self.assertEqual(cat_resp.status, 200)
        cat_json = await cat_resp.json()
        self.assertEqual(cat_json["result"]["gifts"][0]["price_uzs"], 5000)

        buy_resp = await self.client.post(
            "/api/v2/gift/buy",
            headers=self._headers(1001),
            json={
                "username": "uz_user",
                "gift_id": "gift-rose-1",
                "sale_price_uzs": 1,
            },
        )
        self.assertEqual(buy_resp.status, 200)
        buy_call = [c for name, c in fake_api.calls if name == "buy_gift"][-1]
        self.assertEqual(buy_call["gift_id"], "gift-rose-1")
        self.assertEqual(buy_call["sale_price_uzs"], 5000.0)

        await self.text_service.set_setting("stars_price", "250")
        cat_resp = await self.client.get("/api/v2/gifts", headers=self._headers(1001))
        self.assertEqual((await cat_resp.json())["result"]["gifts"][0]["price_uzs"], 6250)

    async def test_retired_tc_links_are_never_saved_or_shared(self):
        service = FakeApilarimService({})
        self.app[APP_APILARIM_SERVICE] = service
        for endpoint in ("display", "account-link"):
            response = await self.client.post("/api/v2/rent/tg/" + endpoint, headers=self._headers(),
                json={"nft_address": "n", "account_link": "tc://account?id=2026"})
            self.assertEqual(response.status, 410)
        self.assertFalse(await self.user_repo.get_tc_account_link(1001))
        self.assertFalse(self.bot.sent_messages)
        self.assertFalse(service.calls)

    async def test_shared_wallet_debits_retail_once_and_never_shows_provider_funds(self):
        api = FakeApilarimService({})
        self.app[APP_APILARIM_SERVICE] = api
        await self.text_service.set_setting("stars_price", "210")
        headers = self._headers()
        url = "/api/v2/stars/buy"
        payload = {"username":"uz_user", "amount":100, "sale_price_uzs":20800,
                   "expected_cost_uzs":21000, "idempotency_key":"once"}
        boot = await (await self.client.get("/api/v2/bootstrap", headers=headers)).json()
        self.assertEqual(boot["api_balance"]["balance_uzs"], 0)
        denied = await self.client.post(url, headers=headers, json=payload)
        self.assertEqual(denied.status, 402)
        self.assertFalse(any(k=="buy_stars" for k,_ in api.calls))
        await self.user_repo.credit_balance(1001, 30000)
        import asyncio
        replies = await asyncio.gather(*(self.client.post(url,headers=headers,json=payload) for _ in range(4)))
        self.assertEqual([r.status for r in replies], [200]*4)
        self.assertEqual(len([k for k,_ in api.calls if k=="buy_stars"]), 1)
        self.assertEqual((await self.user_repo.get_by_id(1001))["balance"], 9000)
        again = await self.client.post(url, headers=headers, json={**payload, "username":"changed"})
        self.assertEqual(again.status,409)
        gift = await self.client.post("/api/v2/gift/buy", headers=headers,
            json={"username":"uz_user","gift_id":"gift-rose-1","expected_cost_uzs":5250})
        self.assertEqual(gift.status,200)
        self.assertEqual((await gift.json())["result"]["balance_uzs"],3750)
        balance = await (await self.client.get("/api/v2/balance",headers=headers)).json()
        self.assertEqual(balance["result"],{"balance_uzs":3750,"stars_afforded":17})
        other = await (await self.client.get("/api/v2/balance",headers=self._headers(2002))).json()
        self.assertEqual(other["result"]["balance_uzs"],0)

    async def test_nft_retail_markup_without_client_price_and_provider_failure(self):
        api = FakeApilarimService({"ok": True, "result": {"quote": {"cost_uzs": 10000}}})
        self.app[APP_APILARIM_SERVICE] = api
        await self.text_service.set_setting("nft_markup_percent","35")
        await self.user_repo.get_or_create(1001,"uz_user","Ali")
        await self.user_repo.credit_balance(1001,50000)
        body = {"username":"uz_user","nft_address":"a","sale_price_uzs":1,"idempotency_key":"nft1"}
        async def pay(key):
            return await self.client.post("/api/v2/nft/buy", headers=self._headers(),
                                          json={**body,"idempotency_key":key})
        self.assertEqual((await pay("nft1")).status,200)
        user = await self.user_repo.get_by_id(1001)
        self.assertEqual((user["balance"],user["total_spent"]),(36500,13500))
        from unittest.mock import AsyncMock
        api.buy_nft = AsyncMock(return_value={"ok":False, "httpStatus":400, "code":"SOLD"})
        for _ in range(2):
            self.assertEqual((await pay("nft2")).status,409)
        self.assertEqual(api.buy_nft.await_count,1)
        self.assertEqual((await self.user_repo.get_by_id(1001))["balance"],36500)
        api.buy_nft = AsyncMock(return_value={"ok":False, "httpStatus":504,"code":"PROVIDER_TIMEOUT"})
        response = await pay("nft3")
        self.assertEqual((await response.json())["result"]["status"],"processing")
        self.assertEqual((await pay("nft4")).status,409)
        self.assertEqual(api.buy_nft.await_count,1)
        self.assertEqual((await self.user_repo.get_by_id(1001))["balance"],23000)
        from services.flow_checkout import reconcile
        key = api.buy_nft.await_args.kwargs["idempotency_key"]
        await self.db.get_connection().execute("UPDATE flow_payments SET created_at=0 WHERE uid=?", (key,))
        api.get_orders = AsyncMock(return_value={"ok":True,"result":{"items":[
            {"idempotency_key":"other","order_id":"wrong"},{"idempotency_key":key,"order_id":"found"}
        ]}})
        api.get_order = AsyncMock(return_value={"ok":True,"result":{"order_id":"found","status":"rejected"}})
        for _ in range(3):
            await reconcile(self.db,api)
        api.get_order.assert_awaited_once_with("found")
        user = await self.user_repo.get_by_id(1001)
        self.assertEqual((user["balance"],user["total_spent"]), (36500,13500))

    async def test_rent_auto_display_ownership_expiry_and_reconciliation(self):
        from services import rental_display
        from services.flow_checkout import reconcile
        from unittest.mock import AsyncMock
        api = FakeApilarimService({})
        self.app[APP_APILARIM_SERVICE] = api
        await self.user_repo.get_or_create(1001,"uz_user","Ali")
        await self.user_repo.credit_balance(1001,50000)
        await self.text_service.set_setting("nft_markup_percent","30")
        body = {"nft_address":"a","days":3,"expected_cost_uzs":3900,"idempotency_key":"r"}
        path = "/api/v2/rent/"
        resp = await self.client.post(path+"buy",headers=self._headers(),json=body)
        self.assertEqual(resp.status,409)
        self.assertEqual((await self.user_repo.get_by_id(1001))["balance"],50000)
        api.tg_status_response = {"ok":True, "result":{"connected":True,"telegram":{"id":1001}}}
        res = await self.client.post(path+"buy",headers=self._headers(),json=body)
        self.assertEqual(res.status,200)
        self.assertEqual((await res.json())["result"]["balance_uzs"],46100)
        row = {"customer_id":"tg_1001","status":"active","order_id":"rent-1",
               "nft_address":"a","end_date":"2099-03-04T10:00:00Z"}
        api.rent_my_by_customer["tg_1001"] = [row]
        api.rent_my_by_customer["tg_2002"] = [row]
        denied = await self.client.post(path+"tg/display",headers=self._headers(2002),json=body)
        self.assertEqual(denied.status,403)
        denied = await self.client.post(path+"extend",headers=self._headers(2002),json=body)
        self.assertEqual(denied.status,403)
        api.get_order = AsyncMock(return_value={"ok":True,"result":{"order_id":"rent-1","status":"completed"}})
        await reconcile(self.db,api)
        await reconcile(self.db,api)
        self.assertEqual((await self.user_repo.get_by_id(1001))["total_spent"],3900)
        await rental_display.refresh(self.db,api)
        await rental_display.refresh(self.db,api)
        self.assertEqual([args for k,args in api.calls if k=="tg_display"],
                         [{"customer_id":"tg_1001","nft_address":"a"}])
        self.assertFalse(self.bot.sent_messages)
        row["end_date"]="2000-01-01T00:00:00Z"
        await rental_display.expire(self.db,4102444800)
        check = await self.client.post(path+"tg/display",headers=self._headers(),json=body)
        self.assertEqual(check.status,403)
        state = await (await self.db.get_connection().execute("SELECT state FROM rental_display")).fetchone()
        self.assertEqual(state[0],"expired")

    async def test_package_and_legacy_gift_sync_at_retail_rate(self):
        from services.pricing_service import sync_star_prices
        api = FakeApilarimService({})
        self.app[APP_APILARIM_SERVICE] = api
        await self.text_service.set_setting("stars_price", "210")
        await sync_star_prices(self.text_service, self.product_repo, api)
        items = await self.product_repo.get_all()
        prices = {x["api_code"]:x["price_uzs"] for x in items}
        self.assertEqual(prices["rose"], 5250)
        self.assertEqual(prices["stars_100"], 21000)
        await self.user_repo.get_or_create(1001, "user", "Ali")
        await self.user_repo.credit_balance(1001, 30000)
        for code, kind, amount in [("rose", "gift", 5250), ("stars_100","stars",21000)]:
            row = next(p for p in items if p["api_code"]==code)
            res = await self.client.post("/api/orders", headers=self._headers(),
                json={"order_type":kind,"product_id":row["id"],"target":"self","payment_method":"balance"})
            self.assertEqual(res.status,200)
            self.assertEqual((await res.json())["order"]["amount_uzs"],amount)
        self.assertEqual((await self.user_repo.get_by_id(1001))["balance"],3750)

    async def test_ambiguous_display_is_checked_before_another_write(self):
        from services import rental_display
        from unittest.mock import AsyncMock
        api = FakeApilarimService({})
        await self.user_repo.get_or_create(1001,"uz_user","Ali")
        api.tg_status_response = {"ok":True,"result":{"connected":True}}
        row = {"order_id":"one","nft_address":"asset","customer_id":"tg_1001",
               "status":"active","end_date":"2099-01-01T00:00:00Z"}
        api.tg_display = AsyncMock(side_effect=TimeoutError)
        for _ in range(2):
            self.assertEqual(await rental_display.display(self.db,api,1001,row),"waiting")
        row["displayed"] = True
        self.assertEqual(await rental_display.display(self.db,api,1001,row),"displayed")
        self.assertEqual(api.tg_display.await_count,1)

    async def test_provider_display_error_is_not_an_admin_queue(self):
        api = FakeApilarimService({})
        self.app[APP_APILARIM_SERVICE] = api
        api.tg_status_response = {"ok":True, "result":{"connected":True}}
        api.tg_display_response = {"ok":False,"httpStatus":403}
        api.rent_my_by_customer["tg_1001"] = [{"order_id":"xx","customer_id":"tg_1001",
            "nft_address":"asset","end_date":"2099-01-01T00:00:00Z"}]
        r = await self.client.post("/api/v2/rent/tg/display",headers=self._headers(),json={"nft_address":"asset"})
        self.assertEqual(r.status,409)
        self.assertFalse(self.bot.sent_messages)



if __name__ == "__main__":
    unittest.main()
