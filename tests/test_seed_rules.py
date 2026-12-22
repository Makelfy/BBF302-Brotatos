"""Seed data obeys the database rules: no two events overlap at one venue, and
python -m seed.fix_overlaps repairs a database that was filled before this rule."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from conftest import run_sql

from db import get_connection
from seed import fix_overlaps as fix
from seed.event import is_free, overlaps, separate_overlaps, weeks_to_free_slot
from seed.ticket_order import DEMO_USER_EMAIL, HOLD, build_orders

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
HOUR, DAY, WEEK = timedelta(hours=1), timedelta(days=1), timedelta(weeks=1)


def event_row(start, hours=2, status="published", venue_id=1, title="Konser"):
    return {"organizer_id": 1, "venue_id": venue_id, "title": title, "status": status,
            "start_datetime": start, "end_datetime": start + hours * HOUR,
            "created_at": min(start, NOW) - 20 * DAY}


# ------------------------------------------------------------ pure logic ----

def test_events_may_touch_but_not_overlap():
    assert not overlaps(NOW, NOW + HOUR, NOW + HOUR, NOW + 2 * HOUR)
    assert overlaps(NOW, NOW + 2 * HOUR, NOW + HOUR, NOW + 3 * HOUR)
    assert overlaps(NOW, NOW + 3 * HOUR, NOW + HOUR, NOW + 2 * HOUR)
    assert is_free(NOW, NOW + HOUR, [])


def test_weeks_to_free_slot():
    slot = (NOW, NOW + HOUR)
    assert weeks_to_free_slot(*slot, []) == 0
    assert weeks_to_free_slot(*slot, [slot]) == 1
    assert weeks_to_free_slot(*slot, [(NOW, NOW + 10 * DAY)]) == 2
    assert weeks_to_free_slot(*slot, [slot], step=-1) == -1
    assert weeks_to_free_slot(*slot, [slot], latest=NOW + DAY) is None
    assert weeks_to_free_slot(*slot, [slot], step=-1, earliest=NOW - DAY) is None
    assert weeks_to_free_slot(*slot, [(NOW, NOW + 60 * DAY)], max_weeks=3) is None


def test_later_upcoming_event_moves_by_whole_weeks():
    first, second = event_row(NOW + DAY), event_row(NOW + DAY + HOUR, status="draft")
    elsewhere = event_row(NOW + DAY, venue_id=2)
    cancelled = event_row(NOW + DAY, status="cancelled")
    separate_overlaps([second, first, elsewhere, cancelled], {1: NOW - 300 * DAY}, NOW)
    assert first["start_datetime"] == elsewhere["start_datetime"] == cancelled["start_datetime"] == NOW + DAY
    assert second["start_datetime"] == NOW + DAY + HOUR + WEEK
    assert second["end_datetime"] - second["start_datetime"] == 2 * HOUR


def test_past_events_stay_in_the_past_and_after_the_verification():
    ready = NOW - 60 * DAY
    old = [event_row(NOW - 30 * DAY, status="completed") for _ in range(2)]
    recent = [event_row(NOW - 2 * DAY, status="completed") for _ in range(2)]
    separate_overlaps(old + recent, {1: ready}, NOW)
    assert old[1]["start_datetime"] == NOW - 30 * DAY + WEEK
    assert recent[1]["start_datetime"] < NOW - 2 * DAY  # a week later would be in the future
    for row in old + recent:
        assert ready < row["created_at"] < row["start_datetime"] < row["end_datetime"] < NOW
    rows = sorted(old + recent, key=lambda r: r["start_datetime"])
    assert all(a["end_datetime"] <= b["start_datetime"] for a, b in zip(rows, rows[1:]))


def test_festival_title_follows_the_year():
    start = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
    rows = [event_row(start, title="Moda Kış Festivali 2026") for _ in range(2)]
    separate_overlaps(rows, {1: NOW - 300 * DAY}, NOW)
    assert [r["title"] for r in rows] == ["Moda Kış Festivali 2026", "Moda Kış Festivali 2027"]


def test_only_young_orders_are_pending():
    import random

    from faker import Faker

    users = [(1, DEMO_USER_EMAIL, "Demo User", NOW - 300 * DAY), (2, "a@b.test", "Ada", NOW - 300 * DAY)]
    events = [{"status": "published", "start": NOW + 30 * DAY, "categories": [
        {"id": 1, "price": 100, "quota": 100_000, "sales_start": NOW - DAY, "sales_end": NOW + 29 * DAY}]}]
    orders = build_orders(Faker(), random.Random(1), users, events, now=NOW)
    pending = [(o, t) for o, t in orders if o["status"] == "pending"]
    assert any(o["user_id"] == 1 for o, _ in pending)
    assert all(NOW - o["created_at"] < HOLD for o, _ in pending)
    for order, tickets in orders:
        cancelled = {t["status"] == "cancelled" for t in tickets}
        assert cancelled == {order["status"] in ("refunded", "cancelled")}
        if order["paid_at"]:
            assert order["created_at"] <= order["paid_at"] <= (order["refunded_at"] or NOW) <= NOW


def plan_event(event_id, start, hours=2, status="published"):
    return {"event_id": event_id, "venue_id": 1, "status": status, "start": start, "end": start + hours * HOUR}


def test_plan_counts_past_pairs_and_leaves_started_events():
    events = [
        plan_event(1, NOW - 9 * DAY, status="completed"), plan_event(2, NOW - 9 * DAY, status="completed"),
        plan_event(3, NOW - HOUR, hours=48), plan_event(4, NOW + HOUR),  # 3 has started
        plan_event(5, NOW + HOUR, status="draft"),
    ]
    moves, stuck, past_pairs = fix.plan_moves(events, NOW)
    assert [(e["event_id"], weeks) for e, weeks in moves] == [(4, 1), (5, 2)]
    assert (stuck, past_pairs) == ([], 1)


def test_plan_reports_events_without_a_free_week():
    events = [plan_event(1, NOW + HOUR, hours=24 * 7 * 20), plan_event(2, NOW + DAY)]
    moves, stuck, _ = fix.plan_moves(events, NOW)
    assert moves == [] and [e["event_id"] for e in stuck] == [2]


# --------------------------------------------------------------- database ----

@pytest.fixture
def overlapping(make_user, make_profile):
    """A published event and two drafts at the same venue and time, the last draft with a
    paid ticket. Everything runs in one transaction that is rolled back after the test,
    so events of the seed that --apply would move are restored too."""
    organizer = make_user(role="organizer")["user_id"]
    make_profile(organizer)
    buyer = make_user()["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            tag = uuid.uuid4().hex[:12]
            cur.execute("""INSERT INTO venue (name, address, district, city, capacity)
                           VALUES (%s, 'x', 'x', 'x', 100) RETURNING venue_id""", (f"Pytest {tag}",))
            venue_id = cur.fetchone()[0]
            cur.execute("SELECT min(category_id) FROM category")
            category_id = cur.fetchone()[0]
            start = datetime.now(timezone.utc).replace(microsecond=0) + 10 * DAY
            events = []
            for i, status in enumerate(["published", "draft", "draft"]):
                cur.execute("""INSERT INTO event (organizer_id, venue_id, category_id, title,
                                                  start_datetime, end_datetime, status)
                               VALUES (%s, %s, %s, 'Pytest', %s, %s, %s) RETURNING event_id""",
                            (organizer, venue_id, category_id, start + i * HOUR, start + (i + 3) * HOUR, status))
                events.append(cur.fetchone()[0])
                cur.execute("""INSERT INTO ticket_category (event_id, name, price, quota, sales_start, sales_end)
                               VALUES (%s, 'Standard', 10, 5, now() - interval '1 day', %s)
                               RETURNING ticket_category_id""", (events[-1], start + i * HOUR))
                ticket_category_id = cur.fetchone()[0]
            cur.execute("""INSERT INTO ticket_order (user_id, status, payment_method, paid_at)
                           VALUES (%s, 'paid', 'wallet', now()) RETURNING order_id""", (buyer,))
            cur.execute("""INSERT INTO ticket (order_id, ticket_category_id, ticket_code, price_paid, user_name)
                           VALUES (%s, %s, %s, 10, 'Pytest')""", (cur.fetchone()[0], ticket_category_id, tag))
            yield cur, events, start
    finally:
        conn.rollback()
        conn.close()


def dates(cur, events):
    cur.execute("""SELECT e.start_datetime, e.end_datetime, tc.sales_end
                   FROM event e JOIN ticket_category tc USING (event_id)
                   WHERE event_id = ANY(%s) ORDER BY event_id""", (events,))
    return cur.fetchall()


def test_dry_run_changes_nothing(overlapping, capsys):
    cur, events, start = overlapping
    before = dates(cur, events)
    moves, _, _ = fix.fix_overlaps(cur)
    assert {e["event_id"]: weeks for e, weeks in moves if e["event_id"] in events} == {events[1]: 1, events[2]: 2}
    assert dates(cur, events) == before
    line = next(x for x in capsys.readouterr().out.splitlines() if x.split()[1] == str(events[2]))
    assert "1 tickets sold" in line and "(+2 weeks)" in line


def test_apply_separates_the_events_and_a_second_run_does_nothing(overlapping):
    cur, events, start = overlapping
    fix.fix_overlaps(cur, apply=True)
    after = dates(cur, events)
    assert [row[0] for row in after] == [start, start + HOUR + WEEK, start + 2 * HOUR + 2 * WEEK]
    assert all(end - begin == 3 * HOUR and sales_end == begin for begin, end, sales_end in after)

    moves, _, _ = fix.fix_overlaps(cur, apply=True)
    assert moves == []
    assert dates(cur, events) == after


def test_command_is_a_dry_run_by_default(capsys):
    sql = "SELECT md5(string_agg(event_id || start_datetime::text, ',' ORDER BY event_id)) FROM event"
    before = run_sql(sql)
    fix.main([])
    assert "Dry run, nothing was written" in capsys.readouterr().out
    assert run_sql(sql) == before
