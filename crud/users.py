"""CRUD operations for the users table. Responsible member: Bahadır Karadağ.

Milestone 2, section 8:
  C  Register an account           (Visitor)          FR-02
  R  Log in / view profile         (Registered User)  FR-02
  U  Edit profile / change password (Registered User) FR-02
  U  Change user role / active flag (Admin)           FR-15
  U/D Deactivate or delete a user  (Admin)            FR-15
"""
from psycopg import errors
from psycopg.rows import dict_row
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_connection

# password_hash is never returned to callers.
USER_COLUMNS = "user_id, email, full_name, phone, role, is_active, created_at"
VALID_ROLES = ("user", "organizer", "admin")


# checked when the e-mail is unknown, so the answer takes as long as for a wrong password.
_UNKNOWN_USER_HASH = generate_password_hash("no such user")


class EmailAlreadyExists(Exception):
    """Raised when registering with an e-mail that is already used."""


class RoleChangeError(Exception):
    """Raised when an admin role or account-status change violates a business rule."""


# ---------------------------------------------------------------- C ----------

def register_user(email: str, password: str, full_name: str, phone: str | None = None) -> dict:
    """Insert a new account with role 'user'. The e-mail is stored lower-case and
    only a salted hash of the password is stored. A duplicate e-mail is rejected
    by the UNIQUE constraint."""
    sql = f"""
        INSERT INTO users (email, password_hash, full_name, phone)
        VALUES (lower(trim(%(email)s)), %(password_hash)s, trim(%(full_name)s), %(phone)s)
        RETURNING {USER_COLUMNS}
    """
    params = {
        "email": email,
        "password_hash": generate_password_hash(password),
        "full_name": full_name,
        "phone": phone or None,
    }
    try:
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchone()
    except errors.UniqueViolation as exc:
        raise EmailAlreadyExists(email) from exc


# ---------------------------------------------------------------- R ----------

def authenticate(email: str, password: str) -> dict | None:
    """Return the user if the e-mail / password pair is correct and the account
    is active; otherwise None."""
    sql = f"SELECT {USER_COLUMNS}, password_hash FROM users WHERE email = lower(trim(%(email)s))"
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"email": email})
        user = cur.fetchone()

    if user is None:
        check_password_hash(_UNKNOWN_USER_HASH, password)
        return None
    password_hash = user.pop("password_hash")
    if not user["is_active"] or not check_password_hash(password_hash, password):
        return None
    return user


def get_user(user_id: int) -> dict | None:
    """Profile page of a user."""
    sql = f"SELECT {USER_COLUMNS} FROM users WHERE user_id = %(user_id)s"
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"user_id": user_id})
        return cur.fetchone()


