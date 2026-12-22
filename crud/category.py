"""CRUD operations for the category table. Responsible member: Mehmet Furkan Unutan.

Milestone 2, section 8:
  C  Create a category                 (Admin)            FR-14
  R  List categories                   (Everyone, Admin)  FR-01, FR-14
  U  Rename / edit a category          (Admin)            FR-14
  D  Delete an unused category         (Admin)            FR-14

Complex query (Milestone 2, section 9):
  Q-03  Category usage statistics for the admin category page (FR-14)

Category names are unique ignoring letter case ("Konser" = "konser"); the
unique index category_name_tr_lower_uq (Turkish ICU collation, so "SERGİ" =
"sergi" and "IŞIK" = "ışık" on any database locale) enforces this and is reported as
DuplicateCategory. A category used by any event cannot be deleted: the
DELETE checks NOT EXISTS, and event.category_id ON DELETE RESTRICT backs it up.
"""
from psycopg import errors
from psycopg.rows import dict_row

from db import get_connection

NAME_MAX_LENGTH = 50  # category.name VARCHAR(50)


class DuplicateCategory(Exception):
    """Raised when another category already has the same name (ignoring case)."""


# ---------------------------------------------------------------- C ----------

def create_category(name: str, description: str | None) -> int:
    """Insert a category and return its category_id. Surrounding spaces are
    trimmed and an empty description is stored as NULL. A blank name is
    rejected by CHECK category_name_not_blank (CheckViolation)."""
    sql = """
        INSERT INTO category (name, description)
        VALUES (btrim(%(name)s), NULLIF(btrim(%(description)s), ''))
        RETURNING category_id
    """
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(sql, {"name": name, "description": description or ""})
            return cur.fetchone()[0]
    except errors.UniqueViolation as exc:
        raise DuplicateCategory(name) from exc


# ---------------------------------------------------------------- R ----------

def list_categories() -> list[dict]:
    """All categories ordered by name (search filter, event form, admin page)."""
    sql = "SELECT category_id, name, description FROM category ORDER BY name"
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql)
        return cur.fetchall()


def get_category(category_id: int) -> dict | None:
    sql = "SELECT category_id, name, description FROM category WHERE category_id = %(category_id)s"
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"category_id": category_id})
        return cur.fetchone()


# ---------------------------------------------------------------- U ----------

def update_category(category_id: int, name: str, description: str | None) -> bool:
    """Rename / edit a category. The same case-insensitive uniqueness rule
    applies (DuplicateCategory). Returns False if the category does not exist."""
    sql = """
        UPDATE category
        SET    name = btrim(%(name)s),
               description = NULLIF(btrim(%(description)s), '')
        WHERE  category_id = %(category_id)s
        RETURNING category_id
    """
    params = {"category_id": category_id, "name": name, "description": description or ""}
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone() is not None
    except errors.UniqueViolation as exc:
        raise DuplicateCategory(name) from exc


# ---------------------------------------------------------------- D ----------

def delete_category(category_id: int) -> str:
    """Delete a category only if no event uses it.

    Returns "deleted", "in_use" (at least one event references it) or
    "not_found". The NOT EXISTS check gives the normal answer; the
    except branch covers an event added at the same moment
    (event.category_id is ON DELETE RESTRICT)."""
    delete_sql = """
        DELETE FROM category c
        WHERE  c.category_id = %(category_id)s
          AND  NOT EXISTS (SELECT 1 FROM event e WHERE e.category_id = c.category_id)
        RETURNING c.category_id
    """
    exists_sql = "SELECT 1 FROM category WHERE category_id = %(category_id)s"
    params = {"category_id": category_id}
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(delete_sql, params)
            if cur.fetchone() is not None:
                return "deleted"
            cur.execute(exists_sql, params)
            return "in_use" if cur.fetchone() is not None else "not_found"
    except (errors.ForeignKeyViolation, errors.RestrictViolation):  # the second one from PostgreSQL 18
        return "in_use"


# ---------------------------------------------------------------- Q-03 -------

def category_usage_stats() -> list[dict]:
    """Q-03: usage statistics for every category, including unused ones (zeros).

    Columns: event_count, upcoming_count (published and not started yet),
    tickets_sold and revenue (paid orders, non-cancelled tickets),
    favorite_count and can_delete (no event uses the category).

    Techniques: LEFT JOIN chain, COUNT(DISTINCT), conditional aggregation
    with FILTER, SUM + COALESCE, a correlated scalar subquery for favorites
    (kept out of the join so ticket rows do not multiply the favorite count),
    GROUP BY."""
    sql = """
        SELECT c.category_id,
               c.name,
               c.description,
               COUNT(DISTINCT e.event_id) AS event_count,
               COUNT(DISTINCT e.event_id) FILTER (
                   WHERE e.status = 'published' AND e.start_datetime > now()
               ) AS upcoming_count,
               COUNT(t.ticket_id) FILTER (
                   WHERE o.status = 'paid' AND t.status <> 'cancelled'
               ) AS tickets_sold,
               COALESCE(SUM(t.price_paid) FILTER (
                   WHERE o.status = 'paid' AND t.status <> 'cancelled'
               ), 0) AS revenue,
               (SELECT COUNT(*)
                FROM favorite f
                JOIN event e2 ON e2.event_id = f.event_id
                WHERE e2.category_id = c.category_id) AS favorite_count,
               COUNT(e.event_id) = 0 AS can_delete
        FROM category c
        LEFT JOIN event e            ON e.category_id = c.category_id
        LEFT JOIN ticket_category tc ON tc.event_id = e.event_id
        LEFT JOIN ticket t           ON t.ticket_category_id = tc.ticket_category_id
        LEFT JOIN ticket_order o     ON o.order_id = t.order_id
        GROUP BY c.category_id, c.name, c.description
        ORDER BY revenue DESC, c.name
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql)
        return cur.fetchall()
