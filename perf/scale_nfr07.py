"""NFR-07: fill a separate local database with 10 times the planned seed volume.

Responsible member: Mehmet Furkan Unutan.

The proposal (NFR-07) asks that the system keeps working with 10x the planned
seed data (10,000 accounts, 5,000 events, 60,000 tickets) and that the event
search and organizer sales dashboard queries run in under 300 ms. The team's
seeders (python -m seed) produce realistic data at 1x with fixed counts per
table; changing all of them to take a scale factor would touch every member's
seeder, so this script generates the 10x volume directly with SQL
generate_series instead. Every row satisfies the same CHECK, UNIQUE and FK
constraints as the real data, and also the rules between tables (sql/rules.sql):
no two events overlap at a venue, quotas fit the venue's capacity, tickets fit the
quota, one order belongs to one event, statuses and dates agree with each other.
perf/check_rules_nfr07.sql counts the rows that break one of these rules.

The random numbers are seeded, so every run gives the same rows; only the dates move,
because they are relative to now(). The few pending orders are 0-10 minutes old when
the script ends. The app cancels unpaid orders after 15 minutes, so a database that is
older than that has "expired" pending orders until the app cleans them up.

Usage (never on the shared Neon database; the script refuses to run unless the
database is on this machine and its name contains "perf"):
    createdb brotatos_perf
    DATABASE_URL=postgresql://.../brotatos_perf python -c "import db; db.init_db(strict=True)"
    DATABASE_URL=postgresql://.../brotatos_perf python -m seed category
    DATABASE_URL=postgresql://.../brotatos_perf python -m perf.scale_nfr07
    psql postgresql://.../brotatos_perf -f perf/check_rules_nfr07.sql
"""
from db import get_connection
from perf._guard import require_local_perf_db

TARGETS = {
    "users": 10_000,
    "organizer_profile": 500,
    "venue": 400,
    "event": 5_000,
    "ticket_category": 12_000,
    "ticket_order": 30_000,
    "ticket": 60_000,
    "follow": 25_000,
    "favorite": 40_000,
}

