"""Seeder for the ticket_order and ticket tables. Responsible member: Muhammed Nusret Yavuz.

Population plan (Milestone 2, section 7):
  - about 3,000 orders and 6,000 tickets, generated after users and ticket categories
  - every order belongs to an existing active user and buys 1-5 tickets of one event
    (one or two ticket categories of that event)
  - an order is placed inside the category's sales window, after the user registered,
    and never in the future, so it is always before the event starts
  - most orders are paid; some are refunded (before the event) or cancelled
  - an unpaid order holds its seats for 15 minutes only, so an order is pending if it is
    younger than that and cancelled otherwise; an unpaid order of the demo account is
    dated a few minutes ago, so it can be paid right after seeding
  - orders of cancelled events are refunded
  - the quota of a category is never exceeded: pending and paid tickets count as sold,
    cancelled tickets do not (the same rule the purchase transaction and Q-08 use)
  - price_paid is copied from the category price at purchase time
  - tickets of refunded / cancelled orders are cancelled; only events that already
    took place have used (checked-in) tickets
  - the order total is not stored; it is SUM(ticket.price_paid)
"""
from datetime import datetime, timedelta, timezone

from crud.ticket_order import HOLD_MINUTES

TOTAL_ORDERS = 3000
DEMO_USER_EMAIL = "user@brotatos.test"
DEMO_USER_ORDERS = 6
HOLD = timedelta(minutes=HOLD_MINUTES)
DEMO_PENDING_AGE = timedelta(minutes=2)

# Number of tickets in one order: 1..5, small orders are the most common.
TICKET_COUNT_WEIGHTS = [0.40, 0.30, 0.15, 0.10, 0.05]
PAYMENT_METHODS = ["credit_card", "debit_card", "wallet"]
PAYMENT_WEIGHTS = [0.60, 0.25, 0.15]
CHECK_IN_SHARE = 0.85  # part of the tickets of a past event that were scanned at the door

ORDER_SQL = """
    INSERT INTO ticket_order (user_id, status, payment_method, created_at, paid_at, refunded_at)
    VALUES (%(user_id)s, %(status)s, %(payment_method)s, %(created_at)s, %(paid_at)s, %(refunded_at)s)
    RETURNING order_id
"""

TICKET_SQL = """
    INSERT INTO ticket (order_id, ticket_category_id, ticket_code, price_paid,
                        user_name, status, checked_in_at)
    VALUES (%(order_id)s, %(ticket_category_id)s, %(ticket_code)s, %(price_paid)s,
            %(user_name)s, %(status)s, %(checked_in_at)s)
"""


def _load_users(cur):
    cur.execute("""
        SELECT user_id, email, full_name, created_at
        FROM users
        WHERE is_active
        ORDER BY user_id
    """)
    return cur.fetchall()


def _load_events(cur):
    """Events that sell tickets, each with its ticket categories."""
    cur.execute("""
        SELECT e.event_id, e.status, e.start_datetime,
               tc.ticket_category_id, tc.price, tc.quota, tc.sales_start, tc.sales_end
        FROM event e
        JOIN ticket_category tc ON tc.event_id = e.event_id
        WHERE e.status IN ('published', 'completed', 'cancelled')
        ORDER BY e.event_id, tc.ticket_category_id
    """)
    events: dict[int, dict] = {}
    for event_id, status, start, tc_id, price, quota, sales_start, sales_end in cur.fetchall():
        event = events.setdefault(event_id, {"status": status, "start": start, "categories": []})
        event["categories"].append({
            "id": tc_id, "price": price, "quota": quota,
            "sales_start": sales_start, "sales_end": sales_end,
        })
    return list(events.values())


def _random_time(rng, start: datetime, end: datetime) -> datetime:
    seconds = int((end - start).total_seconds())
    return start + timedelta(seconds=rng.randint(0, max(0, seconds)))


def _order_status(rng, event: dict, created_at: datetime, now: datetime) -> str:
    if event["status"] == "cancelled":
        return "refunded"
    upcoming = event["start"] > now
    if upcoming and now - created_at < timedelta(days=2) and rng.random() < 0.5:
        return "pending"  # not paid yet
    return rng.choices(["paid", "refunded", "cancelled"], weights=[0.88, 0.08, 0.04])[0]


def _new_code(rng, used: set[str]) -> str:
    """16 hex characters, like secrets.token_hex(8), but reproducible."""
    while True:
        code = f"{rng.getrandbits(64):016x}"
        if code not in used:
            used.add(code)
            return code


