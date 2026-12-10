"""CRUD operations for the favorite table. Responsible member: Mehmet Furkan Unutan.

Milestone 2, section 8 (all FR-03, role Registered User):
  C  Add an event to favorites
  R  View "My Favorites"
  U  Edit the personal note
  D  Remove a favorite

Complex query (Milestone 2, section 9):
  Q-10  Favorite-to-purchase conversion by category (FR-06, FR-14)

Ownership: every function takes the logged-in user's `user_id`, so a user
can only read or change their own favorites.
Only 'published' events can be favorited. This is a rule across two tables,
so it cannot be a CHECK; the INSERT ... SELECT below applies it.
"""
from psycopg import errors
from psycopg.rows import dict_row

from db import get_connection

NOTES_MAX_LENGTH = 500  # favorite.notes VARCHAR(500)


# ---------------------------------------------------------------- C ----------

def add_favorite(user_id: int, event_id: int, notes: str | None = None) -> bool:
    """Save a published event for the user. Saving the same event again has
    no effect (ON CONFLICT DO NOTHING). Returns True only if a new row was
    added; False means already saved, or the event is missing / not published.

    If the event (or the user) is deleted by another transaction between the
    SELECT and the foreign-key check, PostgreSQL raises ForeignKeyViolation;
    that is the same outcome as "event missing", so it also returns False."""
    sql = """
        INSERT INTO favorite (user_id, event_id, notes)
        SELECT %(user_id)s, e.event_id, NULLIF(btrim(%(notes)s), '')
        FROM event e
        WHERE e.event_id = %(event_id)s
          AND e.status = 'published'
        ON CONFLICT (user_id, event_id) DO NOTHING
        RETURNING favorite_id
    """
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(sql, {"user_id": user_id, "event_id": event_id, "notes": notes or ""})
            return cur.fetchone() is not None
    except errors.ForeignKeyViolation:
        return False


# ---------------------------------------------------------------- R ----------

def list_user_favorites(user_id: int) -> list[dict]:
    """'My Favorites': the user's saved events with venue, category and the
    lowest ticket price. Upcoming published events come first (soonest first);
    past or cancelled ones are listed after them (most recent first)."""
    sql = """
        SELECT f.favorite_id, f.event_id, f.notes, f.created_at,
               e.title AS event_title, e.start_datetime, e.status AS event_status,
               v.name AS venue_name, v.district AS venue_district, v.city AS venue_city,
               c.name AS category_name,
               (SELECT MIN(tc.price)
                FROM ticket_category tc
                WHERE tc.event_id = e.event_id) AS min_price
        FROM favorite f
        JOIN event e    ON e.event_id = f.event_id
        JOIN venue v    ON v.venue_id = e.venue_id
        JOIN category c ON c.category_id = e.category_id
        WHERE f.user_id = %(user_id)s
        ORDER BY (e.start_datetime < now() OR e.status <> 'published'),
                 CASE WHEN e.start_datetime >= now() AND e.status = 'published'
                      THEN e.start_datetime END ASC,
                 e.start_datetime DESC
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"user_id": user_id})
        return cur.fetchall()


def get_favorite_status(event_id: int, user_id: int | None) -> dict:
    """Event page: how many users saved the event and whether this user did.
    A visitor passes user_id=None, so is_favorite is False."""
    sql = """
        SELECT COUNT(*) AS favorite_count,
               COALESCE(bool_or(user_id = %(user_id)s::int), false) AS is_favorite
        FROM favorite
        WHERE event_id = %(event_id)s
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"event_id": event_id, "user_id": user_id})
        return cur.fetchone()


# ---------------------------------------------------------------- U ----------

def update_favorite_note(favorite_id: int, user_id: int, notes: str | None) -> bool:
    """Change the personal note of the user's own favorite (an empty note is
    stored as NULL). Returns False if the favorite is not the user's."""
    sql = """
        UPDATE favorite
        SET    notes = NULLIF(btrim(%(notes)s), '')
        WHERE  favorite_id = %(favorite_id)s
          AND  user_id = %(user_id)s
        RETURNING favorite_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"favorite_id": favorite_id, "user_id": user_id, "notes": notes or ""})
        return cur.fetchone() is not None


# ---------------------------------------------------------------- D ----------

def remove_favorite(user_id: int, event_id: int) -> bool:
    """Remove the user's favorite for the given event (the event page button
    works by event). Returns False if it was not saved."""
    sql = """
        DELETE FROM favorite
        WHERE event_id = %(event_id)s
          AND user_id = %(user_id)s
        RETURNING favorite_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"user_id": user_id, "event_id": event_id})
        return cur.fetchone() is not None


# ---------------------------------------------------------------- Q-10 -------

def favorite_conversion_by_category(min_favorites: int = 1) -> list[dict]:
    """Q-10: for each category, how many favorites were saved and what share
    of them the same user later turned into a paid ticket for that event.

    Techniques: a CTE groups paid, non-cancelled tickets into one row per
    (user, event) pair with the latest payment time, so a user who bought
    several tickets is counted once. Favorites are LEFT JOINed to it; a match
    paid at or after the favorite was saved means "converted". GROUP BY
    category, HAVING drops categories with fewer than `min_favorites`
    favorites."""
    sql = """
        WITH bought AS (
            SELECT o.user_id, tc.event_id, MAX(o.paid_at) AS last_paid_at
            FROM ticket t
            JOIN ticket_order o     ON o.order_id = t.order_id
            JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
            WHERE o.status = 'paid'
              AND t.status <> 'cancelled'
            GROUP BY o.user_id, tc.event_id
        )
        SELECT c.category_id,
               c.name,
               COUNT(*)                                      AS favorites,
               COUNT(b.user_id)                              AS converted,
               ROUND(100.0 * COUNT(b.user_id) / COUNT(*), 1) AS conversion_pct
        FROM favorite f
        JOIN event e       ON e.event_id = f.event_id
        JOIN category c    ON c.category_id = e.category_id
        LEFT JOIN bought b ON b.user_id = f.user_id
                          AND b.event_id = f.event_id
                          AND b.last_paid_at >= f.created_at
        GROUP BY c.category_id, c.name
        HAVING COUNT(*) >= %(min_favorites)s
        ORDER BY conversion_pct DESC, favorites DESC
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"min_favorites": min_favorites})
        return cur.fetchall()
