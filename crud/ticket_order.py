"""crud operations for the ticket_order and ticket tables.
author: nusret yavuz

  c  buy tickets                    FR-04
  r  my orders (Q-07), order detail FR-05
  u  pay, refund, rename a ticket   FR-04, FR-05
  d  delete an unpaid order         FR-05
  u  cancel orders of a cancelled event (called by crud/event.py)
  u  cancel unpaid orders after 15 minutes, so their seats are free again   FR-04
  Q-08  events with tickets left, with search filters   FR-01, FR-04
"""
import secrets
from datetime import date
from decimal import Decimal

from psycopg.rows import dict_row

from db import get_connection

MAX_TICKETS_PER_ORDER = 10
# one person cannot hold more seats of an event than this, over all their orders.
MAX_TICKETS_PER_EVENT = 10
PAYMENT_METHODS = ("credit_card", "debit_card", "wallet")

# an unpaid order keeps its seats for this long.
HOLD_MINUTES = 15
HOLD_TIME = f"interval '{HOLD_MINUTES} minutes'"

# tickets sold in a category (cancelled ones do not count).
SOLD_COUNT = """
    (SELECT count(*) FROM ticket t
     WHERE t.ticket_category_id = tc.ticket_category_id AND t.status <> 'cancelled')
"""

# paid, no ticket used, and the event has not started (or was cancelled).
REFUNDABLE = """
    o.status = 'paid'
    AND NOT EXISTS (SELECT 1 FROM ticket t
                    WHERE t.order_id = o.order_id AND t.status = 'used')
    AND EXISTS (SELECT 1 FROM ticket t
                JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
                JOIN event e ON e.event_id = tc.event_id
                WHERE t.order_id = o.order_id
                  AND (e.status = 'cancelled' OR e.start_datetime > now()))
"""

# pending and not expired, the event is still published and upcoming, and its organizer
# is verified.
PAYABLE = f"""
    o.status = 'pending'
    AND o.created_at > now() - {HOLD_TIME}
    AND EXISTS (SELECT 1 FROM ticket t
                JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
                JOIN event e ON e.event_id = tc.event_id
                JOIN organizer_profile op ON op.organizer_id = e.organizer_id
                WHERE t.order_id = o.order_id
                  AND op.status = 'verified'
                  AND e.status = 'published' AND e.start_datetime > now())
"""

# one row per order: event, ticket count and total (total is computed, not stored).
ORDER_SUMMARY = f"""
    SELECT o.order_id, o.status, o.payment_method, o.created_at, o.paid_at, o.refunded_at,
           e.event_id, e.title AS event_title, e.start_datetime, e.status AS event_status,
           count(t.ticket_id) AS ticket_count,
           sum(t.price_paid) AS total,
           o.created_at + {HOLD_TIME} AS pay_until,
           ({REFUNDABLE}) AS can_refund,
           ({PAYABLE}) AS can_pay,
           -- FR-03, did the user attend: tickets used at the door, and whether the event is over
           count(*) FILTER (WHERE t.status = 'used') AS used_count,
           e.start_datetime <= now() AS event_started,
           (e.status <> 'cancelled' AND e.end_datetime < now()) AS event_ended
    FROM ticket_order o
    JOIN ticket t           ON t.order_id = o.order_id
    JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
    JOIN event e            ON e.event_id = tc.event_id
"""


class PurchaseError(Exception):
    """a purchase rule was broken; the message is shown to the user."""


# ---------------------------------------------------------------- c ----------

