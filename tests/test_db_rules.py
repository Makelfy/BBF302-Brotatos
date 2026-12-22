"""Rules that the database itself enforces (sql/rules.sql and the constraints in sql/tables).

Every test sends plain SQL, without the application code, and checks which rule refused it.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from conftest import run_sql
from test_nagehan_tickets_venues import add_category, make_event  # noqa: F401  (fixture)

import db
from crud import event as events
from crud import ticket_order
from crud.organizer_profile import approve_organizer, reject_organizer

NOW = datetime.now(timezone.utc)


def refused(rule: str, sql: str, params: dict | None = None) -> None:
    """The statement must fail because of this rule."""
    with pytest.raises(psycopg.errors.IntegrityError) as exc:
        run_sql(sql, params)
    assert exc.value.diag.constraint_name == rule


@pytest.fixture
def org(make_user, make_profile):
    user_id = make_user(role="organizer")["user_id"]
    make_profile(user_id)
    return user_id


@pytest.fixture
def buyer(make_user):
    return make_user()["user_id"]


@pytest.fixture
def sale(org, buyer, make_event):  # noqa: F811
    """An event with one category (quota 3) and an unpaid order with one ticket."""
    event_id, venue_id = make_event(org, capacity=100)
    category_id = add_category(event_id, quota=3)
    order_id = ticket_order.buy_tickets(buyer, event_id, {category_id: 1})
    ticket_id = run_sql("SELECT ticket_id FROM ticket WHERE order_id = %(o)s", {"o": order_id})[0][0]
    return {"event": event_id, "venue": venue_id, "category": category_id, "order": order_id,
            "ticket": ticket_id, "buyer": buyer, "org": org}


def pay(sale: dict) -> None:
    assert ticket_order.pay_order(sale["order"], sale["buyer"], "wallet")


ADD_TICKET = """
    INSERT INTO ticket (order_id, ticket_category_id, ticket_code, price_paid, user_name)
    VALUES (%(order)s, %(category)s, substr(md5(random()::text), 1, 16), 100, 'Test')
