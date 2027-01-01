import base64
import binascii
from datetime import datetime
import json
import os
import tempfile
import unittest
from pathlib import Path
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import Chat, Message, Update, User
from bot.handlers import get_main_router
from bot.handlers.navigation import handle_channel_check
from bot.keyboards.inline import (
    admin_apilarim_keyboard,
    admin_cms_item_keyboard,
    admin_cms_list_keyboard,
    admin_hub_keyboard,
    loyalty_admin_keyboard,
    admin_pricing_menu_keyboard,
    admin_product_item_keyboard,
    admin_products_manage_keyboard,
    promo_admin_keyboard,
    admin_referral_keyboard,
    admin_settings_keyboard,
    admin_stats_keyboard,
    apilarim_collections_keyboard,
    apilarim_items_keyboard,
    apilarim_nft_menu_keyboard,
    apilarim_profile_keyboard,
    apilarim_rent_profile_keyboard,
    apilarim_rentals_keyboard,
    manual_fulfillment_keyboard,
    moderation_keyboard,
    payment_keyboard,
    referral_keyboard,
    support_ticket_keyboard,
    ton_payment_keyboard,
)
from bot.keyboards.reply import (
    admin_menu_keyboard,
    cancel_keyboard,
    main_menu_keyboard,
    products_reply_keyboard,
    target_keyboard,
)
from bot.ui.custom_emojis import (
    ce,
    ce_id,
    strip_custom_emojis_html,
    strip_keyboard_custom_emojis,
)
from bot.ui.rich_views import (
    build_admin_stats_rich_message,
    build_cabinet_rich_message,
    build_help_rich_message,
    build_invoice_rich_message,
    build_loyalty_rich_message,
    build_orders_rich_message,
    build_promo_redeemed_rich_message,
    build_support_ticket_rich_message,
    build_top_rich_message,
    build_welcome_rich_message,
)
from bot.ui.widgets import (
    _ADMIN_STATS_WIDGET_HTML,
    _CABINET_WIDGET_HTML,
    _ORDERS_WIDGET_HTML,
    _STARS_CALC_HTML,
    validate_widget_size,
)
from config import load_config
from database import (
    DatabaseManager,
    OrderRepository,
    PromotionRepository,
    SettingsRepository,
    SupportTicketRepository,
    TextRepository,
    UserRepository,
)
from services.channel_service import (
    RequiredChannelMiddleware,
    channel_join_keyboard,
    channel_join_url,
    defer_user_update,
    get_required_channels,
    invalidate_member_cache,
    take_deferred_update,
)
from services.gifter_service import extract_error_code
from services.pricing_service import (
    PricingService,
    getStarsPrice,
    nft_price_markup_factor,
    sync_star_prices,
)
from services.rent_utils import (
    format_ton,
    is_valid_tc_link,
    is_valid_ton_address,
    is_valid_tx_reference,
    parse_ton_amount,
)
from services.text_service import TextService
from services.ton_service import build_ton_transfer_link, uzs_to_nano_ton, uzs_to_stars


class FakeGifterService:
    def __init__(self, response: dict) -> None:
        self.response = response
        self.calls = 0

    async def get_price_info(self) -> dict:
        self.calls += 1
        return self.response


class FakeTextService:
    def __init__(self, settings: dict[str, str]) -> None:
        self.settings = settings

    def get_setting(self, key: str, default: str = "") -> str:
        return self.settings.get(key, default)

    def get_int_setting(self, key: str, default: int = 0) -> int:
        try:
            return int(self.settings.get(key, str(default)))
        except ValueError:
            return default

    async def set_setting(self, key: str, value: str) -> None:
        self.settings[key] = value


class PricingServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_stars_catalog_prices_follow_shared_price(self) -> None:
        class FakeProductRepository:
            products = [
                {
                    "id": 1,
                    "api_code": "stars_50",
                    "title": "50 Stars",
                    "price_uzs": 14_000,
                }
            ]

            async def get_by_category(self, category: str, active_only: bool = True):
                return self.products

            async def update_price(self, product_id: int, price_uzs: int) -> None:
                self.products[0]["price_uzs"] = price_uzs

        texts = FakeTextService({"stars_price": "200"})
        products = FakeProductRepository()

        changed = await sync_star_prices(texts, products)

        self.assertEqual(changed, 1)
        self.assertEqual(products.products[0]["price_uzs"], 10_000)

    async def test_text_service_refreshes_shared_price_after_admin_update(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db = DatabaseManager(str(Path(temp_dir) / "settings.sqlite"))
            await db.connect()
            service = TextService(TextRepository(db), SettingsRepository(db))
            try:
                await service.refresh()
                self.assertEqual(getStarsPrice(service), 250)
                await service.set_setting("stars_price", "200")
                self.assertEqual(getStarsPrice(service), 200)
            finally:
                await db.close()

    async def test_sync_applies_markup_and_rounds_up(self) -> None:
        gifter = FakeGifterService(
            {"ok": True, "result": {"price_per_star": "250.5", "currency": "UZS"}}
        )
        texts = FakeTextService(
            {
                "auto_price_enabled": "1",
                "price_markup_percent": "20",
                "stars_price": "200",
            }
        )

        updated = await PricingService(gifter, texts).sync_stars_price()

        self.assertTrue(updated)
        self.assertEqual(texts.settings["stars_price"], "301")

    async def test_sync_adds_fixed_api_surcharge_per_star(self) -> None:
        gifter = FakeGifterService(
            {"ok": True, "result": {"price_per_star": "250.5", "currency": "UZS"}}
        )
        texts = FakeTextService(
            {
                "auto_price_enabled": "1",
                "price_markup_percent": "20",
                "stars_api_surcharge_uzs": "5",
                "stars_price": "200",
            }
        )

        updated = await PricingService(gifter, texts).sync_stars_price()

        self.assertTrue(updated)
        self.assertEqual(texts.settings["stars_price"], "306")

    async def test_two_som_surcharge_and_manual_override(self):
        api = FakeGifterService({"ok":True, "result":{"price_per_star":"208","currency":"UZS"}})
        texts = FakeTextService({"auto_price_enabled":"1","price_markup_percent":"0",
                                 "stars_api_surcharge_uzs":"2","stars_price":"100"})
        prices = PricingService(api,texts)
        self.assertTrue(await prices.sync_stars_price())
        self.assertEqual(texts.settings["stars_price"],"210")
        texts.settings.update(auto_price_enabled="0",stars_price="215")
        self.assertFalse(await prices.sync_stars_price())
        self.assertEqual(texts.settings["stars_price"],"215")

    def test_nft_markup_modes(self) -> None:
        percent_settings = FakeTextService(
            {"nft_markup_mode": "percent", "nft_markup_percent": "35"}
        )
        multiplier_settings = FakeTextService(
            {"nft_markup_mode": "multiplier", "nft_markup_multiplier": "1.5"}
        )

        self.assertEqual(nft_price_markup_factor(percent_settings), Decimal("1.35"))
        self.assertEqual(nft_price_markup_factor(multiplier_settings), Decimal("1.5"))

    async def test_sync_rejects_non_uzs_currency(self) -> None:
        gifter = FakeGifterService(
            {"ok": True, "result": {"price_per_star": "2", "currency": "USD"}}
        )
        texts = FakeTextService(
            {
                "auto_price_enabled": "1",
                "price_markup_percent": "20",
                "stars_price": "250",
            }
        )

        updated = await PricingService(gifter, texts).sync_stars_price()

        self.assertFalse(updated)
        self.assertEqual(texts.settings["stars_price"], "250")

    async def test_disabled_sync_does_not_call_provider(self) -> None:
        gifter = FakeGifterService({"ok": True, "result": {"price_per_star": "250"}})
        texts = FakeTextService({"auto_price_enabled": "0"})

        updated = await PricingService(gifter, texts).sync_stars_price()

        self.assertFalse(updated)
        self.assertEqual(gifter.calls, 0)

    def test_shared_star_price_updates_and_calculates_package_cost(self) -> None:
        texts = FakeTextService({"stars_price": "200"})

        self.assertEqual(50 * getStarsPrice(texts), 10_000)
        texts.settings["stars_price"] = "250"
        self.assertEqual(50 * getStarsPrice(texts), 12_500)

    async def test_database_migrates_legacy_star_prices(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db = DatabaseManager(str(Path(temp_dir) / "legacy.sqlite"))
            await db.connect()
            conn = db.get_connection()
            try:
                await conn.execute(
                    "INSERT OR REPLACE INTO system_settings (key, value) VALUES (?, ?)",
                    ("post_star_price_uzs", "250"),
                )
                await conn.execute(
                    "INSERT OR REPLACE INTO system_settings (key, value) VALUES (?, ?)",
                    ("stars_uzs_rate", "200"),
                )
                await conn.execute(
                    "DELETE FROM system_settings WHERE key = 'stars_price'"
                )
                await db._seed_defaults()
                cursor = await conn.execute(
                    "SELECT value FROM system_settings WHERE key = 'stars_price'"
                )
                setting = await cursor.fetchone()
                cursor = await conn.execute(
                    "SELECT key FROM system_settings WHERE key IN (?, ?)",
                    ("post_star_price_uzs", "stars_uzs_rate"),
                )
                legacy = await cursor.fetchall()
                self.assertEqual(setting["value"], "200")
                self.assertEqual(legacy, [])
            finally:
                await db.close()


class RepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_balance_payment_and_manual_completion_are_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db = DatabaseManager(str(Path(temp_dir) / "test.sqlite"))
            await db.connect()
            users = UserRepository(db)
            orders = OrderRepository(db)
            try:
                await users.get_or_create(123, None, "Test User")
                await users.credit_balance(123, 1000)
                await orders.create_order(
                    order_uid="test-order",
                    user_id=123,
                    order_type="gift",
                    target="@example",
                    quantity=1,
                    amount_uzs=1000,
                    payment_method="balance",
                    status="pending",
                )

                self.assertTrue(
                    await users.pay_order_from_balance("test-order", 123, 1000)
                )
                self.assertFalse(
                    await users.pay_order_from_balance("test-order", 123, 1000)
                )
                account = await users.get_by_id(123)
                self.assertEqual(account["balance"], 0)
                self.assertEqual(account["total_spent"], 1000)
                self.assertEqual(len(await orders.get_user_orders(123)), 1)

                self.assertTrue(
                    await orders.complete_processing_order("test-order", 7)
                )
                self.assertFalse(
                    await orders.complete_processing_order("test-order", 8)
                )
            finally:
                await db.close()


class EngagementRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_promo_redemption_is_single_use_and_credits_balance(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db = DatabaseManager(str(Path(temp_dir) / "engagement.sqlite"))
            await db.connect()
            users = UserRepository(db)
            promos = PromotionRepository(db)
            try:
                await users.get_or_create(321, None, "Promo User")
                await users.get_or_create(322, None, "Other User")
                self.assertTrue(await promos.create("WELCOME", 5000, 1, None, 7))

                self.assertEqual(await promos.redeem("WELCOME", 321), ("redeemed", 5000))
                self.assertEqual(await promos.redeem("WELCOME", 321), ("already_used", 0))
                self.assertEqual(await promos.redeem("WELCOME", 322), ("exhausted", 0))
                self.assertTrue(
                    await promos.create(
                        "OLDPROMO", 1000, 5, "2000-01-01 00:00:00", 7
                    )
                )
                self.assertEqual(await promos.redeem("OLDPROMO", 322), ("expired", 0))
                user = await users.get_by_id(321)
                self.assertEqual(user["balance"], 5000)
            finally:
                await db.close()

    async def test_support_ticket_messages_stop_after_close(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db = DatabaseManager(str(Path(temp_dir) / "support.sqlite"))
            await db.connect()
            tickets = SupportTicketRepository(db)
            try:
                ticket_id = await tickets.create(654, "To‘lov holati")
                self.assertTrue(
                    await tickets.add_message(ticket_id, 7, "Tekshirmoqdaman")
                )
                self.assertEqual(len(await tickets.list_messages(ticket_id)), 2)
                self.assertTrue(await tickets.close(ticket_id))
                self.assertFalse(
                    await tickets.add_message(ticket_id, 7, "Yana javob")
                )
            finally:
                await db.close()


class TextServiceTests(unittest.TestCase):
    def test_format_arguments_are_escaped_for_html_messages(self) -> None:
        service = TextService(None, None)
        service._texts = {"welcome": {"value": "<b>{name}</b>"}}

        self.assertEqual(
            service.get_text("welcome", name="<i>user</i>"),
            "<b>&lt;i&gt;user&lt;/i&gt;</b>",
        )


class RentUtilityTests(unittest.TestCase):
    def test_ton_amount_has_nano_precision(self) -> None:
        self.assertEqual(parse_ton_amount("0.000000001"), 1)
        self.assertIsNone(parse_ton_amount("0.0000000001"))
        self.assertEqual(format_ton(1_500_000_000), "1.5")

    def test_link_and_address_validation(self) -> None:
        raw_address = "0:" + "a" * 64
        self.assertTrue(is_valid_ton_address(raw_address))
        self.assertFalse(is_valid_ton_address("not-a-wallet"))
        raw_friendly = bytes([0x51, 0]) + bytes(range(32))
        checksum = binascii.crc_hqx(raw_friendly, 0).to_bytes(2, "big")
        friendly_address = base64.urlsafe_b64encode(
            raw_friendly + checksum
        ).decode().rstrip("=")
        self.assertTrue(is_valid_ton_address(friendly_address))
        self.assertTrue(is_valid_tx_reference("A" * 64))
        self.assertFalse(is_valid_tx_reference("https://example.com/tx/123"))
        self.assertTrue(is_valid_tc_link("tc://account?id=123"))
        self.assertFalse(is_valid_tc_link("https://example.com"))


class RequiredChannelTests(unittest.IsolatedAsyncioTestCase):
    def test_at_username_is_formatted_as_join_button_url(self) -> None:
        with patch.dict(
            os.environ,
            {
                "REQUIRED_CHANNEL": "@publicchannel",
                "REQUIRED_CHANNEL_LINK": "@publicchannel",
            },
            clear=False,
        ):
            config = load_config()

        self.assertEqual(channel_join_url(config), "https://t.me/publicchannel")
        keyboard = channel_join_keyboard(config)
        self.assertEqual(
            keyboard.inline_keyboard[0][0].url, "https://t.me/publicchannel"
        )

    def test_multiple_required_channels_build_separate_join_buttons(self) -> None:
        config = load_config()
        settings = FakeTextService(
            {
                "required_channels": json.dumps(
                    [
                        {
                            "ref": "@firstchannel",
                            "link": "https://t.me/firstchannel",
                            "title": "Birinchi",
                        },
                        {
                            "ref": "-100123456789",
                            "link": "https://t.me/+invite",
                            "title": "Ikkinchi",
                        },
                    ]
                )
            }
        )

        channels = get_required_channels(config, settings)
        keyboard = channel_join_keyboard(config, settings)

        self.assertEqual(len(channels), 2)
        self.assertEqual(len(keyboard.inline_keyboard), 3)
        self.assertEqual(
            keyboard.inline_keyboard[0][0].url, "https://t.me/firstchannel"
        )
        self.assertEqual(
            keyboard.inline_keyboard[1][0].url, "https://t.me/+invite"
        )
        self.assertEqual(keyboard.inline_keyboard[2][0].callback_data, "chan_check")

    async def test_blocked_message_is_saved_for_later(self) -> None:
        user_id = 987654322
        invalidate_member_cache(user_id)
        message = Message(
            message_id=1,
            date=datetime.now(),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="User"),
            text="/start",
        )
        update = Update(update_id=12346, message=message)
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="left"))
        )
        handler = AsyncMock()
        data = {
            "config": None,
            "text_service": FakeTextService({}),
            "bot": bot,
            "event_update": update,
        }
        middleware = RequiredChannelMiddleware()

        with patch.dict(os.environ, {"REQUIRED_CHANNEL": "@required"}, clear=False):
            data["config"] = load_config()
        with patch("services.channel_service.send_join_prompt", new_callable=AsyncMock):
            await middleware(handler, message, data)

        handler.assert_not_awaited()
        self.assertIs(take_deferred_update(user_id), update)

    async def test_middleware_requires_membership_in_every_channel(self) -> None:
        user_id = 987654323
        invalidate_member_cache(user_id)
        channels = [
            {"ref": "@firstchannel", "link": "https://t.me/firstchannel", "title": "Birinchi"},
            {"ref": "-100123456789", "link": "https://t.me/+invite", "title": "Ikkinchi"},
        ]
        message = Message(
            message_id=2,
            date=datetime.now(),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="User"),
            text="/orders",
        )
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(
                side_effect=[
                    SimpleNamespace(status="member"),
                    SimpleNamespace(status="left"),
                ]
            )
        )
        handler = AsyncMock()
        data = {
            "text_service": FakeTextService(
                {"required_channels": json.dumps(channels)}
            ),
            "bot": bot,
            "event_update": Update(update_id=12347, message=message),
        }
        with patch.dict(
            os.environ,
            {"REQUIRED_CHANNEL": "", "ADMIN_IDS": ""},
            clear=False,
        ):
            data["config"] = load_config()
        with patch("services.channel_service.send_join_prompt", new_callable=AsyncMock) as prompt:
            await RequiredChannelMiddleware()(handler, message, data)

        handler.assert_not_awaited()
        prompt.assert_awaited_once()
        self.assertEqual(bot.get_chat_member.await_count, 2)

    async def test_confirmed_membership_replays_deferred_update_once(self) -> None:
        user_id = 987654321
        invalidate_member_cache(user_id)
        deferred_update = Update(update_id=12345)
        defer_user_update(user_id, deferred_update)
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member"))
        )
        callback = SimpleNamespace(
            bot=bot,
            from_user=SimpleNamespace(id=user_id),
            message=None,
            answer=AsyncMock(),
        )
        dispatcher = SimpleNamespace(feed_update=AsyncMock())
        text_service = FakeTextService({})

        with patch.dict(os.environ, {"REQUIRED_CHANNEL": "@required"}, clear=False):
            config = load_config()

        await handle_channel_check(callback, config, text_service, dispatcher)
        await handle_channel_check(callback, config, text_service, dispatcher)

        dispatcher.feed_update.assert_awaited_once_with(bot, deferred_update)


