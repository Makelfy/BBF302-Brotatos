"""NFR-06: payments and refunds that run at the same time as the event's cancellation,
and the checks of the ticket rename form.
author: nusret yavuz

The race tests hold the lock of the order row, start both requests in a fixed order
and then release the lock, so the same interleaving happens on every run.
"""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import add_category, login, make_event  # noqa: F401

from app import app
from crud.event import cancel_event
from crud.ticket_order import buy_tickets, pay_order, refund_order
from db import get_connection


@pytest.fixture
def sale(make_user, make_profile, make_event):  # noqa: F811
    """an event and a buyer with one unpaid order of 2 tickets."""
    organizer = make_user(role="organizer")["user_id"]
    make_profile(organizer)
    event_id, _ = make_event(organizer)
    category_id = add_category(event_id)
    buyer = make_user()["user_id"]
    order_id = buy_tickets(buyer, event_id, {category_id: 2})
    return {"organizer": organizer, "event": event_id, "category": category_id,
            "buyer": buyer, "order": order_id}


def wait_for_blocked(count: int) -> None:
    """wait until `count` connections of this database wait for a lock."""
    for _ in range(100):
        blocked = run_sql("""SELECT count(*) FROM pg_stat_activity
                             WHERE datname = current_database() AND wait_event_type = 'Lock'""")[0][0]
        if blocked >= count:
            return
        time.sleep(0.05)
    raise AssertionError(f"{count} blocked connections expected")


def run_together(order_id: int, first, second) -> tuple:
    """start first() and then second() while the order row is locked, then release it."""
    with ThreadPoolExecutor(2) as pool:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM ticket_order WHERE order_id = %(o)s FOR UPDATE", {"o": order_id})
            one = pool.submit(first)
            wait_for_blocked(1)
            two = pool.submit(second)
            wait_for_blocked(2)
        return one.result(timeout=20), two.result(timeout=20)


def states(order_id: int) -> tuple[str, set[str]]:
    order = run_sql("SELECT status FROM ticket_order WHERE order_id = %(o)s", {"o": order_id})[0][0]
    return order, {t[0] for t in run_sql("SELECT status FROM ticket WHERE order_id = %(o)s", {"o": order_id})}


def test_payment_just_before_the_cancellation_is_refunded(sale):
    paid, cancelled = run_together(sale["order"],
                                   lambda: pay_order(sale["order"], sale["buyer"], "wallet"),
                                   lambda: cancel_event(sale["event"], sale["organizer"]))
    assert paid and cancelled
    assert states(sale["order"]) == ("refunded", {"cancelled"})


def test_payment_just_after_the_cancellation_is_rejected(sale):
    cancelled, paid = run_together(sale["order"],
                                   lambda: cancel_event(sale["event"], sale["organizer"]),
                                   lambda: pay_order(sale["order"], sale["buyer"], "wallet"))
    assert cancelled and not paid
    assert states(sale["order"]) == ("cancelled", {"cancelled"})


@pytest.mark.parametrize("refund_first", [True, False])
def test_refund_and_cancellation_do_not_deadlock(sale, refund_first):
    assert pay_order(sale["order"], sale["buyer"], "wallet")
    refund = lambda: refund_order(sale["order"], sale["buyer"])  # noqa: E731
    cancel = lambda: cancel_event(sale["event"], sale["organizer"])  # noqa: E731
    run_together(sale["order"], *((refund, cancel) if refund_first else (cancel, refund)))
    assert states(sale["order"]) == ("refunded", {"cancelled"})


def test_rename_needs_the_order_of_the_ticket(sale):
    app.config["TESTING"] = True
    client = app.test_client()
    login(client, sale["buyer"])
    other_order = buy_tickets(sale["buyer"], sale["event"], {sale["category"]: 1})
    ticket_id = run_sql("SELECT min(ticket_id) FROM ticket WHERE order_id = %(o)s", {"o": sale["order"]})[0][0]

    def name_after_rename(order_id: int, name: str) -> str:
        client.post(f"/orders/{order_id}/tickets/{ticket_id}/rename", data={"attendee_name": name})
        return run_sql("SELECT user_name FROM ticket WHERE ticket_id = %(t)s", {"t": ticket_id})[0][0]

    assert name_after_rename(other_order, "Wrong Order") != "Wrong Order"
    assert name_after_rename(sale["order"], "Right Order") == "Right Order"
