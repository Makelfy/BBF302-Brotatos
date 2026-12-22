"""FR-15: /admin/users page and actions (routes/admin_users.py)."""
import pytest
from conftest import run_sql

from app import app


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


def login(client, user_id: int | None) -> None:
    with client.session_transaction() as s:
        if user_id is None:
            s.pop("user_id", None)
        else:
            s["user_id"] = user_id


def flashes(client) -> list[tuple[str, str]]:
    with client.session_transaction() as s:
        return list(s.get("_flashes", []))


def role_of(user_id: int) -> str:
    return run_sql("SELECT role FROM users WHERE user_id = %(id)s", {"id": user_id})[0][0]


def test_access_control(client, make_user, make_profile):
    login(client, None)
    resp = client.get("/admin/users")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]

    user = make_user()
    login(client, user["user_id"])
    assert client.get("/admin/users").status_code == 403

    organizer = make_user(role="organizer")
    make_profile(organizer["user_id"])
    login(client, organizer["user_id"])
    assert client.get("/admin/users").status_code == 403
    assert client.post(f"/admin/users/{user['user_id']}/deactivate").status_code == 403

    admin = make_user(role="admin")
    login(client, admin["user_id"])
    resp = client.get("/admin/users?q=admin@brotatos.test")
    assert resp.status_code == 200
    assert b"admin@brotatos.test" in resp.data


def test_filters_and_paging(client, make_user):
    admin = make_user(role="admin")
    inactive = make_user(active=False)
    login(client, admin["user_id"])

    page = client.get("/admin/users?role=admin").get_data(as_text=True)
    # The navbar user switcher lists demo accounts too, so look at table cells only.
    assert "<td>admin@brotatos.test</td>" in page and "<td>user@brotatos.test</td>" not in page

    page = client.get(f"/admin/users?status=inactive&q={inactive['email']}").get_data(as_text=True)
    assert f"<td>{inactive['email']}</td>" in page

    assert client.get("/admin/users?page=2").status_code == 200
    assert client.get("/admin/users?page=abc").status_code == 200
    assert client.get("/admin/users?page=-5&role=nonsense&status=maybe").status_code == 200
    assert "Bu filtrelerle eşleşen kullanıcı bulunamadı" in client.get("/admin/users?q=zzzz-no-such-user").get_data(as_text=True)


def test_role_change_flow(client, make_user):
    admin = make_user(role="admin")
    target = make_user()
    login(client, admin["user_id"])

    resp = client.post(f"/admin/users/{target['user_id']}/role",
                       data={"role": "admin", "q": target["email"], "role_filter": "", "status": "", "page": "1"})
    assert resp.status_code == 302
    assert "/admin/users" in resp.headers["Location"] and "q=" in resp.headers["Location"]
    assert role_of(target["user_id"]) == "admin"
    assert any(cat == "success" for cat, _ in flashes(client))

    page = client.get(f"/admin/users?q={admin['email']}").get_data(as_text=True)
    assert f"/admin/users/{admin['user_id']}/role" not in page
    assert "(sen)" in page


def test_tampered_inputs(client, make_user):
    admin = make_user(role="admin")
    target = make_user()
    login(client, admin["user_id"])

    for url, data in [
        ("/admin/users/999999999/role", {"role": "user"}),
        (f"/admin/users/{target['user_id']}/role", {"role": "superadmin"}),
        (f"/admin/users/{target['user_id']}/role", {}),
        ("/admin/users/999999999/deactivate", {}),
        ("/admin/users/999999999/delete", {}),
        (f"/admin/users/{admin['user_id']}/deactivate", {}),
    ]:
        resp = client.post(url, data=data)
        assert resp.status_code == 302, url
        assert any(cat == "error" for cat, _ in flashes(client)), url
        login(client, admin["user_id"])  # reset flashes
    assert role_of(target["user_id"]) == "user"


def test_deactivated_user_logged_out(client, make_user):
    admin = make_user(role="admin")
    user = make_user()
    other = app.test_client()
    login(other, user["user_id"])
    assert other.get("/profile").status_code == 200

    login(client, admin["user_id"])
    assert client.post(f"/admin/users/{user['user_id']}/deactivate").status_code == 302

    resp = other.get("/profile")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]

    assert client.post(f"/admin/users/{user['user_id']}/activate").status_code == 302
    assert run_sql("SELECT is_active FROM users WHERE user_id = %(id)s", {"id": user["user_id"]})[0][0] is True


def test_delete_vs_deactivate_message(client, make_user):
    admin = make_user(role="admin")
    login(client, admin["user_id"])

    fan = make_user()
    event_id = run_sql("SELECT event_id FROM event WHERE status = 'published' LIMIT 1")[0][0]
    run_sql("INSERT INTO favorite (user_id, event_id) VALUES (%(u)s, %(e)s)", {"u": fan["user_id"], "e": event_id})
    client.post(f"/admin/users/{fan['user_id']}/delete")
    assert any("Kullanıcı silindi." in msg for _, msg in flashes(client))
    assert run_sql("SELECT 1 FROM favorite WHERE user_id = %(id)s", {"id": fan["user_id"]}) == []

    buyer = run_sql("""SELECT u.user_id FROM users u WHERE u.role = 'user' AND u.is_active
                       AND EXISTS (SELECT 1 FROM ticket_order o WHERE o.user_id = u.user_id) LIMIT 1""")[0][0]
    login(client, admin["user_id"])
    try:
        client.post(f"/admin/users/{buyer}/delete")
        assert any("hesap silinmedi, pasife alındı" in msg for _, msg in flashes(client))
        login(client, admin["user_id"])
        client.post(f"/admin/users/{buyer}/delete")
        assert any("hesabı zaten pasif" in msg for _, msg in flashes(client))
    finally:
        run_sql("UPDATE users SET is_active = TRUE WHERE user_id = %(id)s", {"id": buyer})
