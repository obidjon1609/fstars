import base64
import binascii
import tempfile
import unittest
from pathlib import Path

from database import (
    DatabaseManager,
    NftRentRepository,
    OrderRepository,
    UserRepository,
)
from services.pricing_service import PricingService
from services.rent_utils import (
    format_ton,
    is_valid_tc_link,
    is_valid_ton_address,
    is_valid_tx_reference,
    parse_ton_amount,
)
from services.text_service import TextService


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


if __name__ == "__main__":
    unittest.main()
