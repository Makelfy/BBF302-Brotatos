"""Promises of the Milestone 1 proposal that had no test yet: attendance (FR-03), price
range (FR-01), attendee name before the event, deleting an organizer profile (FR-07) and
the actions an organizer shares with users."""
import re

import pytest
from conftest import run_sql
from test_app_flows import admin, buy, buyer, client, one, order_status, org, said  # noqa: F401
from test_nagehan_tickets_venues import add_category, login, make_event  # noqa: F401


@pytest.fixture
def paid_order(client, org, buyer, make_event):  # noqa: F811
    """a paid order of two tickets, and a function that moves its event into the past."""
    event_id, _ = make_event(org)
    login(client, buyer)
    order_id = buy(client, event_id, add_category(event_id), 2)
    client.post(f"/orders/{order_id}/pay", data={"payment_method": "wallet"})
    assert order_status(order_id) == "paid"

    def move(start: str, end: str, status: str = "published"):
        run_sql("""UPDATE ticket_category SET sales_end = now() - interval '4 days'
                   WHERE event_id = %(e)s""", {"e": event_id})
        run_sql("""UPDATE event SET start_datetime = now() + %(start)s::interval,
                          end_datetime = now() + %(end)s::interval, status = %(status)s
                   WHERE event_id = %(e)s""", {"e": event_id, "start": start, "end": end, "status": status})

    return {"order": order_id, "event": event_id, "move": move}


def pages(client, order) -> tuple[str, str]:  # noqa: F811
    return tuple(client.get(url).get_data(as_text=True) for url in ("/orders", f"/orders/{order['order']}"))


# ---------------------------------------------------------------- FR-03 attendance

def test_attendance_is_shown_on_my_tickets(client, paid_order):  # noqa: F811
    for html in pages(client, paid_order):  # before the event: nothing to say yet
        assert "Katıldın" not in html and "Katılmadın" not in html

    paid_order["move"]("-2 days", "-1 day", "completed")
    for html in pages(client, paid_order):
        assert "Katılmadın" in html and "Katıldın" not in html

    run_sql("""UPDATE ticket SET status = 'used', checked_in_at = now() - interval '2 days'
               WHERE ticket_id = (SELECT min(ticket_id) FROM ticket WHERE order_id = %(o)s)""",
            {"o": paid_order["order"]})
    my_tickets, detail = pages(client, paid_order)
    assert "Katıldın" in my_tickets and "1/2 bilet kullanıldı" in my_tickets
    assert "Katıldın" in detail and "Katılmadın" in detail  # one badge per ticket


def test_order_pages_do_not_link_to_a_hidden_event_page(client, paid_order):  # noqa: F811
    link = f'href="/events/{paid_order["event"]}"'
    assert all(link in html for html in pages(client, paid_order))
    paid_order["move"]("-2 days", "-1 day", "completed")
    # Non-buyers get 404 on completed events; buyers keep read-only access (#47),
    # while order pages omit the public event link once the event is no longer published.
    assert app.test_client().get(f"/events/{paid_order['event']}").status_code == 404
    assert client.get(f"/events/{paid_order['event']}").status_code == 200
    assert not any(link in html for html in pages(client, paid_order))


# ---------------------------------------------------------------- ticket.user_name

def test_attendee_name_can_change_only_before_the_event(client, paid_order):  # noqa: F811
    ticket_id = one("SELECT min(ticket_id) FROM ticket WHERE order_id = %(o)s", o=paid_order["order"])[0]
    url = f"/orders/{paid_order['order']}/tickets/{ticket_id}/rename"

    client.post(url, data={"attendee_name": "Before"})
    paid_order["move"]("-1 hour", "2 hours")
    client.post(url, data={"attendee_name": "During"})
    assert said(client, "etkinlik başlamış")
    assert one("SELECT user_name FROM ticket WHERE ticket_id = %(t)s", t=ticket_id) == ("Before",)
    assert 'name="attendee_name"' not in pages(client, paid_order)[1]


# ---------------------------------------------------------------- FR-01 price range

