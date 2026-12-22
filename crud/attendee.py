"""Attendee list (Q-04) and door check-in (FR-09). Responsible member: Nagehan Raziye Dinç.

Milestone 2, sections 8 and 9:
  R  Attendee list of an organizer's event, with check-in status    Q-04, FR-09
  U  Check in a ticket at the door by its ticket code              FR-09

Ownership: functions take `organizer_id`. An organizer passes their own
user_id, so they only see / check in tickets of their own events. An admin
passes None.

Which tickets count as attendees: tickets of PAID orders that are not
cancelled (status 'valid' = not arrived yet, 'used' = checked in). Tickets of
pending, refunded or cancelled orders are not attendees.

Check-in is the database side of scanning a ticket's QR code at the door: the
organizer enters the code, and one UPDATE checks every rule and marks the
ticket in the same statement, so two scans of the same code can never both
succeed.
"""
from datetime import timedelta

from psycopg.rows import dict_row

from crud.venue import contains
from db import get_connection

# Doors open this long before the event starts; check-in closes when the event ends.
CHECKIN_OPENS_BEFORE = timedelta(hours=3)
ATTENDEE_LIST_LIMIT = 500

OWNER_FILTER = "(%(organizer_id)s::int IS NULL OR e.organizer_id = %(organizer_id)s)"

# Tickets of paid orders that are not cancelled, for one event.
ATTENDEE_FROM = """
    FROM ticket t
    JOIN ticket_order o     ON o.order_id = t.order_id
    JOIN users u            ON u.user_id = o.user_id
    JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
    JOIN event e            ON e.event_id = tc.event_id
    WHERE e.event_id = %(event_id)s
      AND {owner}
      AND o.status = 'paid'
      AND t.status IN ('valid', 'used')
"""

# Result codes of check_in_ticket(); routes turn them into messages.
CHECKED_IN = "checked_in"
NOT_FOUND = "not_found"            # no ticket with this code
OTHER_EVENT = "other_event"        # the ticket is for another event
ALREADY_USED = "already_used"
TICKET_CANCELLED = "cancelled"     # ticket cancelled (refund or event cancellation)
NOT_PAID = "not_paid"              # order is pending / refunded / cancelled
EVENT_CLOSED = "event_closed"      # event not published, or outside the check-in window
NOT_ALLOWED = "not_allowed"        # event does not exist or is not the organizer's


# ---------------------------------------------------------------- Q-04 -------

def attendee_summary(event_id: int, organizer_id: int | None) -> dict | None:
    """Counts for the attendee page header: tickets sold, checked in, not arrived,
    per ticket category. None if the event does not exist or is not owned."""
    sql = f"""
        SELECT e.event_id, e.title, e.status, e.start_datetime, e.end_datetime,
               v.name AS venue_name, v.capacity,
               count(t.ticket_id)                                AS sold,
               count(t.ticket_id) FILTER (WHERE t.status = 'used') AS checked_in,
               (now() BETWEEN e.start_datetime - %(opens_before)s AND e.end_datetime
                AND e.status = 'published')                      AS checkin_open
        FROM event e
        JOIN venue v ON v.venue_id = e.venue_id
        LEFT JOIN (ticket t
                   JOIN ticket_order o     ON o.order_id = t.order_id AND o.status = 'paid'
                   JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id)
               ON tc.event_id = e.event_id AND t.status IN ('valid', 'used')
        WHERE e.event_id = %(event_id)s
          AND {OWNER_FILTER}
        GROUP BY e.event_id, v.venue_id
    """
    params = {"event_id": event_id, "organizer_id": organizer_id,
              "opens_before": CHECKIN_OPENS_BEFORE}
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        summary = cur.fetchone()
        if summary is None:
            return None
        cur.execute(f"""
            SELECT tc.name AS ticket_category,
                   count(t.ticket_id)                                  AS sold,
                   count(t.ticket_id) FILTER (WHERE t.status = 'used') AS checked_in
            {ATTENDEE_FROM.format(owner=OWNER_FILTER)}
            GROUP BY tc.ticket_category_id
            ORDER BY tc.price DESC
        """, params)
        summary["by_category"] = cur.fetchall()
        summary["checkin_opens_at"] = summary["start_datetime"] - CHECKIN_OPENS_BEFORE
        return summary


