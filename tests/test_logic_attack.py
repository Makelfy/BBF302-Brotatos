"""Regression tests for the logic gaps found before the final hand-in: two requests at
the same moment (races and deadlocks) and actions in the wrong state.

The race tests are deterministic: one side is stopped just before its commit (or its
locks are taken by hand), the other side starts, and only then the first one goes on.
"""
import threading
import time
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import (add_category, client, flashes, login,  # noqa: F401
                                         make_event, verified_organizer)

import crud.event
import crud.organizer_profile
import crud.ticket_category
import crud.ticket_order
import db
from crud import admin_users
from crud.event import (EventUpdateError, cancel_event, create_event, delete_event, get_event,
                        update_event)
from crud.follow import follow_organizer
from crud.organizer_profile import approve_organizer
from crud.ticket_category import create_ticket_category, delete_ticket_category, sales_dashboard
from crud.ticket_order import (PurchaseError, buy_tickets, cancel_orders_of_event, delete_pending_order,
                               pay_order, refund_order)
from crud.venue import delete_venue


class Call:
    """func(*args) in its own thread. With pause_in=module the call stops just before
    the commit of that module's connection until release()."""

    def __init__(self, func, *args, pause_in=None, monkeypatch=None):
        self.result = self.error = None
        self._at_commit, self._go = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, args=(func, args), daemon=True)
        if pause_in is not None:
            monkeypatch.setattr(pause_in, "get_connection", self._connect)
        self._thread.start()
        if pause_in is not None:
            assert self._at_commit.wait(10), "the paused call never reached its commit"

    def _connect(self):
        conn = db.get_connection()
        if threading.current_thread() is self._thread:
            commit = conn.commit

            def paused_commit():
                self._at_commit.set()
                self._go.wait(10)
                commit()

            conn.commit = paused_commit
        return conn

    def _run(self, func, args):
        try:
            self.result = func(*args)
        except Exception as exc:  # checked by the test
            self.error = exc

    def assert_waiting(self):
        time.sleep(0.4)
        assert self._thread.is_alive(), "the second transaction must wait for the first one"

    def release(self):
        self._go.set()
        return self.done()

    def done(self):
        self._thread.join(10)
        assert not self._thread.is_alive()
        assert self.error is None, repr(self.error)
        return self.result


@pytest.fixture
def org(make_user, make_profile):
    return verified_organizer(make_user, make_profile)["user_id"]


@pytest.fixture
def sale(org, make_user, make_event):  # noqa: F811
    """a published event of `org` that starts in 2 days, with one category and a buyer."""
    event_id, venue_id = make_event(org, start_in=timedelta(days=2))
    return {"org": org, "event": event_id, "venue": venue_id,
            "category": add_category(event_id), "buyer": make_user()["user_id"]}


def buy(sale: dict, quantity: int = 2) -> int:
    return buy_tickets(sale["buyer"], sale["event"], {sale["category"]: quantity})


def states(order_id: int) -> tuple[str, set[str]]:
    order = run_sql("SELECT status FROM ticket_order WHERE order_id = %(o)s", {"o": order_id})[0][0]
    return order, {t[0] for t in run_sql("SELECT status FROM ticket WHERE order_id = %(o)s", {"o": order_id})}


def profile_status(user_id: int) -> str:
    return run_sql("SELECT status FROM organizer_profile WHERE organizer_id = %(id)s", {"id": user_id})[0][0]


# ---------------------------------------------------------------- races with orders

def test_order_paid_while_its_event_is_cancelled_is_refunded(sale, monkeypatch):
    order = buy(sale)
    pay = Call(pay_order, order, sale["buyer"], "wallet", pause_in=crud.ticket_order, monkeypatch=monkeypatch)
    cancel = Call(cancel_event, sale["event"], sale["org"])
    cancel.assert_waiting()
    assert pay.release() is True
    assert cancel.done() is True
    assert states(order) == ("refunded", {"cancelled"})


def test_refund_and_event_cancellation_do_not_deadlock(sale):
    order = buy(sale)
    assert pay_order(order, sale["buyer"], "wallet")
    with db.get_connection() as conn, conn.cursor() as cur:  # cancel_event, one step at a time
        cur.execute("SELECT 1 FROM ticket_order WHERE order_id = %(o)s FOR UPDATE", {"o": order})
        refund = Call(refund_order, order, sale["buyer"])
        refund.assert_waiting()
        cancel_orders_of_event(cur, sale["event"])
    assert refund.done() is False  # the cancellation already refunded it
    assert states(order) == ("refunded", {"cancelled"})


