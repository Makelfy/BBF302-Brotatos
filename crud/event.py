"""CRUD operations and complex queries for the event table. Responsible member: Bahadır Karadağ.

Milestone 2, section 8 (all FR-08, role Organizer or Admin):
  C  Create an event
  R  List my events
  U  Edit / publish / cancel an event
  D  Delete an event

Complex queries:
  Q-01  Personalized event feed for a registered user (FR-06)
  Q-02  "People who bought tickets for this event also bought..." co-purchase recommendations.
        It replaces the Q-02 of Milestone 2 (the organizer's event management list).

Ownership: CRUD functions take `organizer_id`. An organizer passes their own user_id,
so they can only touch their own events. An admin passes None to act on any event.
"""
from datetime import datetime, timezone

from psycopg import errors
from psycopg.rows import dict_row

from crud.ticket_order import cancel_orders_of_event
from db import get_connection

EVENT_COLUMNS = """
    e.event_id, e.title, e.description, e.start_datetime, e.end_datetime,
    e.status, e.created_at,
    e.organizer_id, op.display_name AS organizer_name, op.status AS organizer_status,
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
# The event's organizer has a verified profile (not suspended, FR-07).
ORGANIZER_VERIFIED = """
    EXISTS (SELECT 1 FROM organizer_profile vop
            WHERE vop.organizer_id = e.organizer_id AND vop.status = 'verified')
"""
# Edit / delete: a suspended organizer keeps users.role = 'organizer', so the profile
# is checked too. An admin (None) can still act on the event.
VERIFIED_OWNER_FILTER = f"(%(organizer_id)s::int IS NULL OR (e.organizer_id = %(organizer_id)s AND {ORGANIZER_VERIFIED}))"


class EventUpdateError(Exception):
    """Raised when an event edit would violate cross-table venue or ticket rules,
    or when a new start time is not in the future."""


def _check_new_start(start_datetime: datetime) -> None:
    if start_datetime <= datetime.now(timezone.utc):
        raise EventUpdateError("Başlangıç gelecekte bir tarih olmalı.")


VENUE_TAKEN = "Bu mekânda aynı saatlerde yayında olan başka bir etkinlik var. Tarihi veya mekânı değiştir."


# ---------------------------------------------------------------- C ----------

def create_event(organizer_id: int, venue_id: int, category_id: int, title: str,
                 description: str | None, start_datetime: datetime, end_datetime: datetime) -> int | None:
    """Insert an event with status 'draft'. The organizer must have a verified
    profile; venue and category must be existing rows (FK). end > start is
    enforced by CHECK. Returns the new event_id, or None if the organizer is
    not verified. (An admin creating an event passes the organizer's id.)
    Raises EventUpdateError if the start is not in the future."""
    _check_new_start(start_datetime)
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


def list_events(
    organizer_id: int | None,
    status: str | None = None,
    upcoming_only: bool = False,
    verified_only: bool = False,
) -> list[dict]:
    """'List my events': the organizer's events (all events for an admin) with
    venue and category, optionally filtered by status and upcoming/ongoing only,
    ordered by start time. verified_only hides events of organizers who are not
    verified (used by the public list)."""
    sql = f"""
        SELECT {EVENT_COLUMNS}
        {EVENT_JOINS}
        WHERE {OWNER_FILTER}
          AND (%(status)s::varchar IS NULL OR e.status = %(status)s)
          AND (NOT %(upcoming_only)s OR e.end_datetime >= now())
          AND (NOT %(verified_only)s OR op.status = 'verified')
        ORDER BY e.start_datetime
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            sql,
            {
                "organizer_id": organizer_id,
                "status": status,
                "upcoming_only": upcoming_only,
                "verified_only": verified_only,
            },
        )
        return cur.fetchall()


# ---------------------------------------------------------------- U ----------

