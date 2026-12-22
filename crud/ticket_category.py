"""CRUD operations for the ticket_category table. Responsible member: Nagehan Raziye Dinç.

Milestone 2, section 8:
  C  Add a ticket category to an event           (Organizer)  FR-10
  R  Ticket categories of an event + remaining   (Everyone)   FR-01, FR-10
  U  Edit a ticket category                      (Organizer)  FR-10
  D  Delete a ticket category with no sales      (Organizer)  FR-10
  R  Sales dashboard of an organizer (Q-06)      (Organizer)  FR-12
  R  Daily sales of an event                     (Organizer)  FR-12

Ownership: functions take `organizer_id`. An organizer passes their own user_id,
so they can only touch categories of their own events. An admin passes None.
Changes (C, U, D) also need the organizer's profile to be 'verified': a
suspended organizer keeps the role 'organizer' (users.role), so the role alone
is not enough (FR-07). Reading the sales dashboard is still allowed.

Rules that need other tables (so CHECK cannot do them) are checked here:
  - the total quota of an event cannot exceed its venue capacity,
  - a quota cannot be lowered below the tickets already taken,
  - sales must end before the event starts,
  - only upcoming 'draft' or 'published' events can get new or changed categories.
The event row is locked (FOR UPDATE) BEFORE these checks read anything, so a
purchase (crud/ticket_order.buy_tickets, which locks the same row) or another
edit cannot change the numbers while they are checked. crud/event.update_event
locks the same row for the venue-capacity and sales-end rules. The venue row is
share-locked too, so crud/venue.update_venue cannot lower the capacity at the
same moment.

"Taken" tickets = tickets that are not cancelled, i.e. tickets of pending and
paid orders (refunds and event cancellations cancel the tickets). The same
definition is used by buy_tickets, the event page and Q-08, so every page shows
the same remaining count.
"""
from datetime import datetime, timezone
from decimal import Decimal

from psycopg import errors
from psycopg.rows import dict_row

from db import get_connection

# Reading: an organizer sees their own events, an admin (None) sees all.
OWNER_FILTER = "(%(organizer_id)s::int IS NULL OR e.organizer_id = %(organizer_id)s)"

# Changing: an organizer also needs a verified organizer profile.
VERIFIED_OWNER_FILTER = """
    (%(organizer_id)s::int IS NULL
     OR (e.organizer_id = %(organizer_id)s
         AND EXISTS (SELECT 1 FROM organizer_profile op
                     WHERE op.organizer_id = e.organizer_id AND op.status = 'verified')))
"""

# Tickets taken from a category: every ticket that is not cancelled.
TAKEN_COUNT = """
    (SELECT count(*) FROM ticket t
     WHERE t.ticket_category_id = tc.ticket_category_id AND t.status <> 'cancelled')
"""


class TicketCategoryNameExists(Exception):
    """Raised when the event already has a ticket category with this name."""


def _lock_event(cur, event_id: int, organizer_id: int | None) -> dict | None:
    """Lock an own, editable event and return its start time, venue capacity and
    current total quota. None if the event does not exist, is not owned, the
    organizer is not verified, the event is cancelled / completed, or it has
    already started."""
    cur.execute(f"""
        SELECT e.event_id, e.start_datetime, v.capacity
        FROM event e
        JOIN venue v ON v.venue_id = e.venue_id
        WHERE e.event_id = %(event_id)s
          AND {VERIFIED_OWNER_FILTER}
          AND e.status IN ('draft', 'published')
          AND e.start_datetime > now()
        FOR UPDATE OF e FOR SHARE OF v
    """, {"event_id": event_id, "organizer_id": organizer_id})
    event = cur.fetchone()
    if event is None:
        return None
    cur.execute("SELECT COALESCE(sum(quota), 0) AS total_quota FROM ticket_category WHERE event_id = %(event_id)s",
                {"event_id": event_id})
    event["total_quota"] = cur.fetchone()["total_quota"]
    return event


# ---------------------------------------------------------------- C ----------

def create_ticket_category(event_id: int, organizer_id: int | None, name: str,
                           price: Decimal, quota: int,
                           sales_start: datetime, sales_end: datetime) -> int | None:
    """Add a ticket category to an own upcoming event. price >= 0, quota > 0 and
    sales_end > sales_start are enforced by CHECK. Returns the new
    ticket_category_id, or None if the event is not editable (see _lock_event),
    sales end after the event starts, or the venue capacity would be exceeded."""
    try:
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            event = _lock_event(cur, event_id, organizer_id)
            if event is None or sales_end > event["start_datetime"]:
                return None
            if sales_end <= datetime.now(timezone.utc):  # nobody could ever buy it
                return None
            if event["total_quota"] + quota > event["capacity"]:
                return None
            cur.execute("""
                INSERT INTO ticket_category (event_id, name, price, quota, sales_start, sales_end)
                VALUES (%(event_id)s, trim(%(name)s), %(price)s, %(quota)s, %(sales_start)s, %(sales_end)s)
                RETURNING ticket_category_id
            """, {"event_id": event_id, "name": name, "price": price, "quota": quota,
                  "sales_start": sales_start, "sales_end": sales_end})
            return cur.fetchone()["ticket_category_id"]
    except errors.UniqueViolation as exc:
        raise TicketCategoryNameExists(name) from exc


