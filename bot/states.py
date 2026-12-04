from aiogram.fsm.state import State, StatesGroup


class PostStarsState(StatesGroup):
    waiting_for_link = State()
    waiting_for_amount = State()
    waiting_for_payment = State()


class CatalogOrderState(StatesGroup):
    choosing_product = State()
    waiting_for_target = State()
    waiting_for_payment = State()


class TopupState(StatesGroup):
    waiting_for_amount = State()
    waiting_for_payment = State()


class AdminState(StatesGroup):
    cms_waiting_value = State()
    price_waiting_post_star = State()
    price_waiting_markup = State()
    product_add_title = State()
    product_add_price = State()
    product_edit_price = State()
    ref_waiting_amount = State()
    settings_waiting_value = State()
    broadcast_waiting_message = State()
    rent_add_title = State()
    rent_add_address = State()
    rent_add_price = State()
    rent_edit_price = State()


class NftRentState(StatesGroup):
    waiting_for_duration = State()
    waiting_for_payment_tx = State()
    waiting_for_account_link = State()
