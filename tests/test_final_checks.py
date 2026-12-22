"""Problems found in the last full review: a payment at the moment of a cancellation, ticket
codes of unpaid orders, search text with % and _, and the error pages 405 and 413."""
from concurrent.futures import ThreadPoolExecutor

from conftest import run_sql
from test_app_flows import admin, buy, buyer, client, one, order_status, org, said  # noqa: F401
from test_nagehan_tickets_venues import add_category, login, make_event  # noqa: F401
from test_order_races import wait_for_blocked

from crud.attendee import list_attendees
from crud.event import EventUpdateError, cancel_event, get_event, update_event
from crud.organizer_profile import delete_organizer_profile
from crud.ticket_order import buy_tickets, pay_order
from crud.venue import list_venues
from db import get_connection


def test_payment_that_starts_after_the_cancellation(org, buyer, make_event):  # noqa: F811
    """The payment is newer than the cancel transaction, which waits for another order."""
    event_id, _ = make_event(org)
    category_id = add_category(event_id)
    waiting, paid = (buy_tickets(buyer, event_id, {category_id: 1}) for _ in range(2))
    with ThreadPoolExecutor(1) as pool:
        with get_connection() as conn:
            conn.execute("SELECT 1 FROM event WHERE event_id = %s FOR UPDATE", (event_id,))
            cancelled = pool.submit(cancel_event, event_id, org)
            wait_for_blocked(1)
            assert pay_order(paid, buyer, "wallet")
        assert cancelled.result(timeout=20) is True
    assert order_status(paid) == "refunded" and order_status(waiting) == "cancelled"


def test_unpaid_cancelled_order_shows_no_ticket_code(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    login(client, buyer)
    order_id = buy(client, event_id, add_category(event_id), 1)
    code = one("SELECT ticket_code FROM ticket WHERE order_id = %(o)s", o=order_id)[0]
    assert cancel_event(event_id, org)
    assert order_status(order_id) == "cancelled"
    assert code not in client.get(f"/orders/{order_id}").get_data(as_text=True)


def test_search_text_is_not_a_pattern(org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    order_id = buy_tickets(buyer, event_id, {add_category(event_id): 1})
    assert pay_order(order_id, buyer, "wallet")
    run_sql("UPDATE ticket SET user_name = 'Işıl IŞIK_1' WHERE order_id = %(o)s", {"o": order_id})
    found = {text: len(list_attendees(event_id, org, search=text))
             for text in ("ışık", "IŞIL", "k_1", "%", "ı_ıl", "\\")}
    assert found == {"ışık": 1, "IŞIL": 1, "k_1": 1, "%": 0, "ı_ıl": 0, "\\": 0}
    assert list_venues(search="%") == [] and list_venues(search="_") == []


def test_started_event_keeps_its_ticket_types(client, org, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    other_id, _ = make_event(org)
    category_id = add_category(event_id)
    login(client, org)
    assert client.post(f"/events/{other_id}/tickets/{category_id}/delete").status_code == 404
    run_sql("""UPDATE ticket_category SET sales_start = now() - interval '9 days', sales_end = now() - interval '2 hours'
               WHERE event_id = %(e)s""", {"e": event_id})
    run_sql("UPDATE event SET start_datetime = now() - interval '1 hour' WHERE event_id = %(e)s", {"e": event_id})
    client.post(f"/events/{event_id}/tickets/{category_id}/delete")
    assert said(client, "Bu etkinlik başladığı için")
    assert one("SELECT count(*) FROM ticket_category WHERE event_id = %(e)s", e=event_id) == (1,)


def test_changing_the_city_drops_the_old_district(client):  # noqa: F811
    city, district = one("""SELECT v.city, v.district FROM event e JOIN venue v USING (venue_id)
                            WHERE e.status = 'published' AND e.start_datetime > now() + interval '1 day' LIMIT 1""")
    query = {"city": city, "district": "Başka ilçe"}
    page = client.get("/tickets/available", query_string=query).get_data(as_text=True)
    assert page.count("<tr>") == client.get("/tickets/available", query_string={"city": city}).get_data(
        as_text=True).count("<tr>") > 1
    assert "selected" in client.get("/tickets/available",
                                    query_string={"city": city, "district": district}).get_data(as_text=True)


def test_error_pages_405_and_413_are_turkish(client, buyer):  # noqa: F811
    response = client.get("/logout")
    assert response.status_code == 405 and "POST" in response.headers["Allow"]
    assert "Bu adres doğrudan açılamaz" in response.get_data(as_text=True)
    login(client, buyer)
    response = client.post("/organizers/apply", data={"display_name": "Test", "bio": "x" * 1_100_000})
    assert response.status_code == 413 and "metin çok uzun" in response.get_data(as_text=True)
    assert one("SELECT 1 FROM organizer_profile WHERE organizer_id = %(u)s", u=buyer) is None


def test_profile_with_events_is_kept(org, admin, make_event):  # noqa: F811
    make_event(org)
    assert delete_organizer_profile(org, admin) == "has_events"
    assert delete_organizer_profile(2_000_000_000, admin) == "not_found"


def test_two_published_events_swap_their_venues(org, make_event):  # noqa: F811
    """Without locking both venues some rounds end in a deadlock."""
    first, second = (get_event(make_event(org)[0]) for _ in range(2))

    def move(event: dict, venue_id: int) -> bool | str:
        try:
            return update_event(event["event_id"], org, venue_id, event["category_id"], event["title"], None,
                                event["start_datetime"], event["end_datetime"])
        except EventUpdateError:
            return "refused"

    with ThreadPoolExecutor(2) as pool:
        for _ in range(15):
            results = [pool.submit(move, first, second["venue_id"]), pool.submit(move, second, first["venue_id"])]
            assert {r.result(timeout=20) for r in results} <= {True, "refused"}