# ---------------------------------------------------------------- R ----------

def list_ticket_categories(event_id: int) -> list[dict]:
    """Ticket categories of an event for the event page: price, quota, sales
    period, taken and remaining tickets (remaining = quota - taken, not stored),
    and whether the category is on sale right now (never while the organizer is
    not verified, as in buy_tickets). Cheapest first."""
    sql = f"""
        SELECT tc.ticket_category_id, tc.event_id, tc.name, tc.price, tc.quota,
               tc.sales_start, tc.sales_end,
               {TAKEN_COUNT} AS sold,
               tc.quota - {TAKEN_COUNT} AS remaining,
               (now() BETWEEN tc.sales_start AND tc.sales_end
                AND op.status = 'verified') AS on_sale
        FROM ticket_category tc
        JOIN event e              ON e.event_id = tc.event_id
        JOIN organizer_profile op ON op.organizer_id = e.organizer_id
        WHERE tc.event_id = %(event_id)s
        ORDER BY tc.price, tc.name
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"event_id": event_id})
        return cur.fetchall()


# ---------------------------------------------------------------- U ----------

def update_ticket_category(ticket_category_id: int, organizer_id: int | None, name: str,
                           price: Decimal, quota: int,
                           sales_start: datetime, sales_end: datetime) -> bool:
    """Edit a category of an own upcoming event. The new quota cannot be lower
    than the tickets already taken, and the event total cannot exceed the venue
    capacity. The event row is locked first; the category's quota and taken
    count are read only after the lock, so a purchase made at the same moment
    is always counted. Returns True if updated."""
    try:
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT event_id FROM ticket_category WHERE ticket_category_id = %(id)s",
                        {"id": ticket_category_id})
            row = cur.fetchone()
            if row is None:
                return False

            event = _lock_event(cur, row["event_id"], organizer_id)
            if event is None or sales_end > event["start_datetime"]:
                return False

            # Read again under the event lock (buy_tickets locks the same row).
            cur.execute(f"""
                SELECT tc.quota, {TAKEN_COUNT} AS taken
                FROM ticket_category tc
                WHERE tc.ticket_category_id = %(id)s AND tc.event_id = %(event_id)s
            """, {"id": ticket_category_id, "event_id": row["event_id"]})
            current = cur.fetchone()
            if current is None:
                return False
            if quota < current["taken"]:
                return False
            if event["total_quota"] - current["quota"] + quota > event["capacity"]:
                return False

            cur.execute("""
                UPDATE ticket_category
                SET name = trim(%(name)s), price = %(price)s, quota = %(quota)s,
                    sales_start = %(sales_start)s, sales_end = %(sales_end)s
                WHERE ticket_category_id = %(id)s
                RETURNING ticket_category_id
            """, {"id": ticket_category_id, "name": name, "price": price, "quota": quota,
                  "sales_start": sales_start, "sales_end": sales_end})
            return cur.fetchone() is not None
    except errors.UniqueViolation as exc:
        raise TicketCategoryNameExists(name) from exc


# ---------------------------------------------------------------- D ----------

def delete_ticket_category(ticket_category_id: int, organizer_id: int | None) -> bool:
    """Delete a category of an own event only if no ticket was ever sold from it
    (NOT EXISTS check, backed by ON DELETE RESTRICT on ticket.ticket_category_id).
    An organizer needs a verified profile. The event is locked first, as in
    buy_tickets, so a purchase cannot use the category while it is deleted."""
    sql = f"""
        DELETE FROM ticket_category tc
        USING event e
        WHERE tc.ticket_category_id = %(id)s
          AND e.event_id = tc.event_id
          AND e.status IN ('draft', 'published')
          AND {VERIFIED_OWNER_FILTER}
          AND NOT EXISTS (SELECT 1 FROM ticket t WHERE t.ticket_category_id = tc.ticket_category_id)
        RETURNING tc.ticket_category_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT 1 FROM event e
            JOIN ticket_category tc ON tc.event_id = e.event_id
            WHERE tc.ticket_category_id = %(id)s
            FOR UPDATE OF e
        """, {"id": ticket_category_id})
        cur.execute(sql, {"id": ticket_category_id, "organizer_id": organizer_id})
        return cur.fetchone() is not None


# ---------------------------------------------------------------- Q-06 -------

def sales_dashboard(organizer_id: int | None) -> list[dict]:
    """Q-06 (FR-12): for each event and ticket category of the organizer (all
    organizers for an admin):
      - sold       = non-cancelled tickets of PAID orders (these bring revenue),
      - reserved   = non-cancelled tickets of PENDING orders (not paid yet),
      - remaining  = quota - sold - reserved (same number as the event page),
      - revenue, check-in rate, the event's occupancy (sold / quota) and whether
        it is above the organizer's average occupancy.

    The organizer filter is applied inside the first CTE, so one organizer's
    dashboard never aggregates other organizers' tickets. The organizer average
    is computed once per organizer with a window function
    (avg(...) OVER (PARTITION BY organizer_id)); the earlier correlated subquery
    ran once per result row and took ~1.8 s for the admin view at 10x data
    (NFR-07 measurement by Mehmet Furkan Unutan, perf/README.md).

    Techniques: CTEs, multi-table JOIN with a nested LEFT JOIN, conditional
    aggregation with FILTER, window function over an aggregate."""
    sql = f"""
        WITH sales AS (
            SELECT tc.event_id, tc.ticket_category_id, tc.name, tc.price, tc.quota,
                   count(t.ticket_id) FILTER (WHERE o.status = 'paid')    AS sold,
                   count(t.ticket_id) FILTER (WHERE o.status = 'pending') AS reserved,
                   COALESCE(sum(t.price_paid) FILTER (WHERE o.status = 'paid'), 0) AS revenue,
                   count(t.ticket_id) FILTER (WHERE o.status = 'paid'
                                                AND t.checked_in_at IS NOT NULL) AS checked_in
            FROM event e
            JOIN ticket_category tc ON tc.event_id = e.event_id
            LEFT JOIN (ticket t
                       JOIN ticket_order o ON o.order_id = t.order_id)
                   ON t.ticket_category_id = tc.ticket_category_id
                  AND t.status <> 'cancelled'
            WHERE {OWNER_FILTER}
            GROUP BY tc.ticket_category_id
        ),
        occupancy AS (
            SELECT e.event_id, e.organizer_id,
                   sum(s.sold)::numeric / NULLIF(sum(s.quota), 0) AS rate,
                   avg(sum(s.sold)::numeric / NULLIF(sum(s.quota), 0))
                       OVER (PARTITION BY e.organizer_id)         AS organizer_avg
            FROM event e
            JOIN sales s ON s.event_id = e.event_id
            GROUP BY e.event_id
        )
        SELECT e.event_id, e.title, e.start_datetime, e.status,
               s.ticket_category_id, s.name AS ticket_category, s.price,
               s.quota, s.sold, s.reserved,
               s.quota - s.sold - s.reserved                      AS remaining,
               s.revenue,
               round(100.0 * s.checked_in / NULLIF(s.sold, 0), 1) AS checkin_pct,
               round(100 * oc.rate, 1)                            AS event_occupancy_pct,
               oc.rate > oc.organizer_avg                         AS above_organizer_avg
        FROM sales s
        JOIN event e      ON e.event_id  = s.event_id
        JOIN occupancy oc ON oc.event_id = e.event_id
        ORDER BY e.start_datetime DESC, s.price
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"organizer_id": organizer_id})
        return cur.fetchall()


