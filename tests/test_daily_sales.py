"""FR-12: daily sales of an event, and ticket codes that stay hidden until the payment."""
import re
import uuid
from datetime import date
from decimal import Decimal

from conftest import run_sql
from test_app_flows import admin, buy, buyer, client, one, org  # noqa: F401
from test_nagehan_tickets_venues import add_category, login, make_event  # noqa: F401

from crud.ticket_category import daily_sales
from db import get_connection


def add_order(user_id: int, tickets: list[tuple[int, str]], paid_at: str | None = None) -> int:
    """Insert an order (paid if paid_at is given) and its (category, price) tickets in one
    transaction, because an order without tickets is not allowed."""
    with get_connection() as conn, conn.cursor() as cur:
        order_id = cur.execute(
            """INSERT INTO ticket_order (user_id, status, payment_method, created_at, paid_at)
               VALUES (%(u)s, CASE WHEN %(p)s::text IS NULL THEN 'pending' ELSE 'paid' END,
                       CASE WHEN %(p)s::text IS NOT NULL THEN 'wallet' END,
                       COALESCE(%(p)s::timestamptz, now()), %(p)s::timestamptz)
               RETURNING order_id""", {"u": user_id, "p": paid_at}).fetchone()[0]
        for category_id, price in tickets:
            cur.execute("""INSERT INTO ticket (order_id, ticket_category_id, ticket_code, price_paid, user_name)
                           VALUES (%(o)s, %(c)s, %(code)s, %(price)s, 'Pytest')""",
                        {"o": order_id, "c": category_id, "code": uuid.uuid4().hex[:16], "price": price})
        return order_id