"""
SET_ORDER = "UPDATE ticket_order SET status = %(s)s WHERE order_id = %(order)s"
SET_EVENT = "UPDATE event SET status = %(s)s WHERE event_id = %(event)s"
SET_TICKET = """UPDATE ticket SET status = %(s)s::varchar, checked_in_at = CASE WHEN %(s)s::varchar = 'used' THEN now() END
                WHERE ticket_id = %(ticket)s"""


# ---------------------------------------------------------------- status changes

@pytest.mark.parametrize("old,new", [
    ("published", "draft"), ("cancelled", "published"), ("cancelled", "draft")])
def test_event_status_flow(org, make_event, old, new):  # noqa: F811
    event_id, _ = make_event(org, status=old)
    refused("event_status_flow", "UPDATE event SET status = %(s)s WHERE event_id = %(e)s", {"s": new, "e": event_id})


def test_order_and_ticket_status_flow(sale):
    refused("ticket_order_status_flow", """UPDATE ticket_order SET status = 'refunded', payment_method = 'wallet',
            paid_at = now(), refunded_at = now() WHERE order_id = %(order)s""", sale)
    run_sql(SET_ORDER, sale | {"s": "cancelled"})
    refused("ticket_order_status_flow", """UPDATE ticket_order SET status = 'paid', payment_method = 'wallet',
            paid_at = now() WHERE order_id = %(order)s""", sale)


def test_check_in_cannot_be_undone(sale):
    pay(sale)
    run_sql(SET_TICKET, sale | {"s": "used"})
    refused("ticket_status_flow", SET_TICKET, sale | {"s": "valid"})


def test_profile_status_flow(org):
    refused("organizer_profile_status_flow", """UPDATE organizer_profile SET status = 'pending', verified_at = NULL
            WHERE organizer_id = %(o)s""", {"o": org})


# ---------------------------------------------------------------- organizers

def test_decider_is_another_admin(make_user, make_profile):
    applicant, other, admin = (make_user(role=r)["user_id"] for r in ("admin", "user", "admin"))
    make_profile(applicant, status="pending")
    decide = """UPDATE organizer_profile SET status = 'verified', verified_at = now(), verified_by = %(by)s
                WHERE organizer_id = %(id)s"""
    refused("organizer_profile_decider_admin", decide, {"by": other, "id": applicant})
    refused("organizer_profile_not_self", decide, {"by": applicant, "id": applicant})
    assert not approve_organizer(applicant, applicant)
    assert not reject_organizer(applicant, applicant)
    assert approve_organizer(applicant, admin)


@pytest.mark.parametrize("rule,change", [
    ("organizer_profile_verified_chk", "verified_at = NULL"),
    ("organizer_profile_dates_chk", "verified_at = applied_at - interval '1 day'"),
    ("organizer_profile_decision_chk", "rejection_reason = 'x'"),
    ("organizer_profile_website_format", "website = 'javascript:alert(1)'"),
    ("organizer_profile_email_format", "contact_email = 'a b@c.d'"),
])
def test_profile_columns_agree(org, rule, change):
    refused(rule, f"UPDATE organizer_profile SET {change} WHERE organizer_id = %(o)s", {"o": org})


def test_organizer_role_needs_a_verified_profile(buyer):
    refused("users_organizer_verified", "UPDATE users SET role = 'organizer' WHERE user_id = %(u)s", {"u": buyer})


def test_unapproved_organizer_has_no_followers_or_events(buyer, make_user, make_profile, sale):
    applicant = make_user()["user_id"]
    make_profile(applicant, status="pending")
    refused("follow_organizer_approved", "INSERT INTO follow (user_id, organizer_id) VALUES (%(u)s, %(o)s)",
            {"u": buyer, "o": applicant})
    refused("event_organizer_verified", """INSERT INTO event (organizer_id, venue_id, category_id, title,
            start_datetime, end_datetime) SELECT %(o)s, venue_id, category_id, title, start_datetime, end_datetime
            FROM event WHERE event_id = %(event)s""", sale | {"o": applicant})


@pytest.mark.parametrize("column,value,rule", [
    ("email", "a b@example.com", "users_email_format"), ("email", "a@b", "users_email_format"),
    ("phone", "telefon", "users_phone_format"), ("password_hash", "", "users_password_not_blank")])
def test_user_formats(buyer, column, value, rule):
    refused(rule, f"UPDATE users SET {column} = %(v)s WHERE user_id = %(u)s", {"v": value, "u": buyer})


# ---------------------------------------------------------------- events and venues

def test_no_double_booking(org, make_event):  # noqa: F811
    first, venue_id = make_event(org, start_in=timedelta(days=30))
    second, _ = make_event(org, start_in=timedelta(days=30, hours=1), status="draft")
    move = "UPDATE event SET venue_id = %(v)s WHERE event_id = %(e)s"
    run_sql(move, {"v": venue_id, "e": second})  # a draft may overlap
    refused("event_venue_no_overlap", SET_EVENT, {"s": "published", "event": second})
    with pytest.raises(events.EventUpdateError, match="aynı saatlerde"):
        events.publish_event(second, org)

    # it may start exactly when the first one ends; moving it back is refused.
    category = run_sql("SELECT category_id FROM event WHERE event_id = %(e)s", {"e": second})[0][0]
    end = run_sql("SELECT end_datetime FROM event WHERE event_id = %(e)s", {"e": first})[0][0]
    details = (org, venue_id, category, "Pytest Event", None)
    assert events.update_event(second, *details, end, end + timedelta(hours=1))
    assert events.publish_event(second, org)
    with pytest.raises(events.EventUpdateError, match="aynı saatlerde"):
        events.update_event(second, *details, end - timedelta(minutes=1), end + timedelta(hours=1))

    # a cancelled event frees the venue.
    assert events.cancel_event(first, org)
    assert events.update_event(second, *details, end - timedelta(minutes=1), end + timedelta(hours=1))


def test_two_overlapping_events_published_at_the_same_time(org, make_event):  # noqa: F811
    first, venue_id = make_event(org, start_in=timedelta(days=30), status="draft")
    second, _ = make_event(org, start_in=timedelta(days=30), status="draft")
    run_sql("UPDATE event SET venue_id = %(v)s WHERE event_id = %(e)s", {"v": venue_id, "e": second})
    results: list[str] = []

    def publish(event_id: int) -> None:
        try:
            results.append(str(events.publish_event(event_id, org)))
        except events.EventUpdateError:
            results.append("refused")

    threads = [threading.Thread(target=publish, args=(e,)) for e in (first, second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(results) == ["True", "refused"]


def test_two_events_moved_to_the_same_time_and_venue(org, make_event):  # noqa: F811
    first, venue_id = make_event(org, start_in=timedelta(days=30))
    second, _ = make_event(org, start_in=timedelta(days=40))
    category_id = run_sql("SELECT category_id FROM event WHERE event_id = %(e)s", {"e": first})[0][0]
    for i in range(15):  # without the venue lock some rounds end in a deadlock
        start = datetime.now(timezone.utc) + timedelta(days=100 + i)
        results: list[str] = []
        barrier = threading.Barrier(2)

        def move(event_id: int) -> None:
            barrier.wait()
            try:
                results.append(str(events.update_event(event_id, org, venue_id, category_id, "Test", None,
                                                       start, start + timedelta(hours=1))))
            except events.EventUpdateError:
                results.append("refused")

        threads = [threading.Thread(target=move, args=(e,)) for e in (first, second)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        assert sorted(results) == ["True", "refused"]


def test_event_is_completed_only_after_its_end(sale):
    refused("event_completed_after_end", SET_EVENT, sale | {"s": "completed"})


def test_dates_are_finite(sale):
    refused("event_dates_finite", "UPDATE event SET end_datetime = 'infinity' WHERE event_id = %(event)s", sale)


def test_quota_fits_the_venue(sale, org, make_event):  # noqa: F811
    refused("ticket_category_venue_capacity", "UPDATE ticket_category SET quota = 101 WHERE event_id = %(event)s", sale)
    refused("ticket_category_venue_capacity", """INSERT INTO ticket_category (event_id, name, price, quota, sales_start, sales_end)
            SELECT event_id, 'VIP', 1, 98, sales_start, sales_end FROM ticket_category WHERE event_id = %(event)s""", sale)
    refused("venue_capacity_upcoming", "UPDATE venue SET capacity = 2 WHERE venue_id = %(venue)s", sale)
    _, small = make_event(org, start_in=timedelta(days=30), capacity=2)
    refused("ticket_category_venue_capacity", "UPDATE event SET venue_id = %(small)s WHERE event_id = %(event)s",
            sale | {"small": small})


def test_sales_end_before_the_event(sale):
    refused("ticket_category_sales_before_event", """UPDATE ticket_category SET sales_end = now() + interval '1 day'
            WHERE event_id = %(event)s""", sale)
    refused("ticket_category_sales_before_event", """UPDATE event SET start_datetime = now()
            WHERE event_id = %(event)s""", sale)


def test_names_ignore_letter_case(sale):
    run_sql("UPDATE venue SET name = 'ışık Vip Sahnesi ' || venue_id WHERE venue_id = %(venue)s", sale)
    refused("venue_name_city_lower_uq", """INSERT INTO venue (name, address, district, city, capacity)
            SELECT 'IŞIK VIP SAHNESİ ' || venue_id, address, district, 'ISTANBUL', 5
            FROM venue WHERE venue_id = %(venue)s""", sale)
    refused("ticket_category_event_name_lower_uq", """INSERT INTO ticket_category
            (event_id, name, price, quota, sales_start, sales_end)
            SELECT event_id, upper(name), 1, 1, sales_start, sales_end FROM ticket_category
            WHERE event_id = %(event)s""", sale)


def test_draft_cannot_be_a_favorite(org, buyer, make_event):  # noqa: F811
    draft, _ = make_event(org, status="draft")
    refused("favorite_event_public", "INSERT INTO favorite (user_id, event_id) VALUES (%(u)s, %(e)s)",
            {"u": buyer, "e": draft})


# ---------------------------------------------------------------- orders and tickets

def test_quota_is_never_oversold(sale):
    run_sql(ADD_TICKET, sale)
    run_sql(ADD_TICKET, sale)
    refused("ticket_quota", ADD_TICKET, sale)
    refused("ticket_quota", "UPDATE ticket_category SET quota = 2 WHERE event_id = %(event)s", sale)


def test_last_seats_with_parallel_inserts(sale):
    """Ten connections insert a ticket at the same moment; only the 2 free seats are given."""
    results: list[str] = []

    def insert() -> None:
        try:
            run_sql(ADD_TICKET, sale)
            results.append("ok")
        except psycopg.errors.CheckViolation as exc:
            results.append(exc.diag.constraint_name)

    threads = [threading.Thread(target=insert) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert (results.count("ok"), results.count("ticket_quota")) == (2, 8)


def test_order_limits(sale, org, make_event):  # noqa: F811
    other_event, _ = make_event(org)
    refused("ticket_order_one_event", ADD_TICKET, sale | {"category": add_category(other_event)})
    run_sql("UPDATE ticket_category SET quota = 50 WHERE event_id = %(event)s", sale)
    for _ in range(ticket_order.MAX_TICKETS_PER_ORDER - 1):
        run_sql(ADD_TICKET, sale)
    refused("ticket_order_max_tickets", ADD_TICKET, sale)


def test_concurrent_last_ticket_in_different_categories(sale):
    second = sale | {"category": add_category(sale["event"], name="VIP", quota=20)}
    with db.get_connection() as setup:
        for _ in range(8):
            setup.execute(ADD_TICKET, second)
    with ThreadPoolExecutor(1) as pool, db.get_connection() as other:
        with db.get_connection() as first:
            # Nine tickets are committed. Hold the tenth until the other insert starts.
            first.execute(ADD_TICKET, sale)
            pending = pool.submit(other.execute, ADD_TICKET, second)
            for _ in range(100):
                if pending.done() or first.execute(
                    "SELECT %s = ANY(pg_blocking_pids(%s))",
                    (first.info.backend_pid, other.info.backend_pid),
                ).fetchone()[0]:
                    break
                time.sleep(0.05)
            else:
                pytest.fail("Second insert did not start")
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            pending.result(timeout=10)
        assert exc.value.diag.constraint_name == "ticket_order_max_tickets"
        other.rollback()
    assert run_sql("SELECT count(*) FROM ticket WHERE order_id = %(order)s", sale) == [(10,)]


def test_order_needs_a_ticket(sale):
    refused("ticket_order_has_ticket", "INSERT INTO ticket_order (user_id) VALUES (%(buyer)s)", sale)
    refused("ticket_order_has_ticket", "DELETE FROM ticket WHERE order_id = %(order)s", sale)


def test_unpaid_order_expires_in_the_database_too(sale):
    pay_now = """UPDATE ticket_order SET status = 'paid', payment_method = 'wallet', paid_at = now()
                 WHERE order_id = %(order)s"""
    age = "UPDATE ticket_order SET created_at = now() - make_interval(mins => %(m)s) WHERE order_id = %(order)s"
    run_sql(age, sale | {"m": ticket_order.HOLD_MINUTES})
    refused("ticket_order_payment_time", pay_now, sale)
    run_sql(age, sale | {"m": ticket_order.HOLD_MINUTES - 1})
    run_sql(pay_now, sale)


def test_order_dates_are_in_order(sale):
    pay(sale)
    refused("ticket_order_dates_chk", """UPDATE ticket_order SET paid_at = created_at - interval '1 second'
            WHERE order_id = %(order)s""", sale)
    refused("ticket_order_dates_chk", """UPDATE ticket_order SET status = 'refunded',
            refunded_at = paid_at - interval '1 second' WHERE order_id = %(order)s""", sale)


def test_ticket_status_follows_the_order(sale):
    refused("ticket_matches_order", SET_TICKET, sale | {"s": "used"})       # not paid
    pay(sale)
    refused("ticket_matches_order", SET_TICKET, sale | {"s": "cancelled"})  # without a refund
    run_sql("UPDATE ticket_order SET status = 'refunded', refunded_at = now() WHERE order_id = %(order)s", sale)
    status = "SELECT status FROM ticket WHERE ticket_id = %(ticket)s"
    assert run_sql(status, sale)[0][0] == "cancelled"                       # done by the trigger
    refused("ticket_matches_order", ADD_TICKET, sale)


def test_sales_records_are_kept(sale):
    pay(sale)
    refused("ticket_order_delete_pending", "DELETE FROM ticket_order WHERE order_id = %(order)s", sale)
    refused("ticket_delete_pending", "DELETE FROM ticket WHERE ticket_id = %(ticket)s", sale)
    refused("ticket_purchase_fixed", "UPDATE ticket SET price_paid = 1 WHERE ticket_id = %(ticket)s", sale)
    refused("ticket_order_user_fixed", "UPDATE ticket_order SET user_id = %(org)s WHERE order_id = %(order)s", sale)
    run_sql("UPDATE ticket SET user_name = 'Yeni Ad' WHERE ticket_id = %(ticket)s", sale)


# ---------------------------------------------------------------- set-up

def test_rules_can_be_installed_again():
    count = "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal"
    before = run_sql(count)
    applied, skipped = db.init_db(strict=True)
    assert applied[-1] == "rules.sql" and skipped == []
    assert run_sql(count) == before


def test_every_rule_is_in_the_documentation():
    """er-diagram.md lists each trigger rule by the name that the error message shows."""
    import re
    source = (db.SQL_DIR / "rules.sql").read_text(encoding="utf-8")
    names = set(re.findall(r"(?:rule_violation|forbid)\('(\w+)'", source))
    text = (db.SQL_DIR.parent / "er-diagram.md").read_text(encoding="utf-8")
    assert not {n for n in names if f"`{n}`" not in text}