# ---------------------------------------------------------------- daily sales

def daily_sales(event_id: int, organizer_id: int | None) -> list[dict]:
    """Daily sales of one own event (FR-12), oldest day first: paid orders, tickets
    sold, revenue and the running total of tickets. Days without a sale have no row.

    Only non-cancelled tickets of PAID orders count (same rule as `sold` in
    sales_dashboard). A day is a day in Istanbul: an order paid at 00:30 in
    Istanbul is still the day before in UTC.

    Techniques: multi-table JOIN, GROUP BY on an expression, window function over
    an aggregate (sum(count(*)) OVER (ORDER BY day))."""
    sql = f"""
        SELECT (o.paid_at AT TIME ZONE 'Europe/Istanbul')::date AS day,
               count(DISTINCT o.order_id)                       AS orders,
               count(*)                                         AS sold,
               sum(t.price_paid)                                AS revenue,
               sum(count(*)) OVER (
                   ORDER BY (o.paid_at AT TIME ZONE 'Europe/Istanbul')::date
               )::int                                           AS running_sold
        FROM event e
        JOIN ticket_category tc ON tc.event_id = e.event_id
        JOIN ticket t           ON t.ticket_category_id = tc.ticket_category_id
        JOIN ticket_order o     ON o.order_id = t.order_id
        WHERE e.event_id = %(event_id)s
          AND {OWNER_FILTER}
          AND o.status = 'paid'
          AND t.status <> 'cancelled'
        GROUP BY day
        ORDER BY day
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"event_id": event_id, "organizer_id": organizer_id})
        return cur.fetchall()
