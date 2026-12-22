"""CRUD operations for the venue table. Responsible member: Nagehan Raziye Dinç.

Milestone 2, section 8:
  C  Add a venue                 (Organizer, Admin)  FR-11
  R  List venues / one venue     (Organizer, Admin)  FR-08, FR-11, FR-13
  U  Edit own venue / any venue  (Organizer / Admin) FR-11, FR-13
  D  Delete an unused venue      (Organizer / Admin) FR-11, FR-13

Ownership: update and delete take `user_id`. An organizer passes their own
user_id, so they can only change venues they added. An admin passes None to
act on any venue (FR-13). An organizer also needs a verified organizer
profile to add, edit or delete venues: a suspended organizer keeps the role
'organizer' (users.role), so the role alone is not enough (FR-07).

Capacity rule: a venue's capacity cannot go below the total ticket quota of an
upcoming event there. update_venue locks the venue row first and only then adds
up the quotas; crud/ticket_category locks the same venue row (FOR SHARE) while it
adds quota, so the two can never pass their checks at the same time.
"""
from psycopg import errors
from psycopg.rows import dict_row

from db import get_connection

VENUE_COLUMNS = "v.venue_id, v.name, v.address, v.district, v.city, v.capacity, v.created_by, v.created_at"
# Added to WHERE clauses of changes: an organizer only matches venues they created
# (and only with a verified profile), an admin (None) matches all.
OWNER_FILTER = """
    (%(user_id)s::int IS NULL
     OR (v.created_by = %(user_id)s
         AND EXISTS (SELECT 1 FROM organizer_profile op
                     WHERE op.organizer_id = %(user_id)s AND op.status = 'verified')))
"""


class VenueAlreadyExists(Exception):
    """Raised when a venue with the same name already exists in the same city."""


class VenueUsedByOthers(Exception):
    """Raised when an organizer edits a venue where another organizer has an upcoming event."""


# ---------------------------------------------------------------- C ----------

def create_venue(created_by: int, name: str, address: str, district: str,
                 city: str, capacity: int) -> dict | None:
    """Insert a venue added by the logged-in organizer or admin.
    capacity > 0 is enforced by CHECK; the same name in the same city is
    rejected by the unique index venue_name_city_lower_uq. Returns None (nothing inserted) unless
    created_by is an active admin or an active organizer with a verified profile."""
    sql = f"""
        INSERT INTO venue AS v (created_by, name, address, district, city, capacity)
        SELECT u.user_id, trim(%(name)s), trim(%(address)s), trim(%(district)s),
               trim(%(city)s), %(capacity)s
        FROM users u
        WHERE u.user_id = %(created_by)s
          AND u.is_active
          AND (u.role = 'admin'
               OR (u.role = 'organizer'
                   AND EXISTS (SELECT 1 FROM organizer_profile op
                               WHERE op.organizer_id = u.user_id AND op.status = 'verified')))
        RETURNING {VENUE_COLUMNS}
    """
    params = {"created_by": created_by, "name": name, "address": address,
              "district": district, "city": city, "capacity": capacity}
    try:
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchone()
    except errors.UniqueViolation as exc:
        raise VenueAlreadyExists(f"{name} ({city})") from exc


# ---------------------------------------------------------------- R ----------

