"""CRUD operations and complex query Q-05 for the organizer_profile table.
Responsible member: Ömer Faruk Demir.

Milestone 2, section 8 (all FR-07):
  C  Apply to become an organizer   (Registered User)
  R  List pending applications      (Admin)
  U  Approve, reject or suspend an organizer (Admin)
  U  Edit own organizer profile     (Organizer)
  D  Withdraw an application        (Registered User, only while 'pending')
  D  Delete an organizer profile    (Admin, only without events)

Complex query (Milestone 2/3, section 9):
  Q-05  Organizer public profile stats (FR-03, FR-07)
"""
from psycopg import errors
from psycopg.rows import dict_row

from db import get_connection

PROFILE_COLUMNS = """
    op.organizer_id, op.display_name, op.bio, op.contact_email, op.website,
    op.status, op.applied_at, op.verified_at, op.verified_by,
    op.rejected_at, op.rejected_by, op.rejection_reason,
    u.full_name AS user_full_name, u.email AS user_email, u.role AS user_role,
    v.full_name AS verified_by_name
"""
PROFILE_JOINS = """
    FROM organizer_profile op
    JOIN users u      ON u.user_id = op.organizer_id
    LEFT JOIN users v ON v.user_id = op.verified_by
"""


class AlreadyApplied(Exception):
    """Raised when a user applies for an organizer profile a second time."""


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


# ---------------------------------------------------------------- C ----------

def apply_organizer(
    user_id: int,
    display_name: str,
    bio: str | None = None,
    contact_email: str | None = None,
    website: str | None = None,
) -> dict:
    """Insert a new organizer profile with status 'pending'. A user can apply
    only once (organizer_id is the primary key). Raises AlreadyApplied on
    duplicate submission."""
    sql = """
        INSERT INTO organizer_profile (
            organizer_id, display_name, bio, contact_email, website
        )
        VALUES (
            %(user_id)s, trim(%(display_name)s), %(bio)s, %(contact_email)s, %(website)s
        )
        RETURNING
            organizer_id, display_name, bio, contact_email, website,
            status, applied_at, verified_at, verified_by
    """
    params = {
        "user_id": user_id,
        "display_name": display_name,
        "bio": _clean_optional(bio),
        "contact_email": _clean_optional(contact_email),
        "website": _clean_optional(website),
    }
    try:
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchone()
    except errors.UniqueViolation as exc:
        raise AlreadyApplied(user_id) from exc


# ---------------------------------------------------------------- R ----------

def get_organizer_profile(organizer_id: int) -> dict | None:
    """Return one organizer profile with applicant and verifying admin details."""
    sql = f"SELECT {PROFILE_COLUMNS} {PROFILE_JOINS} WHERE op.organizer_id = %(organizer_id)s"
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"organizer_id": organizer_id})
        return cur.fetchone()


def list_pending_applications() -> list[dict]:
    """Admin queue: pending organizer profiles with applicant name and e-mail,
    oldest application first."""
    sql = """
        SELECT
            op.organizer_id, op.display_name, op.bio, op.contact_email,
            op.website, op.status, op.applied_at,
            u.full_name, u.email
        FROM organizer_profile op
        JOIN users u ON u.user_id = op.organizer_id
        WHERE op.status = 'pending'
        ORDER BY op.applied_at ASC
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql)
        return cur.fetchall()


def list_organizers(status: str | None = "verified") -> list[dict]:
    """List organizer profiles, optionally filtered by status."""
    sql = f"""
        SELECT {PROFILE_COLUMNS}
        {PROFILE_JOINS}
        WHERE (%(status)s::varchar IS NULL OR op.status = %(status)s)
        ORDER BY op.display_name ASC
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"status": status})
        return cur.fetchall()


# ---------------------------------------------------------------- U ----------

def approve_organizer(organizer_id: int, admin_id: int) -> bool:
    """Admin action (FR-07). In one transaction: verify that admin_id is an
    active admin, set status = 'verified', verified_at = now() and
    verified_by = admin_id, and set users.role = 'organizer'.
    A rejected application can also be approved later; its rejected_* columns
    are kept as history. Nobody can approve their own application.
    Returns True if the profile was verified."""
    with get_connection() as conn, conn.cursor() as cur:
        # Same lock order as crud/admin_users.change_role (users, then profile),
        # so approving and demoting the same person cannot deadlock.
        # A deactivated account cannot be approved: its events would be on sale again.
        cur.execute(
            "SELECT 1 FROM users WHERE user_id = %(organizer_id)s AND is_active FOR NO KEY UPDATE",
            {"organizer_id": organizer_id},
        )
        if cur.fetchone() is None:
            return False
        cur.execute(
            """
            UPDATE organizer_profile
            SET status = 'verified',
                verified_at = now(),
                verified_by = %(admin_id)s
            WHERE organizer_id = %(organizer_id)s
              AND status IN ('pending', 'suspended', 'rejected')
              AND organizer_id <> %(admin_id)s
              AND EXISTS (
                  SELECT 1
                  FROM users
                  WHERE user_id = %(admin_id)s
                    AND role = 'admin'
                    AND is_active = TRUE
              )
            RETURNING organizer_id
            """,
            {"organizer_id": organizer_id, "admin_id": admin_id},
        )
        if cur.fetchone() is None:
            return False

        cur.execute(
            """
            UPDATE users
            SET role = 'organizer'
            WHERE user_id = %(organizer_id)s
              AND role <> 'admin'
            """,
            {"organizer_id": organizer_id},
        )
        return True