def buy_tickets(user_id: int, event_id: int, quantities: dict[int, int]) -> int:
    """create a pending order and its tickets in one transaction.
    quantities: {ticket_category_id: count}. returns the new order_id."""
    quantities = {cid: qty for cid, qty in quantities.items() if qty > 0}
    total = sum(quantities.values())
    if total == 0:
        raise PurchaseError("En az bir bilet seç.")
    if total > MAX_TICKETS_PER_ORDER:
        raise PurchaseError(f"Bir siparişte en fazla {MAX_TICKETS_PER_ORDER} bilet alabilirsin.")

    # an exception inside the block rolls everything back.
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        # lock the event so two buyers cannot take the same last seat. the organizer's
        # profile is share-locked, so a suspension waits for this purchase or stops it.
        cur.execute("""
            SELECT e.event_id, e.status, e.start_datetime > now() AS upcoming,
                   op.status AS organizer_status
            FROM event e
            JOIN organizer_profile op ON op.organizer_id = e.organizer_id
            WHERE e.event_id = %(event_id)s
            FOR UPDATE OF e FOR SHARE OF op
        """, {"event_id": event_id})
        event = cur.fetchone()
        if event is None or event["status"] != "published" or not event["upcoming"]:
            raise PurchaseError("Bu etkinliğin biletleri satışta değil.")
        if event["organizer_status"] != "verified":
            raise PurchaseError("Bu etkinliğin bilet satışı durduruldu (organizatör onaylı değil).")

        # the event is locked, so two orders of the same user cannot pass this check together.
        cur.execute("""
            SELECT count(*) AS held
            FROM ticket_order o
            JOIN ticket t           ON t.order_id = o.order_id
            JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
            WHERE o.user_id = %(user_id)s AND tc.event_id = %(event_id)s AND t.status <> 'cancelled'
        """, {"user_id": user_id, "event_id": event_id})
        held = cur.fetchone()["held"]
        if held + total > MAX_TICKETS_PER_EVENT:
            raise PurchaseError(f"Bir etkinlik için en fazla {MAX_TICKETS_PER_EVENT} bilet alabilirsin. "
                                f"Şu anda {held} biletin var.")

        # chosen categories of this event only (one order = one event).
        cur.execute(f"""
            SELECT tc.ticket_category_id, tc.name, tc.price, tc.quota,
                   {SOLD_COUNT} AS sold,
                   (now() BETWEEN tc.sales_start AND tc.sales_end) AS on_sale
            FROM ticket_category tc
            WHERE tc.event_id = %(event_id)s
              AND tc.ticket_category_id = ANY(%(ids)s)
        """, {"event_id": event_id, "ids": list(quantities)})
        categories = cur.fetchall()
        if len(categories) != len(quantities):
            raise PurchaseError("Seçtiğin bilet türü bu etkinliğe ait değil.")

        # check sales period and remaining quota.
        for c in categories:
            if not c["on_sale"]:
                raise PurchaseError(f"'{c['name']}' biletleri şu anda satışta değil.")
            remaining = c["quota"] - c["sold"]
            if quantities[c["ticket_category_id"]] > remaining:
                raise PurchaseError(f"'{c['name']}' türünde yalnızca {remaining} bilet kaldı.")

        cur.execute("""
            INSERT INTO ticket_order (user_id)
            VALUES (%(user_id)s)
            RETURNING order_id
        """, {"user_id": user_id})
        order_id = cur.fetchone()["order_id"]

        # one ticket per seat; price is copied from the category.
        cur.execute("SELECT full_name FROM users WHERE user_id = %(user_id)s", {"user_id": user_id})
        buyer_name = cur.fetchone()["full_name"]
        for c in categories:
            for _ in range(quantities[c["ticket_category_id"]]):
                cur.execute("""
                    INSERT INTO ticket (order_id, ticket_category_id, ticket_code, price_paid, user_name)
                    VALUES (%(order_id)s, %(category_id)s, %(code)s, %(price)s, %(name)s)
                """, {"order_id": order_id, "category_id": c["ticket_category_id"],
                      "code": secrets.token_hex(8), "price": c["price"], "name": buyer_name})
        return order_id


# ---------------------------------------------------------------- r ----------

