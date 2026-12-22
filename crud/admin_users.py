"""Admin user management (FR-15). Responsible member: Mehmet Furkan Unutan.

Uses the users table (Bahadır Karadağ) and reuses its delete-or-deactivate rule
(crud.users.delete_or_deactivate_in) inside this module's locked transaction,
so the rule lives in one place.

  R  List / search users with order counts  (Admin)
  U  Change a user's role                   (Admin)
  U  Activate / deactivate an account       (Admin)
  D  Delete an account (or deactivate it)   (Admin)

Every action returns a short result code instead of raising, so the route can
show a message: 'ok', 'unchanged', 'not_found', 'invalid_role', 'self',
'last_admin', 'not_verified', 'forbidden'; change_role also returns 'demoted' (role
set to 'user' and the organizer profile suspended with it); set_active also returns
'ok_suspended'; delete_user also returns 'deleted', 'deactivated', 'deactivated_suspended' or
'admin_target'. '..._suspended' means a verified organizer profile was suspended as well, so a
deactivated organizer's events stop selling tickets.

The 'last_admin' checks are defence in depth: with the 'forbidden' check an
acting admin is always one of the locked active admins, so two distinct active
admins exist whenever an admin targets another one.

An admin cannot change, deactivate or delete their own account, and the last
active admin cannot be demoted or deactivated. Both checks run in the same
transaction as the update, after locking every active admin row, so two admins
acting at the same time cannot leave the system without an admin.
"""
from psycopg.rows import dict_row

from crud.users import delete_or_deactivate_in
from db import get_connection

ROLES = ("user", "organizer", "admin")

# Shared WHERE clause of the list and count queries. The name is compared with
# Turkish case rules (İ/i, I/ı); %, _ and \ typed by the admin are escaped so
# they match literally.
_FILTERS = r"""
    WHERE (%(role)s::varchar IS NULL OR u.role = %(role)s)
      AND (%(is_active)s::boolean IS NULL OR u.is_active = %(is_active)s)
      AND (%(q)s::varchar IS NULL
           OR lower(u.full_name COLLATE "tr-TR-x-icu")
                LIKE '%%' || lower(%(q)s COLLATE "tr-TR-x-icu") || '%%' ESCAPE '\'
           OR u.email ILIKE '%%' || %(q)s || '%%' ESCAPE '\')
"""


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filter_params(search: str | None, role: str | None, is_active: bool | None) -> dict:
    search = (search or "").strip()
    return {
        "q": _escape_like(search) if search else None,
        "role": role if role in ROLES else None,
        "is_active": is_active,
    }


# ---------------------------------------------------------------- R ----------

def list_users_admin(search: str | None, role: str | None, is_active: bool | None,
                     limit: int = 50, offset: int = 0) -> list[dict]:
    """Admin user list, newest first, with each user's order count and organizer
    profile status (None when the user never applied)."""
    sql = f"""
        SELECT u.user_id, u.email, u.full_name, u.role, u.is_active, u.created_at,
               (SELECT count(*) FROM ticket_order o WHERE o.user_id = u.user_id) AS order_count,
               op.status AS organizer_status
        FROM users u
        LEFT JOIN organizer_profile op ON op.organizer_id = u.user_id
        {_FILTERS}
        ORDER BY u.created_at DESC, u.user_id DESC
        LIMIT %(limit)s OFFSET %(offset)s
    """
    params = _filter_params(search, role, is_active) | {"limit": limit, "offset": offset}
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def count_users_admin(search: str | None, role: str | None, is_active: bool | None) -> int:
    """Number of users matching the same filters (for paging)."""
    sql = f"SELECT count(*) FROM users u {_FILTERS}"
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, _filter_params(search, role, is_active))
        return cur.fetchone()[0]


def user_summary() -> dict:
    """Totals for the admin page header."""
    sql = """
        SELECT count(*), count(*) FILTER (WHERE is_active),
               (SELECT count(*) FROM ticket_order)
        FROM users
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql)
        total, active, orders = cur.fetchone()
        return {"total": total, "active": active, "orders": orders}


# ---------------------------------------------------------------- U ----------

def _lock_active_admins(cur) -> set[int]:
    """Lock every active admin row (in id order, so concurrent calls queue instead
    of deadlocking) and return their ids. NO KEY: a new order's foreign key check on
    users does not wait for this lock. buy_tickets does that check while it holds the
    organizer's profile, which change_role needs next: with FOR UPDATE they deadlock."""
    cur.execute("""SELECT user_id FROM users WHERE role = 'admin' AND is_active
                   ORDER BY user_id FOR NO KEY UPDATE""")
    return {row[0] for row in cur.fetchall()}


