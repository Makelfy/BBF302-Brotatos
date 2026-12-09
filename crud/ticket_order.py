"""CRUD operations for the ticket_order and ticket tables. Responsible member: Muhammed Nusret Yavuz.

Milestone 2, section 8:
  C  Buy tickets (order + its tickets in one transaction)  (Registered User)  FR-04
  R  My orders (Q-07) and the detail of one order          (Registered User)  FR-05
  U  Pay a pending order                                   (Registered User)  FR-04
  U  Refund a paid order before the event                  (Registered User)  FR-05
  U  Change the attendee name on a ticket                  (Registered User)  FR-05
  D  Delete an unpaid (pending) order                      (Registered User)  FR-05

Every function takes the logged-in user's id and only touches that user's orders,
so one user can never see or change another user's order.

Rules that need other tables (so CHECK cannot do them) are checked here:
  - the quota of a ticket category is never exceeded,
  - tickets are sold only while the category is on sale and the event is published,
  - one order buys tickets of one event,
  - a refund is possible only before the event (or if it was cancelled) and only
    if no ticket of the order has been used.
"""
import secrets

from psycopg.rows import dict_row

from db import get_connection

MAX_TICKETS_PER_ORDER = 10
PAYMENT_METHODS = ("credit_card", "debit_card", "wallet")

# Same definition as crud/ticket_category.py: a ticket counts as sold unless it is cancelled.
SOLD_COUNT = """
    (SELECT count(*) FROM ticket t
     WHERE t.ticket_category_id = tc.ticket_category_id AND t.status <> 'cancelled')
"""

# An order can be refunded if it is paid, its event has not started (or was cancelled)
# and none of its tickets has been used. Used by get_order() to show the button and by
# refund_order() to do the refund, so both always follow the same rule.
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

# A pending order can be paid only while its event is published and has not started.
PAYABLE = """
    o.status = 'pending'
    AND EXISTS (SELECT 1 FROM ticket t
                JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
                JOIN event e ON e.event_id = tc.event_id
                WHERE t.order_id = o.order_id
                  AND e.status = 'published' AND e.start_datetime > now())
"""

# One row per order: its event, number of tickets and total. The total is not stored,
# it is SUM(price_paid). Grouping by the primary keys o.order_id and e.event_id lets us
# select the other columns of those tables (they depend on the key).
ORDER_SUMMARY = f"""
    SELECT o.order_id, o.status, o.payment_method, o.created_at, o.paid_at, o.refunded_at,
           e.event_id, e.title AS event_title, e.start_datetime, e.status AS event_status,
           count(t.ticket_id) AS ticket_count,
           sum(t.price_paid) AS total,
           ({REFUNDABLE}) AS can_refund,
           ({PAYABLE}) AS can_pay
    FROM ticket_order o
    JOIN ticket t           ON t.order_id = o.order_id
    JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
    JOIN event e            ON e.event_id = tc.event_id
"""


class PurchaseError(Exception):
    """A purchase broke a business rule; the message is shown to the user."""


# ---------------------------------------------------------------- C ----------

def buy_tickets(user_id: int, event_id: int, quantities: dict[int, int]) -> int:
    """Create a pending order with one ticket per seat, in one transaction.

    quantities maps ticket_category_id -> number of tickets. Returns the new
    order_id. Raises PurchaseError if a rule is broken; then the transaction is
    rolled back and nothing is saved."""
    quantities = {cid: qty for cid, qty in quantities.items() if qty > 0}
    total = sum(quantities.values())
    if total == 0:
        raise PurchaseError("Choose at least one ticket.")
    if total > MAX_TICKETS_PER_ORDER:
        raise PurchaseError(f"You can buy at most {MAX_TICKETS_PER_ORDER} tickets in one order.")

    # Leaving the `with` block normally commits; an exception rolls everything back.
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        # 1. Lock the event row. crud/ticket_category.py takes the same lock when an
        #    organizer changes a quota, so purchases of this event and quota changes
        #    run one after another and the sold count below cannot go out of date.
        cur.execute("""
            SELECT event_id, status, start_datetime > now() AS upcoming
            FROM event
            WHERE event_id = %(event_id)s
            FOR UPDATE
        """, {"event_id": event_id})
        event = cur.fetchone()
        if event is None or event["status"] != "published" or not event["upcoming"]:
            raise PurchaseError("Tickets for this event are not on sale.")

        # 2. Read the chosen categories with their sold count. Only categories of this
        #    event are returned, so one order always belongs to one event.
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
            raise PurchaseError("A chosen ticket category does not belong to this event.")

        # 3. Check the sales period and the remaining quota of every category.
        for c in categories:
            if not c["on_sale"]:
                raise PurchaseError(f"'{c['name']}' tickets are not on sale right now.")
            remaining = c["quota"] - c["sold"]
            if quantities[c["ticket_category_id"]] > remaining:
                raise PurchaseError(f"Only {remaining} '{c['name']}' tickets are left.")

        # 4. Insert the order. status defaults to 'pending' and created_at to now().
        cur.execute("""
            INSERT INTO ticket_order (user_id)
            VALUES (%(user_id)s)
            RETURNING order_id
        """, {"user_id": user_id})
        order_id = cur.fetchone()["order_id"]

        # 5. Insert one ticket per seat. price_paid is copied from today's category
        #    price; the attendee name starts as the buyer's name and can be changed later.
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