def list_orders(user_id: int) -> list[dict]:
    """Q-07: the user's orders, newest first."""
    sql = ORDER_SUMMARY + """
        WHERE o.user_id = %(user_id)s
        GROUP BY o.order_id, e.event_id
        ORDER BY o.created_at DESC, o.order_id DESC
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"user_id": user_id})
        return cur.fetchall()


def get_order(order_id: int, user_id: int) -> dict | None:
    """one order of the user with its tickets; none if not found or not theirs."""
    sql = ORDER_SUMMARY + """
        WHERE o.order_id = %(order_id)s AND o.user_id = %(user_id)s
        GROUP BY o.order_id, e.event_id
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"order_id": order_id, "user_id": user_id})
        order = cur.fetchone()
        if order is None:
            return None
        cur.execute("""
            SELECT t.ticket_id, t.ticket_code, t.user_name, t.price_paid, t.status,
                   t.checked_in_at, tc.name AS category_name
            FROM ticket t
            JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
            WHERE t.order_id = %(order_id)s
            ORDER BY t.ticket_id
        """, {"order_id": order_id})
        order["tickets"] = cur.fetchall()
        return order


def has_order_for_event(user_id: int, event_id: int) -> bool:
    """did the user ever order a ticket for this event (whatever became of it)?"""
    sql = """
        SELECT EXISTS (SELECT 1 FROM ticket_order o
                       JOIN ticket t           ON t.order_id = o.order_id
                       JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
                       WHERE o.user_id = %(user_id)s AND tc.event_id = %(event_id)s)
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"user_id": user_id, "event_id": event_id})
        return cur.fetchone()[0]


# ---------------------------------------------------------------- u ----------

def pay_order(order_id: int, user_id: int, payment_method: str) -> bool:
    """mark a pending order as paid (simulated payment)."""
    sql = f"""
        UPDATE ticket_order o
        SET status = 'paid', payment_method = %(payment_method)s, paid_at = now()
        WHERE o.order_id = %(order_id)s AND o.user_id = %(user_id)s
          AND {PAYABLE}
        RETURNING o.order_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"order_id": order_id, "user_id": user_id, "payment_method": payment_method})
        return cur.fetchone() is not None


def refund_order(order_id: int, user_id: int) -> bool:
    """refund a paid order and cancel its tickets in one transaction."""
    with get_connection() as conn, conn.cursor() as cur:
        # lock the order first and then its tickets, the same order as cancel_orders_of_event
        # (the other way round the two could deadlock).
        cur.execute("""SELECT 1 FROM ticket_order
                       WHERE order_id = %(order_id)s AND user_id = %(user_id)s FOR UPDATE""",
                    {"order_id": order_id, "user_id": user_id})
        if cur.fetchone() is None:
            return False
        # lock the tickets so none is checked in during the refund.
        cur.execute("SELECT ticket_id FROM ticket WHERE order_id = %(order_id)s FOR UPDATE",
                    {"order_id": order_id})
        cur.execute(f"""
            UPDATE ticket_order o
            SET status = 'refunded', refunded_at = clock_timestamp()
            WHERE o.order_id = %(order_id)s AND o.user_id = %(user_id)s
              AND {REFUNDABLE}
            RETURNING o.order_id
        """, {"order_id": order_id, "user_id": user_id})
        if cur.fetchone() is None:
            return False
        # cancelled tickets free their seats.
        cur.execute("UPDATE ticket SET status = 'cancelled' WHERE order_id = %(order_id)s",
                    {"order_id": order_id})
        return True


