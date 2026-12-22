"""Small checks for form values, so that a value PostgreSQL cannot store gives a
message on the form and not a server error. Every *_error function returns the
message to show, or None if the value is fine.

The text limits passed by the routes are the VARCHAR lengths in sql/tables/*.sql.
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

INT_MAX = 2147483647             # largest INTEGER
PRICE_MAX = Decimal("99999999.99")  # largest NUMERIC(10,2)
YEAR_MIN, YEAR_MAX = 2000, 2099


def length_error(*fields: tuple[str, str | None, int]) -> str | None:
    """Each field is (label, value, maximum length)."""
    for label, value, limit in fields:
        if value and len(value) > limit:
            return f"{label} en fazla {limit} karakter olabilir."
    return None


def phone_error(phone: str | None) -> str | None:
    """Same format as the constraint users_phone_format."""
    if phone and not re.fullmatch(r"[+]?[0-9][0-9 ()-]{6,18}", phone):
        return "Geçerli bir telefon numarası yaz (örnek: +905551234567)."
    return None


def website_error(website: str | None) -> str | None:
    """Same format as the constraint organizer_profile_website_format."""
    if website and not re.fullmatch(r"https?://\S+", website, re.IGNORECASE):
        return "Web sitesi http:// veya https:// ile başlamalı ve boşluk içermemeli."
    return None


def parse_id(text: str | None) -> int:
    """An id chosen in a form: 1..INT_MAX, otherwise ValueError (like int())."""
    number = int(text or "")
    if not 1 <= number <= INT_MAX:
        raise ValueError("id out of range")
    return number


def max_number_error(label: str, number: int) -> str | None:
    return f"{label} en fazla {INT_MAX} olabilir." if number > INT_MAX else None


def price_error(price: Decimal) -> str | None:
    if not price.is_finite():  # Decimal() also accepts NaN and Infinity
        return "Fiyat bir sayı olmalı."
    if price > PRICE_MAX:
        return f"Fiyat en fazla {PRICE_MAX} olabilir."
    if price.as_tuple().exponent < -2:  # would be rounded silently by NUMERIC(10,2)
        return "Fiyatta en fazla 2 ondalık basamak olabilir."
    return None


def date_error(label: str, value: datetime | None) -> str | None:
    """Python cannot read back dates near year 1 or 9999, so one such row would
    break every page that lists it. None (missing date) is checked by the caller."""
    if value is not None and not YEAR_MIN <= value.year <= YEAR_MAX:
        return f"{label} {YEAR_MIN} ile {YEAR_MAX} yılları arasında olmalı."
    return None
