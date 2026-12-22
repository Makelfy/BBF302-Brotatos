"""Tests for Nagehan Raziye Dinç's part: venues (FR-11), ticket categories (FR-10),
sales dashboard Q-06 (FR-12), attendee list / check-in Q-04 (FR-09) and the
purchase rollback of NFR-06.

Every test builds its own venue, event and ticket categories and deletes them
afterwards, so it does not depend on the seed data. Needs a local DATABASE_URL
(see conftest.py).
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from conftest import run_sql

from app import app
from crud import attendee, ticket_order
from crud.ticket_category import create_ticket_category, list_ticket_categories, sales_dashboard
from crud.venue import create_venue

NOW = datetime.now(timezone.utc)


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


def login(client, user_id: int) -> None:
    with client.session_transaction() as s:
        s["user_id"] = user_id


def flashes(client) -> list[str]:
    with client.session_transaction() as s:
        return [message for _, message in s.get("_flashes", [])]


@pytest.fixture
def make_event():
    """Factory: make_event(organizer_id, start_in, capacity, status) -> (event_id, venue_id).
    Creates a venue and an event; orders, tickets, categories, events and venues
    made during the test are deleted afterwards."""
    events: list[int] = []
    venues: list[int] = []

    def _make(organizer_id: int, start_in: timedelta = timedelta(hours=2),
              capacity: int = 100, status: str = "published") -> tuple[int, int]:
        venue_id = run_sql(
            """INSERT INTO venue (created_by, name, address, district, city, capacity)
               VALUES (%(by)s, %(name)s, 'Test Sok. 1', 'Kadıköy', 'İstanbul', %(cap)s)
               RETURNING venue_id""",
            {"by": organizer_id, "name": f"Pytest Venue {uuid.uuid4().hex[:8]}", "cap": capacity},
        )[0][0]
        start = NOW + start_in
        event_id = run_sql(
            """INSERT INTO event (organizer_id, venue_id, category_id, title,
                                  start_datetime, end_datetime, status, created_at)
               VALUES (%(org)s, %(venue)s, (SELECT min(category_id) FROM category),
                       'Pytest Event', %(start)s, %(end)s, %(status)s, %(created)s)
               RETURNING event_id""",
            {"org": organizer_id, "venue": venue_id, "start": start,
             "end": start + timedelta(hours=3), "status": status,
             "created": NOW - timedelta(days=10)},
        )[0][0]
        venues.append(venue_id)
        events.append(event_id)
        return event_id, venue_id

    yield _make
    if events:
        run_sql("""DELETE FROM ticket_order WHERE order_id IN (
                     SELECT t.order_id FROM ticket t
                     JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
                     WHERE tc.event_id = ANY(%(ids)s))""", {"ids": events})
        run_sql("DELETE FROM event WHERE event_id = ANY(%(ids)s)", {"ids": events})
    if venues:
        run_sql("DELETE FROM venue WHERE venue_id = ANY(%(ids)s)", {"ids": venues})


def add_category(event_id: int, name: str = "Standard", price: str = "100", quota: int = 50) -> int:
    """Insert a category on sale now, ending 1 hour before an event that starts in 2 hours."""
    return run_sql(
        """INSERT INTO ticket_category (event_id, name, price, quota, sales_start, sales_end)
           SELECT %(e)s, %(name)s, %(price)s, %(quota)s, now() - interval '5 days',
                  e.start_datetime - interval '1 hour'
           FROM event e WHERE e.event_id = %(e)s
           RETURNING ticket_category_id""",
        {"e": event_id, "name": name, "price": price, "quota": quota},
    )[0][0]


def category_form(event_start: datetime, **overrides) -> dict:
    local = timezone(timedelta(hours=3))
    data = {"name": "VIP", "price": "250", "quota": "10",
            "sales_start": NOW.astimezone(local).strftime("%Y-%m-%dT%H:%M"),
            "sales_end": (event_start - timedelta(minutes=30)).astimezone(local).strftime("%Y-%m-%dT%H:%M")}
    return data | overrides


def verified_organizer(make_user, make_profile, status: str = "verified") -> dict:
    org = make_user(role="organizer")
    make_profile(org["user_id"], status=status)
    return org


# ---------------------------------------------------------------- FR-07 / FR-11

def test_suspended_organizer_cannot_add_venue(client, make_user, make_profile):
    org = verified_organizer(make_user, make_profile, status="suspended")
    assert create_venue(org["user_id"], "Pytest Blocked Hall", "x", "y", "İstanbul", 10) is None
    login(client, org["user_id"])
    resp = client.post("/venues/new", data={"name": "Pytest Blocked Hall 2", "address": "x",
                                            "district": "y", "city": "İstanbul", "capacity": "10"})
    assert resp.status_code == 302
    assert run_sql("SELECT 1 FROM venue WHERE name LIKE 'Pytest Blocked Hall%%'") == []
    assert any("profilin onaylı değil" in m for m in flashes(client))


def test_suspended_organizer_cannot_edit_own_venue(client, make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    _, venue_id = make_event(org["user_id"])
    run_sql("UPDATE organizer_profile SET status = 'suspended' WHERE organizer_id = %(id)s",
            {"id": org["user_id"]})
    login(client, org["user_id"])
    client.post(f"/venues/{venue_id}/edit", data={"name": "Changed", "address": "x",
                                                  "district": "y", "city": "İstanbul", "capacity": "500"})
    assert run_sql("SELECT capacity FROM venue WHERE venue_id = %(v)s", {"v": venue_id}) == [(100,)]


def test_suspended_organizer_cannot_add_ticket_category(client, make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    event_id, _ = make_event(org["user_id"])
    run_sql("UPDATE organizer_profile SET status = 'suspended' WHERE organizer_id = %(id)s",
            {"id": org["user_id"]})
    start = NOW + timedelta(hours=2)
    assert create_ticket_category(event_id, org["user_id"], "VIP", Decimal("1"), 1,
                                  NOW, start - timedelta(hours=1)) is None
    login(client, org["user_id"])
    client.post(f"/events/{event_id}/tickets", data=category_form(start))
    assert run_sql("SELECT 1 FROM ticket_category WHERE event_id = %(e)s", {"e": event_id}) == []


def test_admin_can_still_add_ticket_category_for_suspended_organizer(make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile, status="suspended")
    event_id, _ = make_event(org["user_id"])
    start = NOW + timedelta(hours=2)
    assert create_ticket_category(event_id, None, "VIP", Decimal("1"), 1,
                                  NOW, start - timedelta(hours=1)) is not None


# ---------------------------------------------------------------- FR-10

def test_no_ticket_category_for_started_event(client, make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    event_id, _ = make_event(org["user_id"], start_in=-timedelta(hours=1))
    login(client, org["user_id"])
    client.post(f"/events/{event_id}/tickets",
                data=category_form(NOW - timedelta(hours=1), sales_end=category_form(NOW)["sales_start"]))
    assert run_sql("SELECT 1 FROM ticket_category WHERE event_id = %(e)s", {"e": event_id}) == []
    assert any("Bu etkinlik başladığı için" in m for m in flashes(client))


def test_quota_capped_by_venue_capacity(make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    event_id, _ = make_event(org["user_id"], capacity=100)
    end = NOW + timedelta(hours=1)
    assert create_ticket_category(event_id, org["user_id"], "Standard", Decimal("100"), 80, NOW, end)
    assert create_ticket_category(event_id, org["user_id"], "VIP", Decimal("300"), 21, NOW, end) is None
    assert create_ticket_category(event_id, org["user_id"], "VIP", Decimal("300"), 20, NOW, end)


# ---------------------------------------------------------------- FR-12 / Q-06

def test_sales_dashboard_matches_event_page(make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    buyer = make_user()
    event_id, _ = make_event(org["user_id"])
    category_id = add_category(event_id, quota=50)

    paid = ticket_order.buy_tickets(buyer["user_id"], event_id, {category_id: 3})
    assert ticket_order.pay_order(paid, buyer["user_id"], "credit_card")
    ticket_order.buy_tickets(buyer["user_id"], event_id, {category_id: 2})  # stays pending

    row = next(r for r in sales_dashboard(org["user_id"]) if r["ticket_category_id"] == category_id)
    assert (row["sold"], row["reserved"], row["remaining"]) == (3, 2, 45)
    assert row["revenue"] == Decimal("300.00")
    page = next(c for c in list_ticket_categories(event_id) if c["ticket_category_id"] == category_id)
    assert page["remaining"] == row["remaining"]


def test_sales_dashboard_only_own_events(make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    other = verified_organizer(make_user, make_profile)
    mine, _ = make_event(org["user_id"])
    theirs, _ = make_event(other["user_id"])
    add_category(mine)
    add_category(theirs)
    event_ids = {r["event_id"] for r in sales_dashboard(org["user_id"])}
    assert mine in event_ids and theirs not in event_ids


# ---------------------------------------------------------------- FR-09 / Q-04

def test_check_in_once(client, make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    buyer = make_user()
    event_id, _ = make_event(org["user_id"])
    category_id = add_category(event_id)
    order_id = ticket_order.buy_tickets(buyer["user_id"], event_id, {category_id: 1})
    code = run_sql("SELECT ticket_code FROM ticket WHERE order_id = %(o)s", {"o": order_id})[0][0]

    assert attendee.check_in_ticket(event_id, org["user_id"], code)[0] == attendee.NOT_PAID
    assert ticket_order.pay_order(order_id, buyer["user_id"], "wallet")
    assert attendee.check_in_ticket(event_id, org["user_id"], code.upper())[0] == attendee.CHECKED_IN
    assert attendee.check_in_ticket(event_id, org["user_id"], code)[0] == attendee.ALREADY_USED
    assert [a["status"] for a in attendee.list_attendees(event_id, org["user_id"])] == ["used"]


def test_check_in_only_by_owner(client, make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    other = verified_organizer(make_user, make_profile)
    event_id, _ = make_event(org["user_id"])
    login(client, other["user_id"])
    assert client.get(f"/events/{event_id}/attendees").status_code == 403
    assert client.post(f"/events/{event_id}/attendees/check-in",
                       data={"ticket_code": "0000000000000000"}).status_code == 403


def test_check_in_closed_before_doors_open(make_user, make_profile, make_event):
    org = verified_organizer(make_user, make_profile)
    event_id, _ = make_event(org["user_id"], start_in=timedelta(days=5))
    assert attendee.check_in_ticket(event_id, org["user_id"], "0000000000000000")[0] == attendee.EVENT_CLOSED


# ---------------------------------------------------------------- NFR-06

def test_purchase_rolls_back_when_a_step_fails(make_user, make_profile, make_event):
    """NFR-06: if any step of a purchase fails, nothing of it is saved. The ticket
    code generator is forced to repeat a code, so the SECOND ticket INSERT breaks
    ticket_code_uq after the order and the first ticket were already inserted."""
    org = verified_organizer(make_user, make_profile)
    buyer = make_user()
    event_id, _ = make_event(org["user_id"])
    category_id = add_category(event_id)

    with patch.object(ticket_order.secrets, "token_hex", return_value="feedfacefeedface"):
        with pytest.raises(Exception):
            ticket_order.buy_tickets(buyer["user_id"], event_id, {category_id: 2})

    assert run_sql("SELECT count(*) FROM ticket_order WHERE user_id = %(u)s", {"u": buyer["user_id"]}) == [(0,)]
    assert run_sql("SELECT count(*) FROM ticket WHERE ticket_category_id = %(c)s", {"c": category_id}) == [(0,)]

    # The same purchase without the forced failure saves the order and both tickets.
    order_id = ticket_order.buy_tickets(buyer["user_id"], event_id, {category_id: 2})
    assert run_sql("SELECT count(*) FROM ticket WHERE order_id = %(o)s", {"o": order_id}) == [(2,)]