def test_purchase_and_role_change_do_not_deadlock(sale, make_user):
    """buy_tickets locks the organizer's profile and then (foreign key) the buyer's row.
    change_role locks the admins and then the profile. The buyer here is an admin."""
    acting, buying = make_user(role="admin")["user_id"], make_user(role="admin")["user_id"]
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM organizer_profile WHERE organizer_id = %(id)s FOR SHARE", {"id": sale["org"]})
        demote = Call(admin_users.change_role, sale["org"], "user", acting)
        demote.assert_waiting()
        for buyer in (buying, sale["org"]):  # what INSERT INTO ticket_order locks
            cur.execute("SELECT 1 FROM users WHERE user_id = %(id)s FOR KEY SHARE", {"id": buyer})
    assert demote.done() == "demoted"


# ---------------------------------------------------------------- deletes during another action

def test_delete_event_during_a_purchase(sale, monkeypatch):
    purchase = Call(buy, sale, pause_in=crud.ticket_order, monkeypatch=monkeypatch)
    delete = Call(delete_event, sale["event"], sale["org"])
    delete.assert_waiting()
    order = purchase.release()
    assert delete.done() is False
    assert states(order) == ("pending", {"valid"})


def test_delete_ticket_category_during_a_purchase(sale, monkeypatch):
    purchase = Call(buy, sale, pause_in=crud.ticket_order, monkeypatch=monkeypatch)
    delete = Call(delete_ticket_category, sale["category"], sale["org"])
    delete.assert_waiting()
    order = purchase.release()
    assert delete.done() is False
    assert states(order) == ("pending", {"valid"})


def test_purchase_during_the_delete_of_its_ticket_category(sale, monkeypatch):
    delete = Call(delete_ticket_category, sale["category"], sale["org"],
                  pause_in=crud.ticket_category, monkeypatch=monkeypatch)
    purchase = Call(buy, sale)
    purchase.assert_waiting()
    assert delete.release() is True
    with pytest.raises(AssertionError):  # done() reports the PurchaseError
        purchase.done()
    assert isinstance(purchase.error, PurchaseError)


def _new_event(org: int, venue_id: int, start_in: timedelta = timedelta(days=3)) -> int | None:
    category_id = run_sql("SELECT min(category_id) FROM category")[0][0]
    start = datetime.now(timezone.utc) + start_in
    return create_event(org, venue_id, category_id, "Pytest Event", None, start, start + timedelta(hours=2))


def test_delete_venue_while_an_event_is_created_there(org, make_event, monkeypatch):  # noqa: F811
    first, venue_id = make_event(org)
    run_sql("DELETE FROM event WHERE event_id = %(e)s", {"e": first})
    create = Call(_new_event, org, venue_id, pause_in=crud.event, monkeypatch=monkeypatch)
    delete = Call(delete_venue, venue_id, org)
    delete.assert_waiting()
    event_id = create.release()
    try:
        assert delete.done() is False
    finally:
        run_sql("DELETE FROM event WHERE event_id = %(e)s", {"e": event_id})


def test_delete_organizer_while_they_create_an_event(org, make_user, make_event, monkeypatch):  # noqa: F811
    _, venue_id = make_event(make_admin_organizer(make_user))
    admin = make_user(role="admin")["user_id"]
    create = Call(_new_event, org, venue_id, pause_in=crud.event, monkeypatch=monkeypatch)
    delete = Call(admin_users.delete_user, org, admin)
    delete.assert_waiting()
    event_id = create.release()
    try:
        assert delete.done() == "deactivated_suspended"
        assert get_event(event_id)["organizer_id"] == org
    finally:
        run_sql("DELETE FROM event WHERE event_id = %(e)s", {"e": event_id})


def make_admin_organizer(make_user) -> int:
    """another verified organizer, only used as the owner of a venue."""
    user_id = make_user(role="organizer")["user_id"]
    run_sql("""INSERT INTO organizer_profile (organizer_id, display_name, status, verified_at)
               VALUES (%(id)s, 'Pytest Organizer 2', 'verified', now())""", {"id": user_id})
    return user_id