def list_users(role: str | None = None, is_active: bool | None = None,
               search: str | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
    """Admin user list, newest first. Every filter is optional."""
    sql = f"""
        SELECT {USER_COLUMNS}
        FROM users
        WHERE (%(role)s::varchar IS NULL OR role = %(role)s)
          AND (%(is_active)s::boolean IS NULL OR is_active = %(is_active)s)
          AND (%(search)s::varchar IS NULL
               OR email ILIKE '%%' || %(search)s || '%%'
               OR full_name ILIKE '%%' || %(search)s || '%%')
        ORDER BY created_at DESC
        LIMIT %(limit)s OFFSET %(offset)s
    """
    params = {"role": role, "is_active": is_active, "search": search or None,
              "limit": limit, "offset": offset}
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# ---------------------------------------------------------------- U ----------

def update_profile(user_id: int, full_name: str, phone: str | None) -> dict | None:
    """Update the logged-in user's name and phone. Returns the updated row."""
    sql = f"""
        UPDATE users
        SET full_name = trim(%(full_name)s), phone = %(phone)s
        WHERE user_id = %(user_id)s
        RETURNING {USER_COLUMNS}
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"user_id": user_id, "full_name": full_name, "phone": phone or None})
        return cur.fetchone()


def change_password(user_id: int, old_password: str, new_password: str) -> bool:
    """Replace the password hash after the old password is checked.
    Returns False if the old password is wrong."""
    with get_connection() as conn, conn.cursor() as cur:
        # FOR UPDATE: no other request can change the password between check and update.
        cur.execute("SELECT password_hash FROM users WHERE user_id = %(user_id)s FOR UPDATE",
                    {"user_id": user_id})
        row = cur.fetchone()
        if row is None or not check_password_hash(row[0], old_password):
            return False
        cur.execute("UPDATE users SET password_hash = %(password_hash)s WHERE user_id = %(user_id)s",
                    {"user_id": user_id, "password_hash": generate_password_hash(new_password)})
        return True


def change_user_role(user_id: int, new_role: str, acting_admin_id: int) -> dict:
    """Admin action (FR-15): change a user's role inside one transaction.

    Business rules enforced:
      - `new_role` must be one of ('user', 'organizer', 'admin').
      - An admin cannot change their own role (prevents self-demotion).
      - The last active admin cannot be demoted.
      - Assigning 'organizer' requires a verified row in `organizer_profile`.

    Returns the updated user dict, or raises RoleChangeError.
    """
    if new_role not in VALID_ROLES:
        raise RoleChangeError(f"Invalid role: {new_role!r}.")
    if user_id == acting_admin_id:
        raise RoleChangeError("Administrators cannot change their own role.")

    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT user_id, role, is_active FROM users WHERE user_id = %(user_id)s FOR UPDATE",
            {"user_id": user_id},
        )
        target = cur.fetchone()
        if target is None:
            raise RoleChangeError("User not found.")

        if target["role"] == "admin" and new_role != "admin" and target["is_active"]:
            cur.execute(
                """
                SELECT COUNT(*) AS remaining_admins
                FROM users
                WHERE role = 'admin' AND is_active = TRUE AND user_id <> %(user_id)s
                """,
                {"user_id": user_id},
            )
            if cur.fetchone()["remaining_admins"] == 0:
                raise RoleChangeError("Cannot demote the last active administrator.")

        if new_role == "organizer":
            cur.execute(
                "SELECT status FROM organizer_profile WHERE organizer_id = %(user_id)s",
                {"user_id": user_id},
            )
            profile = cur.fetchone()
            if profile is None or profile["status"] != "verified":
                raise RoleChangeError(
                    "Only users with a verified organizer profile can be assigned the 'organizer' role."
                )

        cur.execute(
            f"""
            UPDATE users
            SET role = %(new_role)s
            WHERE user_id = %(user_id)s
            RETURNING {USER_COLUMNS}
            """,
            {"user_id": user_id, "new_role": new_role},
        )
        return cur.fetchone()


def set_user_active(user_id: int, is_active: bool, acting_admin_id: int) -> dict:
    """Admin action (FR-15): activate or deactivate an account.
    Prevents an admin from deactivating themselves or the last active admin."""
    if not is_active and user_id == acting_admin_id:
        raise RoleChangeError("Administrators cannot deactivate their own account.")

    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT user_id, role, is_active FROM users WHERE user_id = %(user_id)s FOR UPDATE",
            {"user_id": user_id},
        )
        target = cur.fetchone()
        if target is None:
            raise RoleChangeError("User not found.")

        if not is_active and target["role"] == "admin" and target["is_active"]:
            cur.execute(
                """
                SELECT COUNT(*) AS remaining_admins
                FROM users
                WHERE role = 'admin' AND is_active = TRUE AND user_id <> %(user_id)s
                """,
                {"user_id": user_id},
            )
            if cur.fetchone()["remaining_admins"] == 0:
                raise RoleChangeError("Cannot deactivate the last active administrator.")

        cur.execute(
            f"""
            UPDATE users
            SET is_active = %(is_active)s
            WHERE user_id = %(user_id)s
            RETURNING {USER_COLUMNS}
            """,
            {"user_id": user_id, "is_active": is_active},
        )
        return cur.fetchone()


# ---------------------------------------------------------------- U / D ------

def delete_or_deactivate_user(user_id: int) -> str | None:
    """Admin action (FR-15). A user is deleted only if nothing depends on them:
    no orders (RESTRICT on ticket_order.user_id) and no events as an organizer
    (RESTRICT on event.organizer_id). Otherwise the account is deactivated.

    Returns 'deleted', 'deactivated', or None if the user does not exist."""
    with get_connection() as conn, conn.cursor() as cur:
        return delete_or_deactivate_in(cur, user_id)


def delete_or_deactivate_in(cur, user_id: int) -> str | None:
    """Same rule as delete_or_deactivate_user, run on the caller's cursor so it
    can share a transaction (crud/admin_users.delete_user locks rows first)."""
    cur.execute("""
        DELETE FROM users u
        WHERE u.user_id = %(user_id)s
          AND NOT EXISTS (SELECT 1 FROM ticket_order o WHERE o.user_id = u.user_id)
          AND NOT EXISTS (SELECT 1 FROM event e WHERE e.organizer_id = u.user_id)
        RETURNING u.user_id
    """, {"user_id": user_id})
    if cur.fetchone():
        return "deleted"

    cur.execute("""
        UPDATE users SET is_active = FALSE
        WHERE user_id = %(user_id)s
        RETURNING user_id
    """, {"user_id": user_id})
    return "deactivated" if cur.fetchone() else None