def test_price_range(client, org, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    add_category(event_id, name="Student", price="99.50", quota=5)
    add_category(event_id, name="VIP", price="300", quota=7)

    def seats(**filters) -> str | None:
        html = client.get("/tickets/available", query_string=filters).get_data(as_text=True)
        row = re.search(rf'/events/{event_id}".*?</tr>', html, re.S)
        return re.findall(r"<td>(\d+)</td>", row[0])[-1] if row else None

    assert seats() == "12"
    assert seats(min_price="99.51") == "7"
    assert seats(min_price="99.501") == "7"  # rounded up, never down to 99.50
    assert seats(min_price="50", max_price="100") == "5"
    assert seats(min_price="100", max_price="299") is None
    page = client.get("/tickets/available?min_price=abc&max_price=5").get_data(as_text=True)
    assert "En düşük fiyat 0 veya daha büyük bir sayı olmalı" in page
    page = client.get("/tickets/available?min_price=9&max_price=5").get_data(as_text=True)
    assert "En düşük fiyat en yüksek fiyattan büyük" in page


# ---------------------------------------------------------------- FR-07 delete a profile

def profile_and_role(user_id: int):
    return one("""SELECT op.status, u.role FROM users u
                  LEFT JOIN organizer_profile op ON op.organizer_id = u.user_id
                  WHERE u.user_id = %(u)s""", u=user_id)


def test_admin_deletes_an_organizer_profile(client, org, admin, buyer):  # noqa: F811
    url = f"/admin/organizers/{org}/delete"
    login(client, buyer)
    client.post(f"/organizers/{org}/follow")
    assert client.post(url).status_code == 403
    login(client, org)
    assert client.post(url).status_code == 403
    login(client, admin)
    assert f'action="{url}"' in client.get("/admin/organizers").get_data(as_text=True)
    client.post(url)
    assert said(client, "profili silindi")
    assert profile_and_role(org) == (None, "user")
    assert one("SELECT count(*) FROM follow WHERE organizer_id = %(o)s", o=org) == (0,)
    client.post(url)
    assert said(client, "profili bulunamadı")


def test_organizer_profile_with_events_is_not_deleted(client, org, admin, make_event):  # noqa: F811
    make_event(org)
    login(client, admin)
    client.post(f"/admin/organizers/{org}/delete")
    assert said(client, "etkinlikleri olduğu için")
    assert profile_and_role(org) == ("verified", "organizer")


# ---------------------------------------------------------------- section 3, roles

@pytest.mark.parametrize("role", ["organizer", "admin"])
def test_organizers_and_admins_can_do_what_users_can(client, org, make_user, make_event, role):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id)
    me = make_user(role=role)["user_id"]
    login(client, me)
    order_id = buy(client, event_id, category_id, 1)
    client.post(f"/orders/{order_id}/pay", data={"payment_method": "wallet"})
    client.post(f"/organizers/{org}/follow")
    client.post(f"/events/{event_id}/favorite")
    assert order_status(order_id) == "paid"
    assert one("""SELECT (SELECT count(*) FROM follow WHERE user_id = %(u)s),
                         (SELECT count(*) FROM favorite WHERE user_id = %(u)s)""", u=me) == (1, 1)
    for url in ("/orders", "/feed", "/favorites", "/following", "/profile"):
        assert client.get(url).status_code == 200
    client.post(f"/orders/{order_id}/refund")
    assert order_status(order_id) == "refunded"


# ---------------------------------------------------------------- NFR-03, WCAG 3.3.8

def test_password_managers_and_paste_are_not_blocked(client, buyer):  # noqa: F811
    login_page, register = (client.get(u).get_data(as_text=True) for u in ("/login", "/register"))
    login(client, buyer)
    profile = client.get("/profile").get_data(as_text=True)
    for html, tokens in ((login_page, ("username", "current-password")),
                         (register, ("username", "new-password", "name", "tel")),
                         (profile, ("current-password", "new-password", "name", "tel"))):
        assert all(f'autocomplete="{token}"' in html for token in tokens)
        assert "onpaste" not in html
    assert "paste" not in client.get("/static/yerel.js").get_data(as_text=True)