def test_follow_an_organizer_who_is_deleted_at_that_moment(org, make_user, monkeypatch):
    admin, user = make_user(role="admin")["user_id"], make_user()["user_id"]
    delete = Call(admin_users.delete_user, org, admin, pause_in=admin_users, monkeypatch=monkeypatch)
    follow = Call(follow_organizer, user, org)
    follow.assert_waiting()
    assert delete.release() == "deleted"
    assert follow.done() is False


# ---------------------------------------------------------------- deactivated organizers

@pytest.mark.parametrize("action", ["deactivate", "delete"])
def test_deactivated_organizer_stops_selling(client, sale, make_user, action):  # noqa: F811
    login(client, make_user(role="admin")["user_id"])
    client.post(f"/admin/users/{sale['org']}/{action}")
    assert any("Organizatör profili de askıya alındı" in m for m in flashes(client))
    assert profile_status(sale["org"]) == "suspended"
    with pytest.raises(PurchaseError):
        buy(sale)


def test_deactivating_a_normal_user_does_not_mention_a_profile(make_user):
    admin, user = make_user(role="admin")["user_id"], make_user()["user_id"]
    assert admin_users.set_active(user, False, admin) == "ok"


# ---------------------------------------------------------------- event dates and states

def _edit(event_id: int, org: int, start: datetime, end: datetime) -> bool:
    event = get_event(event_id)
    return update_event(event_id, org, event["venue_id"], event["category_id"], event["title"],
                        None, start, end)


def test_event_cannot_be_moved_or_created_in_the_past(sale):
    event = get_event(sale["event"])
    past = datetime.now(timezone.utc) - timedelta(days=1)
    run_sql("DELETE FROM ticket_category WHERE event_id = %(e)s", {"e": sale["event"]})
    with pytest.raises(EventUpdateError):
        _edit(sale["event"], sale["org"], past, event["end_datetime"])
    assert get_event(sale["event"])["start_datetime"] == event["start_datetime"]
    with pytest.raises(EventUpdateError):
        _new_event(sale["org"], sale["venue"], start_in=timedelta(days=-1))


def test_running_event_can_still_be_edited_without_a_new_start(org, make_event):  # noqa: F811
    event_id, _ = make_event(org, start_in=timedelta(hours=-1))
    event = get_event(event_id)
    assert _edit(event_id, org, event["start_datetime"], event["end_datetime"])


def test_ended_event_cannot_be_moved_to_the_future(org, make_event):  # noqa: F811
    """it is 'completed' in fact, even if the once-a-minute status update did not run yet."""
    event_id, _ = make_event(org, start_in=timedelta(days=-2))
    future = datetime.now(timezone.utc) + timedelta(days=2)
    assert not _edit(event_id, org, future, future + timedelta(hours=2))


# ---------------------------------------------------------------- pages

def test_buyer_can_open_the_page_of_a_cancelled_event(client, sale, make_user):  # noqa: F811
    order = buy(sale)
    assert pay_order(order, sale["buyer"], "wallet")
    assert cancel_event(sale["event"], sale["org"])
    page = f"/events/{sale['event']}"
    assert client.get(page).status_code == 404
    login(client, make_user()["user_id"])
    assert client.get(page).status_code == 404
    login(client, sale["buyer"])
    response = client.get(page)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "qty_" not in html and "/organizer/events/" not in html
    assert "Bu etkinlik iptal edildi" in html


def test_event_with_only_an_expired_order_gets_a_correct_delete_message(client, sale):  # noqa: F811
    buy(sale)
    login(client, sale["org"])
    client.post(f"/organizer/events/{sale['event']}/delete")
    message = flashes(client)[-1]
    assert "sipariş" in message and "bileti satılmış" not in message


def test_sales_pages_release_expired_orders(client, sale):  # noqa: F811
    """an expired order was still 'reserved' on the dashboard and blocked a lower quota."""
    login(client, sale["org"])
    for page in ("/organizer/sales", f"/events/{sale['event']}/tickets"):
        order = buy(sale)
        run_sql("UPDATE ticket_order SET created_at = now() - interval '16 minutes' WHERE order_id = %(o)s",
                {"o": order})
        assert client.get(page).status_code == 200
        assert states(order) == ("cancelled", {"cancelled"})
        assert sales_dashboard(sale["org"])[0]["reserved"] == 0