def update_event(event_id: int, organizer_id: int | None, venue_id: int, category_id: int,
                 title: str, description: str | None,
                 start_datetime: datetime, end_datetime: datetime) -> bool:
    """Edit the details of an own 'draft' or 'published' event inside one transaction.

    Locks the event row (FOR UPDATE, matching ticket_category and buy_tickets) and
    verifies cross-table ticket invariants before updating:
      - the chosen venue's capacity is at least the event's total ticket quota,
      - the new start_datetime is not earlier than any ticket category's sales_end,
      - a changed start_datetime is in the future.

    Completed and cancelled events cannot be edited (nor a published one that has
    ended but is not marked 'completed' yet), and a suspended organizer cannot edit
    their events (returns False). Once an event has started, its start and venue stay.
    Raises EventUpdateError if a cross-table venue/ticket rule would be violated,
    or if a published event would overlap another one at the same venue
    (exclusion constraint event_venue_no_overlap).
    """
    params = {
        "event_id": event_id, "organizer_id": organizer_id,
        "venue_id": venue_id, "category_id": category_id,
        "title": title, "description": description or None,
        "start_datetime": start_datetime, "end_datetime": end_datetime,
    }
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        # Lock event row first (same lock order as ticket_category and buy_tickets).
        cur.execute(
            f"""
            SELECT e.event_id, e.venue_id, e.start_datetime,
                   (e.status = 'published' AND e.start_datetime <= now()) AS running
            FROM event e
            WHERE e.event_id = %(event_id)s
              AND {VERIFIED_OWNER_FILTER}
              AND (e.status = 'draft' OR (e.status = 'published' AND e.end_datetime > now()))
            FOR UPDATE
            """,
            {"event_id": event_id, "organizer_id": organizer_id},
        )
        current = cur.fetchone()
        if current is None:
            return False
        if current["running"] and (start_datetime != current["start_datetime"] or venue_id != current["venue_id"]):
            raise EventUpdateError("Etkinlik başladı; başlangıç zamanı ve mekân artık değiştirilemez.")
        if start_datetime != current["start_datetime"]:
            _check_new_start(start_datetime)

        # Edits at the same venue wait for each other here (as in publish_event), so an
        # overlap raises ExclusionViolation instead of a deadlock. The old venue is locked
        # too, always in id order: two events may swap their venues.
        cur.execute(
            """
            SELECT venue_id, capacity FROM venue
            WHERE venue_id IN (%(new)s, %(old)s)
            ORDER BY venue_id
            FOR NO KEY UPDATE
            """,
            {"new": venue_id, "old": current["venue_id"]},
        )
        venue = next((v for v in cur.fetchall() if v["venue_id"] == venue_id), None)
        if venue is None:
            raise EventUpdateError("Seçtiğin mekân bulunamadı.")

        cur.execute(
            """
            SELECT COALESCE(SUM(quota), 0) AS total_quota,
                   MAX(sales_end)          AS max_sales_end,
                   COALESCE(%(start_datetime)s < MAX(sales_end), FALSE) AS starts_before_sales_end
            FROM ticket_category
            WHERE event_id = %(event_id)s
            """,
            {"event_id": event_id, "start_datetime": start_datetime},
        )
        tier_stats = cur.fetchone()
        total_quota = tier_stats["total_quota"]
        max_sales_end = tier_stats["max_sales_end"]

        if total_quota > venue["capacity"]:
            raise EventUpdateError(
                f"Seçtiğin mekânın kapasitesi ({venue['capacity']}), "
                f"bu etkinliğin toplam bilet kotasından ({total_quota}) düşük."
            )
        if tier_stats["starts_before_sales_end"]:
            raise EventUpdateError(
                "Etkinlik, son bilet satışı bitmeden başlayamaz "
                f"({max_sales_end.strftime('%d.%m.%Y %H:%M')})."
            )

        try:
            cur.execute(
                """
                UPDATE event
                SET venue_id = %(venue_id)s, category_id = %(category_id)s,
                    title = trim(%(title)s), description = %(description)s,
                    start_datetime = %(start_datetime)s, end_datetime = %(end_datetime)s
                WHERE event_id = %(event_id)s
                RETURNING event_id
                """,
                params,
            )
        except errors.ExclusionViolation as exc:
            raise EventUpdateError(VENUE_TAKEN) from exc
        return cur.fetchone() is not None


