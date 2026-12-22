"""Small problems found by using the site like a visitor."""
import re

import pytest
from conftest import run_sql
from test_app_flows import admin, buyer, client, org  # noqa: F401
from test_nagehan_tickets_venues import login, make_event  # noqa: F401


@pytest.mark.parametrize("city", ["istanbul", "ISTANBUL", "İSTANBUL", "İstanbul"])
def test_venue_filter_ignores_letter_case(client, admin, city):  # noqa: F811
    login(client, admin)
    count = run_sql("SELECT count(*) FROM venue WHERE city = 'İstanbul'")[0][0]
    html = client.get("/venues", query_string={"city": city}).get_data(as_text=True)
    assert len(set(re.findall(r"/venues/(\d+)/edit", html))) == min(count, 50) > 0


def test_a_bad_phone_is_named_and_the_form_keeps_its_text(client, buyer):  # noqa: F811
    form = {"full_name": "Yeni İsim", "phone": "abc"}
    login(client, buyer)
    html = client.post("/profile/edit", data=form).get_data(as_text=True)
    assert "Telefon geçersiz" in html and 'value="Yeni İsim"' in html

    client.post("/logout")
    form |= {"email": "telefon@pytest.test", "password": "Uzunsifre1!", "confirm_password": "Uzunsifre1!"}
    assert "telefonu kontrol et" in client.post("/register", data=form).get_data(as_text=True)


def test_only_a_suspended_organizer_is_told_that_the_door_check_is_open(client, org):  # noqa: F811
    login(client, org)
    for role, shown in (("organizer", True), ("user", False)):
        run_sql("UPDATE organizer_profile SET status = 'suspended' WHERE organizer_id = %(o)s AND status = 'verified'",
                {"o": org})
        run_sql("UPDATE users SET role = %(r)s WHERE user_id = %(o)s", {"r": role, "o": org})
        html = client.get("/organizers/me").get_data(as_text=True)
        assert "Profilin askıda" in html
        assert ("kapıda bilet kontrolü açık" in html) is shown


def test_going_back_is_not_called_cancel(client, org, make_event):  # noqa: F811
    event_id, _ = make_event(org)
    login(client, org)
    html = client.get(f"/organizer/events/{event_id}/edit").get_data(as_text=True)
    assert re.search(r"<a [^>]*>Vazgeç</a>", html) and "İptal et</a>" not in html