def rename_ticket(order_id: int, ticket_id: int, user_id: int, attendee_name: str) -> bool:
    """change the attendee name on a valid ticket of this order of the user, until the event starts."""
    sql = """
        UPDATE ticket t
        SET user_name = trim(%(name)s)
        FROM ticket_order o
        WHERE t.ticket_id = %(ticket_id)s
          AND t.order_id = %(order_id)s
          AND o.order_id = t.order_id
          AND o.user_id = %(user_id)s
          AND t.status = 'valid'
          AND EXISTS (SELECT 1 FROM ticket_category tc
                      JOIN event e ON e.event_id = tc.event_id
                      WHERE tc.ticket_category_id = t.ticket_category_id
                        AND e.start_datetime > now())
        RETURNING t.ticket_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"order_id": order_id, "ticket_id": ticket_id, "user_id": user_id,
                          "name": attendee_name})
        return cur.fetchone() is not None


def cancel_expired_orders() -> int:
    """cancel the unpaid orders older than HOLD_MINUTES and their tickets in one
    transaction, so the seats are free again. returns the number of cancelled orders.
    skip locked: an order that is being paid or deleted right now is left alone."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(f"""
            UPDATE ticket_order SET status = 'cancelled'
            WHERE order_id IN (SELECT order_id FROM ticket_order
                               WHERE status = 'pending' AND created_at <= now() - {HOLD_TIME}
                               FOR UPDATE SKIP LOCKED)
            RETURNING order_id
        """)
        order_ids = [row[0] for row in cur.fetchall()]
        if order_ids:
            cur.execute("UPDATE ticket SET status = 'cancelled' WHERE order_id = ANY(%(ids)s)",
                        {"ids": order_ids})
        return len(order_ids)


def cancel_orders_of_event(cur, event_id: int) -> None:
    """when an event is cancelled: paid orders are refunded, pending orders are
    cancelled and valid tickets are cancelled. runs on the caller's cursor, so it
    is part of the same transaction as the event update."""
    event_orders = """
        SELECT t.order_id FROM ticket t
        JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
        WHERE tc.event_id = %(event_id)s
    """
    # pending first: an order that is being paid right now is waited for here, and the
    # next statement then finds it as 'paid' and refunds it. now() is the start of this
    # transaction and can be before that payment, so refunded_at uses clock_timestamp().
    cur.execute(f"""
        UPDATE ticket_order SET status = 'cancelled'
        WHERE status = 'pending' AND order_id IN ({event_orders})
    """, {"event_id": event_id})
    cur.execute(f"""
        UPDATE ticket_order SET status = 'refunded', refunded_at = clock_timestamp()
        WHERE status = 'paid' AND order_id IN ({event_orders})
    """, {"event_id": event_id})
    # used tickets keep their check-in record; only valid ones are cancelled.
    cur.execute("""
        UPDATE ticket SET status = 'cancelled'
        WHERE status = 'valid'
          AND ticket_category_id IN (SELECT ticket_category_id FROM ticket_category
                                     WHERE event_id = %(event_id)s)
    """, {"event_id": event_id})


# ---------------------------------------------------------------- d ----------

def delete_pending_order(order_id: int, user_id: int) -> bool:
    """delete an unpaid order; its tickets go with it (on delete cascade)."""
    sql = """
        DELETE FROM ticket_order
        WHERE order_id = %(order_id)s AND user_id = %(user_id)s AND status = 'pending'
        RETURNING order_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"order_id": order_id, "user_id": user_id})
        return cur.fetchone() is not None


# ---------------------------------------------------------------- Q-08 -------

# turkish upper and lower case letters, same order (used by translate() in sql).
# I, İ and ı all become i, so "indie" finds "Indie" and "ışık" finds "IŞIK".
TR_UPPER = "ABCÇDEFGĞHIİıJKLMNOÖPQRSŞTUÜVWXYZÂÎÛ"
TR_LOWER = "abcçdefgğhiiijklmnoöpqrsştuüvwxyzâîû"
assert len(TR_UPPER) == len(TR_LOWER)


def _like_pattern(text: str) -> str:
    """'%text%' in turkish lower case; % _ and \\ typed by the user match literally."""
    text = text.translate(str.maketrans(TR_UPPER, TR_LOWER)).lower()
    text = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{text}%"