def build_orders(fake, rng, users, events, now: datetime | None = None) -> list[tuple[dict, list[dict]]]:
    """Return (order, tickets) pairs; tickets get their order_id after the order is inserted."""
    now = now or datetime.now(timezone.utc)
    sold = {c["id"]: 0 for e in events for c in e["categories"]}
    used_codes: set[str] = set()
    demo_user = next((u for u in users if u[1] == DEMO_USER_EMAIL), None)
    result = []

    attempts = 0
    while len(result) < TOTAL_ORDERS and attempts < TOTAL_ORDERS * 20:
        attempts += 1
        # The demo account gets the first few orders so "My Orders" has data to show.
        user = demo_user if demo_user and len(result) < DEMO_USER_ORDERS else rng.choice(users)
        user_id, _email, full_name, user_created_at = user
        event = rng.choice(events)

        categories = rng.sample(event["categories"], min(len(event["categories"]), rng.choice([1, 1, 2])))
        # Orders are placed while every chosen category is on sale and the user exists.
        earliest = max([user_created_at] + [c["sales_start"] for c in categories])
        latest = min([now] + [c["sales_end"] for c in categories])
        if earliest >= latest:
            continue
        created_at = _random_time(rng, earliest, latest)

        count = rng.choices([1, 2, 3, 4, 5], weights=TICKET_COUNT_WEIGHTS)[0]
        picks = [categories[i % len(categories)] for i in range(count)]
        need: dict[int, int] = {}
        for c in picks:
            need[c["id"]] = need.get(c["id"], 0) + 1
        if any(sold[c["id"]] + need.get(c["id"], 0) > c["quota"] for c in categories):
            continue  # sold out, like the purchase transaction would refuse it

        status = _order_status(rng, event, created_at, now)
        if status == "pending":
            if user is demo_user and now - DEMO_PENDING_AGE <= latest:
                created_at = max(created_at, now - DEMO_PENDING_AGE)
            if now - created_at >= HOLD:
                status = "cancelled"  # not paid in time
        paid = status in ("paid", "refunded")
        # Paid while the order was held (at most 14.5 minutes), not in the future.
        paid_at = min(created_at + timedelta(seconds=29 * rng.randint(1, 30)), now) if paid else None
        refunded_at = None
        if status == "refunded":
            # A refund happens before the event (or when the event is cancelled).
            refund_end = min(now, event["start"]) if event["status"] != "cancelled" else now
            if paid_at >= refund_end:
                status, refunded_at = "paid", None
            else:
                refunded_at = _random_time(rng, paid_at, refund_end)

        order = {
            "user_id": user_id,
            "status": status,
            "payment_method": rng.choices(PAYMENT_METHODS, weights=PAYMENT_WEIGHTS)[0] if paid else None,
            "created_at": created_at,
            "paid_at": paid_at,
            "refunded_at": refunded_at,
        }

        event_over = event["start"] <= now
        tickets = []
        for i, c in enumerate(picks):
            if status in ("refunded", "cancelled"):
                ticket_status, checked_in_at = "cancelled", None
            elif status == "paid" and event_over and rng.random() < CHECK_IN_SHARE:
                ticket_status = "used"
                door_time = event["start"] + timedelta(minutes=rng.randint(-60, 30))
                checked_in_at = max(door_time, paid_at)
            else:
                ticket_status, checked_in_at = "valid", None
            tickets.append({
                "ticket_category_id": c["id"],
                "ticket_code": _new_code(rng, used_codes),
                "price_paid": c["price"],
                # The buyer's own ticket first, then the people they bought for.
                "user_name": full_name if i == 0 else fake.name(),
                "status": ticket_status,
                "checked_in_at": checked_in_at,
            })
            if ticket_status != "cancelled":
                sold[c["id"]] += 1

        result.append((order, tickets))
    return result


def seed_ticket_orders(cur, fake, rng) -> None:
    cur.execute("SELECT count(*) FROM ticket_order")
    if cur.fetchone()[0] > 0:
        print("       ticket_order already populated, skipping")
        return

    users = _load_users(cur)
    events = _load_events(cur)
    missing = [name for name, rows in (("users", users), ("ticket_category", events)) if not rows]
    if missing:
        print(f"       cannot seed orders yet, no rows in: {', '.join(missing)}")
        return

    orders = build_orders(fake, rng, users, events)

    # Insert the orders, then their tickets with the generated order ids.
    cur.executemany(ORDER_SQL, [order for order, _ in orders], returning=True)
    ticket_rows = []
    for _order, tickets in orders:
        order_id = cur.fetchone()[0]
        for ticket in tickets:
            ticket_rows.append({**ticket, "order_id": order_id})
        cur.nextset()
    cur.executemany(TICKET_SQL, ticket_rows)

    cur.execute("SELECT status, count(*) FROM ticket_order GROUP BY status ORDER BY status")
    for status, total in cur.fetchall():
        print(f"       order  {status:<10} {total:>5} rows")
    cur.execute("SELECT status, count(*) FROM ticket GROUP BY status ORDER BY status")
    for status, total in cur.fetchall():
        print(f"       ticket {status:<10} {total:>5} rows")