class BugfixAndUiTests(unittest.IsolatedAsyncioTestCase):
    async def test_config_does_not_fallback_to_hardcoded_admin(self) -> None:
        with patch.dict(os.environ, {"BOT_TOKEN": "tok", "ADMIN_IDS": ""}, clear=False):
            cfg = load_config()
            self.assertEqual(cfg.admin_ids, ())
            self.assertIsNone(cfg.primary_admin_id)

    async def test_wal_backup_snapshot_and_receipt_guards(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "main.db"
            backup_path = Path(temp_dir) / "backup.db"
            db = DatabaseManager(str(db_path))
            await db.connect()
            users = UserRepository(db)
            orders = OrderRepository(db)
            try:
                referrer, created = await users.get_or_create(1, "ref", "Ref User")
                self.assertTrue(created)
                ref_user, created2 = await users.get_or_create(2, "u2", "User Two", referrer_id=1)
                self.assertTrue(created2)
                self.assertEqual(ref_user["referrer_id"], 1)
                self.assertEqual(await users.claim_register_bonus(2), 1)
                self.assertIsNone(await users.claim_register_bonus(2))

                await users.credit_balance(2, 5000)
                await orders.create_order(
                    order_uid="ord-receipt-1",
                    user_id=2,
                    order_type="gift",
                    target="@target",
                    quantity=1,
                    amount_uzs=5000,
                    payment_method="p2p_card",
                    status="pending",
                )
                self.assertTrue(await orders.set_receipt("ord-receipt-1", "fid1", "uid1"))
                self.assertFalse(await orders.set_receipt("ord-receipt-1", "fid2", "uid2"))
                self.assertFalse(await users.pay_order_from_balance("ord-receipt-1", 2, 5000))
                self.assertFalse(await orders.cancel_pending_order("ord-receipt-1", 2))

                await db.create_backup_snapshot(str(backup_path))
                self.assertTrue(backup_path.exists())
                backup_db = DatabaseManager(str(backup_path))
                await backup_db.connect()
                try:
                    b_user = await UserRepository(backup_db).get_by_id(2)
                    self.assertIsNotNone(b_user)
                    self.assertEqual(b_user["balance"], 5000)
                finally:
                    await backup_db.close()
            finally:
                await db.close()

    async def test_text_service_malformed_braces_and_all_ui_builders(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db = DatabaseManager(str(Path(temp_dir) / "ui.db"))
            await db.connect()
            try:
                ts = TextService(TextRepository(db), SettingsRepository(db))
                await ts.refresh()
                broken_ts = TextService(None, None)
                broken_ts._texts = {"broken": {"value": "Salom {full_name"}}
                self.assertEqual(broken_ts.get_text("broken", full_name="Ali"), "Salom {full_name")

                for kb in [
                    main_menu_keyboard(ts),
                    cancel_keyboard(ts),
                    target_keyboard(ts),
                    products_reply_keyboard(
                        [{"id": 1, "category": "gift", "api_code": "bear", "title": "Ayiq", "price_uzs": 4500}],
                        ts,
                    ),
                    admin_menu_keyboard(),
                ]:
                    for row in kb.keyboard:
                        for btn in row:
                            self.assertTrue(btn.icon_custom_emoji_id)

                for ikb in [
                    payment_keyboard("o1", "8600 0000 0000 0000", True),
                    moderation_keyboard("o1"),
                    manual_fulfillment_keyboard("o1"),
                    referral_keyboard("mybot", 1),
                    admin_cms_list_keyboard(ts.get_all_texts()),
                    admin_cms_item_keyboard("welcome_message"),
                    admin_pricing_menu_keyboard("1", 20),
                    admin_products_manage_keyboard(
                        [{"id": 1, "api_code": "bear", "title": "Ayiq", "price_uzs": 4500, "is_active": 1}],
                        "gift",
                    ),
                    admin_product_item_keyboard(1, 1, "gift"),
                    admin_referral_keyboard("1", "purchase", "5"),
                    admin_settings_keyboard(),
                    admin_stats_keyboard(),
                    promo_admin_keyboard(
                        [
                            {
                                "code": "TEST",
                                "used_count": 1,
                                "max_uses": 2,
                                "is_active": 1,
                            }
                        ]
                    ),
                    loyalty_admin_keyboard(),
                    support_ticket_keyboard(3),
                    admin_apilarim_keyboard({"stars": True, "premium": False, "gifts": True, "rent": True, "nft": False}),
                    apilarim_nft_menu_keyboard(),
                    apilarim_nft_menu_keyboard(True),
                    apilarim_profile_keyboard(True),
                    apilarim_profile_keyboard(False),
                    apilarim_rent_profile_keyboard(True),
                    apilarim_rent_profile_keyboard(False),
                    apilarim_rentals_keyboard(
                        [{"nft_address": "0:abc", "nft_name": "NFT 1", "displayed_count": 1}],
                        True,
                    ),
                    apilarim_collections_keyboard([{"address": "0:abc", "name": "Cool"}], "rent"),
                    apilarim_items_keyboard(
                        [{"nft_address": "0:abc", "nft_name": "NFT 1", "price_per_day_uzs": 1000}],
                        "rent",
                        cursor="next",
                    ),
                ]:
                    for row in ikb.inline_keyboard:
                        for btn in row:
                            self.assertTrue(btn.icon_custom_emoji_id)

                self.assertIn("tg-emoji", ce("star"))
                self.assertEqual(strip_custom_emojis_html(ce("star")), "⭐")
                stripped_kb = strip_keyboard_custom_emojis(payment_keyboard("o1", "8600", True))
                self.assertIsNone(stripped_kb.inline_keyboard[0][0].icon_custom_emoji_id)

                self.assertTrue(validate_widget_size(_STARS_CALC_HTML))
                self.assertTrue(validate_widget_size(_CABINET_WIDGET_HTML))
                self.assertTrue(validate_widget_size(_ORDERS_WIDGET_HTML))
                self.assertTrue(validate_widget_size(_ADMIN_STATS_WIDGET_HTML))

                self.assertTrue(build_welcome_rich_message("Ali", "Hi", 250, 1).blocks)
                self.assertTrue(build_help_rich_message().blocks)
                for panel in (build_help_rich_message(), build_welcome_rich_message("Ali", "Hi", 250, 1),
                              build_support_ticket_rich_message(1, 2, "Yordam")):
                    self.assertFalse(any(block.type == "buttons" for block in panel.blocks))
                self.assertTrue(
                    build_loyalty_rich_message(
                        250_000,
                        {"silver": 100_000, "gold": 500_000, "platinum": 2_000_000},
                    ).blocks
                )
                self.assertTrue(build_support_ticket_rich_message(1, 2, "Yordam").blocks)
                self.assertTrue(build_promo_redeemed_rich_message("WELCOME", 5000).blocks)
                self.assertTrue(
                    build_cabinet_rich_message(
                        {"user_id": 1, "balance": 1000, "total_spent": 500, "referrals_count": 2},
                        1,
                        "@admin",
                    ).blocks
                )
                self.assertTrue(
                    build_orders_rich_message(
                        [{"order_uid": "ORD-1", "order_type": "gift", "amount_uzs": 4500, "status": "completed"}]
                    ).blocks
                )
                self.assertTrue(
                    build_top_rich_message([{"user_id": 1, "full_name": "Ali", "total_spent": 1000}]).blocks
                )
                self.assertTrue(
                    build_invoice_rich_message("ORD-1", "Gift", "@u", "4,500", "8600", "Admin").blocks
                )
                self.assertTrue(
                    build_admin_stats_rich_message(
                        10,
                        {"total_orders": 5, "total_revenue": 10000, "today_orders": 1, "today_revenue": 2000},
                        250,
                    ).blocks
                )

                root = get_main_router()
                self.assertGreater(len(root.sub_routers), 0)
                self.assertEqual(
                    extract_error_code({"code": "insufficient_balance", "message": "No"}),
                    "insufficient_balance",
                )
                self.assertEqual(extract_error_code("network_error"), "network_error")

                self.assertEqual(uzs_to_stars(2500, 250), 10)
                self.assertGreater(uzs_to_nano_ton(35000, 35000), 0)
                self.assertIn("ton://transfer/", build_ton_transfer_link("0:" + "a" * 64, 1000000, "ORD-1"))
                self.assertTrue(admin_hub_keyboard().inline_keyboard)
                self.assertTrue(ton_payment_keyboard("ORD-1", "ton://transfer/x").inline_keyboard)
                self.assertTrue(payment_keyboard("ORD-1", "8600", True, stars_amount=10, show_ton_btn=True).inline_keyboard)
            finally:
                await db.close()


if __name__ == "__main__":
    unittest.main()
