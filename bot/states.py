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
    contest_waiting_text = State()
    contest_waiting_channel = State()
    contest_waiting_prize = State()


class ApilarimNftState(StatesGroup):
    rent_asking_days = State()
    buy_asking_recipient = State()
    waiting_for_payment = State()