def publish_event(event_id: int, organizer_id: int | None) -> bool:
    """'draft' -> 'published', only for an event that has not started yet and
    whose organizer is verified (also when an admin publishes it).
    Raises EventUpdateError if another published event overlaps at the venue."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT e.venue_id
            FROM event e
            WHERE e.event_id = %(event_id)s
              AND {OWNER_FILTER}
              AND {ORGANIZER_VERIFIED}
              AND e.status = 'draft'
              AND e.start_datetime > now()
            FOR UPDATE
            """,
            {"event_id": event_id, "organizer_id": organizer_id},
        )
        row = cur.fetchone()
        if row is None:
            return False

        # Serialize concurrent publishes on the same venue (lock order: event -> venue)
        # so the GiST exclusion constraint raises ExclusionViolation instead of deadlocking.
        cur.execute(
            "SELECT 1 FROM venue WHERE venue_id = %(venue_id)s FOR UPDATE",
            {"venue_id": row[0]},
        )
        try:
            cur.execute(
                "UPDATE event SET status = 'published' WHERE event_id = %(event_id)s RETURNING event_id",
                {"event_id": event_id},
            )
            return cur.fetchone() is not None
        except errors.ExclusionViolation as exc:
            raise EventUpdateError(VENUE_TAKEN) from exc


def cancel_event(event_id: int, organizer_id: int | None) -> bool:
    """Cancel an upcoming event. The row is updated, not deleted, so its
    ticket history is kept. A suspended organizer may still cancel: it only
    refunds buyers."""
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


