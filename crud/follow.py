"""CRUD operations and complex query Q-09 for the follow table.
Responsible member: Ömer Faruk Demir.

Milestone 2, section 8 (all FR-03):
  C  Follow an organizer       (Registered User — verified organizers only)
  R  View followed organizers  (Registered User — newest follow first)
  R  Show follower count       (Everyone — COUNT with GROUP BY)
  D  Unfollow an organizer     (Registered User)

Complex query (Milestone 2/3, section 9):
  Q-09  Most-followed organizers with recent 30-day growth and RANK() (FR-03)
"""
from psycopg import errors
from psycopg.rows import dict_row

from db import get_connection


class CannotFollowSelf(Exception):
    """Raised when a user tries to follow their own organizer profile."""


# ---------------------------------------------------------------- C ----------

def follow_organizer(user_id: int, organizer_id: int) -> bool:
    """Insert a follow for a verified organizer. Following the same organizer
    again has no effect (ON CONFLICT DO NOTHING) and returns False.
    Self-follows are blocked by CHECK (user_id <> organizer_id) and raise
    CannotFollowSelf. An organizer deleted at the same moment (ForeignKeyViolation)
    counts as not found: False."""
    sql = """
        INSERT INTO follow (user_id, organizer_id)
        SELECT %(user_id)s, op.organizer_id
        FROM organizer_profile op
        WHERE op.organizer_id = %(organizer_id)s
          AND op.status = 'verified'
        ON CONFLICT (user_id, organizer_id) DO NOTHING
        RETURNING follow_id
    """
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(sql, {"user_id": user_id, "organizer_id": organizer_id})
            return cur.fetchone() is not None
    except errors.ForeignKeyViolation:
        return False
    except errors.CheckViolation as exc:
        if exc.diag.constraint_name == "follow_no_self_chk":
            raise CannotFollowSelf(user_id) from exc
        raise


# ---------------------------------------------------------------- R ----------

def list_followed_organizers(user_id: int) -> list[dict]:
    """Return the organizers the logged-in user follows with their display
    names, newest follow first."""
    sql = """
        SELECT
            f.follow_id,
            f.organizer_id,
            f.followed_at,
            op.display_name,
            op.bio,
            op.contact_email,
            op.website,
            op.status
        FROM follow f
        JOIN organizer_profile op ON op.organizer_id = f.organizer_id
        WHERE f.user_id = %(user_id)s
        ORDER BY f.followed_at DESC
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"user_id": user_id})
        return cur.fetchall()


def get_follower_count(organizer_id: int) -> int:
    """Count the followers of an organizer (COUNT with GROUP BY) for the
    organizer's profile page."""
    sql = """
        SELECT op.organizer_id, COUNT(f.follow_id) AS follower_count
        FROM organizer_profile op
        LEFT JOIN follow f ON f.organizer_id = op.organizer_id
        WHERE op.organizer_id = %(organizer_id)s
        GROUP BY op.organizer_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"organizer_id": organizer_id})
        row = cur.fetchone()
        return row[1] if row else 0


def get_follower_counts(organizer_ids: list[int] | None = None) -> dict[int, int]:
    """Return {organizer_id: follower_count} using COUNT with GROUP BY.
    If organizer_ids is None, returns counts for all organizer profiles."""
    sql = """
        SELECT op.organizer_id, COUNT(f.follow_id) AS follower_count
        FROM organizer_profile op
        LEFT JOIN follow f ON f.organizer_id = op.organizer_id
        WHERE (%(organizer_ids)s::int[] IS NULL OR op.organizer_id = ANY(%(organizer_ids)s))
        GROUP BY op.organizer_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"organizer_ids": organizer_ids})
        return {org_id: count for org_id, count in cur.fetchall()}


def is_following(user_id: int, organizer_id: int) -> bool:
    """Return True if user_id currently follows organizer_id."""
    sql = """
        SELECT 1
        FROM follow
        WHERE user_id = %(user_id)s
          AND organizer_id = %(organizer_id)s
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"user_id": user_id, "organizer_id": organizer_id})
        return cur.fetchone() is not None


# ---------------------------------------------------------------- D ----------

def unfollow_organizer(user_id: int, organizer_id: int) -> bool:
    """Delete the follow row of the logged-in user for the given organizer.
    Returns True if a follow row was removed."""
    sql = """
        DELETE FROM follow
        WHERE user_id = %(user_id)s
          AND organizer_id = %(organizer_id)s
        RETURNING follow_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"user_id": user_id, "organizer_id": organizer_id})
        return cur.fetchone() is not None


# ---------------------------------------------------------------- Q-09 -------

def list_most_followed_organizers(limit: int = 25, days: int = 30) -> list[dict]:
    """Q-09 (FR-03): Most-followed verified organizers ranked by followers,
    alongside recent follower growth over the last `days` days (default 30).

    Tables: follow, organizer_profile.
    Techniques: LEFT JOIN, COUNT, conditional aggregation with FILTER
    (followed in the last N days), GROUP BY, and RANK() window function.
    """
    sql = """
        SELECT
            RANK() OVER (ORDER BY COUNT(f.follow_id) DESC) AS follower_rank,
            op.organizer_id,
            op.display_name,
            op.bio,
            op.contact_email,
            op.website,
            op.status,
            COUNT(f.follow_id) AS follower_count,
            COUNT(f.follow_id) FILTER (
                WHERE f.followed_at >= now() - make_interval(days => %(days)s)
            ) AS recent_follows
        FROM organizer_profile op
        LEFT JOIN follow f ON f.organizer_id = op.organizer_id
        WHERE op.status = 'verified'
        GROUP BY
            op.organizer_id,
            op.display_name,
            op.bio,
            op.contact_email,
            op.website,
            op.status
        ORDER BY follower_rank ASC, recent_follows DESC, op.display_name ASC
        LIMIT %(limit)s
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"limit": limit, "days": days})
        return cur.fetchall()