def get_venue(venue_id: int) -> dict | None:
    """One venue with the name of the user who added it and its number of events."""
    sql = f"""
        SELECT {VENUE_COLUMNS}, u.full_name AS created_by_name,
               (SELECT count(*) FROM event e WHERE e.venue_id = v.venue_id) AS event_count
        FROM venue v
        LEFT JOIN users u ON u.user_id = v.created_by
        WHERE v.venue_id = %(venue_id)s
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"venue_id": venue_id})
        return cur.fetchone()


def folded(text: str) -> str:
    """SQL that ignores letter case with Turkish rules, as in the index venue_name_city_lower_uq
    ("istanbul", "İSTANBUL" and "Istanbul" are the same)."""
    return f"""lower(translate({text}, 'Iİı', 'iii') COLLATE "tr-TR-x-icu")"""


def contains(column: str, param: str) -> str:
    """SQL: column contains the text of param. A % or _ in the text is an ordinary character."""
    text = rf"regexp_replace({param}, '([\\%%_])', '\\\1', 'g')"
    return f"{folded(column)} LIKE '%%' || {folded(text)} || '%%'"


def list_venues(city: str | None = None, search: str | None = None,
                created_by: int | None = None, limit: int | None = 50, offset: int = 0) -> list[dict]:
    """Venue list (event form dropdown, 'my venues', admin venue list).
    Every filter is optional; each venue comes with its creator and number of events.
    limit None means every venue (LIMIT NULL)."""
    sql = f"""
        SELECT {VENUE_COLUMNS}, u.full_name AS created_by_name,
               count(e.event_id) AS event_count
        FROM venue v
        LEFT JOIN users u ON u.user_id  = v.created_by
        LEFT JOIN event e ON e.venue_id = v.venue_id
        WHERE (%(city)s::varchar IS NULL OR {folded("v.city")} = {folded("%(city)s::varchar")})
          AND (%(created_by)s::int IS NULL OR v.created_by = %(created_by)s)
          AND (%(search)s::varchar IS NULL
               OR {contains("v.name", "%(search)s::varchar")}
               OR {contains("v.district", "%(search)s::varchar")})
        GROUP BY v.venue_id, u.full_name
        ORDER BY v.city, v.name
        LIMIT %(limit)s OFFSET %(offset)s
    """
    params = {"city": city, "search": search or None, "created_by": created_by,
              "limit": limit, "offset": offset}
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# ---------------------------------------------------------------- U ----------

def update_venue(venue_id: int, user_id: int | None, name: str, address: str,
                 district: str, city: str, capacity: int) -> bool:
    """Edit a venue. The new capacity cannot be lower than the total ticket quota
    of any upcoming event at this venue. Returns True if updated, False if the
    venue does not exist, is not owned (or the organizer is not verified), or
    the capacity is too small. Raises VenueAlreadyExists if the new name is
    already used in that city, and VenueUsedByOthers if another organizer has an
    upcoming event there (their buyers rely on the address; an admin can still edit it).

    One transaction: lock the venue row, then add up the quotas, then update.
    Quota is only added while this row is share-locked (crud/ticket_category),
    so no quota can be added between the check and the update."""
    params = {"venue_id": venue_id, "user_id": user_id, "name": name, "address": address,
              "district": district, "city": city, "capacity": capacity}
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(f"""
                SELECT v.venue_id FROM venue v
                WHERE v.venue_id = %(venue_id)s AND {OWNER_FILTER}
                FOR UPDATE
            """, params)
            if cur.fetchone() is None:
                return False
            cur.execute("""
                SELECT EXISTS (SELECT 1 FROM event e
                               WHERE e.venue_id = %(venue_id)s AND e.organizer_id <> %(user_id)s::int
                                 AND e.status = 'published' AND e.end_datetime > now())
            """, params)
            if user_id is not None and cur.fetchone()[0]:
                raise VenueUsedByOthers(venue_id)
            cur.execute("""
                SELECT COALESCE(max(event_quota), 0)
                FROM (SELECT sum(tc.quota) AS event_quota
                      FROM event e
                      JOIN ticket_category tc ON tc.event_id = e.event_id
                      WHERE e.venue_id = %(venue_id)s
                        AND e.start_datetime > now()
                        AND e.status IN ('draft', 'published')
                      GROUP BY e.event_id) AS upcoming
            """, params)
            if capacity < cur.fetchone()[0]:
                return False
            cur.execute("""
                UPDATE venue
                SET name = trim(%(name)s), address = trim(%(address)s),
                    district = trim(%(district)s), city = trim(%(city)s), capacity = %(capacity)s
                WHERE venue_id = %(venue_id)s
                RETURNING venue_id
            """, params)
            return cur.fetchone() is not None
    except errors.UniqueViolation as exc:
        raise VenueAlreadyExists(f"{name} ({city})") from exc


# ---------------------------------------------------------------- D ----------

def delete_venue(venue_id: int, user_id: int | None) -> bool:
    """Delete a venue only if no event uses it (NOT EXISTS check, backed by
    ON DELETE RESTRICT on event.venue_id). Returns False if the venue does not
    exist, is not owned (or the organizer is not verified), or is in use (also
    when an event is created there at the same moment)."""
    sql = f"""
        DELETE FROM venue v
        WHERE v.venue_id = %(venue_id)s
          AND {OWNER_FILTER}
          AND NOT EXISTS (SELECT 1 FROM event e WHERE e.venue_id = v.venue_id)
        RETURNING v.venue_id
    """
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(sql, {"venue_id": venue_id, "user_id": user_id})
            return cur.fetchone() is not None
    except (errors.ForeignKeyViolation, errors.RestrictViolation):
        return False