def reject_organizer(organizer_id: int, admin_id: int, reason: str | None = None) -> bool:
    """Admin action (FR-07). Turn down a pending application: status = 'rejected'
    with who, when and (optionally) why. The row is kept, so the decision stays on
    record and the user cannot apply again. Returns True if a pending application
    was rejected by an active admin."""
    sql = """
        UPDATE organizer_profile
        SET status = 'rejected',
            rejected_at = now(),
            rejected_by = %(admin_id)s,
            rejection_reason = %(reason)s
        WHERE organizer_id = %(organizer_id)s
          AND status = 'pending'
          AND organizer_id <> %(admin_id)s
          AND EXISTS (
              SELECT 1
              FROM users
              WHERE user_id = %(admin_id)s
                AND role = 'admin'
                AND is_active = TRUE
          )
        RETURNING organizer_id
    """
    params = {"organizer_id": organizer_id, "admin_id": admin_id, "reason": _clean_optional(reason)}
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone() is not None


def suspend_organizer(organizer_id: int) -> bool:
    """Admin action (FR-07). Suspend a verified organizer. users.role stays
    'organizer', so every write path checks the profile status as well: the
    organizer's events cannot be edited, published or deleted by them and their
    tickets are not sold until an admin approves the profile again.
    Returns True if updated."""
    sql = """
        UPDATE organizer_profile
        SET status = 'suspended'
        WHERE organizer_id = %(organizer_id)s
          AND status = 'verified'
        RETURNING organizer_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"organizer_id": organizer_id})
        return cur.fetchone() is not None


def update_organizer_profile(
    organizer_id: int,
    display_name: str,
    bio: str | None = None,
    contact_email: str | None = None,
    website: str | None = None,
) -> dict | None:
    """Organizer action (FR-07). Update display_name, bio, contact_email and
    website for the logged-in organizer's own profile."""
    sql = """
        UPDATE organizer_profile
        SET display_name = trim(%(display_name)s),
            bio = %(bio)s,
            contact_email = %(contact_email)s,
            website = %(website)s
        WHERE organizer_id = %(organizer_id)s
        RETURNING
            organizer_id, display_name, bio, contact_email, website,
            status, applied_at, verified_at, verified_by
    """
    params = {
        "organizer_id": organizer_id,
        "display_name": display_name,
        "bio": _clean_optional(bio),
        "contact_email": _clean_optional(contact_email),
        "website": _clean_optional(website),
    }
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchone()


# ---------------------------------------------------------------- D ----------

