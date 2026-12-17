"""CRUD operations for the event table. Responsible member: Bahadır Karadağ.

Milestone 2, section 8 (all FR-08, role Organizer or Admin):
  C  Create an event
  R  List my events
  U  Edit / publish / cancel an event
  D  Delete an event

Ownership: functions take `organizer_id`. An organizer passes their own user_id,
so they can only touch their own events. An admin passes None to act on any event.
"""
from datetime import datetime

from psycopg.rows import dict_row

from crud.ticket_order import cancel_orders_of_event
from db import get_connection

EVENT_COLUMNS = """
    e.event_id, e.title, e.description, e.start_datetime, e.end_datetime,
    e.status, e.created_at,
    e.organizer_id, op.display_name AS organizer_name,
    e.venue_id,     v.name          AS venue_name, v.district AS venue_district, v.city AS venue_city,
    e.category_id,  c.name          AS category_name
"""
EVENT_JOINS = """
    FROM event e
    JOIN organizer_profile op ON op.organizer_id = e.organizer_id
    JOIN venue v              ON v.venue_id      = e.venue_id
    JOIN category c           ON c.category_id   = e.category_id
"""
# Added to WHERE clauses: an organizer only matches their own events, an admin (None) matches all.
OWNER_FILTER = "(%(organizer_id)s::int IS NULL OR e.organizer_id = %(organizer_id)s)"


# ---------------------------------------------------------------- C ----------

def create_event(organizer_id: int, venue_id: int, category_id: int, title: str,
                 description: str | None, start_datetime: datetime, end_datetime: datetime) -> int | None:
    """Insert an event with status 'draft'. The organizer must have a verified
    profile; venue and category must be existing rows (FK). end > start is
    enforced by CHECK. Returns the new event_id, or None if the organizer is
    not verified. (An admin creating an event passes the organizer's id.)"""
    sql = """
        INSERT INTO event (organizer_id, venue_id, category_id, title, description,
                           start_datetime, end_datetime)
        SELECT op.organizer_id, %(venue_id)s, %(category_id)s, trim(%(title)s), %(description)s,
               %(start_datetime)s, %(end_datetime)s
        FROM organizer_profile op
        WHERE op.organizer_id = %(organizer_id)s AND op.status = 'verified'
        RETURNING event_id
    """
    params = {
        "organizer_id": organizer_id, "venue_id": venue_id, "category_id": category_id,
        "title": title, "description": description or None,
        "start_datetime": start_datetime, "end_datetime": end_datetime,
    }
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else None


# ---------------------------------------------------------------- R ----------

def get_event(event_id: int) -> dict | None:
    """One event with its organizer, venue and category names."""
    sql = f"SELECT {EVENT_COLUMNS} {EVENT_JOINS} WHERE e.event_id = %(event_id)s"
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"event_id": event_id})
        return cur.fetchone()


def list_events(organizer_id: int | None, status: str | None = None) -> list[dict]:
    """'List my events': the organizer's events (all events for an admin) with
    venue and category, optionally filtered by status, ordered by start time."""
    sql = f"""
        SELECT {EVENT_COLUMNS}
        {EVENT_JOINS}
        WHERE {OWNER_FILTER}
          AND (%(status)s::varchar IS NULL OR e.status = %(status)s)
        ORDER BY e.start_datetime
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"organizer_id": organizer_id, "status": status})
        return cur.fetchall()


# ---------------------------------------------------------------- U ----------

def update_event(event_id: int, organizer_id: int | None, venue_id: int, category_id: int,
                 title: str, description: str | None,
                 start_datetime: datetime, end_datetime: datetime) -> bool:
    """Edit the details of an own 'draft' or 'published' event.
    Completed and cancelled events cannot be edited. Returns True if updated."""
    sql = f"""
        UPDATE event e
        SET venue_id = %(venue_id)s, category_id = %(category_id)s,
            title = trim(%(title)s), description = %(description)s,
            start_datetime = %(start_datetime)s, end_datetime = %(end_datetime)s
        WHERE e.event_id = %(event_id)s
          AND {OWNER_FILTER}
          AND e.status IN ('draft', 'published')
        RETURNING e.event_id
    """
    params = {
        "event_id": event_id, "organizer_id": organizer_id,
        "venue_id": venue_id, "category_id": category_id,
        "title": title, "description": description or None,
        "start_datetime": start_datetime, "end_datetime": end_datetime,
    }
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone() is not None


def publish_event(event_id: int, organizer_id: int | None) -> bool:
    """'draft' -> 'published', only for an event that has not started yet."""
    sql = f"""
        UPDATE event e SET status = 'published'
        WHERE e.event_id = %(event_id)s
          AND {OWNER_FILTER}
          AND e.status = 'draft'
          AND e.start_datetime > now()
        RETURNING e.event_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"event_id": event_id, "organizer_id": organizer_id})
        return cur.fetchone() is not None


def cancel_event(event_id: int, organizer_id: int | None) -> bool:
    """Cancel an upcoming event. The row is updated, not deleted, so its
    ticket history is kept."""
    sql = f"""
        UPDATE event e SET status = 'cancelled'
        WHERE e.event_id = %(event_id)s
          AND {OWNER_FILTER}
          AND e.status IN ('draft', 'published')
          AND e.start_datetime > now()
        RETURNING e.event_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"event_id": event_id, "organizer_id": organizer_id})
        if cur.fetchone() is None:
            return False
        # same transaction: refund / cancel the orders and tickets of the event.
        cancel_orders_of_event(cur, event_id)
        return True


# ---------------------------------------------------------------- D ----------

def delete_event(event_id: int, organizer_id: int | None) -> bool:
    """Delete an event only if no ticket has been sold for it (NOT EXISTS check).
    Its ticket categories are removed by ON DELETE CASCADE.
    Returns False if the event does not exist, is not owned, or has tickets."""
    sql = f"""
        DELETE FROM event e
        WHERE e.event_id = %(event_id)s
          AND {OWNER_FILTER}
          AND NOT EXISTS (
              SELECT 1
              FROM ticket t
              JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
              WHERE tc.event_id = e.event_id
          )
        RETURNING e.event_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"event_id": event_id, "organizer_id": organizer_id})
        return cur.fetchone() is not None
