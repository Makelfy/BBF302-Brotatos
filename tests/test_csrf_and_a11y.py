"""NFR-02 CSRF protection and NFR-03 accessibility markup."""
import re
from pathlib import Path

import pytest
from conftest import run_sql

from app import app

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
TOKEN = re.compile(r'name="csrf_token" value="([^"]+)"')


@pytest.fixture
def client():
    app.config.update(TESTING=True, CSRF_ENABLED=True)
    return app.test_client()


def test_post_without_or_with_wrong_token_is_rejected(client, make_user):
    user = make_user()
    with client.session_transaction() as s:
        s["user_id"] = user["user_id"]
    assert client.post("/profile/edit", data={"full_name": "Forged"}).status_code == 403  # no token yet
    client.get("/profile")
    for data in ({"full_name": "Forged"}, {"full_name": "Forged", "csrf_token": "wrong-ğ"}):
        resp = client.post("/profile/edit", data=data)
        assert resp.status_code == 403
        assert "Formun süresi dolmuş" in resp.get_data(as_text=True)
    name = run_sql("SELECT full_name FROM users WHERE user_id = %(u)s", {"u": user["user_id"]})[0][0]
    assert name == user["full_name"]


def test_post_with_the_page_token_works(client, make_user):
    user = make_user()
    with client.session_transaction() as s:
        s["user_id"] = user["user_id"]
    token = TOKEN.search(client.get("/profile").get_data(as_text=True))[1]
    resp = client.post("/profile/edit", data={"full_name": "Real Change", "csrf_token": token})
    assert resp.status_code == 302
    assert run_sql("SELECT full_name FROM users WHERE user_id = %(u)s",
                   {"u": user["user_id"]}) == [("Real Change",)]


def test_login_with_token_starts_a_new_session_token(client):
    old = TOKEN.search(client.get("/login").get_data(as_text=True))[1]
    resp = client.post("/login", data={"email": "user@brotatos.test", "password": "Brotatos123!",
                                       "csrf_token": old})
    assert resp.status_code == 302
    assert TOKEN.search(client.get("/profile").get_data(as_text=True))[1] != old


def test_every_post_form_has_a_token():
    for path in TEMPLATES.rglob("*.html"):
        html = path.read_text(encoding="utf-8")
        for form in re.finditer(r'<form\b[^>]*method="post"[^>]*>(.{0,40})', html, re.S | re.I):
            assert "csrf_field()" in form[1], f"{path.name}: {form[0][:120]}"


def test_page_language_skip_link_and_flash_roles(client):
    page = client.get("/profile", follow_redirects=True).get_data(as_text=True)
    assert '<html lang="tr">' in page and 'href="#main-content"' in page
    assert re.search(r'class="flash flash-error" role="alert"', page)
    token = TOKEN.search(page)[1]
    page = client.post("/logout", data={"csrf_token": token}, follow_redirects=True).get_data(as_text=True)
    assert re.search(r'class="flash flash-info" role="status"', page)
    css = client.get("/static/brotatos.css").get_data(as_text=True)
    assert "prefers-reduced-motion: reduce" in css


def test_every_page_carries_the_brotatos_name(client):
    for path in ("/", "/login", "/register", "/events", "/organizers", "/tickets/available", "/no-such-page"):
        html = client.get(path).get_data(as_text=True)
        title = html.split("<title>")[1].split("</title>")[0]
        assert "Brotatos" in title, path
        assert "yerel." not in html, path
