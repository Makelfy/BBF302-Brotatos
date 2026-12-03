"""CRUD operations for the ticket_category table. Responsible member: Nagehan Raziye Dinç.

Milestone 2, section 8:
  C  Add a ticket category to an event           (Organizer)  FR-10
  R  Ticket categories of an event + remaining   (Everyone)   FR-01, FR-10
  U  Edit a ticket category                      (Organizer)  FR-10
  D  Delete a ticket category with no sales      (Organizer)  FR-10
  R  Sales dashboard of an organizer (Q-06)      (Organizer)  FR-12

Ownership: functions take `organizer_id`. An organizer passes their own user_id,
so they can only touch categories of their own events. An admin passes None.

Rules that need other tables (so CHECK cannot do them) are checked here:
  - the total quota of an event cannot exceed its venue capacity,
  - a quota cannot be lowered below the tickets already sold,
  - sales must end before the event starts,
  - only 'draft' or 'published' events can get new or changed categories.
The event row is locked (FOR UPDATE) while these checks run, so two requests
cannot add quota to the same event at the same time.
"""
from datetime import datetime
from decimal import Decimal

from psycopg import errors
from psycopg.rows import dict_row

from db import get_connection

OWNER_FILTER = "(%(organizer_id)s::int IS NULL OR e.organizer_id = %(organizer_id)s)"

# Tickets that count as sold: not cancelled.
SOLD_COUNT = """
    (SELECT count(*) FROM ticket t
     WHERE t.ticket_category_id = tc.ticket_category_id AND t.status <> 'cancelled')
"""


class TicketCategoryNameExists(Exception):
    """Raised when the event already has a ticket category with this name."""


def _lock_event(cur, event_id: int, organizer_id: int | None) -> dict | None:
    """Lock an own, editable event and return its start time, venue capacity and
    current total quota. None if the event does not exist, is not owned, or is
    cancelled / completed."""
    cur.execute(f"""
        SELECT e.event_id, e.start_datetime, v.capacity
        FROM event e
        JOIN venue v ON v.venue_id = e.venue_id
        WHERE e.event_id = %(event_id)s
          AND {OWNER_FILTER}
          AND e.status IN ('draft', 'published')
        FOR UPDATE OF e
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
    """Add a ticket category to an own event. price >= 0, quota > 0 and
    sales_end > sales_start are enforced by CHECK. Returns the new
    ticket_category_id, or None if the event is not editable, sales end after
    the event starts, or the venue capacity would be exceeded."""
    try:
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            event = _lock_event(cur, event_id, organizer_id)
            if event is None or sales_end > event["start_datetime"]:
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
    period, sold and remaining tickets (remaining = quota - sold, not stored),
    and whether the category is on sale right now. Cheapest first."""
    sql = f"""
        SELECT tc.ticket_category_id, tc.event_id, tc.name, tc.price, tc.quota,
               tc.sales_start, tc.sales_end,
               {SOLD_COUNT} AS sold,
               tc.quota - {SOLD_COUNT} AS remaining,
               (now() BETWEEN tc.sales_start AND tc.sales_end) AS on_sale
        FROM ticket_category tc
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
    """Edit a category of an own event. The new quota cannot be lower than the
    tickets already sold, and the event total cannot exceed the venue capacity.
    Returns True if updated."""
    try:
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"""
                SELECT tc.event_id, tc.quota, {SOLD_COUNT} AS sold
                FROM ticket_category tc
                WHERE tc.ticket_category_id = %(id)s
            """, {"id": ticket_category_id})
            current = cur.fetchone()
            if current is None:
                return False

            event = _lock_event(cur, current["event_id"], organizer_id)
            if event is None or sales_end > event["start_datetime"]:
                return False
            if quota < current["sold"]:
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
    (NOT EXISTS check, backed by ON DELETE RESTRICT on ticket.ticket_category_id)."""
    sql = f"""
        DELETE FROM ticket_category tc
        USING event e
        WHERE tc.ticket_category_id = %(id)s
          AND e.event_id = tc.event_id
          AND {OWNER_FILTER}
          AND NOT EXISTS (SELECT 1 FROM ticket t WHERE t.ticket_category_id = tc.ticket_category_id)
        RETURNING tc.ticket_category_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"id": ticket_category_id, "organizer_id": organizer_id})
        return cur.fetchone() is not None


# ---------------------------------------------------------------- Q-06 -------

def sales_dashboard(organizer_id: int | None) -> list[dict]:
    """Q-06 (FR-12): for each event and ticket category of the organizer:
    tickets sold, remaining, revenue and check-in rate. Only non-cancelled
    tickets of paid orders count as sales. Each event's occupancy is compared
    with the organizer's average occupancy (nested query)."""
    sql = f"""
        WITH sales AS (
            SELECT tc.event_id, tc.ticket_category_id, tc.name, tc.price, tc.quota,
                   count(t.ticket_id)                                            AS sold,
                   COALESCE(sum(t.price_paid), 0)                                AS revenue,
                   count(t.ticket_id) FILTER (WHERE t.checked_in_at IS NOT NULL) AS checked_in
            FROM ticket_category tc
            LEFT JOIN (ticket t
                       JOIN ticket_order o ON o.order_id = t.order_id AND o.status = 'paid')
                   ON t.ticket_category_id = tc.ticket_category_id
                  AND t.status <> 'cancelled'
            GROUP BY tc.ticket_category_id
        ),
        occupancy AS (
            SELECT e.event_id, e.organizer_id,
                   sum(s.sold)::numeric / NULLIF(sum(s.quota), 0) AS rate
            FROM event e
            JOIN sales s ON s.event_id = e.event_id
            GROUP BY e.event_id
        )
        SELECT e.event_id, e.title, e.start_datetime, e.status,
               s.ticket_category_id, s.name AS ticket_category, s.price,
               s.quota, s.sold, s.quota - s.sold AS remaining, s.revenue,
               round(100.0 * s.checked_in / NULLIF(s.sold, 0), 1) AS checkin_pct,
               round(100 * oc.rate, 1)                            AS event_occupancy_pct,
               oc.rate > (SELECT avg(o2.rate) FROM occupancy o2
                          WHERE o2.organizer_id = oc.organizer_id) AS above_organizer_avg
        FROM sales s
        JOIN event e      ON e.event_id  = s.event_id
        JOIN occupancy oc ON oc.event_id = e.event_id
        WHERE {OWNER_FILTER}
        ORDER BY e.start_datetime DESC, s.price
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"organizer_id": organizer_id})
        return cur.fetchall()
