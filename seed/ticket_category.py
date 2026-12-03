"""Seeder for the ticket_category table. Responsible member: Nagehan Raziye Dinç.

Population plan (Milestone 2, section 7):
  - generated after events: 1-4 ticket categories per event (about 1,200 rows for 500 events)
  - names come from a fixed list: Standard, Student, VIP, Early Bird;
    every event has a Standard category and a name is used once per event
  - prices depend on the event category (workshops and talks are cheaper than
    concerts and festivals) and VIP > Standard > Early Bird > Student
  - the total quota of an event never exceeds its venue capacity
  - sales start after the event is created and end before the event starts;
    Early Bird sales end earlier than the others
  - the remaining ticket count is not stored; it is quota minus sold tickets
"""
import re
from datetime import datetime, timedelta

# How many categories an event gets: 1, 2, 3 or 4.
CATEGORY_COUNT_WEIGHTS = [0.15, 0.35, 0.30, 0.20]
OPTIONAL_TIERS = ["Student", "VIP", "Early Bird"]

# Part of the venue capacity a tier may use at most, and its price factor.
# The shares add up to 0.90, so an event never sells more than its venue holds.
TIERS = {
    "Standard":   {"share": 0.45, "price_factor": 1.00},
    "Student":    {"share": 0.25, "price_factor": 0.60},
    "VIP":        {"share": 0.10, "price_factor": 2.50},
    "Early Bird": {"share": 0.10, "price_factor": 0.80},
}

# Standard ticket price (TL) by event category, keyed like seed/event.py does.
BASE_PRICES = {
    "konser": 600, "tiyatro": 400, "standup": 450, "atölye": 350,
    "sergi": 150, "festival": 900, "söyleşi": 100, "dans": 350,
}
DEFAULT_BASE_PRICE = 300

INSERT_SQL = """
    INSERT INTO ticket_category (event_id, name, price, quota, sales_start, sales_end)
    VALUES (%(event_id)s, %(name)s, %(price)s, %(quota)s, %(sales_start)s, %(sales_end)s)
    ON CONFLICT (event_id, name) DO NOTHING
"""


def _category_key(name: str) -> str:
    """Same normalisation as seed/event.py: 'Stand-up' -> 'standup'."""
    return re.sub(r"[^a-zçğıöşü]", "", name.lower())


def _load_events(cur):
    cur.execute("""
        SELECT e.event_id, e.start_datetime, e.created_at, v.capacity, c.name
        FROM event e
        JOIN venue v    ON v.venue_id    = e.venue_id
        JOIN category c ON c.category_id = e.category_id
        ORDER BY e.event_id
    """)
    return cur.fetchall()


def _price(base: int, factor: float, rng) -> int:
    """Base price × tier factor with ±15% variation, rounded to 10 TL."""
    value = base * factor * rng.uniform(0.85, 1.15)
    return max(10, int(round(value / 10)) * 10)


def build_ticket_categories(rng, events) -> list[dict]:
    rows: list[dict] = []
    for event_id, start, created_at, capacity, category_name in events:
        count = rng.choices([1, 2, 3, 4], weights=CATEGORY_COUNT_WEIGHTS)[0]
        names = ["Standard"] + rng.sample(OPTIONAL_TIERS, count - 1)
        base = BASE_PRICES.get(_category_key(category_name), DEFAULT_BASE_PRICE)

        # Sales open shortly after the event is created and close 1-3 hours before it starts.
        sales_start = created_at + timedelta(hours=rng.randint(1, 48))
        sales_end = start - timedelta(hours=rng.randint(1, 3))
        if sales_start >= sales_end:  # very short-notice event
            sales_start = created_at
            sales_end = start
        early_bird_end = sales_start + (sales_end - sales_start) * 0.3

        for name in names:
            tier = TIERS[name]
            # Up to the tier's share of the capacity; at least 1 ticket.
            quota = max(1, int(capacity * tier["share"] * rng.uniform(0.6, 1.0)))
            rows.append({
                "event_id": event_id,
                "name": name,
                "price": _price(base, tier["price_factor"], rng),
                "quota": quota,
                "sales_start": sales_start,
                "sales_end": early_bird_end if name == "Early Bird" else sales_end,
            })
    return rows


def seed_ticket_categories(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM ticket_category")
    if cur.fetchone()[0] > 0:
        print("       ticket_category already populated, skipping")
        return

    events = _load_events(cur)
    if not events:
        print("       cannot seed ticket categories yet, no rows in: event")
        return

    cur.executemany(INSERT_SQL, build_ticket_categories(rng, events))

    cur.execute("""
        SELECT name, count(*), round(avg(price)), sum(quota)
        FROM ticket_category GROUP BY name ORDER BY avg(price)
    """)
    for name, total, avg_price, quota in cur.fetchall():
        print(f"       {name:<10} {total:>5} rows, avg price {avg_price} TL, {quota} tickets")
