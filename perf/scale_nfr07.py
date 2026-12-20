"""NFR-07: fill a separate local database with 10 times the planned seed volume.

Responsible member: Mehmet Furkan Unutan.

The proposal (NFR-07) asks that the system keeps working with 10x the planned
seed data (10,000 accounts, 5,000 events, 60,000 tickets) and that the event
search and organizer sales dashboard queries run in under 300 ms. The team's
seeders (python -m seed) produce realistic data at 1x with fixed counts per
table; changing all of them to take a scale factor would touch every member's
seeder, so this script generates the 10x volume directly with SQL
generate_series instead. Every row satisfies the same CHECK, UNIQUE and FK
constraints as the real data.

Usage (never on the shared Neon database; the script refuses to run unless the
database name contains "perf"):
    createdb brotatos_perf
    DATABASE_URL=postgresql://.../brotatos_perf python -c "import db; db.init_db(strict=True)"
    DATABASE_URL=postgresql://.../brotatos_perf python -m seed category
    DATABASE_URL=postgresql://.../brotatos_perf python -m perf.scale_nfr07
"""
from db import get_connection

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
    """
    INSERT INTO users (email, password_hash, full_name, role, is_active, created_at)
    SELECT 'perf' || i || '@perf.test', 'not-a-login-hash', 'Perf User ' || i,
           CASE WHEN i <= 5 THEN 'admin' WHEN i <= 505 THEN 'organizer' ELSE 'user' END,
           random() > 0.03 OR i <= 505,
           now() - random() * interval '700 days'
    FROM generate_series(1, 10000) AS i
    """,
    """
    INSERT INTO organizer_profile (organizer_id, display_name, status, verified_at)
    SELECT user_id, 'Perf Organizer ' || user_id, 'verified', now()
    FROM users WHERE role = 'organizer' AND email LIKE '%@perf.test'
    """,
    # 400 venues, about 60% in İstanbul.
    """
    WITH org AS (SELECT array_agg(user_id) AS ids FROM users WHERE role = 'organizer')
    INSERT INTO venue (created_by, name, address, district, city, capacity)
    SELECT org.ids[1 + floor(random() * cardinality(org.ids))::int],
           'Perf Venue ' || i, 'Perf Sok. No: ' || i,
           (ARRAY['Kadıköy','Beşiktaş','Şişli','Üsküdar','Çankaya','Konak','Nilüfer','Bakırköy'])[1 + i % 8],
           CASE WHEN i % 10 < 6 THEN 'İstanbul' WHEN i % 10 < 8 THEN 'Ankara'
                WHEN i % 10 < 9 THEN 'İzmir' ELSE 'Bursa' END,
           100 + floor(random() * 4900)::int
    FROM generate_series(1, 400) AS i, org
    """,
    # 5,000 events spread from one year ago to six months ahead.
    """
    WITH org AS (SELECT array_agg(organizer_id) AS ids FROM organizer_profile),
         ven AS (SELECT array_agg(venue_id) AS ids FROM venue),
         cat AS (SELECT array_agg(category_id) AS ids FROM category),
         raw AS (
            SELECT i, now() + (random() * 540 - 360) * interval '1 day' AS start_at, random() AS r
            FROM generate_series(1, 5000) AS i)
    INSERT INTO event (organizer_id, venue_id, category_id, title, description,
                       start_datetime, end_datetime, status)
    SELECT org.ids[1 + floor(random() * cardinality(org.ids))::int],
           ven.ids[1 + floor(random() * cardinality(ven.ids))::int],
           cat.ids[1 + floor(random() * cardinality(cat.ids))::int],
           'Perf Event ' || i, 'Generated for NFR-07',
           start_at, start_at + interval '3 hours',
           CASE WHEN r < 0.70 THEN 'published' WHEN r < 0.80 THEN 'draft'
                WHEN r < 0.90 THEN 'cancelled'
                WHEN start_at < now() THEN 'completed' ELSE 'published' END
    FROM raw, org, ven, cat
    """,
    # 12,000 ticket categories: Standard and VIP for every event, Student for 2,000.
    """
    INSERT INTO ticket_category (event_id, name, price, quota, sales_start, sales_end)
    SELECT e.event_id, t.name, round((t.base + random() * t.base)::numeric, 2),
           50 + floor(random() * 450)::int,
           e.start_datetime - interval '60 days', e.start_datetime
    FROM event e
    CROSS JOIN (VALUES ('Standard', 200), ('VIP', 600)) AS t(name, base)
    UNION ALL
    SELECT e.event_id, 'Student', round((100 + random() * 100)::numeric, 2),
           50 + floor(random() * 200)::int,
           e.start_datetime - interval '60 days', e.start_datetime
    FROM (SELECT event_id, start_datetime FROM event ORDER BY event_id LIMIT 2000) AS e
    """,
    # 30,000 orders: 75% paid, 10% pending, 8% refunded, 7% cancelled.
    """
    WITH usr AS (SELECT array_agg(user_id) AS ids FROM users WHERE role = 'user'),
         raw AS (SELECT i, random() AS r, now() - random() * interval '300 days' AS made
                 FROM generate_series(1, 30000) AS i)
    INSERT INTO ticket_order (user_id, status, payment_method, created_at, paid_at, refunded_at)
    SELECT usr.ids[1 + floor(random() * cardinality(usr.ids))::int], s.status,
           CASE WHEN s.status IN ('paid', 'refunded')
                THEN (ARRAY['credit_card','debit_card','wallet'])[1 + i % 3] END,
           made,
           CASE WHEN s.status IN ('paid', 'refunded') THEN made + interval '5 minutes' END,
           CASE WHEN s.status = 'refunded' THEN made + interval '2 days' END
    FROM raw, usr,
         LATERAL (SELECT CASE WHEN r < 0.75 THEN 'paid' WHEN r < 0.85 THEN 'pending'
                              WHEN r < 0.93 THEN 'refunded' ELSE 'cancelled' END AS status) AS s
    """,
    # 60,000 tickets: two per order.
    """
    WITH tcs AS (SELECT array_agg(ticket_category_id) AS ids FROM ticket_category),
         raw AS (SELECT o.order_id, o.status AS order_status, n, random() AS r
                 FROM ticket_order o CROSS JOIN generate_series(1, 2) AS n)
    INSERT INTO ticket (order_id, ticket_category_id, ticket_code, price_paid, user_name,
                        status, checked_in_at)
    SELECT raw.order_id, tc.ticket_category_id,
           'P' || lpad((raw.order_id * 2 + raw.n)::text, 12, '0'),
           tc.price, 'Perf Guest ' || raw.order_id, t.status,
           CASE WHEN t.status = 'used' THEN now() - interval '1 day' END
    FROM raw, tcs,
         LATERAL (SELECT ticket_category_id, price FROM ticket_category
                  WHERE ticket_category_id = tcs.ids[1 + floor(raw.r * cardinality(tcs.ids))::int]) AS tc,
         LATERAL (SELECT CASE WHEN raw.order_status IN ('refunded', 'cancelled') THEN 'cancelled'
                              WHEN raw.r < 0.4 THEN 'used' ELSE 'valid' END AS status) AS t
    """,
    # 25,000 distinct follows (user -> organizer, never oneself).
    """
    WITH usr AS (SELECT array_agg(user_id) AS ids FROM users),
         org AS (SELECT array_agg(organizer_id) AS ids FROM organizer_profile)
    INSERT INTO follow (user_id, organizer_id, followed_at)
    SELECT DISTINCT ON (u, o) u, o, now() - random() * interval '200 days'
    FROM (SELECT usr.ids[1 + floor(random() * cardinality(usr.ids))::int] AS u,
                 org.ids[1 + floor(random() * cardinality(org.ids))::int] AS o
          FROM generate_series(1, 30000), usr, org) AS pairs
    WHERE u <> o
    LIMIT 25000
    """,
    # 40,000 distinct favorites.
    """
    WITH usr AS (SELECT array_agg(user_id) AS ids FROM users),
         evt AS (SELECT array_agg(event_id) AS ids FROM event)
    INSERT INTO favorite (user_id, event_id, notes, created_at)
    SELECT DISTINCT ON (u, e) u, e, NULL, now() - random() * interval '200 days'
    FROM (SELECT usr.ids[1 + floor(random() * cardinality(usr.ids))::int] AS u,
                 evt.ids[1 + floor(random() * cardinality(evt.ids))::int] AS e
          FROM generate_series(1, 45000), usr, evt) AS pairs
    LIMIT 40000
    """,
]


def main() -> None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        name = cur.fetchone()[0]
        if "perf" not in name:
            raise SystemExit(f"Refusing to run on database '{name}': its name must contain 'perf'.")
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