def list_events_with_tickets_left(city: str | None = None, district: str | None = None,
                                  keyword: str | None = None, category_id: int | None = None,
                                  date_from: date | None = None, date_to: date | None = None,
                                  max_price: Decimal | None = None,
                                  min_price: Decimal | None = None) -> list[dict]:
    """Q-08: upcoming published events whose tickets can be bought right now, with the
    lowest price and the number of tickets left. none means no filter.
    keyword searches the title and description; dates are istanbul days (inclusive);
    with min_price / max_price only the categories in that price range count."""
    sql = """
        SELECT e.event_id,
               e.title,
               e.start_datetime,
               cat.name                            AS category_name,
               v.name                              AS venue_name,
               v.district,
               v.city,
               MIN(tc.price)                       AS lowest_price,
               SUM(tc.quota - COALESCE(s.sold, 0)) AS tickets_left
        FROM event e
        JOIN category cat       ON cat.category_id = e.category_id
        JOIN venue v            ON v.venue_id = e.venue_id
        JOIN organizer_profile op ON op.organizer_id = e.organizer_id
        JOIN ticket_category tc ON tc.event_id = e.event_id
        -- nested query: tickets sold per category (pending and paid orders)
        LEFT JOIN (
            SELECT t.ticket_category_id, COUNT(*) AS sold
            FROM ticket t
            JOIN ticket_order o ON o.order_id = t.order_id
            WHERE o.status IN ('pending', 'paid')
              AND t.status <> 'cancelled'
            GROUP BY t.ticket_category_id
        ) s ON s.ticket_category_id = tc.ticket_category_id
        WHERE e.status = 'published'
          AND op.status = 'verified'
          AND e.start_datetime > now()
          AND (%(city)s::varchar IS NULL OR v.city = %(city)s)
          AND (%(district)s::varchar IS NULL OR v.district = %(district)s)
          -- keyword: both sides in turkish lower case (works with any database locale)
          AND (%(pattern)s::varchar IS NULL
               OR translate(e.title, %(upper)s, %(lower)s) LIKE %(pattern)s ESCAPE '\\'
               OR translate(e.description, %(upper)s, %(lower)s) LIKE %(pattern)s ESCAPE '\\')
          AND (%(category_id)s::int IS NULL OR e.category_id = %(category_id)s)
          AND (%(date_from)s::date IS NULL
               OR e.start_datetime >= %(date_from)s::timestamp AT TIME ZONE 'Europe/Istanbul')
          AND (%(date_to)s::date IS NULL
               OR e.start_datetime < (%(date_to)s::date + 1)::timestamp AT TIME ZONE 'Europe/Istanbul')
          AND (%(min_price)s::numeric IS NULL OR tc.price >= %(min_price)s)
          AND (%(max_price)s::numeric IS NULL OR tc.price <= %(max_price)s)
          AND now() BETWEEN tc.sales_start AND tc.sales_end
          AND tc.quota - COALESCE(s.sold, 0) > 0
        GROUP BY e.event_id, e.title, e.start_datetime, cat.name, v.name, v.district, v.city
        ORDER BY e.start_datetime
    """
    params = {
        "city": city, "district": district,
        "pattern": _like_pattern(keyword) if keyword else None,
        "upper": TR_UPPER, "lower": TR_LOWER,
        "category_id": category_id, "date_from": date_from, "date_to": date_to,
        "min_price": min_price, "max_price": max_price,
    }
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def list_event_locations() -> list[dict]:
    """city and district pairs that have an upcoming published event (for the filters)."""
    sql = """
        SELECT DISTINCT v.city, v.district
        FROM event e
        JOIN venue v ON v.venue_id = e.venue_id
        JOIN organizer_profile op ON op.organizer_id = e.organizer_id
        WHERE e.status = 'published' AND op.status = 'verified' AND e.start_datetime > now()
        ORDER BY v.city, v.district
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql)
        return cur.fetchall()
