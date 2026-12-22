"""NFR-05: end-to-end tests of the main user flows through the Flask routes, checked
against the rows they leave in PostgreSQL. Every test creates and deletes its own rows."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import (  # noqa: F401
    NOW,
    add_category,
    category_form,
    flashes,
    login,
    make_event,
)

from app import app

LOCAL = timezone(timedelta(hours=3))


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture
def org(make_user, make_profile):
    user = make_user(role="organizer")
    make_profile(user["user_id"])
    return user["user_id"]


@pytest.fixture
def admin(make_user):
    return make_user(role="admin")["user_id"]


@pytest.fixture
def buyer(make_user):
    return make_user()["user_id"]


def one(sql: str, **params):
    rows = run_sql(sql, params)
    return rows[0] if rows else None


def said(client, text: str) -> bool:
    return any(text in m for m in flashes(client))


def buy(client, event_id: int, category_id: int, qty: int) -> int:
    resp = client.post(f"/events/{event_id}/buy", data={f"qty_{category_id}": str(qty)})
    return int(resp.headers["Location"].rsplit("/", 1)[1])


def order_status(order_id: int) -> str:
    return one("SELECT status FROM ticket_order WHERE order_id = %(o)s", o=order_id)[0]


def ticket_states(order_id: int) -> list[str]:
    return [r[0] for r in run_sql("SELECT status FROM ticket WHERE order_id = %(o)s ORDER BY ticket_id",
                                  {"o": order_id})]


# ---------------------------------------------------------------- FR-04 / FR-05 orders

def test_buy_pay_rename_refund(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id, quota=5)
    login(client, buyer)
    order_id = buy(client, event_id, category_id, 2)
    assert order_status(order_id) == "pending"
    assert client.get(f"/orders/{order_id}").status_code == 200

    client.post(f"/orders/{order_id}/pay", data={"payment_method": "cash"})
    assert order_status(order_id) == "pending"
    client.post(f"/orders/{order_id}/pay", data={"payment_method": "credit_card"})
    assert order_status(order_id) == "paid"
    client.post(f"/orders/{order_id}/pay", data={"payment_method": "credit_card"})
    assert said(client, "Bu sipariş ödenemez")

    ticket_id = one("SELECT min(ticket_id) FROM ticket WHERE order_id = %(o)s", o=order_id)[0]
    rename = f"/orders/{order_id}/tickets/{ticket_id}/rename"
    client.post(rename, data={"attendee_name": " "})
    client.post(rename, data={"attendee_name": "Ayşe Yılmaz"})
    assert one("SELECT user_name FROM ticket WHERE ticket_id = %(t)s", t=ticket_id) == ("Ayşe Yılmaz",)

    client.post(f"/orders/{order_id}/delete")
    assert order_status(order_id) == "paid"  # only unpaid orders can be deleted
    client.post(f"/orders/{order_id}/refund")
    assert order_status(order_id) == "refunded" and ticket_states(order_id) == ["cancelled"] * 2
    client.post(f"/orders/{order_id}/refund")
    assert said(client, "Bu sipariş iade edilemez")
    client.post(rename, data={"attendee_name": "Too late"})
    assert said(client, "Bu bilet değiştirilemez")
    assert client.get("/orders").status_code == 200


@pytest.mark.parametrize("quantity, message", [
    ("abc", "tam sayı olmalı"), ("-1", "negatif olamaz"), ("0", "En az bir bilet"),
    ("11", "en fazla 10 bilet"), ("4", "yalnızca 3 bilet kaldı"),
])
def test_buy_rejects_bad_quantities(client, org, buyer, make_event, quantity, message):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id, quota=3)
    login(client, buyer)
    client.post(f"/events/{event_id}/buy", data={f"qty_{category_id}": quantity, "other": "x"})
    assert said(client, message)
    assert one("SELECT count(*) FROM ticket_order WHERE user_id = %(u)s", u=buyer) == (0,)


def test_buy_rejects_wrong_event_and_closed_sales(client, org, buyer, make_event):  # noqa: F811
    first, _ = make_event(org)
    second, _ = make_event(org)
    draft, _ = make_event(org, status="draft")
    category = add_category(first)
    draft_category = add_category(draft)
    login(client, buyer)
    client.post(f"/events/{second}/buy", data={f"qty_{category}": "1"})
    assert said(client, "bu etkinliğe ait değil")
    client.post(f"/events/{draft}/buy", data={f"qty_{draft_category}": "1"})
    assert said(client, "Bu etkinliğin biletleri satışta değil")
    run_sql("UPDATE ticket_category SET sales_end = now() - interval '1 minute' WHERE ticket_category_id = %(c)s",
            {"c": category})
    client.post(f"/events/{first}/buy", data={f"qty_{category}": "1"})
    assert said(client, "şu anda satışta değil")


def test_deleting_an_unpaid_order_frees_its_seats(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id, quota=2)
    login(client, buyer)
    order_id = buy(client, event_id, category_id, 2)
    client.post(f"/events/{event_id}/buy", data={f"qty_{category_id}": "1"})
    assert said(client, "yalnızca 0 bilet kaldı")
    client.post(f"/orders/{order_id}/delete")
    assert one("SELECT 1 FROM ticket_order WHERE order_id = %(o)s", o=order_id) is None
    assert buy(client, event_id, category_id, 2)


def test_orders_are_private(client, org, buyer, make_user, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id)
    login(client, buyer)
    order_id = buy(client, event_id, category_id, 1)
    login(client, make_user()["user_id"])
    assert client.get(f"/orders/{order_id}").status_code == 404
    client.post(f"/orders/{order_id}/pay", data={"payment_method": "wallet"})
    client.post(f"/orders/{order_id}/delete")
    assert order_status(order_id) == "pending"


def test_available_tickets_filter(client, org, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    add_category(event_id)
    link = f'/events/{event_id}"'
    assert link in client.get("/tickets/available?city=İstanbul&district=Kadıköy").get_data(as_text=True)
    assert link not in client.get("/tickets/available?city=Ankara").get_data(as_text=True)


# ---------------------------------------------------------------- FR-09 check-in

def test_check_in_page_and_messages(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    other_event, _ = make_event(org)
    category_id = add_category(event_id)
    login(client, buyer)
    paid, refunded = buy(client, event_id, category_id, 1), buy(client, event_id, category_id, 1)
    for order_id in (paid, refunded):
        client.post(f"/orders/{order_id}/pay", data={"payment_method": "wallet"})
    client.post(f"/orders/{refunded}/refund")
    code, cancelled = (one("SELECT ticket_code FROM ticket WHERE order_id = %(o)s", o=o)[0]
                       for o in (paid, refunded))

    login(client, org)
    for event, value, message in (
        (event_id, "", "Bir bilet kodu yaz"), (event_id, "feedfacefeedface", "kodlu bilet bulunamadı"),
        (event_id, cancelled, "kodlu bilet iptal edilmiş"), (other_event, code, "kodlu bilet bu etkinliğe ait değil"),
        (event_id, code, "Giriş kaydedildi"), (event_id, code, "zaten kullanıldı"),
    ):
        client.post(f"/events/{event}/attendees/check-in", data={"ticket_code": value})
        assert said(client, message), message
    assert ticket_states(paid) == ["used"]
    page = f"/events/{event_id}/attendees"
    assert code in client.get(f"{page}?status=used").get_data(as_text=True)
    assert code not in client.get(f"{page}?status=valid").get_data(as_text=True)
    assert client.get("/events/999999999/attendees").status_code == 404

    # A used ticket blocks the refund, and cancelling the event keeps the check-in record.
    login(client, buyer)
    client.post(f"/orders/{paid}/refund")
    assert order_status(paid) == "paid"
    login(client, org)
    client.post(f"/organizer/events/{event_id}/cancel")
    assert order_status(paid) == "refunded" and ticket_states(paid) == ["used"]


# ---------------------------------------------------------------- FR-08 events

def event_form(venue_id: int, /, **overrides) -> dict:
    start = datetime.now(LOCAL) + timedelta(days=20)
    data = {"title": "Pytest Created", "description": "x", "venue_id": str(venue_id),
            "category_id": str(one("SELECT min(category_id) FROM category")[0]),
            "start_datetime": start.strftime("%Y-%m-%dT%H:%M"),
            "end_datetime": (start + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")}
    return data | overrides


def test_event_create_edit_publish_delete(client, org, make_event):  # noqa: F811
    _, venue_id = make_event(org)  # its cleanup also removes the venue
    login(client, org)
    assert client.get("/organizer/events/new").status_code == 200
    for bad in ({"venue_id": ""}, {"title": " "}, {"start_datetime": "nonsense"},
                {"end_datetime": "2020-01-01T10:00"}, {"venue_id": "999999999"}):
        assert client.post("/organizer/events/new", data=event_form(venue_id, **bad)).status_code == 200
    assert one("SELECT count(*) FROM event WHERE organizer_id = %(o)s", o=org) == (1,)

    resp = client.post("/organizer/events/new", data=event_form(venue_id))
    event_id = int(resp.headers["Location"].rsplit("/", 1)[1])
    url = f"/organizer/events/{event_id}"

    def row():
        return one("SELECT title, status FROM event WHERE event_id = %(e)s", e=event_id)

    try:
        assert row() == ("Pytest Created", "draft")
        assert client.get(f"{url}/edit").status_code == 200
        for bad in ({"venue_id": ""}, {"title": ""}, {"end_datetime": "2020-01-01T10:00"},
                    {"venue_id": "999999999"}):
            client.post(f"{url}/edit", data=event_form(venue_id, **bad))
        assert row()[0] == "Pytest Created"
        client.post(f"{url}/edit", data=event_form(venue_id, title="Pytest Edited"))
        assert row()[0] == "Pytest Edited"
        client.post(f"{url}/publish")
        assert row()[1] == "published"
        client.post(f"{url}/publish")
        assert said(client, "Etkinlik yayınlanamadı")
        assert client.get("/organizer/events?status=published").status_code == 200
        client.post(f"{url}/delete")
        assert row() is None
    finally:
        run_sql("DELETE FROM event WHERE event_id = %(e)s", {"e": event_id})


def test_event_edit_respects_ticket_rules(client, org, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    _, small_venue = make_event(org, capacity=10)
    add_category(event_id, quota=50)
    login(client, org)
    page = client.post(f"/organizer/events/{event_id}/edit", data=event_form(small_venue))
    assert "toplam bilet kotasından (50) düşük" in page.get_data(as_text=True)
    early = datetime.now(LOCAL) + timedelta(minutes=5)
    venue_id = one("SELECT venue_id FROM event WHERE event_id = %(e)s", e=event_id)[0]
    page = client.post(f"/organizer/events/{event_id}/edit", data=event_form(
        venue_id, start_datetime=early.strftime("%Y-%m-%dT%H:%M")))
    assert "son bilet satışı bitmeden başlayamaz" in page.get_data(as_text=True)


def test_event_access_rules(client, org, admin, buyer, make_event, make_user, make_profile):  # noqa: F811
    draft, _ = make_event(org, status="draft")
    done, _ = make_event(org, start_in=-timedelta(days=2), status="completed")
    assert client.get(f"/events/{draft}").status_code == 404
    rival = make_user(role="organizer")["user_id"]
    make_profile(rival)
    login(client, rival)
    assert client.get(f"/organizer/events/{draft}/edit").status_code == 403
    client.post(f"/organizer/events/{draft}/cancel")
    assert said(client, "Etkinlik iptal edilemedi")
    login(client, buyer)
    assert client.get(f"/organizer/events/{draft}/edit").status_code == 403
    login(client, org)
    assert client.get(f"/events/{draft}").status_code == 200
    assert client.get(f"/organizer/events/{done}/edit").status_code == 302
    login(client, admin)
    assert client.get("/organizer/events?status=bogus").status_code == 200
    assert client.get("/organizer/events/new").status_code == 200
    assert client.get("/organizer/events/999999999/edit").status_code == 404


def test_unverified_organizer_cannot_open_the_event_form(client, make_user, make_profile):
    user_id = make_user(role="organizer")["user_id"]
    make_profile(user_id, status="pending")
    login(client, user_id)
    assert client.get("/organizer/events/new").headers["Location"].endswith("/organizers/me")
    venue_id = one("SELECT min(venue_id) FROM venue")[0]
    client.post("/organizer/events/new", data=event_form(venue_id))
    assert one("SELECT count(*) FROM event WHERE organizer_id = %(o)s", o=user_id) == (0,)


def test_feed_and_recommendations(client):
    login(client, one("SELECT user_id FROM users WHERE email = 'user@brotatos.test'")[0])
    assert client.get("/feed").status_code == 200
    event_id = one("SELECT min(event_id) FROM event WHERE status = 'published' AND start_datetime > now()")[0]
    assert client.get(f"/events/{event_id}").status_code == 200


# ---------------------------------------------------------------- FR-10 ticket categories

def test_ticket_category_create_edit_delete(client, org, make_event):  # noqa: F811
    event_id, _ = make_event(org, capacity=100)
    start = NOW + timedelta(hours=2)
    url = f"/events/{event_id}/tickets"
    login(client, org)
    for bad in ({"name": ""}, {"price": "abc"}, {"quota": "0"}, {"sales_end": ""},
                {"sales_end": "2020-01-01T10:00"}, {"quota": "101"}):
        assert client.post(url, data=category_form(start, **bad)).status_code == 200
    assert one("SELECT count(*) FROM ticket_category WHERE event_id = %(e)s", e=event_id) == (0,)

    assert client.post(url, data=category_form(start)).status_code == 302
    assert "adlı bir bilet türü zaten var" in client.post(
        url, data=category_form(start)).get_data(as_text=True)
    category_id = one("SELECT ticket_category_id FROM ticket_category WHERE event_id = %(e)s", e=event_id)[0]
    edit = f"{url}/{category_id}/edit"
    assert client.get(edit).status_code == 200
    assert client.get(f"{url}/999999999/edit").status_code == 404
    client.post(edit, data=category_form(start, price="-1"))
    client.post(edit, data=category_form(start, quota="500"))
    client.post(edit, data=category_form(start, price="300,50", quota="20"))
    assert one("SELECT price::text, quota FROM ticket_category WHERE ticket_category_id = %(c)s",
               c=category_id) == ("300.50", 20)
    add_category(event_id, name="Student")
    assert "adlı bir bilet türü zaten var" in client.post(edit, data=category_form(start, name="Student")).get_data(as_text=True)
    client.post(f"{url}/{category_id}/delete")
    assert one("SELECT 1 FROM ticket_category WHERE ticket_category_id = %(c)s", c=category_id) is None


def test_sold_category_keeps_its_tickets(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    category_id = add_category(event_id)
    login(client, buyer)
    buy(client, event_id, category_id, 3)
    login(client, org)
    url = f"/events/{event_id}/tickets/{category_id}"
    client.post(f"{url}/edit", data=category_form(NOW + timedelta(hours=2), quota="2"))
    client.post(f"{url}/delete")
    assert said(client, "Bilet türü silinemedi")
    assert one("SELECT quota FROM ticket_category WHERE ticket_category_id = %(c)s", c=category_id) == (50,)
    assert client.get("/organizer/sales").status_code == 200


# ---------------------------------------------------------------- FR-11 venues

def test_venue_create_edit_delete(client, org, make_event):  # noqa: F811
    login(client, org)
    name = f"Pytest Hall {uuid.uuid4().hex[:8]}"
    form = {"name": name, "address": "Test Sok. 1", "district": "Kadıköy", "city": "İstanbul", "capacity": "80"}
    assert client.get("/venues/new").status_code == 200
    for bad in ({"name": ""}, {"capacity": "x"}, {"capacity": "0"}):
        assert client.post("/venues/new", data=form | bad).status_code == 200
    client.post("/venues/new", data=form)
    venue_id = one("SELECT venue_id FROM venue WHERE name = %(n)s", n=name)[0]
    try:
        assert "adlı mekân bu şehirde zaten var" in client.post("/venues/new", data=form).get_data(as_text=True)
        assert name in client.get(f"/venues?q={name}&city=İstanbul&mine=1").get_data(as_text=True)
        edit = f"/venues/{venue_id}/edit"
        assert client.get(edit).status_code == 200
        client.post(edit, data=form | {"capacity": ""})
        client.post(edit, data=form | {"capacity": "90"})
        assert one("SELECT capacity FROM venue WHERE venue_id = %(v)s", v=venue_id) == (90,)
        client.post(f"/venues/{venue_id}/delete")
        assert one("SELECT 1 FROM venue WHERE venue_id = %(v)s", v=venue_id) is None
    finally:
        run_sql("DELETE FROM venue WHERE venue_id = %(v)s", {"v": venue_id})
    event_id, used = make_event(org, capacity=100)
    add_category(event_id, quota=50)
    page = client.post(f"/venues/{used}/edit", data=form | {"capacity": "49"})
    assert "yaklaşan bir etkinliğin toplam bilet kotasından düşük olamaz" in page.get_data(as_text=True)
    client.post(f"/venues/{used}/delete")
    assert said(client, "Mekân silinemedi")


# ---------------------------------------------------------------- FR-14 categories

def test_category_create_edit_delete(client, admin):
    login(client, admin)
    url = "/admin/categories"
    name = f"pytest {uuid.uuid4().hex[:8]} ışık"
    try:
        assert client.get(f"{url}?min_favorites=x").status_code == 200
        for bad in ("", "a\x00b", "x" * 51):
            assert client.post(url, data={"name": bad}).status_code == 400
        assert client.post(url, data={"name": name}).status_code == 302
        assert client.post(url, data={"name": name.replace("ışık", "IŞIK")}).status_code == 409
        category_id = one("SELECT category_id FROM category WHERE name = %(n)s", n=name)[0]
        edit = f"{url}/{category_id}/edit"
        assert client.get(edit).status_code == 200
        assert client.post(edit, data={"name": ""}).status_code == 400
        taken = one("SELECT name FROM category ORDER BY category_id LIMIT 1")[0]
        assert client.post(edit, data={"name": taken}).status_code == 409
        assert client.post(edit, data={"name": name, "description": "Yeni"}).status_code == 302
        assert one("SELECT description FROM category WHERE category_id = %(c)s", c=category_id) == ("Yeni",)
        client.post(f"{url}/{category_id}/delete")
        assert one("SELECT 1 FROM category WHERE category_id = %(c)s", c=category_id) is None
        client.post(f"{url}/{category_id}/delete")
        assert said(client, "numaralı kategori bulunamadı")
        used = one("SELECT min(category_id) FROM event")[0]
        client.post(f"{url}/{used}/delete")
        assert said(client, "en az bir etkinlikte kullanıldığı için")
        assert client.get(f"{url}/999999999/edit").status_code == 404
    finally:
        run_sql("DELETE FROM category WHERE name = %(n)s", {"n": name})


# ---------------------------------------------------------------- FR-03 favorites and follows

def test_favorites(client, org, buyer, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    draft, _ = make_event(org, status="draft")
    login(client, buyer)
    client.post(f"/events/{event_id}/favorite")
    client.post(f"/events/{event_id}/favorite", headers={"Referer": f"http://localhost/events/{event_id}"})
    client.post(f"/events/{draft}/favorite")
    client.post("/events/999999999/favorite")
    assert run_sql("SELECT event_id FROM favorite WHERE user_id = %(u)s", {"u": buyer}) == [(event_id,)]
    favorite_id = one("SELECT favorite_id FROM favorite WHERE user_id = %(u)s", u=buyer)[0]

    for bad in ("a\x00b", "x" * 5000):
        client.post(f"/favorites/{favorite_id}/note", data={"notes": bad})
    client.post("/favorites/999999999/note", data={"notes": "x"})
    assert said(client, "Favori bulunamadı")
    client.post(f"/favorites/{favorite_id}/note", data={"notes": "Ön sıra"})
    assert "Ön sıra" in client.get("/favorites").get_data(as_text=True)

    client.post(f"/events/{event_id}/unfavorite")
    client.post(f"/events/{event_id}/unfavorite")
    client.post("/events/999999999/unfavorite")
    assert run_sql("SELECT 1 FROM favorite WHERE user_id = %(u)s", {"u": buyer}) == []


def test_follow_and_unfollow(client, org, buyer):
    login(client, buyer)
    client.post(f"/organizers/{org}/follow")
    client.post(f"/organizers/{org}/follow")
    assert one("SELECT count(*) FROM follow WHERE user_id = %(u)s", u=buyer) == (1,)
    for page in ("/following", "/organizers", "/organizers/top?days=7", "/organizers/top?days=x",
                 "/organizers/top?days=5", f"/organizers/{org}"):
        assert client.get(page).status_code == 200, page
    client.post(f"/organizers/{org}/unfollow")
    assert one("SELECT count(*) FROM follow WHERE user_id = %(u)s", u=buyer) == (0,)
    login(client, org)
    client.post(f"/organizers/{org}/follow")
    assert said(client, "Kendi organizatör profilini takip edemezsin")


# ---------------------------------------------------------------- FR-07 application

def test_organizer_application_pages(client, buyer, admin):
    login(client, buyer)
    assert client.get("/organizers/me").status_code == 200
    client.post("/organizers/me/edit", data={"display_name": "Nobody"})
    assert said(client, "organizatör profili bulunamadı")
    client.post("/organizers/apply", data={"display_name": " "})
    client.post("/organizers/apply", data={"display_name": "Pytest", "contact_email": "not-an-email"})
    assert one("SELECT 1 FROM organizer_profile WHERE organizer_id = %(u)s", u=buyer) is None
    client.post("/organizers/apply", data={"display_name": "Pytest"})
    client.post("/organizers/apply", data={"display_name": "Pytest"})
    assert said(client, "Zaten bir organizatör profilin")
    for form in ({"display_name": ""}, {"display_name": "Pytest", "contact_email": "bad"},
                 {"display_name": "Pytest 2"}):
        client.post("/organizers/me/edit", data=form)
    assert one("SELECT display_name FROM organizer_profile WHERE organizer_id = %(u)s", u=buyer) == ("Pytest 2",)
    client.post("/organizers/me/withdraw")
    client.post("/organizers/me/withdraw")
    assert said(client, "Yalnızca bekleyen")
    client.post("/organizers/apply", data={"display_name": "Pytest"})

    login(client, admin)
    client.post(f"/admin/organizers/{buyer}/approve")
    client.post(f"/admin/organizers/{buyer}/approve")
    assert said(client, "organizatör onaylanamadı")
    client.post(f"/admin/organizers/{buyer}/suspend")
    client.post(f"/admin/organizers/{buyer}/suspend")
    assert said(client, "organizatör askıya alınamadı")
    assert one("SELECT status FROM organizer_profile WHERE organizer_id = %(u)s", u=buyer) == ("suspended",)


# ---------------------------------------------------------------- FR-02 accounts

def test_register_profile_and_password(client):
    email = f"pytest-{uuid.uuid4().hex[:10]}@pytest.test"
    form = {"email": email.upper(), "full_name": "Pytest Yeni", "password": "Sifre123!",
            "confirm_password": "Sifre123!"}
    try:
        assert client.get("/register").status_code == 200
        for bad in ({"full_name": ""}, {"confirm_password": "other"}, {"email": "user@brotatos.test"}):
            assert client.post("/register", data=form | bad).status_code == 200
        assert client.post("/register", data=form).status_code == 302
        stored = one("SELECT password_hash FROM users WHERE email = %(e)s", e=email)[0]
        assert "Sifre123!" not in stored
        assert client.get("/register").status_code == 302  # already signed in

        client.post("/profile/edit", data={"full_name": ""})
        client.post("/profile/edit", data={"full_name": "Pytest Değişti", "phone": "+905551112233"})
        assert one("SELECT full_name FROM users WHERE email = %(e)s", e=email) == ("Pytest Değişti",)

        for old, new, confirm, message in (("", "", "", "yeni şifre zorunlu"), ("Sifre123!", "a", "b", "Yeni şifreler eşleşmiyor"),
                                           ("wrong", "Yeni123!", "Yeni123!", "Mevcut şifre yanlış"),
                                           ("Sifre123!", "Yeni123!", "Yeni123!", "Şifren değiştirildi")):
            client.post("/profile/password", data={"old_password": old, "new_password": new,
                                                   "confirm_password": confirm})
            assert said(client, message)
        client.post("/logout")
        client.post("/login", data={"email": email, "password": "Sifre123!"})
        assert client.get("/profile").status_code == 302
        client.post("/login", data={"email": email, "password": "Yeni123!"})
        assert client.get("/profile").status_code == 200
    finally:
        run_sql("DELETE FROM users WHERE email = %(e)s", {"e": email})
