"""FR-04: an unpaid order holds its seats for 15 minutes, then it is cancelled.
author: nusret yavuz
"""
import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import add_category, login, make_event  # noqa: F401

from app import app
from crud.ticket_order import buy_tickets, cancel_expired_orders, pay_order
from db import get_connection


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture
def sale(make_user, make_profile, make_event):  # noqa: F811
    """an event with 2 seats, and a buyer whose unpaid order holds both."""
    organizer = make_user(role="organizer")["user_id"]
    make_profile(organizer)
    event_id, _ = make_event(organizer)
    category_id = add_category(event_id, quota=2)
    buyer = make_user()["user_id"]
    order_id = buy_tickets(buyer, event_id, {category_id: 2})
    return {"event": event_id, "category": category_id, "buyer": buyer, "order": order_id}


def make_older(order_id: int, minutes: int) -> None:
    run_sql("""UPDATE ticket_order SET created_at = now() - make_interval(mins => %(m)s)
               WHERE order_id = %(o)s""", {"m": minutes, "o": order_id})


def states(order_id: int) -> tuple[str, list[str]]:
    order = run_sql("SELECT status FROM ticket_order WHERE order_id = %(o)s", {"o": order_id})[0][0]
    tickets = run_sql("SELECT status FROM ticket WHERE order_id = %(o)s", {"o": order_id})
    return order, [t[0] for t in tickets]


def test_order_can_be_paid_before_the_limit(sale):
    make_older(sale["order"], 14)
    cancel_expired_orders()
    assert states(sale["order"]) == ("pending", ["valid", "valid"])
    assert pay_order(sale["order"], sale["buyer"], "wallet")


def test_expired_order_cannot_be_paid_even_before_the_cleanup(sale):
    make_older(sale["order"], 16)
    assert not pay_order(sale["order"], sale["buyer"], "wallet")


def test_paid_order_never_expires(sale):
    assert pay_order(sale["order"], sale["buyer"], "wallet")
    make_older(sale["order"], 60)
    cancel_expired_orders()
    assert states(sale["order"]) == ("paid", ["valid", "valid"])


def test_expired_seats_can_be_bought_by_someone_else(client, sale, make_user):
    login(client, make_user()["user_id"])
    buy = {"path": f"/events/{sale['event']}/buy", "data": {f"qty_{sale['category']}": "2"}}
    assert "/orders/" not in client.post(**buy).headers["Location"]  # both seats are held
    make_older(sale["order"], 16)
    assert "/orders/" in client.post(**buy).headers["Location"]
    assert states(sale["order"]) == ("cancelled", ["cancelled", "cancelled"])


@pytest.mark.parametrize("path", ["/tickets/available", "/events/{event}", "/orders", "/orders/{order}"])
def test_pages_release_expired_seats(client, sale, path):
    login(client, sale["buyer"])
    make_older(sale["order"], 16)
    assert client.get(path.format(**sale)).status_code == 200
    assert states(sale["order"]) == ("cancelled", ["cancelled", "cancelled"])


def test_order_page_shows_the_limit_and_the_reason(client, sale):
    login(client, sale["buyer"])
    page = f"/orders/{sale['order']}"
    assert "Son ödeme saati" in client.get(page).get_data(as_text=True)
    make_older(sale["order"], 16)
    html = client.get(page).get_data(as_text=True)
    assert "Ödeme süresi dolduğu için" in html and f"{page}/pay" not in html
    codes = run_sql("SELECT ticket_code FROM ticket WHERE order_id = %(order)s", sale)
    assert "data-copy" not in html
    assert all(code not in html for (code,) in codes)


def test_an_order_locked_by_another_transaction_is_skipped(sale):
    make_older(sale["order"], 16)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM ticket_order WHERE order_id = %(o)s FOR UPDATE", {"o": sale["order"]})
        cancel_expired_orders()  # does not wait for the lock
        assert states(sale["order"])[0] == "pending"
    cancel_expired_orders()
    assert states(sale["order"])[0] == "cancelled"