def complete_ended_events() -> int:
    """Automatically transition published events whose end_datetime has passed
    to 'completed'. Returns the number of rows updated."""
    sql = """
        UPDATE event
        SET status = 'completed'
        WHERE status = 'published'
          AND end_datetime < now()
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql)
        return cur.rowcount


# ---------------------------------------------------------------- D ----------

def delete_event(event_id: int, organizer_id: int | None) -> bool:
    """Delete an event only if no ticket has been sold for it (NOT EXISTS check).
    Its ticket categories are removed by ON DELETE CASCADE.
    Returns False if the event does not exist, is not owned (or the organizer is
    not verified), or has tickets (also when one is bought at the same moment: then
    ON DELETE RESTRICT on ticket.ticket_category_id stops the delete)."""
    sql = f"""
        DELETE FROM event e
        WHERE e.event_id = %(event_id)s
          AND {VERIFIED_OWNER_FILTER}
          AND NOT EXISTS (
              SELECT 1
              FROM ticket t
              JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
              WHERE tc.event_id = e.event_id
          )
        RETURNING e.event_id
    """
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(sql, {"event_id": event_id, "organizer_id": organizer_id})
            return cur.fetchone() is not None
    except (errors.ForeignKeyViolation, errors.RestrictViolation):
        return False


# ---------------------------------------------------------------- Q-01 -------

def personalized_feed(user_id: int, limit: int = 25) -> list[dict]:
    """Q-01 (FR-06): personalized upcoming event feed for a registered user.

    Ranks upcoming published events (excluding the user's own events and any
    event they already hold a non-cancelled ticket for) by:
      1. Followed organizer (+4)
      2. Category of the user's past paid tickets (+2)
      3. Category of the user's favorited events (+1)
      4. Popularity tie-breaker (paid tickets sold + favorites)
      5. Soonest start time

    Cold-start fallback: if the user has no matching personalized events (for
    example a brand-new account with no follows, favorites, or purchases), the
    WHERE clause automatically falls back to the most popular upcoming events
    (`is_personalized = False`, reason = 'Popular upcoming event').

    Techniques: multiple CTEs, UNION ALL + GROUP BY + BOOL_OR, multi-table
    JOIN and LEFT JOIN, conditional aggregation with FILTER, correlated
    NOT EXISTS nested subquery, CASE scoring and reason labeling, fallback
    NOT EXISTS check.
    """
    sql = """
        WITH preferred_categories AS (
            SELECT category_id,
                   BOOL_OR(src = 'purchase') AS from_purchase,
                   BOOL_OR(src = 'favorite') AS from_favorite
            FROM (
                SELECT e.category_id, 'purchase' AS src
                FROM ticket_order o
                JOIN ticket t           ON t.order_id = o.order_id
                JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
                JOIN event e            ON e.event_id = tc.event_id
                WHERE o.user_id = %(user_id)s
                  AND o.status = 'paid'
                  AND t.status <> 'cancelled'
                UNION ALL
                SELECT e.category_id, 'favorite' AS src
                FROM favorite f
                JOIN event e ON e.event_id = f.event_id
                WHERE f.user_id = %(user_id)s
            ) signals
            GROUP BY category_id
        ),
        event_sales AS (
            SELECT tc.event_id,
                   MIN(tc.price) AS min_price,
                   COUNT(t.ticket_id) FILTER (
                       WHERE o.status = 'paid' AND t.status <> 'cancelled'
                   ) AS tickets_sold
            FROM ticket_category tc
            LEFT JOIN ticket t       ON t.ticket_category_id = tc.ticket_category_id
            LEFT JOIN ticket_order o ON o.order_id = t.order_id
            GROUP BY tc.event_id
        ),
        event_favorites AS (
            SELECT event_id, COUNT(*) AS favorite_count
            FROM favorite
            GROUP BY event_id
        ),
        scored AS (
            SELECT e.event_id, e.title, e.start_datetime, e.end_datetime,
                   e.organizer_id, op.display_name AS organizer_name,
                   e.venue_id,     v.name          AS venue_name,
                   v.district      AS venue_district,
                   v.city          AS venue_city,
                   e.category_id,  c.name          AS category_name,
                   es.min_price,
                   COALESCE(es.tickets_sold, 0)    AS tickets_sold,
                   COALESCE(ef.favorite_count, 0)  AS favorite_count,
                   (fl.follow_id IS NOT NULL)      AS is_followed,
                   COALESCE(pc.from_purchase, FALSE) AS in_bought_category,
                   COALESCE(pc.from_favorite, FALSE) AS in_favorited_category,
                   (CASE WHEN fl.follow_id IS NOT NULL THEN 4 ELSE 0 END
                    + CASE WHEN COALESCE(pc.from_purchase, FALSE) THEN 2 ELSE 0 END
                    + CASE WHEN COALESCE(pc.from_favorite, FALSE) THEN 1 ELSE 0 END) AS relevance_score
            FROM event e
            JOIN organizer_profile op         ON op.organizer_id = e.organizer_id
            JOIN venue v                      ON v.venue_id      = e.venue_id
            JOIN category c                   ON c.category_id   = e.category_id
            LEFT JOIN follow fl               ON fl.organizer_id = e.organizer_id
                                             AND fl.user_id      = %(user_id)s
            LEFT JOIN preferred_categories pc ON pc.category_id  = e.category_id
            LEFT JOIN event_sales es          ON es.event_id     = e.event_id
            LEFT JOIN event_favorites ef      ON ef.event_id     = e.event_id
            WHERE e.status = 'published'
              AND e.start_datetime > now()
              AND op.status = 'verified'
              AND e.organizer_id <> %(user_id)s
              AND NOT EXISTS (
                  SELECT 1
                  FROM ticket_order o2
                  JOIN ticket t2           ON t2.order_id = o2.order_id
                  JOIN ticket_category tc2 ON tc2.ticket_category_id = t2.ticket_category_id
                  WHERE o2.user_id = %(user_id)s
                    AND tc2.event_id = e.event_id
                    AND o2.status IN ('pending', 'paid')
                    AND t2.status <> 'cancelled'
              )
        )
        SELECT event_id, title, start_datetime, end_datetime,
               organizer_id, organizer_name,
               venue_id, venue_name, venue_district, venue_city,
               category_id, category_name,
               min_price, tickets_sold, favorite_count,
               is_followed, in_bought_category, in_favorited_category,
               relevance_score,
               (relevance_score > 0) AS is_personalized,
               CASE
                   WHEN is_followed AND (in_bought_category OR in_favorited_category)
                       THEN 'You follow this organizer & like ' || category_name
                   WHEN is_followed
                       THEN 'You follow this organizer'
                   WHEN in_bought_category AND in_favorited_category
                       THEN 'Based on your tickets & favorites in ' || category_name
                   WHEN in_bought_category
                       THEN 'Based on your past tickets in ' || category_name
                   WHEN in_favorited_category
                       THEN 'Matches your favorited category: ' || category_name
                   ELSE 'Popular upcoming event'
               END AS reason
        FROM scored
        WHERE relevance_score > 0
           OR NOT EXISTS (SELECT 1 FROM scored WHERE relevance_score > 0)
        ORDER BY relevance_score DESC,
                 (tickets_sold + favorite_count) DESC,
                 start_datetime ASC
        LIMIT %(limit)s
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"user_id": user_id, "limit": limit})
        return cur.fetchall()


