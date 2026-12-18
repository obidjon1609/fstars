import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot.admin_ui import (
    _ADMIN_PANELS,
    AdminPanelRef,
    get_admin_panel,
    parent_menu,
    render_admin_panel,
)
from bot.keyboards.inline import (
    admin_confirm_keyboard,
    admin_content_keyboard,
    admin_contest_keyboard,
    admin_growth_keyboard,
    admin_hub_keyboard,
    admin_input_keyboard,
    admin_order_detail_keyboard,
    admin_order_list_keyboard,
    admin_orders_keyboard,
    admin_product_item_keyboard,
    admin_products_categories_keyboard,
    admin_settings_sections_keyboard,
    promo_admin_keyboard,
)


def _buttons(keyboard):
    return [button for row in keyboard.inline_keyboard for button in row]


class AdminMenuTests(unittest.TestCase):
    def test_root_and_submenus_have_expected_back_navigation(self) -> None:
        root = admin_hub_keyboard()
        root_buttons = _buttons(root)
        self.assertEqual(len(root_buttons), 10)
        self.assertFalse(any(button.text == "⬅️ Qaytish" for button in root_buttons))
        self.assertTrue(all(button.icon_custom_emoji_id for button in root_buttons))

        for keyboard in (
            admin_orders_keyboard(0, 0),
            admin_order_list_keyboard([], "pending"),
            admin_order_detail_keyboard("ORD-1", "processing", manual_fulfillment=True),
            admin_settings_sections_keyboard(),
            admin_content_keyboard(),
            admin_growth_keyboard(),
            admin_products_categories_keyboard(),
            admin_product_item_keyboard(1, 1, "gift"),
            admin_input_keyboard(),
            promo_admin_keyboard(),
            admin_contest_keyboard(),
            admin_confirm_keyboard("confirm:test"),
        ):
            buttons = _buttons(keyboard)
            back_rows = [
                index
                for index, row in enumerate(keyboard.inline_keyboard)
                if any(button.text == "⬅️ Qaytish" for button in row)
            ]
            self.assertEqual(back_rows, [len(keyboard.inline_keyboard) - 1])
            self.assertEqual(
                [button.text for button in keyboard.inline_keyboard[-1]],
                ["⬅️ Qaytish"],
            )

    def test_back_navigation_uses_immediate_parent(self) -> None:
        self.assertEqual(parent_menu("menu"), "menu")
        self.assertEqual(parent_menu("contests"), "menu")
        self.assertEqual(parent_menu("contests:list"), "contests")
        self.assertEqual(parent_menu("contests:detail:12"), "contests:list")
        self.assertEqual(parent_menu("orders:detail:pending:abc"), "orders:pending")
        self.assertEqual(parent_menu("product:gift:12"), "product_category:gift")


class AdminPanelRenderingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        _ADMIN_PANELS.pop(12345, None)

    async def asyncTearDown(self) -> None:
        _ADMIN_PANELS.pop(12345, None)

    async def test_stored_panel_is_edited_instead_of_sending_another(self) -> None:
        bot = SimpleNamespace(edit_message_text=AsyncMock(return_value=True))
        sent = SimpleNamespace(message_id=77)
        with patch("bot.admin_ui.safe_send_message", new=AsyncMock(return_value=sent)) as send:
            await render_admin_panel(
                bot,
                12345,
                "Bosh sahifa",
                admin_hub_keyboard(),
                path="menu",
                chat_id=456,
            )
            send.assert_awaited_once()

        await render_admin_panel(
            bot,
            12345,
            "Buyurtmalar",
            admin_orders_keyboard(0, 0),
            path="orders",
        )

        bot.edit_message_text.assert_awaited_once()
        self.assertEqual(get_admin_panel(12345), AdminPanelRef(456, 77, "orders"))
