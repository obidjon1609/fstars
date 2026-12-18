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
    price_waiting_markup = State()
    price_waiting_nft_markup = State()
    price_waiting_stars_surcharge = State()
    product_add_title = State()
    product_add_price = State()
    product_edit_price = State()
    ref_waiting_amount = State()
    settings_waiting_value = State()
    broadcast_waiting_message = State()
    broadcast_waiting_confirmation = State()
    promo_waiting_details = State()
    loyalty_waiting_thresholds = State()
    support_waiting_reply = State()
    contest_waiting_text = State()
    contest_waiting_channel = State()
    contest_waiting_prize = State()
    admin_waiting_id = State()


class SupportState(StatesGroup):
    waiting_for_message = State()


class PromoState(StatesGroup):
    waiting_for_code = State()


class ApilarimNftState(StatesGroup):
    rent_asking_days = State()
    rent_asking_profile = State()
    rent_asking_profile_link = State()
    tg_link = State()
    buy_asking_recipient = State()
    waiting_for_payment = State()


class ApilarimGiftState(StatesGroup):
    waiting_for_recipient = State()
