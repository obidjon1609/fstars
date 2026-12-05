import base64
import binascii
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot.handlers import get_main_router
from bot.keyboards.inline import (
    admin_cms_item_keyboard,
    admin_cms_list_keyboard,
    admin_hub_keyboard,
    admin_pricing_menu_keyboard,
    admin_product_item_keyboard,
    admin_products_manage_keyboard,
    admin_referral_keyboard,
    admin_settings_keyboard,
    admin_stats_keyboard,
    manual_fulfillment_keyboard,
    moderation_keyboard,
    nft_rent_catalog_keyboard,
    payment_keyboard,
    referral_keyboard,
    rent_admin_item_keyboard,
    rent_admin_items_keyboard,
    rent_admin_menu_keyboard,
    rent_installation_keyboard,
    rent_payment_keyboard,
    rent_payment_review_keyboard,
    rent_removal_keyboard,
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
    build_invoice_rich_message,
    build_orders_rich_message,
    build_top_rich_message,
    build_welcome_rich_message,
)
from bot.ui.widgets import (
    _ADMIN_STATS_WIDGET_HTML,
    _CABINET_WIDGET_HTML,
    _STARS_CALC_HTML,
    validate_widget_size,
)
from config import load_config
from database import (
    DatabaseManager,
    NftRentRepository,
    OrderRepository,
    SettingsRepository,
    TextRepository,
    UserRepository,
)
from services.fragment_service import (
    parse_gift_collections,
    parse_gifts_html,
    parse_table_items_html,
)
from services.gifter_service import extract_error_code
from services.pricing_service import PricingService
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

    async def set_setting(self, key: str, value: str) -> None:
        self.settings[key] = value


class PricingServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_sync_applies_markup_and_rounds_up(self) -> None:
        gifter = FakeGifterService(
            {"ok": True, "result": {"price_per_star": "250.5", "currency": "UZS"}}
        )
        texts = FakeTextService(
            {"auto_price_enabled": "1", "price_markup_percent": "20"}
        )

        updated = await PricingService(gifter, texts).sync_post_star_price()

        self.assertTrue(updated)
        self.assertEqual(texts.settings["post_star_price_uzs"], "301")

    async def test_sync_rejects_non_uzs_currency(self) -> None:
        gifter = FakeGifterService(
            {"ok": True, "result": {"price_per_star": "2", "currency": "USD"}}
        )
        texts = FakeTextService(
            {
                "auto_price_enabled": "1",
                "price_markup_percent": "20",
                "post_star_price_uzs": "250",
            }
        )

        updated = await PricingService(gifter, texts).sync_post_star_price()

        self.assertFalse(updated)
        self.assertEqual(texts.settings["post_star_price_uzs"], "250")

    async def test_disabled_sync_does_not_call_provider(self) -> None:
        gifter = FakeGifterService({"ok": True, "result": {"price_per_star": "250"}})
        texts = FakeTextService({"auto_price_enabled": "0"})

        updated = await PricingService(gifter, texts).sync_post_star_price()

        self.assertFalse(updated)
        self.assertEqual(gifter.calls, 0)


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


    async def test_nft_rental_reserves_asset_and_transitions_through_approval(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db = DatabaseManager(str(Path(temp_dir) / "rent.sqlite"))
            await db.connect()
            rent_repo = NftRentRepository(db)
            try:
                nft_id = await rent_repo.create_nft(
                    "Collectible", "0:" + "a" * 64, 500_000_000
                )
                self.assertTrue(
                    await rent_repo.update_nft_price(nft_id, 600_000_000)
                )
                rental = await rent_repo.create_rental(
                    "rent-1", 10, nft_id, 3, 1_800_000_000, "0:" + "b" * 64
                )
                self.assertIsNotNone(rental)
                self.assertEqual(rental["wallet_address"], "0:" + "b" * 64)
                self.assertEqual(await rent_repo.get_nfts(), [])
                self.assertIsNone(
                    await rent_repo.create_rental(
                        "rent-2", 11, nft_id, 1, 500_000_000, "0:" + "b" * 64
                    )
                )

                self.assertTrue(
                    await rent_repo.submit_payment_tx(1, 10, "A" * 64)
                )
                self.assertTrue(await rent_repo.approve_payment(1))
                self.assertTrue(
                    await rent_repo.submit_account_link(
                        1, 10, "tc://account?id=123"
                    )
                )
                self.assertTrue(await rent_repo.activate_rental(1))
                self.assertFalse(await rent_repo.activate_rental(1))

                conn = db.get_connection()
                await conn.execute(
                    "UPDATE nft_rentals SET expires_at = datetime('now', '-1 day') WHERE id = 1"
                )
                await conn.commit()
                due_for_removal = await rent_repo.mark_due_rentals_for_removal()
                self.assertEqual([item["id"] for item in due_for_removal], [1])
                self.assertIsNone(
                    await rent_repo.create_rental(
                        "rent-3", 12, nft_id, 1, 500_000_000, "0:" + "b" * 64
                    )
                )
                self.assertTrue(await rent_repo.complete_rental_removal(1))
                completed = await rent_repo.get_rental(1)
                self.assertIsNone(completed["account_link"])
                self.assertEqual(len(await rent_repo.get_nfts()), 1)
                self.assertIsNotNone(
                    await rent_repo.create_rental(
                        "rent-4", 12, nft_id, 1, 500_000_000, "0:" + "b" * 64
                    )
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
                    nft_rent_catalog_keyboard([{"id": 1, "title": "NFT #1", "daily_price": "1 TON/kun"}]),
                    rent_admin_menu_keyboard(),
                    rent_admin_items_keyboard([{"id": 1, "title": "NFT #1", "is_active": 1}]),
                    rent_admin_item_keyboard(1, 1),
                    rent_payment_review_keyboard(1),
                    rent_payment_keyboard(1),
                    rent_installation_keyboard(1),
                    rent_removal_keyboard(1),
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
                self.assertTrue(validate_widget_size(_ADMIN_STATS_WIDGET_HTML))

                self.assertTrue(build_welcome_rich_message("Ali", "Hi", 250, 1).blocks)
                self.assertTrue(
                    build_cabinet_rich_message(
                        {"user_id": 1, "balance": 1000, "total_spent": 500, "referrals_count": 2},
                        1,
                        0,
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

                sample_gifts_html = (
                    '<div data-value="plushpepe"><img src="/file/gifts/plushpepe/thumb.webp">'
                    '<span class="tm-main-filters-name">Plush Pepes</span></div>'
                    '<a href="/gift/plushpepe-1?filter=sale" class="tm-grid-item">'
                    '<img src="https://nft.fragment.com/gift/plushpepe-1.medium.jpg"/>'
                    '<span class="item-name">Plush Pepe</span><span class="item-num">#1</span>'
                    '<div class="icon-ton">120</div></a>'
                )
                cols = parse_gift_collections(sample_gifts_html)
                self.assertEqual(len(cols), 1)
                self.assertEqual(cols[0].slug, "plushpepe")
                gifts = parse_gifts_html(sample_gifts_html)
                self.assertEqual(len(gifts), 1)
                self.assertEqual(gifts[0].price_ton, 120.0)

                sample_users_html = (
                    '<tr class="tm-row-selectable"><td><a href="/username/fstars">'
                    '<div class="tm-value">@fstars</div></a></td>'
                    '<td><div class="tm-value icon-ton">1,500</div></td></tr>'
                )
                usernames = parse_table_items_html(sample_users_html, "usernames")
                self.assertEqual(len(usernames), 1)
                self.assertEqual(usernames[0].title, "@fstars")
                self.assertEqual(usernames[0].price_ton, 1500.0)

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