def cells(html: str) -> list[list[str]]:
    """Text of the cells of every table row on the page."""
    return [[re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<t[hd]\b.*?</t[hd]>", row, re.S)]
            for row in re.findall(r"<tr>.*?</tr>", html, re.S)]


def test_days_running_total_and_page(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    standard, vip = add_category(event_id), add_category(event_id, name="VIP", price="250")
    # Two categories in one order must still count as one order.
    add_order(buyer, [(standard, "100"), (vip, "250")], "2026-03-01 12:00+03")
    add_order(buyer, [(standard, "80.50")], "2026-03-01 18:00+03")
    add_order(buyer, [(standard, "100")] * 3, "2026-03-04 09:00+03")

    rows = daily_sales(event_id, org)
    assert [tuple(r.values()) for r in rows] == [
        (date(2026, 3, 1), 2, 3, Decimal("430.50"), 3),
        (date(2026, 3, 4), 1, 3, Decimal("300.00"), 6),
    ]
    assert daily_sales(event_id, None) == rows  # admin

    login(client, org)
    table = cells(client.get(f"/events/{event_id}/sales").get_data(as_text=True))
    assert table[1] == ["01.03.2026", "2", "3", "430,50 ₺", "3"]
    assert table[-1] == ["Toplam", "3", "6", "730,50 ₺", "6"]


def test_istanbul_day_boundary(org, buyer, make_event):  # noqa: F811
    """23:59 and 00:00 in Istanbul are both the same day in UTC, but two days here."""
    event_id, _ = make_event(org)
    category = add_category(event_id)
    add_order(buyer, [(category, "10")], "2026-03-01 20:59:59+00")  # 23:59:59 in Istanbul
    add_order(buyer, [(category, "20")], "2026-03-01 21:00:00+00")  # 00:00 the next day
    assert [(r["day"], r["revenue"]) for r in daily_sales(event_id, org)] == [
        (date(2026, 3, 1), Decimal("10.00")), (date(2026, 3, 2), Decimal("20.00"))]


def test_pending_refunded_and_cancelled_are_not_counted(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category = add_category(event_id)
    paid_at = "2026-03-01 12:00+03"
    add_order(buyer, [(category, "10")])  # pending
    refunded, checked_in = (add_order(buyer, [(category, "10")], paid_at) for _ in range(2))
    # An event cancellation keeps a used ticket, but its order is refunded.
    run_sql("UPDATE ticket SET status = 'used', checked_in_at = now() WHERE order_id = %(o)s", {"o": checked_in})
    run_sql("UPDATE ticket_order SET status = 'refunded', refunded_at = now() WHERE order_id = ANY(%(o)s)",
            {"o": [refunded, checked_in]})
    run_sql("UPDATE ticket SET status = 'cancelled' WHERE order_id = %(o)s", {"o": refunded})
    assert daily_sales(event_id, org) == []
    login(client, org)
    html = client.get(f"/events/{event_id}/sales").get_data(as_text=True)
    assert "henüz ödenmiş bilet yok" in html and "<table" not in html


def test_seed_event_matches_independent_sql():
    """Compare the busiest seed event with a query written another way (subqueries, fixed UTC+3)."""
    event_id = one("""SELECT tc.event_id FROM ticket_category tc JOIN ticket t USING (ticket_category_id)
                      JOIN ticket_order o USING (order_id) WHERE o.status = 'paid'
                      GROUP BY tc.event_id ORDER BY count(*) DESC, tc.event_id LIMIT 1""")[0]
    expected = run_sql("""
        SELECT to_char(o.paid_at AT TIME ZONE 'UTC' + interval '3 hours', 'YYYY-MM-DD') AS d,
               count(*), sum(x.n)::int, sum(x.total)
        FROM ticket_order o
        CROSS JOIN LATERAL (
            SELECT count(*) AS n, sum(t.price_paid) AS total FROM ticket t
            WHERE t.order_id = o.order_id AND t.status IN ('valid', 'used')
              AND t.ticket_category_id IN (SELECT ticket_category_id FROM ticket_category
                                           WHERE event_id = %(e)s)) x
        WHERE o.status = 'paid' AND x.n > 0
        GROUP BY d ORDER BY d""", {"e": event_id})
    rows = daily_sales(event_id, None)
    assert expected
    assert [(str(r["day"]), r["orders"], r["sold"], r["revenue"]) for r in rows] == expected
    assert [r["running_sold"] for r in rows] == [sum(e[2] for e in expected[:i + 1])
                                                 for i in range(len(expected))]


def test_access_and_links(client, org, admin, buyer, make_user, make_profile, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    add_order(buyer, [(add_category(event_id), "10")], "2026-03-01 12:00+03")
    other = make_user(role="organizer")["user_id"]
    make_profile(other)
    page = f"/events/{event_id}/sales"
    assert daily_sales(event_id, other) == []
    assert client.get(page).status_code == 302  # guest: login page
    for user_id, code in ((buyer, 403), (other, 403), (org, 200), (admin, 200)):
        login(client, user_id)
        assert client.get(page).status_code == code
    assert client.get("/events/999999999/sales").status_code == 404
    login(client, org)
    for link_page in ("/organizer/sales", "/organizer/events"):
        assert f'href="{page}"' in client.get(link_page).get_data(as_text=True)


def test_ticket_code_is_hidden_until_payment(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category = add_category(event_id)
    login(client, buyer)
    order_id = buy(client, event_id, category, 2)
    codes = [r[0] for r in run_sql("SELECT ticket_code FROM ticket WHERE order_id = %(o)s", {"o": order_id})]

    html = client.get(f"/orders/{order_id}").get_data(as_text=True)
    assert not any(code in html for code in codes)
    assert "data-copy" not in html and html.count("Ödemeden sonra görünür") == 2
    assert 'aria-label="Standard bileti 2 için katılımcı adı"' in html

    client.post(f"/orders/{order_id}/pay", data={"payment_method": "wallet"})
    html = client.get(f"/orders/{order_id}").get_data(as_text=True)
    assert "Ödemeden sonra görünür" not in html
    for code in codes:
        assert f'data-copy="{code}"' in html and f"bileti {code} için" in html
