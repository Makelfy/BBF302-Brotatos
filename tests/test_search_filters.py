"""FR-01: tests of the search filters of Q-08 on /tickets/available.
author: nusret yavuz

Every test uses its own event (a unique word in the title), so the seed data does not matter.
"""
import uuid
from datetime import timedelta, timezone
from decimal import Decimal

import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import add_category, make_event  # noqa: F401

from app import app
from routes.orders import _parse_price

ISTANBUL = timezone(timedelta(hours=3))


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture
def event(make_user, make_profile, make_event):  # noqa: F811
    """an event on sale with two prices: 99.50 (5 seats) and 300 (7 seats)."""
    organizer = make_user(role="organizer")["user_id"]
    make_profile(organizer)
    event_id, _ = make_event(organizer)
    word = uuid.uuid4().hex[:10]
    category_id, start = run_sql(
        """UPDATE event SET title = %(title)s, description = 'Açık hava, %%50 indirim'
           WHERE event_id = %(e)s RETURNING category_id, start_datetime""",
        {"title": f"IŞIK Indie GECESİ {word}", "e": event_id},
    )[0]
    add_category(event_id, name="Student", price="99.50", quota=5)
    add_category(event_id, name="VIP", price="300", quota=7)
    return {"id": event_id, "word": word, "category_id": category_id,
            "day": start.astimezone(ISTANBUL).date()}


def page(client, **filters) -> str:
    resp = client.get("/tickets/available", query_string=filters)
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def found(client, event, **filters) -> bool:
    return f'/events/{event["id"]}"' in page(client, **filters)


@pytest.mark.parametrize("text", ["ışık indie", "IŞIK INDIE", "işik İNDİE", "gecesi", "GECESİ", "AÇIK HAVA", "%50"])
def test_keyword_ignores_case_and_turkish_i(client, event, text):
    assert found(client, event, q=text)


@pytest.mark.parametrize("text", ["no-such-event", "indie_gecesi", "%60", "\\", "' OR 1=1 --"])
def test_keyword_is_matched_literally(client, event, text):
    assert not found(client, event, q=text)


def test_category_filter(client, event):
    other = run_sql("SELECT max(category_id) FROM category")[0][0]
    assert other != event["category_id"]
    assert found(client, event, category=event["category_id"])
    assert not found(client, event, category=other)
    assert found(client, event, category="abc")  # not a number: no category filter


def test_date_filter_includes_both_days(client, event):
    day, one = event["day"], timedelta(days=1)
    assert found(client, event, date_from=day, date_to=day)
    assert not found(client, event, date_from=day + one)
    assert not found(client, event, date_to=day - one)


def test_price_filter_counts_only_the_affordable_seats(client, event):
    def seats(**filters):
        html = page(client, q=event["word"], **filters)
        return [n for n in (5, 7, 12) if f"<td>{n}</td>" in html]

    assert seats() == [12]
    assert seats(max_price="99.50") == [5]
    assert seats(max_price="99.49") == []


@pytest.mark.parametrize("text, price", [
    ("99.50", "99.50"), ("99.999", "99.99"), ("0", "0"), ("1e-20000", "0"), ("1e999", "1000000000"),
    ("", None), (None, None), ("abc", None), ("-1", None), ("NaN", None), ("Infinity", None),
])
def test_parse_price(text, price):
    assert _parse_price(text) == (None if price is None else Decimal(price))


def test_extreme_prices_do_not_break_the_page(client, event):
    assert not found(client, event, max_price="1e-20000")
    assert found(client, event, max_price="1e999")


@pytest.mark.parametrize("filters, message", [
    ({"date_from": "31.12.2026"}, "Tarih YYYY-AA-GG biçiminde olmalı"),
    ({"max_price": "abc"}, "En yüksek fiyat 0 veya daha büyük bir sayı olmalı"),
    ({"date_from": "2027-02-02", "date_to": "2027-02-01"}, "Başlangıç tarihi bitiş tarihinden sonra"),
])
def test_bad_filters_show_a_message(client, filters, message):
    assert message in page(client, **filters)


def test_form_keeps_the_values_and_has_labels(client, event):
    html = page(client, q=event["word"], max_price="99.50", date_from=event["day"])
    for text in (f'value="{event["word"]}"', 'value="99.50"', f'value="{event["day"]}"', 'step="0.01"',
                 'aria-label="Başlık veya açıklamada ara"', 'aria-label="Kategori"',
                 'aria-label="En yüksek fiyat (TL)"'):
        assert text in html
