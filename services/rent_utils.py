import base64
import binascii
import re
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from urllib.parse import urlparse


NANO_TON = 1_000_000_000
MAX_NANO_TON = 9_223_372_036_854_775_807
TON_FRIENDLY_ADDRESS = re.compile(r"^[A-Za-z0-9_-]{48}$")
TON_RAW_ADDRESS = re.compile(r"^(?:-1|0):[0-9a-fA-F]{64}$")
TX_HASH = re.compile(r"^[A-Za-z0-9_-]{32,100}$")


def parse_ton_amount(value: str) -> int | None:
    try:
        amount = Decimal(value.strip())
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    nano_ton = amount * NANO_TON
    if nano_ton != nano_ton.to_integral_value() or nano_ton > MAX_NANO_TON:
        return None
    return int(nano_ton.to_integral_value(rounding=ROUND_CEILING))


def format_ton(amount_nano: int) -> str:
    amount = Decimal(amount_nano) / NANO_TON
    return format(amount.normalize(), "f")


def is_valid_ton_address(value: str) -> bool:
    address = value.strip()
    if TON_RAW_ADDRESS.fullmatch(address):
        return True
    if not TON_FRIENDLY_ADDRESS.fullmatch(address):
        return False
    try:
        decoded = base64.urlsafe_b64decode(address + "=" * (-len(address) % 4))
    except (binascii.Error, ValueError):
        return False
    if len(decoded) != 36 or decoded[0] & 0x7F not in {0x11, 0x51}:
        return False
    checksum = binascii.crc_hqx(decoded[:34], 0).to_bytes(2, "big")
    return decoded[34:] == checksum


def is_valid_tx_reference(value: str) -> bool:
    reference = value.strip()
    if TX_HASH.fullmatch(reference):
        return True
    parsed = urlparse(reference)
    return (
        parsed.scheme == "https"
        and parsed.hostname in {"tonscan.org", "tonviewer.com"}
        and bool(parsed.path.strip("/"))
    )


def is_valid_tc_link(value: str) -> bool:
    link = value.strip()
    return (
        link.startswith("tc://")
        and len(link) <= 500
        and not any(char.isspace() for char in link)
        and bool(urlparse(link).netloc or urlparse(link).path or urlparse(link).query)
    )
