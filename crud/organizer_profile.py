"""CRUD operations for the organizer_profile table. Responsible member: Ömer Faruk Demir.

Milestone 2, section 8 (all FR-07):
  C  Apply to become an organizer   (Registered User)
  R  List pending applications      (Admin)
  U  Approve or suspend an organizer (Admin)
  U  Edit own organizer profile     (Organizer)
  D  Withdraw an application        (Registered User, only while 'pending')
"""
from psycopg import errors
from psycopg.rows import dict_row

from db import get_connection

PROFILE_COLUMNS = """
    op.organizer_id, op.display_name, op.bio, op.contact_email, op.website,
    op.status, op.applied_at, op.verified_at, op.verified_by,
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
    """Admin action (FR-07). In one transaction: set status = 'verified',
    verified_at = now() and verified_by = admin_id, and set users.role = 'organizer'.
    Returns True if a pending/suspended profile was verified."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE organizer_profile
            SET status = 'verified',
                verified_at = now(),
                verified_by = %(admin_id)s
            WHERE organizer_id = %(organizer_id)s
              AND status IN ('pending', 'suspended')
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


def suspend_organizer(organizer_id: int) -> bool:
    """Admin action (FR-07). Set organizer_profile.status = 'suspended'.
    Returns True if updated."""
    sql = """
        UPDATE organizer_profile
        SET status = 'suspended'
        WHERE organizer_id = %(organizer_id)s
          AND status <> 'suspended'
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
