"""Values PostgreSQL cannot store (too long, too large, NaN, year 1, NUL) must give
a message on the form and not a server error: nothing is written and the typed
values stay in the form. Needs a local DATABASE_URL (see conftest.py)."""
import html
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import add_category, client, login, make_event  # noqa: F401 (fixtures)

from app import app
from routes._input import parse_id

ISTANBUL = timezone(timedelta(hours=3))
TOO_BIG = "2147483648"
NUL = "a\x00b"


def local(days: float) -> str:
    """Now + days, as a datetime-local input sends it."""
    return (datetime.now(ISTANBUL) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M")


@pytest.fixture
def organizer(make_user, make_profile, client):  # noqa: F811
    user = make_user(role="organizer")
    make_profile(user["user_id"])
    login(client, user["user_id"])
    return user


@pytest.fixture
def event(organizer, make_event):  # noqa: F811
    event_id, venue_id = make_event(organizer["user_id"], start_in=timedelta(days=5))
    return {"event_id": event_id, "venue_id": venue_id, "category_id": add_category(event_id)}


def row(table: str, key: str, value: int) -> list[tuple]:
    return run_sql(f"SELECT * FROM {table} WHERE {key} = %(value)s", {"value": value})


def assert_rejected(response, typed: dict, message: str | None = None) -> None:
    """The form is shown again with a message and the typed values."""
    page = html.unescape(response.get_data(as_text=True))
    assert response.status_code == 200
    assert "flash-error" in page
    if message:
        assert message in page
    for value in typed.values():
        assert value in page


def assert_nul_page(response) -> None:
    assert response.status_code == 400
    assert "geçersiz bir karakter" in response.get_data(as_text=True)


# ---------------------------------------------------------------- venues -----

VENUE = {"name": "Limit Salonu", "address": "Test Sok. 7", "district": "Moda", "city": "Ankara",
         "capacity": "120"}
BAD_VENUE = [("name", "x" * 151, "en fazla 150 karakter"), ("address", "x" * 256, "en fazla 255 karakter"),
             ("district", "x" * 51, "en fazla 50 karakter"), ("city", "x" * 51, "en fazla 50 karakter"),
             ("capacity", TOO_BIG, "Kapasite en fazla 2147483647")]


@pytest.mark.parametrize("field,value,message", BAD_VENUE)
def test_venue_limits(client, organizer, event, field, value, message):  # noqa: F811
    form = {**VENUE, field: value}
    before = row("venue", "created_by", organizer["user_id"])
    for url in ("/venues/new", f"/venues/{event['venue_id']}/edit"):
        assert_rejected(client.post(url, data=form), form, message)
    assert row("venue", "created_by", organizer["user_id"]) == before


@pytest.mark.parametrize("field", ["name", "address", "district", "city"])
def test_venue_nul(client, organizer, event, field):  # noqa: F811
    before = row("venue", "created_by", organizer["user_id"])
    for url in ("/venues/new", f"/venues/{event['venue_id']}/edit"):
        assert_nul_page(client.post(url, data={**VENUE, field: NUL}))
    assert row("venue", "created_by", organizer["user_id"]) == before


def test_venue_longest_values_are_saved(client, organizer, event):  # noqa: F811
    form = {"name": "n" * 150, "address": "a" * 255, "district": "d" * 50, "city": "c" * 50,
            "capacity": "2147483647"}
    assert client.post(f"/venues/{event['venue_id']}/edit", data=form).status_code == 302
    assert run_sql("SELECT length(name), capacity FROM venue WHERE venue_id = %(id)s",
                   {"id": event["venue_id"]}) == [(150, 2147483647)]


# ---------------------------------------------------------------- tickets ----

BAD_TICKET = [("name", "x" * 51), ("quota", TOO_BIG), ("price", "NaN"), ("price", "sNaN"),
              ("price", "Infinity"), ("price", "-Infinity"), ("price", "1e400"), ("price", "1e-20000"),
              ("price", "0e-20000"), ("price", "100000000"), ("price", "1.005"), ("price", "5,000"),
              ("sales_start", "0001-01-01T00:00"), ("sales_start", "0001-01-01T00:00+14:00"),
              ("sales_end", "9999-12-31T23:59")]


@pytest.mark.parametrize("field,value", BAD_TICKET)
def test_ticket_category_limits(client, event, field, value):  # noqa: F811
    form = {"name": "Limit", "price": "12.50", "quota": "3", "sales_start": local(-1),
            "sales_end": local(1), field: value}
    url = f"/events/{event['event_id']}/tickets"
    before = row("ticket_category", "event_id", event["event_id"])
    assert_rejected(client.post(url, data=form), form)
    assert_rejected(client.post(f"{url}/{event['category_id']}/edit", data=form), form)
    assert row("ticket_category", "event_id", event["event_id"]) == before
    assert client.get(url).status_code == 200


def test_ticket_category_nul_and_highest_price(client, event):  # noqa: F811
    form = {"name": NUL, "price": "99999999.99", "quota": "3", "sales_start": local(-1),
            "sales_end": local(1)}
    url = f"/events/{event['event_id']}/tickets"
    assert_nul_page(client.post(url, data=form))
    assert client.post(url, data={**form, "name": "Top"}).status_code == 302
    assert len(row("ticket_category", "event_id", event["event_id"])) == 2


# ---------------------------------------------------------------- events -----

def event_form(event: dict, **changes) -> dict:
    category = run_sql("SELECT min(category_id) FROM category")[0][0]
    return {"title": "Limit Etkinliği", "description": "Uzun açıklama", "venue_id": str(event["venue_id"]),
            "category_id": str(category), "start_datetime": local(10), "end_datetime": local(11), **changes}


BAD_EVENT = [{"title": "x" * 151}, {"venue_id": TOO_BIG}, {"category_id": TOO_BIG}, {"venue_id": "0"},
             {"start_datetime": "0001-01-01T00:00"}, {"start_datetime": "0001-01-01T00:00+14:00"},
             {"start_datetime": "2020-01-01T00:00"}, {"end_datetime": "9999-12-31T23:59"},
             {"end_datetime": "9999-12-31T23:59-12:00"}, {"end_datetime": "2100-01-01T00:00"},
             {"start_datetime": "2100-01-01T00:00", "end_datetime": "2100-01-02T00:00"}]


@pytest.mark.parametrize("changes", BAD_EVENT, ids=str)
def test_event_limits(client, organizer, event, changes):  # noqa: F811
    form = event_form(event, **changes)
    # a number that is not in a <select> list cannot be shown again
    typed = {k: v for k, v in form.items() if k not in ("venue_id", "category_id")}
    before = row("event", "organizer_id", organizer["user_id"])
    for url in ("/organizer/events/new", f"/organizer/events/{event['event_id']}/edit"):
        assert_rejected(client.post(url, data=form), typed)
    assert row("event", "organizer_id", organizer["user_id"]) == before
    assert client.get("/organizer/events").status_code == 200


def test_event_nul_and_large_organizer_id(client, make_user, event):  # noqa: F811
    for field in ("title", "description"):
        assert_nul_page(client.post("/organizer/events/new", data=event_form(event, **{field: NUL})))
    login(client, make_user(role="admin")["user_id"])
    form = event_form(event, organizer_id=TOO_BIG)
    assert_rejected(client.post("/organizer/events/new", data=form), {"title": form["title"]})


def test_started_event_can_be_edited_without_changing_its_dates(client, organizer, make_event):  # noqa: F811
    event_id, venue_id = make_event(organizer["user_id"], start_in=timedelta(hours=-1))
    dates = "SELECT start_datetime, end_datetime FROM event WHERE event_id = %(id)s"
    old = run_sql(dates, {"id": event_id})
    start, end = (d.astimezone(ISTANBUL).strftime("%Y-%m-%dT%H:%M") for d in old[0])
    form = event_form({"venue_id": venue_id}, title="Yeni ad", start_datetime=start, end_datetime=end)
    url = f"/organizer/events/{event_id}/edit"
    assert client.post(url, data=form).status_code == 302
    assert run_sql("SELECT title FROM event WHERE event_id = %(id)s", {"id": event_id}) == [("Yeni ad",)]
    assert run_sql(dates, {"id": event_id}) == old  # seconds are kept too

    assert_rejected(client.post(url, data={**form, "start_datetime": local(-0.5)}), {},
                    "Başlangıç gelecekte bir tarih olmalı.")


# ---------------------------------------------------------------- users ------

@pytest.mark.parametrize("field,value", [("full_name", "x" * 101), ("phone", "5" * 21),
                                         ("email", "x" * 250 + "@test.co")])
def test_register_limits(client, field, value):  # noqa: F811
    form = {"full_name": "Limit Kişi", "email": "limit@pytest.test", "phone": "0555", field: value}
    response = client.post("/register", data={**form, "password": "pw", "confirm_password": "pw"})
    assert_rejected(response, form, "karakter olabilir")
    assert row("users", "email", form["email"]) == []


@pytest.mark.parametrize("field,value", [("full_name", "x" * 101), ("phone", "5" * 21)])
def test_profile_limits(client, make_user, field, value):  # noqa: F811
    user = make_user()
    login(client, user["user_id"])
    before = row("users", "user_id", user["user_id"])
    form = {"full_name": "Limit Kişi", "phone": "0555", field: value}
    assert_rejected(client.post("/profile/edit", data=form), form, "karakter olabilir")
    assert_nul_page(client.post("/profile/edit", data={**form, field: NUL}))
    assert row("users", "user_id", user["user_id"]) == before


@pytest.mark.parametrize("field,value", [("display_name", "x" * 101), ("contact_email", "x" * 250 + "@test.co"),
                                         ("website", "https://" + "x" * 250), ("contact_email", "ali@test")])
def test_organizer_profile_limits(client, make_user, make_profile, field, value):  # noqa: F811
    user = make_user()
    login(client, user["user_id"])
    form = {"display_name": "Limit Org", "bio": "Kısa tanıtım", "contact_email": "a@pytest.test",
            "website": "https://pytest.test", field: value}
    assert_rejected(client.post("/organizers/apply", data=form), form)
    assert row("organizer_profile", "organizer_id", user["user_id"]) == []

    make_profile(user["user_id"])
    before = row("organizer_profile", "organizer_id", user["user_id"])
    assert_rejected(client.post("/organizers/me/edit", data=form), form)
    assert row("organizer_profile", "organizer_id", user["user_id"]) == before


# ---------------------------------------------------------------- NUL, ids ---

def test_nul_in_other_fields_and_searches(client, organizer, event):  # noqa: F811
    event_url = f"/events/{event['event_id']}"
    for url in ("/venues", f"{event_url}/attendees"):
        assert_nul_page(client.get(url, query_string={"q": NUL}))
    assert_nul_page(client.get("/venues", query_string={"city": NUL}))
    assert_nul_page(client.post(f"{event_url}/attendees/check-in", data={"ticket_code": NUL}))
    assert_nul_page(client.post("/orders/1/tickets/1/rename", data={"attendee_name": NUL}))
    assert_nul_page(client.post("/login", data={"email": NUL, "password": "x"}))
    assert client.get("/tickets/available", query_string={"q": NUL}).status_code == 200


def test_nul_in_admin_search(client, make_user):  # noqa: F811
    login(client, make_user(role="admin")["user_id"])
    assert_nul_page(client.get("/admin/users", query_string={"q": NUL}))


@pytest.mark.parametrize("number", [TOO_BIG, "9" * 25])
def test_large_ids_in_the_url(client, organizer, number):  # noqa: F811
    for url in (f"/events/{number}", f"/venues/{number}/edit", f"/organizers/{number}", f"/orders/{number}"):
        assert client.get(url).status_code == 404


@pytest.mark.parametrize("text", [None, "", "x", "0", "-1", TOO_BIG, "9" * 5000])
def test_parse_id_rejects(text):
    with pytest.raises(ValueError):
        parse_id(text)


def test_data_error_safety_net(client, monkeypatch):  # noqa: F811
    """A value no check knows about still gives a 400 page."""
    def refuse(*_args, **_kwargs):
        raise psycopg.errors.NumericValueOutOfRange("too large")

    monkeypatch.setattr("routes.events.list_events", refuse)
    monkeypatch.setitem(app.config, "TESTING", False)
    response = client.get("/events")
    assert response.status_code == 400
    assert "Gönderdiğin bilgi geçersiz" in response.get_data(as_text=True)