def test_short_passwords_are_refused(client, make_user):  # noqa: F811
    form = {"email": "kisa@pytest.test", "full_name": "Kısa Şifre"}
    response = client.post("/register", data=form | {"password": "1234567", "confirm_password": "1234567"})
    assert "Şifre en az 8 karakter olmalı" in response.get_data(as_text=True)
    assert run_sql("SELECT 1 FROM users WHERE email = 'kisa@pytest.test'") == []

    login(client, run_sql("SELECT user_id FROM users WHERE email = 'user@brotatos.test'")[0][0])
    client.post("/profile/password", data={"old_password": "Brotatos123!", "new_password": "1234567",
                                           "confirm_password": "1234567"})
    assert flashes(client)[-1] == "Şifre en az 8 karakter olmalı."


# ---------------------------------------------------------------- limits and frozen data

def test_deactivated_account_cannot_be_approved(make_user, make_profile):
    admin = make_user(role="admin")["user_id"]
    applicant = make_user(active=False)["user_id"]
    make_profile(applicant, status="pending")
    assert not approve_organizer(applicant, admin)


def test_ticket_limit_counts_all_orders_of_a_person(make_user, make_profile, make_event):  # noqa: F811
    org, buyer, other = (make_user(role=r)["user_id"] for r in ("organizer", "user", "user"))
    make_profile(org)
    event_id, _ = make_event(org)
    category = add_category(event_id)
    first = buy_tickets(buyer, event_id, {category: 7})
    with pytest.raises(PurchaseError, match="en fazla 10 bilet"):
        buy_tickets(buyer, event_id, {category: 4})
    assert buy_tickets(buyer, event_id, {category: 3})
    assert buy_tickets(other, event_id, {category: 10})
    assert delete_pending_order(first, buyer)
    assert buy_tickets(buyer, event_id, {category: 7})


def test_running_event_keeps_its_start_and_venue(make_user, make_profile, make_event):  # noqa: F811
    org = make_user(role="organizer")["user_id"]
    make_profile(org)
    running, venue_id = make_event(org, start_in=-timedelta(hours=1))
    _, other_venue = make_event(org)
    category, start, end = run_sql("SELECT category_id, start_datetime, end_datetime FROM event WHERE event_id = %(e)s",
                                   {"e": running})[0]
    for venue, new_start in ((venue_id, start + timedelta(days=3)), (other_venue, start)):
        with pytest.raises(EventUpdateError, match="Etkinlik başladı"):
            update_event(running, org, venue, category, "X", None, new_start, new_start + timedelta(hours=3))
    assert update_event(running, org, venue_id, category, "Yeni ad", None, start, end)


def test_venue_used_by_another_organizer(client, make_user, make_profile, make_event):  # noqa: F811
    owner, guest, admin = (make_user(role=r)["user_id"] for r in ("organizer", "organizer", "admin"))
    for user_id in (owner, guest):
        make_profile(user_id)
    _, venue_id = make_event(owner)
    event_id, _ = make_event(guest, start_in=timedelta(days=9))
    form = {"name": f"Pytest Venue {venue_id}", "address": "Yeni Sok. 2", "district": "Moda",
            "city": "İstanbul", "capacity": "100"}
    address = lambda: run_sql("SELECT address FROM venue WHERE venue_id = %(v)s", {"v": venue_id})[0][0]  # noqa: E731
    run_sql("UPDATE event SET venue_id = %(v)s WHERE event_id = %(e)s", {"v": venue_id, "e": event_id})
    login(client, owner)
    page = client.post(f"/venues/{venue_id}/edit", data=form)
    assert "başka bir organizatörün" in page.get_data(as_text=True) and address() == "Test Sok. 1"
    login(client, admin)
    client.post(f"/venues/{venue_id}/edit", data=form)
    assert address() == "Yeni Sok. 2"


def test_ticket_categories_of_past_sales(make_user, make_profile, make_event):  # noqa: F811
    org = make_user(role="organizer")["user_id"]
    make_profile(org)
    event_id, _ = make_event(org)
    now = datetime.now(timezone.utc)
    assert create_ticket_category(event_id, org, "Eski", 10, 5, now - timedelta(days=2), now - timedelta(days=1)) is None
    category = add_category(event_id)
    assert cancel_event(event_id, org)
    assert not delete_ticket_category(category, org)
