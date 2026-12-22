"""Unexpected errors: Turkish 409 / 500 pages, a log entry, and no exception text for the visitor."""
import logging

import psycopg
import pytest

import app as app_module
from app import app
from conftest import run_sql
from routes import events as events_module

SECRET = "secret-database-detail"


def fail(*_args, **_kwargs):
    raise psycopg.OperationalError(SECRET)


@pytest.fixture
def client(monkeypatch):
    # With TESTING, Flask passes errors to the test; show the error page as in production.
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "PROPAGATE_EXCEPTIONS", False)
    return app.test_client()


def test_unexpected_error_page(client, monkeypatch, caplog):
    monkeypatch.setattr(events_module, "list_events", fail)
    resp = client.get("/events")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 500
    assert "<h1>Beklenmeyen bir hata oluştu</h1>" in html and "Bir şeyler ters gitti" in html
    assert SECRET not in html and SECRET in caplog.text


def test_integrity_error_page(client, monkeypatch, caplog):
    def duplicate_email(**_kwargs):  # a real constraint violation, with the text of PostgreSQL
        run_sql("""INSERT INTO users (email, password_hash, full_name)
                   SELECT email, 'x', 'Pytest' FROM users LIMIT 1""")

    monkeypatch.setattr(events_module, "list_events", duplicate_email)
    resp = client.get("/events")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 409
    assert "<h1>İşlem tamamlanamadı</h1>" in html
    assert "Bu işlem veritabanı kurallarına uymuyor" in html
    assert "duplicate key" not in html and "duplicate key" in caplog.text


def test_failed_user_lookup_is_logged_and_visitor_is_a_guest(client, monkeypatch, caplog):
    with client.session_transaction() as s:
        s["user_id"] = 1
    monkeypatch.setattr(app_module, "get_user", fail)
    resp = client.get("/events")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200 and "Giriş yap" in html
    assert SECRET not in html and SECRET in caplog.text


def test_home_logs_a_database_error(client, monkeypatch, caplog):
    monkeypatch.setattr(app_module, "get_connection", fail)
    resp = client.get("/")
    assert resp.status_code == 200
    assert SECRET not in resp.get_data(as_text=True) and SECRET in caplog.text


def test_failed_event_completion_is_logged(client, monkeypatch, caplog):
    monkeypatch.setattr(events_module, "_last_completion_sync", float("-inf"))
    monkeypatch.setattr(events_module, "complete_ended_events", fail)
    resp = client.get("/events")
    assert resp.status_code == 200 and SECRET not in resp.get_data(as_text=True)
    assert any(r.levelno == logging.ERROR and "complete_ended_events" in r.message for r in caplog.records)
