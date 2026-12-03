"""Seeder for the favorite table. Responsible member: Mehmet Furkan Unutan.

Population plan (Milestone 2, section 7):
  - 4,000 rows, generated after users, events and tickets
  - about 1,000 pairs come from users who bought a paid ticket for the same event
    (they saved the event a few days before buying), the rest are random
    user-event pairs
  - only active regular users and published events are used
  - duplicate pairs are skipped by UNIQUE (user_id, event_id)
  - about 20% of the favorites have a personal note
  - the demo account user@brotatos.test gets a few favorites for testing

If the ticket tables are still empty, the buyer pairs are skipped and the
random pairs fill all 4,000 rows.
"""
from datetime import datetime, timedelta, timezone

TOTAL_FAVORITES = 4000
BUYER_FAVORITES = 1000
NOTE_RATE = 0.20
DEMO_USER_EMAIL = "user@brotatos.test"
DEMO_FAVORITES = 5

NOTES = [
    "Arkadaşlarla gidelim",
    "Bilet fiyatına tekrar bak",
    "Maaştan sonra bilet al",
    "Ön sıralar dolmadan al",
    "Annemle gidebiliriz",
    "Hafta sonuna denk geliyor",
    "Doğum günü hediyesi olabilir",
    "Erken kayıt indirimini kaçırma",
]

INSERT_SQL = """
    INSERT INTO favorite (user_id, event_id, notes, created_at)
    VALUES (%(user_id)s, %(event_id)s, %(notes)s, %(created_at)s)
    ON CONFLICT (user_id, event_id) DO NOTHING
"""


def _random_between(rng, start: datetime, end: datetime) -> datetime:
    if end <= start:
        return end
    return start + timedelta(seconds=rng.uniform(0, (end - start).total_seconds()))


def _load_prerequisites(cur):
    cur.execute("""
        SELECT user_id, created_at
        FROM users
        WHERE role = 'user' AND is_active
        ORDER BY user_id
    """)
    users = cur.fetchall()

    cur.execute("""
        SELECT event_id, created_at, start_datetime
        FROM event
        WHERE status = 'published'
        ORDER BY event_id
    """)
    events = cur.fetchall()

    # Users who bought a paid, non-cancelled ticket for a published event,
    # with the time of their first such order.
    cur.execute("""
        SELECT o.user_id, tc.event_id, min(o.created_at)
        FROM ticket t
        JOIN ticket_order o     ON o.order_id = t.order_id
        JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
        JOIN event e            ON e.event_id = tc.event_id
        JOIN users u            ON u.user_id = o.user_id
        WHERE o.status = 'paid'
          AND t.status <> 'cancelled'
          AND e.status = 'published'
          AND u.role = 'user' AND u.is_active
        GROUP BY o.user_id, tc.event_id
        ORDER BY o.user_id, tc.event_id
    """)
    buyer_pairs = cur.fetchall()

    cur.execute("SELECT user_id FROM users WHERE email = %(email)s", {"email": DEMO_USER_EMAIL})
    demo = cur.fetchone()
    return users, events, buyer_pairs, demo[0] if demo else None


def build_favorites(rng, users, events, buyer_pairs, demo_user_id) -> list[dict]:
    now = datetime.now(timezone.utc)
    user_created = dict(users)
    event_info = {event_id: (created_at, start) for event_id, created_at, start in events}
    taken: set[tuple[int, int]] = set()
    rows: list[dict] = []

    def add(user_id: int, event_id: int, latest: datetime) -> None:
        event_created, _ = event_info[event_id]
        earliest = max(user_created[user_id], event_created)
        latest = max(min(latest, now), earliest)  # never before the user or the event existed
        rows.append({
            "user_id": user_id,
            "event_id": event_id,
            "notes": rng.choice(NOTES) if rng.random() < NOTE_RATE else None,
            "created_at": _random_between(rng, earliest, latest),
        })
        taken.add((user_id, event_id))

    # 1) Buyers: the event was saved some days before the first order.
    for user_id, event_id, ordered_at in rng.sample(buyer_pairs, min(BUYER_FAVORITES, len(buyer_pairs))):
        add(user_id, event_id, ordered_at - timedelta(hours=rng.randint(1, 240)))

    # 2) Demo account: a few upcoming events, so "My Favorites" is not empty.
    if demo_user_id in user_created:
        upcoming = [e for e in events if e[2] > now]
        for event_id, _, _ in rng.sample(upcoming, min(DEMO_FAVORITES, len(upcoming))):
            if (demo_user_id, event_id) not in taken:
                add(demo_user_id, event_id, now)

    # 3) Random user-event pairs until the total is reached.
    user_ids = [user_id for user_id, _ in users]
    event_ids = [event_id for event_id, _, _ in events]
    max_pairs = len(user_ids) * len(event_ids)
    while len(rows) < min(TOTAL_FAVORITES, max_pairs):
        pair = (rng.choice(user_ids), rng.choice(event_ids))
        if pair in taken:
            continue
        _, start = event_info[pair[1]]
        add(pair[0], pair[1], start)  # saved before the event starts

    return rows


def seed_favorites(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM favorite")
    if cur.fetchone()[0] > 0:
        print("       favorite already populated, skipping")
        return

    users, events, buyer_pairs, demo_user_id = _load_prerequisites(cur)
    missing = [name for name, rows in [("active regular users", users),
                                       ("published events", events)] if not rows]
    if missing:
        print(f"       cannot seed favorites yet, no rows in: {', '.join(missing)}")
        return
    if not buyer_pairs:
        print("       no paid tickets yet, using random user-event pairs only")

    cur.executemany(INSERT_SQL, build_favorites(rng, users, events, buyer_pairs, demo_user_id))

    cur.execute("SELECT count(*), count(notes) FROM favorite")
    total, with_notes = cur.fetchone()
    print(f"       favorite   {total:>5} rows ({with_notes} with a note)")
