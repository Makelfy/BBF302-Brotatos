"""Redirects after a form, messages for a wrong phone or website, links to hidden pages
and the lowest price on the organizer page."""
import re
import threading
import time

import pytest
from conftest import run_sql
from test_app_flows import buy, buyer, client, one, org  # noqa: F401
from test_nagehan_tickets_venues import add_category, flashes, login, make_event  # noqa: F401

from app import app
from crud.category import delete_category
from db import get_connection
from routes._redirect import previous_page


@pytest.mark.parametrize("referer, expected", [
    (None, "/fallback"),
    ("http://localhost/venues?page=2", "/venues?page=2"),
    ("https://evil.example/phish", "/fallback"),
    ("http://localhost//evil.example", "/fallback"),
    ("http://localhost/\\evil.example", "/fallback"),
    ("javascript:alert(1)", "/fallback"),
    ("http://[bad", "/fallback"),
])
def test_previous_page_stays_on_this_site(referer, expected):
    headers = {"Referer": referer} if referer else {}
    with app.test_request_context("/", headers=headers):
        assert previous_page("/fallback") == expected


def test_event_actions_do_not_redirect_to_another_site(client, org, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    login(client, org)
    resp = client.post(f"/organizer/events/{event_id}/cancel", headers={"Referer": "https://evil.example/x"})
    assert (resp.status_code, resp.headers["Location"]) == (302, "/organizer/events")


def test_favorite_with_a_broken_referer(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    login(client, buyer)
    assert client.post(f"/events/{event_id}/favorite", headers={"Referer": "http://[bad"}).status_code == 302
    assert one("SELECT count(*) FROM favorite WHERE user_id = %(u)s", u=buyer) == (1,)


def test_wrong_phone_and_website_are_named_in_the_message(client, buyer):  # noqa: F811
    form = {"email": "phone-test@example.com", "full_name": "Pytest", "phone": "abc",
            "password": "long-enough", "confirm_password": "long-enough"}
    assert "Geçerli bir telefon numarası yaz" in client.post("/register", data=form).get_data(as_text=True)
    assert one("SELECT 1 FROM users WHERE email = %(e)s", e=form["email"]) is None

    login(client, buyer)
    page = client.post("/profile/edit", data={"full_name": "Pytest", "phone": "abc"}).get_data(as_text=True)
    assert "Geçerli bir telefon numarası yaz" in page
    page = client.post("/organizers/apply", data={"display_name": "Pytest", "website": "example.com"})
    assert "Web sitesi http:// veya https:// ile başlamalı" in page.get_data(as_text=True)
    assert one("SELECT 1 FROM organizer_profile WHERE organizer_id = %(u)s", u=buyer) is None


def test_following_page_does_not_link_to_a_suspended_organizer(client, org, buyer):  # noqa: F811
    run_sql("INSERT INTO follow (user_id, organizer_id) VALUES (%(u)s, %(o)s)", {"u": buyer, "o": org})
    login(client, buyer)
    link = f'href="/organizers/{org}"'
    assert link in client.get("/following").get_data(as_text=True)
    run_sql("UPDATE organizer_profile SET status = 'suspended' WHERE organizer_id = %(o)s", {"o": org})
    page = client.get("/following").get_data(as_text=True)
    assert link not in page and "Askıda" in page


def test_organizer_page_price_and_past_counter(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    cheap = add_category(event_id, name="Early Bird", price="100")
    add_category(event_id, name="VIP", price="500")
    run_sql("UPDATE ticket_category SET quota = 1 WHERE ticket_category_id = %(c)s", {"c": cheap})

    def prices():
        return re.findall(r"<td>([\d.,]+ ₺)</td>", client.get(f"/organizers/{org}").get_data(as_text=True))

    assert prices() == ["100,00 ₺"]
    login(client, buyer)
    buy(client, event_id, cheap, 1)
    assert prices() == ["500,00 ₺"]  # the cheap category is sold out

    from crud.organizer_profile import get_organizer_public_profile, list_organizer_public_events
    run_sql("""UPDATE ticket_category SET sales_end = now() - interval '2 hours', sales_start = now() - interval '9 days'
               WHERE event_id = %(e)s""", {"e": event_id})
    run_sql("""UPDATE event SET start_datetime = now() - interval '1 hour', end_datetime = now() + interval '1 hour'
               WHERE event_id = %(e)s""", {"e": event_id})
    listed = [e for e in list_organizer_public_events(org) if not e["is_upcoming"]]
    assert get_organizer_public_profile(org)["past_event_count"] == len(listed) == 1  # a running event


def test_category_gets_an_event_while_it_is_deleted(org, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    old = one("SELECT category_id FROM event WHERE event_id = %(e)s", e=event_id)[0]
    new = one("INSERT INTO category (name) VALUES ('Pytest race') RETURNING category_id")[0]
    move = "UPDATE event SET category_id = %(c)s WHERE event_id = %(e)s"
    results = []
    try:
        with get_connection() as conn:
            conn.execute(move, {"c": new, "e": event_id})  # not committed: the delete does not see it and waits
            thread = threading.Thread(target=lambda: results.append(delete_category(new)))
            thread.start()
            time.sleep(0.5)
            assert not results
        thread.join(20)
        assert results == ["in_use"]
    finally:
        run_sql(move, {"c": old, "e": event_id})
        run_sql("DELETE FROM category WHERE category_id = %(c)s", {"c": new})