# ---------------------------------------------------------------- R ----------

def list_orders(user_id: int) -> list[dict]:
    """Q-07: the user's orders with event, ticket count and total, newest first."""
    sql = ORDER_SUMMARY + """
        WHERE o.user_id = %(user_id)s
        GROUP BY o.order_id, e.event_id
        ORDER BY o.created_at DESC, o.order_id DESC
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"user_id": user_id})
        return cur.fetchall()


def get_order(order_id: int, user_id: int) -> dict | None:
    """One order of the user with its tickets under the key 'tickets'.
    None if the order does not exist or belongs to someone else."""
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


# ---------------------------------------------------------------- U ----------

def pay_order(order_id: int, user_id: int, payment_method: str) -> bool:
    """Mark a pending order as paid (payment is simulated). payment_method must be one
    of PAYMENT_METHODS (also enforced by CHECK). False if the order is not the
    user's, not pending, or its event is no longer on sale."""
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
    """Refund a paid order: the order becomes 'refunded' and its tickets 'cancelled',
    in one transaction. False if the order is not refundable (see REFUNDABLE)."""
    with get_connection() as conn, conn.cursor() as cur:
        # Lock the order's tickets first, so a door check-in cannot happen between
        # the "no ticket is used" check and the update.
        cur.execute("SELECT ticket_id FROM ticket WHERE order_id = %(order_id)s FOR UPDATE",
                    {"order_id": order_id})
        cur.execute(f"""
            UPDATE ticket_order o
            SET status = 'refunded', refunded_at = now()
            WHERE o.order_id = %(order_id)s AND o.user_id = %(user_id)s
              AND {REFUNDABLE}
            RETURNING o.order_id
        """, {"order_id": order_id, "user_id": user_id})
        if cur.fetchone() is None:
            return False
        # Cancelled tickets no longer count as sold, so the seats go back on sale.
        cur.execute("UPDATE ticket SET status = 'cancelled' WHERE order_id = %(order_id)s",
                    {"order_id": order_id})
        return True


def rename_ticket(ticket_id: int, user_id: int, attendee_name: str) -> bool:
    """Change the attendee name of a valid ticket in one of the user's orders.
    A blank name is rejected by CHECK (ticket_user_name_chk)."""
    sql = """
        UPDATE ticket t
        SET user_name = trim(%(name)s)
        FROM ticket_order o
        WHERE t.ticket_id = %(ticket_id)s
          AND o.order_id = t.order_id
          AND o.user_id = %(user_id)s
          AND t.status = 'valid'
        RETURNING t.ticket_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"ticket_id": ticket_id, "user_id": user_id, "name": attendee_name})
        return cur.fetchone() is not None


# ---------------------------------------------------------------- D ----------

def delete_pending_order(order_id: int, user_id: int) -> bool:
    """Delete an unpaid order of the user. Its tickets are removed by
    ON DELETE CASCADE on ticket.order_id, which frees the seats."""
    sql = """
        DELETE FROM ticket_order
        WHERE order_id = %(order_id)s AND user_id = %(user_id)s AND status = 'pending'
        RETURNING order_id
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, {"order_id": order_id, "user_id": user_id})
        return cur.fetchone() is not None
