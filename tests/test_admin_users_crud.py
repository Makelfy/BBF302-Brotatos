"""FR-15: admin user queries in crud/admin_users.py."""
import threading

from conftest import run_sql

from crud import admin_users as au


def _active_admin_count() -> int:
    return run_sql("SELECT count(*) FROM users WHERE role = 'admin' AND is_active")[0][0]


def test_list_has_order_count_and_filters():
    user_id, email, orders = run_sql("""
        SELECT u.user_id, u.email, count(o.order_id)
        FROM users u JOIN ticket_order o ON o.user_id = u.user_id
        GROUP BY u.user_id ORDER BY count(o.order_id) DESC LIMIT 1
    """)[0]
    rows = au.list_users_admin(search=email, role=None, is_active=None)
    assert [r["user_id"] for r in rows] == [user_id]
    assert rows[0]["order_count"] == orders

    admins = au.list_users_admin(search=None, role="admin", is_active=None)
    assert admins and all(r["role"] == "admin" for r in admins)

    inactive = au.list_users_admin(search=None, role=None, is_active=False, limit=500)
    assert inactive and all(r["is_active"] is False for r in inactive)
    assert au.count_users_admin(None, None, False) == len(inactive)


def test_search_literal_and_turkish(make_user):
    user = make_user(full_name="Işıl İnce Pytest")
    assert au.list_users_admin(search="%", role=None, is_active=None) == []
    assert au.list_users_admin(search="_", role=None, is_active=None) == []
    for query in ("IŞIL İNCE", "ışıl ince"):
        ids = [r["user_id"] for r in au.list_users_admin(search=query, role=None, is_active=None)]
        assert user["user_id"] in ids, query


def test_user_summary_counts():
    total, active = run_sql("SELECT count(*), count(*) FILTER (WHERE is_active) FROM users")[0]
    orders = run_sql("SELECT count(*) FROM ticket_order")[0][0]
    assert au.user_summary() == {"total": total, "active": active, "orders": orders}


def test_change_role_rules(make_user, make_profile):
    admin = make_user(role="admin")
    plain = make_user()
    pending = make_user()
    make_profile(pending["user_id"], status="pending")
    verified = make_user()
    make_profile(verified["user_id"], status="verified")

    assert au.change_role(admin["user_id"], "user", admin["user_id"]) == "self"
    assert au.change_role(plain["user_id"], "superadmin", admin["user_id"]) == "invalid_role"
    assert au.change_role(plain["user_id"], "organizer", admin["user_id"]) == "not_verified"
    assert au.change_role(pending["user_id"], "organizer", admin["user_id"]) == "not_verified"
    assert au.change_role(verified["user_id"], "organizer", admin["user_id"]) == "ok"
    assert run_sql("SELECT role FROM users WHERE user_id = %(id)s", {"id": verified["user_id"]})[0][0] == "organizer"
    assert au.change_role(verified["user_id"], "organizer", admin["user_id"]) == "unchanged"
    assert au.change_role(plain["user_id"], "admin", admin["user_id"]) == "ok"
    assert au.change_role(999_999_999, "user", admin["user_id"]) == "not_found"


def test_last_admin_rules(only_admins, make_user):
    # With one active admin, the only account allowed to act is that admin, and it
    # cannot act on itself; a deactivated or demoted admin is refused.
    (last,) = only_admins(1)
    former = make_user(role="admin", active=False)
    assert au.change_role(last["user_id"], "user", last["user_id"]) == "self"
    assert au.set_active(last["user_id"], False, last["user_id"]) == "self"
    assert au.change_role(last["user_id"], "user", former["user_id"]) == "forbidden"
    assert au.set_active(last["user_id"], False, former["user_id"]) == "forbidden"
    assert au.delete_user(last["user_id"], former["user_id"]) == "admin_target"
    assert _active_admin_count() == 1


def test_last_admin_concurrent(only_admins):
    a, b = only_admins(2)
    barrier = threading.Barrier(2)
    results: dict[str, str] = {}

    def demote(target: dict, actor: dict, key: str) -> None:
        barrier.wait()
        results[key] = au.change_role(target["user_id"], "user", actor["user_id"])

    threads = [
        threading.Thread(target=demote, args=(a, b, "a")),
        threading.Thread(target=demote, args=(b, a, "b")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results.values()).count("ok") == 1, results
    assert _active_admin_count() >= 1


def test_set_active_and_delete(make_user):
    admin = make_user(role="admin")
    user = make_user()
    assert au.set_active(user["user_id"], False, admin["user_id"]) == "ok"
    assert au.set_active(user["user_id"], False, admin["user_id"]) == "unchanged"
    assert au.set_active(user["user_id"], True, admin["user_id"]) == "ok"
    assert au.set_active(admin["user_id"], False, admin["user_id"]) == "self"
    assert au.set_active(999_999_999, False, admin["user_id"]) == "not_found"

    event_id = run_sql("SELECT event_id FROM event WHERE status = 'published' LIMIT 1")[0][0]
    run_sql("INSERT INTO favorite (user_id, event_id) VALUES (%(u)s, %(e)s)", {"u": user["user_id"], "e": event_id})
    assert au.delete_user(user["user_id"], admin["user_id"]) == "deleted"
    assert run_sql("SELECT 1 FROM users WHERE user_id = %(id)s", {"id": user["user_id"]}) == []
    assert au.delete_user(admin["user_id"], admin["user_id"]) == "self"

    buyer = run_sql("""SELECT u.user_id FROM users u WHERE u.role = 'user' AND u.is_active
                       AND EXISTS (SELECT 1 FROM ticket_order o WHERE o.user_id = u.user_id) LIMIT 1""")[0][0]
    try:
        assert au.delete_user(buyer, admin["user_id"]) == "deactivated"
        assert run_sql("SELECT is_active FROM users WHERE user_id = %(id)s", {"id": buyer})[0][0] is False
    finally:
        run_sql("UPDATE users SET is_active = TRUE WHERE user_id = %(id)s", {"id": buyer})