def withdraw_application(organizer_id: int) -> bool:
    """Registered User action (FR-07). Delete the user's own organizer profile
    only while its status is 'pending'. Returns True if deleted."""
    sql = """
        DELETE FROM organizer_profile
        WHERE organizer_id = %(organizer_id)s
          AND status = 'pending'
        RETURNING organizer_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"organizer_id": organizer_id})
        return cur.fetchone() is not None


def delete_organizer_profile(organizer_id: int, admin_id: int) -> str:
    """Admin action (FR-07). Delete an organizer profile that has no events and give
    the account the role 'user' again, in one transaction. The followers go with it
    (ON DELETE CASCADE). Returns 'deleted', 'has_events' or 'not_found'."""
    params = {"organizer_id": organizer_id, "admin_id": admin_id}
    try:
        with get_connection() as conn, conn.cursor() as cur:
            # Same lock order as approve_organizer (users, then profile). NOT EXISTS: a profile
            # with events is not locked, so this cannot deadlock with a ticket purchase.
            cur.execute("SELECT 1 FROM users WHERE user_id = %(organizer_id)s FOR UPDATE", params)
            cur.execute(
                """
                DELETE FROM organizer_profile
                WHERE organizer_id = %(organizer_id)s
                  AND EXISTS (SELECT 1 FROM users
                              WHERE user_id = %(admin_id)s AND role = 'admin' AND is_active)
                  AND NOT EXISTS (SELECT 1 FROM event WHERE organizer_id = %(organizer_id)s)
                RETURNING organizer_id
                """,
                params,
            )
            if cur.fetchone() is None:
                cur.execute("SELECT 1 FROM event WHERE organizer_id = %(organizer_id)s LIMIT 1", params)
                return "has_events" if cur.fetchone() else "not_found"
            cur.execute(
                "UPDATE users SET role = 'user' WHERE user_id = %(organizer_id)s AND role = 'organizer'",
                params,
            )
            return "deleted"
    except (errors.ForeignKeyViolation, errors.RestrictViolation):  # the second one from PostgreSQL 18
        return "has_events"


# ---------------------------------------------------------------- Q-05 -------

def get_organizer_public_profile(organizer_id: int) -> dict | None:
    """Q-05 (FR-03, FR-07): Organizer public profile with aggregate statistics.

    Tables: organizer_profile, users, follow, event, ticket_category, ticket,
    ticket_order.
    Techniques: scalar subquery (follower_count, avoiding join fan-out),
    LEFT JOIN chain, COUNT(DISTINCT) with FILTER for upcoming/past events,
    and COUNT with FILTER for paid non-cancelled tickets sold.
    """
    sql = """
        SELECT
            op.organizer_id,
            op.display_name,
            op.bio,
            op.contact_email,
            op.website,
            op.status,
            op.applied_at,
            op.verified_at,
            op.verified_by,
            u.full_name AS user_full_name,
            u.email     AS user_email,
            u.role      AS user_role,
            v.full_name AS verified_by_name,
            (
                SELECT COUNT(*)
                FROM follow f
                WHERE f.organizer_id = op.organizer_id
            ) AS follower_count,
            COUNT(DISTINCT e.event_id) FILTER (
                WHERE e.status = 'published' AND e.start_datetime >= now()
            ) AS upcoming_event_count,
            COUNT(DISTINCT e.event_id) FILTER (
                WHERE e.status = 'completed'
                   OR (e.status = 'published' AND e.start_datetime < now())
            ) AS past_event_count,
            COUNT(t.ticket_id) FILTER (
                WHERE o.status = 'paid' AND t.status <> 'cancelled'
            ) AS total_tickets_sold
        FROM organizer_profile op
        JOIN users u                 ON u.user_id = op.organizer_id
        LEFT JOIN users v            ON v.user_id = op.verified_by
        LEFT JOIN event e            ON e.organizer_id = op.organizer_id
        LEFT JOIN ticket_category tc ON tc.event_id = e.event_id
        LEFT JOIN ticket t           ON t.ticket_category_id = tc.ticket_category_id
        LEFT JOIN ticket_order o     ON o.order_id = t.order_id
        WHERE op.organizer_id = %(organizer_id)s
        GROUP BY
            op.organizer_id, op.display_name, op.bio, op.contact_email,
            op.website, op.status, op.applied_at, op.verified_at,
            op.verified_by, u.full_name, u.email, u.role, v.full_name
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"organizer_id": organizer_id})
        return cur.fetchone()


def list_organizer_public_events(organizer_id: int) -> list[dict]:
    """Return an organizer's public (published / completed) events with venue,
    category, and lowest ticket price for the organizer detail page."""
    sql = """
        SELECT
            e.event_id,
            e.title,
            e.start_datetime,
            e.end_datetime,
            e.status,
            (e.status = 'published' AND e.start_datetime >= now()) AS is_upcoming,
            v.name     AS venue_name,
            v.district AS venue_district,
            v.city     AS venue_city,
            c.name     AS category_name,
            -- lowest price that can still be bought; if there is none, of all categories
            (
                SELECT COALESCE(
                    MIN(tc.price) FILTER (
                        WHERE tc.sales_end > now()
                          AND tc.quota > (SELECT COUNT(*) FROM ticket t
                                          WHERE t.ticket_category_id = tc.ticket_category_id
                                            AND t.status <> 'cancelled')),
                    MIN(tc.price))
                FROM ticket_category tc
                WHERE tc.event_id = e.event_id
            ) AS min_price
        FROM event e
        JOIN venue v    ON v.venue_id = e.venue_id
        JOIN category c ON c.category_id = e.category_id
        WHERE e.organizer_id = %(organizer_id)s
          AND e.status IN ('published', 'completed')
        ORDER BY
            (e.status = 'published' AND e.start_datetime >= now()) DESC,
            CASE WHEN e.status = 'published' AND e.start_datetime >= now()
                 THEN e.start_datetime END ASC,
            e.start_datetime DESC
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"organizer_id": organizer_id})
        return cur.fetchall()