STEPS = [
    # 10,000 users: 5 admins, 500 organizers, the rest regular users; 3% inactive.
    # All registered 510-700 days ago, before the first event was created.
    """
    INSERT INTO users (email, password_hash, full_name, role, is_active, created_at)
    SELECT 'perf' || i || '@perf.test', 'not-a-login-hash', 'Perf User ' || i,
           CASE WHEN i <= 5 THEN 'admin' WHEN i <= 505 THEN 'organizer' ELSE 'user' END,
           random() > 0.03 OR i <= 505,
           now() - (510 + random() * 190) * interval '1 day'
    FROM generate_series(1, 10000) AS i
    """,
    # Every organizer applied on the day they registered; an admin verified them 2 days later.
    """
    WITH adm AS (SELECT array_agg(user_id ORDER BY user_id) AS ids FROM users WHERE role = 'admin')
    INSERT INTO organizer_profile (organizer_id, display_name, status, applied_at,
                                   verified_at, verified_by)
    SELECT u.user_id, 'Perf Organizer ' || u.user_id, 'verified', u.created_at,
           u.created_at + interval '2 days', adm.ids[1 + u.user_id % cardinality(adm.ids)]
    FROM users u, adm
    WHERE u.role = 'organizer'
    ORDER BY u.user_id
    """,
    # 400 venues, about 60% in İstanbul, capacity 300-5,000.
    """
    WITH org AS (SELECT array_agg(user_id ORDER BY user_id) AS ids FROM users WHERE role = 'organizer')
    INSERT INTO venue (created_by, name, address, district, city, capacity, created_at)
    SELECT org.ids[1 + floor(random() * cardinality(org.ids))::int],
           'Perf Venue ' || i, 'Perf Sok. No: ' || i,
           (ARRAY['Kadıköy','Beşiktaş','Şişli','Üsküdar','Çankaya','Konak','Nilüfer','Bakırköy'])[1 + i % 8],
           CASE WHEN i % 10 < 6 THEN 'İstanbul' WHEN i % 10 < 8 THEN 'Ankara'
                WHEN i % 10 < 9 THEN 'İzmir' ELSE 'Bursa' END,
           300 + floor(random() * 4701)::int, now() - interval '505 days'
    FROM generate_series(1, 400) AS i, org
    """,
    # 5,000 events from 360 days ago to 180 days ahead. The 540 days are cut into 13 slots
    # and a venue gets at most one event per slot (5,000 / 400 = 12.5). An event starts at
    # least one day before its slot ends and lasts 3 hours, so events never overlap at a venue.
    # 10% draft, 10% cancelled; the others are completed if they ended, else published.
    """
    WITH org AS (SELECT array_agg(organizer_id ORDER BY organizer_id) AS ids FROM organizer_profile),
         ven AS (SELECT array_agg(venue_id ORDER BY venue_id) AS ids FROM venue),
         cat AS (SELECT array_agg(category_id ORDER BY category_id) AS ids FROM category),
         raw AS (
            SELECT i, random() AS r,
                   now() + (-360 + (i - 1) / 400 * (540 / 13.0) + random() * (540 / 13.0 - 1))
                           * interval '1 day' AS start_at
            FROM generate_series(1, 5000) AS i)
    INSERT INTO event (organizer_id, venue_id, category_id, title, description,
                       start_datetime, end_datetime, status, created_at)
    SELECT org.ids[1 + floor(random() * cardinality(org.ids))::int],
           ven.ids[1 + (i - 1) % cardinality(ven.ids)],
           cat.ids[1 + floor(random() * cardinality(cat.ids))::int],
           'Perf Event ' || i, 'Generated for NFR-07',
           start_at, start_at + interval '3 hours',
           CASE WHEN r < 0.10 THEN 'draft' WHEN r < 0.20 THEN 'cancelled'
                WHEN start_at + interval '3 hours' < now() THEN 'completed' ELSE 'published' END,
           least(now(), start_at - interval '130 days')
    FROM raw, org, ven, cat
    ORDER BY i
    """,
    # 12,000 ticket categories: Standard and VIP for every event, Student for 2 events of 5.
    # Quotas are 80-100% of a share of the capacity; the shares add up to 95%.
    """
    INSERT INTO ticket_category (event_id, name, price, quota, sales_start, sales_end)
    SELECT e.event_id, t.name, round((t.base + random() * t.base)::numeric, 2),
           floor(v.capacity * t.share * (0.8 + random() * 0.2))::int,
           e.start_datetime - interval '120 days', e.start_datetime
    FROM (SELECT *, row_number() OVER (ORDER BY event_id) AS n FROM event) AS e
    JOIN venue v ON v.venue_id = e.venue_id
    CROSS JOIN (VALUES ('Standard', 200, 0.60), ('VIP', 600, 0.15), ('Student', 100, 0.20))
               AS t(name, base, share)
    WHERE t.name <> 'Student' OR e.n % 5 < 2
    ORDER BY e.event_id, t.name
    """,
    # The plan of the 30,000 orders: ticket_order does not store the event, so the event and
    # the dates are chosen here first. Orders go to completed events and to published events
    # already on sale, and are made in the sales period, before the event and before now.
    # 75% paid, 8% refunded, 17% cancelled (not paid in 15 minutes). The last 30 orders are
    # pending: 0-10 minutes old and for published events that start later than tomorrow.
    """
    CREATE TEMP TABLE perf_order ON COMMIT DROP AS
    WITH usr AS (SELECT array_agg(user_id ORDER BY user_id) AS ids FROM users WHERE role = 'user'),
         on_sale AS (SELECT e.event_id, e.status, e.start_datetime
                     FROM event e
                     WHERE e.status IN ('completed', 'published')
                       AND e.start_datetime - interval '120 days' < now() - interval '1 day'),
         evt AS (SELECT array_agg(event_id ORDER BY event_id) AS ids,
                        array_agg(event_id ORDER BY event_id) FILTER (
                            WHERE status = 'published'
                              AND start_datetime > now() + interval '1 day') AS upcoming_ids
                 FROM on_sale),
         raw AS (SELECT i, i > 29970 AS is_pending, random() AS r, random() AS r_event,
                        random() AS r_made, random() AS r_refund,
                        usr.ids[1 + floor(random() * cardinality(usr.ids))::int] AS user_id
                 FROM generate_series(1, 30000) AS i, usr),
         picked AS (SELECT raw.*,
                           CASE WHEN is_pending
                                THEN evt.upcoming_ids[1 + floor(r_event * cardinality(evt.upcoming_ids))::int]
                                ELSE evt.ids[1 + floor(r_event * cardinality(evt.ids))::int] END AS event_id
                    FROM raw, evt)
    SELECT p.i, p.user_id, p.event_id, p.r_refund,
           CASE WHEN p.is_pending THEN 'pending' WHEN p.r < 0.75 THEN 'paid'
                WHEN p.r < 0.83 THEN 'refunded' ELSE 'cancelled' END AS status,
           least(now(), e.start_datetime) AS last_moment,
           CASE WHEN p.is_pending THEN now() - p.r_made * interval '10 minutes'
                ELSE e.start_datetime - interval '120 days'
                     + p.r_made * (least(now(), e.start_datetime) - interval '1 hour'
                                   - (e.start_datetime - interval '120 days')) END AS created_at
    FROM picked p JOIN event e ON e.event_id = p.event_id
    """,
    # 30,000 orders, paid 5 minutes after they were made; refunds come before the event starts.
    """
    INSERT INTO ticket_order (user_id, status, payment_method, created_at, paid_at, refunded_at)
    SELECT user_id, status,
           CASE WHEN status IN ('paid', 'refunded')
                THEN (ARRAY['credit_card','debit_card','wallet'])[1 + (i / 3) % 3] END,
           created_at,
           CASE WHEN status IN ('paid', 'refunded') THEN created_at + interval '5 minutes' END,
           CASE WHEN status = 'refunded'
                THEN created_at + interval '5 minutes'
                     + r_refund * (last_moment - created_at - interval '5 minutes') END
    FROM perf_order
    ORDER BY i
    """,
    # 60,000 tickets: 1, 2 or 3 per order (2 on average), all for the event of the order.
    # 70% Standard, 15% VIP, 15% Student (Standard if the event has no Student tickets).
    # An event gets about 20 tickets, so the smallest VIP quota (36) is never reached.
    # For completed events 80% of the paid tickets were used at the door.
    """
    WITH ord AS (SELECT order_id, row_number() OVER (ORDER BY order_id) AS i FROM ticket_order),
         raw AS (SELECT ord.order_id, p.event_id, p.status AS order_status, n,
                        random() AS r_name, random() AS r_used, random() AS r_time
                 FROM ord JOIN perf_order p ON p.i = ord.i
                 CROSS JOIN LATERAL generate_series(1, 1 + p.i % 3) AS n)
    INSERT INTO ticket (order_id, ticket_category_id, ticket_code, price_paid, user_name,
                        status, checked_in_at)
    SELECT raw.order_id, tc.ticket_category_id,
           'P' || lpad((raw.order_id * 4 + raw.n)::text, 12, '0'),
           tc.price, 'Perf Guest ' || raw.order_id, t.status,
           CASE WHEN t.status = 'used'
                THEN e.start_datetime + r_time * interval '1 hour' END
    FROM raw
    JOIN event e ON e.event_id = raw.event_id
    LEFT JOIN ticket_category st ON st.event_id = raw.event_id AND st.name = 'Student'
    JOIN ticket_category tc
      ON tc.event_id = raw.event_id
     AND tc.name = CASE WHEN r_name < 0.15 THEN 'VIP'
                        WHEN r_name < 0.30 AND st.ticket_category_id IS NOT NULL THEN 'Student'
                        ELSE 'Standard' END
    CROSS JOIN LATERAL (
        SELECT CASE WHEN raw.order_status IN ('refunded', 'cancelled') THEN 'cancelled'
                    WHEN raw.order_status = 'paid' AND e.status = 'completed'
                         AND r_used < 0.8 THEN 'used'
                    ELSE 'valid' END AS status) AS t
    ORDER BY raw.order_id, raw.n
    """,
    # 25,000 distinct follows (user -> organizer, never oneself).
    """
    WITH usr AS (SELECT array_agg(user_id ORDER BY user_id) AS ids FROM users),
         org AS (SELECT array_agg(organizer_id ORDER BY organizer_id) AS ids FROM organizer_profile)
    INSERT INTO follow (user_id, organizer_id, followed_at)
    SELECT DISTINCT ON (u, o) u, o, now() - random() * interval '200 days'
    FROM (SELECT usr.ids[1 + floor(random() * cardinality(usr.ids))::int] AS u,
                 org.ids[1 + floor(random() * cardinality(org.ids))::int] AS o
          FROM generate_series(1, 30000), usr, org) AS pairs
    WHERE u <> o
    LIMIT 25000
    """,
    # 40,000 distinct favorites of events that are or were published, saved after the event
    # was created and before it started.
    """
    WITH usr AS (SELECT array_agg(user_id ORDER BY user_id) AS ids FROM users),
         evt AS (SELECT array_agg(event_id ORDER BY event_id) AS ids
                 FROM event WHERE status IN ('published', 'completed')),
         pairs AS (SELECT usr.ids[1 + floor(random() * cardinality(usr.ids))::int] AS u,
                          evt.ids[1 + floor(random() * cardinality(evt.ids))::int] AS e
                   FROM generate_series(1, 45000), usr, evt),
         uniq AS (SELECT DISTINCT u, e FROM pairs ORDER BY u, e LIMIT 40000)
    INSERT INTO favorite (user_id, event_id, notes, created_at)
    SELECT uniq.u, uniq.e, NULL,
           ev.created_at + random() * (least(now(), ev.start_datetime) - ev.created_at)
    FROM uniq JOIN event ev ON ev.event_id = uniq.e
    ORDER BY uniq.u, uniq.e
    """,
]


def main() -> None:
    require_local_perf_db()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM category")
        if cur.fetchone()[0] == 0:
            raise SystemExit("No categories: run `python -m seed category` first.")
        cur.execute("SELECT count(*) FROM users")
        if cur.fetchone()[0] > 0:
            raise SystemExit("users is not empty: use a freshly created perf database.")
        cur.execute("SELECT setseed(0.302)")
        for step in STEPS:
            cur.execute(step)
    with get_connection() as conn:
        conn.autocommit = True
        conn.execute("VACUUM ANALYZE")
    with get_connection() as conn, conn.cursor() as cur:
        for table, target in TARGETS.items():
            cur.execute(f"SELECT count(*) FROM {table}")  # table names come from TARGETS only
            count = cur.fetchone()[0]
            print(f"{table:<18} {count:>7}  (target {target})")


if __name__ == "__main__":
    main()