def _lock_target(cur, user_id: int) -> tuple[str, bool] | None:
    cur.execute("SELECT role, is_active FROM users WHERE user_id = %(id)s FOR NO KEY UPDATE", {"id": user_id})
    return cur.fetchone()


def _suspend_profile(cur, user_id: int) -> bool:
    """Suspend the user's organizer profile if it is verified: ticket sales stop."""
    cur.execute("""UPDATE organizer_profile SET status = 'suspended'
                   WHERE organizer_id = %(id)s AND status = 'verified'
                   RETURNING organizer_id""", {"id": user_id})
    return cur.fetchone() is not None


def change_role(target_id: int, new_role: str, acting_admin_id: int) -> str:
    """Set a user's role. Organizer requires a verified organizer profile (FR-07).
    Demoting to 'user' also suspends a verified organizer profile in the same
    transaction, so users.role and organizer_profile.status cannot contradict each
    other. The events keep their organizer_id; their ticket sales stop."""
    if new_role not in ROLES:
        return "invalid_role"
    if target_id == acting_admin_id:
        return "self"
    with get_connection() as conn, conn.cursor() as cur:
        admins = _lock_active_admins(cur)
        if acting_admin_id not in admins:
            return "forbidden"
        target = _lock_target(cur, target_id)
        if target is None:
            return "not_found"
        role, is_active = target
        if role == new_role:
            return "unchanged"
        if new_role == "organizer":
            cur.execute("SELECT 1 FROM organizer_profile WHERE organizer_id = %(id)s AND status = 'verified' FOR SHARE",
                        {"id": target_id})
            if cur.fetchone() is None:
                return "not_verified"
        if role == "admin" and is_active and len(admins) <= 1:
            return "last_admin"
        cur.execute("UPDATE users SET role = %(role)s WHERE user_id = %(id)s", {"role": new_role, "id": target_id})
        if new_role == "user" and _suspend_profile(cur, target_id):
            return "demoted"
        return "ok"


def set_active(target_id: int, active: bool, acting_admin_id: int) -> str:
    """Activate or deactivate an account. A deactivated user cannot log in and
    is signed out on their next request (app.load_current_user). Deactivating also
    suspends a verified organizer profile; activating does not undo that (an admin
    approves the profile again)."""
    if target_id == acting_admin_id:
        return "self"
    with get_connection() as conn, conn.cursor() as cur:
        admins = _lock_active_admins(cur)
        if acting_admin_id not in admins:
            return "forbidden"
        target = _lock_target(cur, target_id)
        if target is None:
            return "not_found"
        role, is_active = target
        if is_active == active:
            return "unchanged"
        if not active and role == "admin" and len(admins) <= 1:
            return "last_admin"
        cur.execute("UPDATE users SET is_active = %(active)s WHERE user_id = %(id)s",
                    {"active": active, "id": target_id})
        return "ok_suspended" if not active and _suspend_profile(cur, target_id) else "ok"


# ---------------------------------------------------------------- D ----------

def delete_user(target_id: int, acting_admin_id: int) -> str:
    """Delete an account, or deactivate it when it has orders or events.
    Admin accounts are never deleted here: change their role first, which goes
    through the last-admin check. The acting admin is checked, the target row is
    locked and the delete/deactivate runs in one transaction, so a concurrent
    demotion of the acting admin or promotion of the target is respected."""
    if target_id == acting_admin_id:
        return "self"
    with get_connection() as conn, conn.cursor() as cur:
        admins = _lock_active_admins(cur)
        if acting_admin_id not in admins:
            return "forbidden"
        target = _lock_target(cur, target_id)
        if target is None:
            return "not_found"
        role, is_active = target
        if role == "admin":
            return "admin_target"
        # wait for an event or an order that is being created for this user, so the
        # delete below sees it (first the profile, then the user: see _lock_active_admins).
        cur.execute("SELECT 1 FROM organizer_profile WHERE organizer_id = %(id)s FOR UPDATE", {"id": target_id})
        cur.execute("SELECT 1 FROM users WHERE user_id = %(id)s FOR UPDATE", {"id": target_id})
        result = delete_or_deactivate_in(cur, target_id)
        if result == "deactivated":
            if _suspend_profile(cur, target_id):
                return "deactivated_suspended"
            if not is_active:
                return "unchanged"
        return result or "not_found"