def list_attendees(event_id: int, organizer_id: int | None,
                   status: str | None = None, search: str | None = None) -> list[dict]:
    """Q-04 (FR-09): attendees of an own event — ticket code, attendee name,
    buyer name and e-mail, ticket category, check-in status and time.
    status: None (all), 'valid' (not arrived yet) or 'used' (checked in).
    search: part of a ticket code, attendee name or buyer e-mail.
    Not arrived first, then by attendee name."""
    sql = f"""
        SELECT t.ticket_id, t.ticket_code, t.user_name AS attendee_name, t.status,
               t.checked_in_at, tc.name AS ticket_category, t.price_paid,
               o.order_id, u.full_name AS buyer_name, u.email AS buyer_email
        {ATTENDEE_FROM.format(owner=OWNER_FILTER)}
          AND (%(status)s::varchar IS NULL OR t.status = %(status)s)
          AND (%(search)s::varchar IS NULL
               OR {contains("t.ticket_code", "%(search)s::varchar")}
               OR {contains("t.user_name", "%(search)s::varchar")}
               OR {contains("u.email", "%(search)s::varchar")})
        ORDER BY (t.status = 'used'), t.user_name, t.ticket_id
        LIMIT %(limit)s
    """
    params = {"event_id": event_id, "organizer_id": organizer_id,
              "status": status if status in ("valid", "used") else None,
              "search": (search or "").strip() or None,
              "limit": ATTENDEE_LIST_LIMIT}
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# ---------------------------------------------------------------- U ----------

def check_in_ticket(event_id: int, organizer_id: int | None, ticket_code: str) -> tuple[str, dict | None]:
    """Check in a ticket at the door of an own event (FR-09).

    One UPDATE marks the ticket as used only if every rule holds: the code
    belongs to this event, the ticket is 'valid', its order is 'paid', the event
    is 'published' and the check-in window is open (CHECKIN_OPENS_BEFORE the
    start until the end). status and checked_in_at change together, as
    ticket_checked_in_chk requires. The row lock taken by the UPDATE means two
    scans of the same code cannot both succeed.

    Returns (result code, ticket row). If nothing was updated, a second query
    finds out why, so the door staff gets a clear message."""
    code = (ticket_code or "").strip().lower()
    params = {"event_id": event_id, "organizer_id": organizer_id, "code": code,
              "opens_before": CHECKIN_OPENS_BEFORE}

    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f"""
            UPDATE ticket t
            SET status = 'used', checked_in_at = now()
            FROM ticket_order o, ticket_category tc, event e
            WHERE t.ticket_code = %(code)s
              AND o.order_id = t.order_id
              AND tc.ticket_category_id = t.ticket_category_id
              AND e.event_id = tc.event_id
              AND e.event_id = %(event_id)s
              AND {OWNER_FILTER}
              AND e.status = 'published'
              AND now() BETWEEN e.start_datetime - %(opens_before)s AND e.end_datetime
              AND o.status = 'paid'
              AND t.status = 'valid'
            RETURNING t.ticket_id, t.ticket_code, t.user_name AS attendee_name,
                      t.checked_in_at, tc.name AS ticket_category
        """, params)
        ticket = cur.fetchone()
        if ticket is not None:
            return CHECKED_IN, ticket

        # Nothing changed: find the reason.
        cur.execute(f"""
            SELECT e.event_id, e.status AS event_status,
                   (now() BETWEEN e.start_datetime - %(opens_before)s AND e.end_datetime) AS in_window,
                   {OWNER_FILTER} AS owned
            FROM event e
            WHERE e.event_id = %(event_id)s
        """, params)
        event = cur.fetchone()
        if event is None or not event["owned"]:
            return NOT_ALLOWED, None
        if event["event_status"] != "published" or not event["in_window"]:
            return EVENT_CLOSED, None

        cur.execute("""
            SELECT t.ticket_id, t.ticket_code, t.user_name AS attendee_name, t.status,
                   t.checked_in_at, tc.name AS ticket_category, tc.event_id,
                   o.status AS order_status
            FROM ticket t
            JOIN ticket_order o     ON o.order_id = t.order_id
            JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
            WHERE t.ticket_code = %(code)s
        """, params)
        ticket = cur.fetchone()
        if ticket is None:
            return NOT_FOUND, None
        if ticket["event_id"] != event_id:
            return OTHER_EVENT, None          # do not reveal another event's ticket
        if ticket["status"] == "used":
            return ALREADY_USED, ticket
        if ticket["status"] == "cancelled":
            return TICKET_CANCELLED, ticket
        return NOT_PAID, ticket