# ---------------------------------------------------------------- Q-02 -------

def related_events_by_copurchase(
    event_id: int,
    limit: int = 6,
    min_shared_buyers: int = 1,
) -> list[dict]:
    """Q-02: 'People who bought tickets for this event also bought...'

    Finds other upcoming published events that still have available ticket
    quota and share at least `min_shared_buyers` paid ticket buyers with
    `event_id`, ordered by the number of shared buyers descending, then soonest
    start time.

    Techniques: CTE (`buyer_events`), self-join on `buyer_events` (`b1`/`b2`)
    to pair distinct events bought by the same user, multi-table JOINs for
    event details, correlated EXISTS nested query with an inner COUNT subquery
    to exclude sold-out events, correlated scalar subquery for lowest price,
    GROUP BY, COUNT(DISTINCT), HAVING.
    """
    sql = """
        WITH buyer_events AS (
            SELECT DISTINCT o.user_id, tc.event_id
            FROM ticket_order o
            JOIN ticket t           ON t.order_id = o.order_id
            JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
            WHERE o.status = 'paid'
              AND t.status <> 'cancelled'
        )
        SELECT e.event_id,
               e.title,
               e.start_datetime,
               e.organizer_id,
               op.display_name AS organizer_name,
               v.name          AS venue_name,
               v.district      AS venue_district,
               v.city          AS venue_city,
               c.name          AS category_name,
               COUNT(DISTINCT b2.user_id) AS shared_buyers,
               (SELECT MIN(tc2.price)
                FROM ticket_category tc2
                WHERE tc2.event_id = e.event_id) AS min_price
        FROM buyer_events b1
        JOIN buyer_events b2      ON b2.user_id = b1.user_id
                                 AND b2.event_id <> b1.event_id
        JOIN event e              ON e.event_id      = b2.event_id
        JOIN organizer_profile op ON op.organizer_id = e.organizer_id
        JOIN venue v              ON v.venue_id      = e.venue_id
        JOIN category c           ON c.category_id   = e.category_id
        WHERE b1.event_id = %(event_id)s
          AND op.status = 'verified'
          AND e.status = 'published'
          AND e.start_datetime > now()
          AND EXISTS (
              SELECT 1
              FROM ticket_category tc_avail
              WHERE tc_avail.event_id = e.event_id
                AND tc_avail.quota > (
                    SELECT COUNT(*)
                    FROM ticket t_sold
                    JOIN ticket_order o_sold ON o_sold.order_id = t_sold.order_id
                    WHERE t_sold.ticket_category_id = tc_avail.ticket_category_id
                      AND o_sold.status IN ('pending', 'paid')
                      AND t_sold.status <> 'cancelled'
                )
          )
        GROUP BY e.event_id, e.title, e.start_datetime,
                 e.organizer_id, op.display_name,
                 v.name, v.district, v.city, c.name
        HAVING COUNT(DISTINCT b2.user_id) >= %(min_shared_buyers)s
        ORDER BY shared_buyers DESC, e.start_datetime ASC
        LIMIT %(limit)s
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            sql,
            {
                "event_id": event_id,
                "min_shared_buyers": min_shared_buyers,
                "limit": limit,
            },
        )
        return cur.fetchall()
