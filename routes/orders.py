"""routes for buying tickets and managing orders (FR-04, FR-05).
author: nusret yavuz
"""
from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_DOWN, Decimal, InvalidOperation

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from crud.category import list_categories
from crud.ticket_order import (
    HOLD_MINUTES,
    PAYMENT_METHODS,
    PurchaseError,
    buy_tickets,
    cancel_expired_orders,
    delete_pending_order,
    get_order,
    list_event_locations,
    list_events_with_tickets_left,
    list_orders,
    pay_order,
    refund_order,
    rename_ticket,
)
from routes._auth import current_user, login_required

orders_bp = Blueprint("orders", __name__)

PAYMENT_LABELS = {"credit_card": "Credit card", "debit_card": "Debit card", "wallet": "Wallet"}


# ---------------------------------------------------------------- c ----------

@orders_bp.post("/events/<int:event_id>/buy")
@login_required
def buy_action(event_id: int):
    """form fields: qty_<ticket_category_id> = number of tickets."""
    quantities: dict[int, int] = {}
    for field, value in request.form.items():
        if not field.startswith("qty_"):
            continue
        try:
            category_id, qty = int(field[4:]), int(value or 0)
        except ValueError:
            flash("Ticket quantities must be whole numbers.", "error")
            return redirect(url_for("events.detail_page", event_id=event_id))
        if qty < 0:
            flash("Ticket quantities cannot be negative.", "error")
            return redirect(url_for("events.detail_page", event_id=event_id))
        quantities[category_id] = qty

    cancel_expired_orders()  # their seats can be bought now
    try:
        order_id = buy_tickets(current_user()["user_id"], event_id, quantities)
    except PurchaseError as exc:
        flash(str(exc), "error")
        return redirect(url_for("events.detail_page", event_id=event_id))

    flash(f"Order #{order_id} created and your seats are reserved. "
          f"Pay within {HOLD_MINUTES} minutes to confirm it.", "success")
    return redirect(url_for("orders.detail_page", order_id=order_id))


# ---------------------------------------------------------------- r ----------

@orders_bp.get("/orders")
@login_required
def list_page():
    cancel_expired_orders()
    orders = list_orders(current_user()["user_id"])
    return render_template("orders/list.html", orders=orders)


@orders_bp.get("/orders/<int:order_id>")
@login_required
def detail_page(order_id: int):
    cancel_expired_orders()
    order = get_order(order_id, current_user()["user_id"])
    if order is None:  # not found or not this user's
        abort(404)
    return render_template("orders/detail.html", order=order,
                           payment_methods=PAYMENT_METHODS, payment_labels=PAYMENT_LABELS)


# ---------------------------------------------------------------- u ----------

@orders_bp.post("/orders/<int:order_id>/pay")
@login_required
def pay_action(order_id: int):
    method = request.form.get("payment_method")
    if method not in PAYMENT_METHODS:
        flash("Choose a payment method.", "error")
    elif pay_order(order_id, current_user()["user_id"], method):
        flash(f"Order #{order_id} is paid. Enjoy the event!", "success")
    else:
        flash("This order cannot be paid (already paid or deleted, the payment time is over, "
              "or the event is no longer on sale).", "error")
    return redirect(url_for("orders.detail_page", order_id=order_id))


@orders_bp.post("/orders/<int:order_id>/refund")
@login_required
def refund_action(order_id: int):
    if refund_order(order_id, current_user()["user_id"]):
        flash(f"Order #{order_id} is refunded and its tickets are cancelled.", "success")
    else:
        flash("This order cannot be refunded (not paid, the event has started, or a ticket was used).", "error")
    return redirect(url_for("orders.detail_page", order_id=order_id))


@orders_bp.post("/orders/<int:order_id>/tickets/<int:ticket_id>/rename")
@login_required
def rename_ticket_action(order_id: int, ticket_id: int):
    name = (request.form.get("attendee_name") or "").strip()
    if not name or len(name) > 100:
        flash("The attendee name must be 1-100 characters.", "error")
    elif rename_ticket(ticket_id, current_user()["user_id"], name):
        flash("Attendee name updated.", "success")
    else:
        flash("This ticket cannot be changed (it is used or cancelled).", "error")
    return redirect(url_for("orders.detail_page", order_id=order_id))


# ---------------------------------------------------------------- d ----------

@orders_bp.post("/orders/<int:order_id>/delete")
@login_required
def delete_action(order_id: int):
    if delete_pending_order(order_id, current_user()["user_id"]):
        flash(f"Unpaid order #{order_id} deleted; its seats are free again.", "success")
        return redirect(url_for("orders.list_page"))
    flash("Only unpaid (pending) orders can be deleted.", "error")
    return redirect(url_for("orders.detail_page", order_id=order_id))


# ---------------------------------------------------------------- Q-08 -------

def _parse_date(text: str | None) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def _parse_price(text: str | None) -> Decimal | None:
    try:
        price = Decimal(text) if text else None
    except InvalidOperation:
        return None
    if price is None or not price.is_finite() or price < 0:
        return None
    price = min(price, Decimal(10**9))  # a huge number means no price limit
    # prices have 2 decimals; rounding down never lets in a ticket above the limit.
    return price.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


@orders_bp.get("/tickets/available")
def available_page():
    """public page: events that still have tickets, with search filters (FR-01)."""
    # query string values; nul bytes are removed because postgresql rejects them.
    args = {k: v.replace("\x00", "").strip() for k, v in request.args.items()}
    city = args.get("city") or None
    district = args.get("district") or None
    keyword = args.get("q", "")[:100] or None
    category = args.get("category", "")
    category_id = int(category) if re.fullmatch(r"[0-9]{1,9}", category) else None
    date_from = _parse_date(args.get("date_from"))
    date_to = _parse_date(args.get("date_to"))
    max_price = _parse_price(args.get("max_price"))

    # a filter the user typed but we could not read is ignored, with a message.
    if args.get("date_from") and date_from is None or args.get("date_to") and date_to is None:
        flash("Dates must be in YYYY-MM-DD format; that date filter was ignored.", "error")
    if args.get("max_price") and max_price is None:
        flash("The maximum price must be a number of 0 or more; it was ignored.", "error")
    if date_from and date_to and date_from > date_to:
        flash("The start date is after the end date, so no event can match.", "error")

    cancel_expired_orders()  # so the seats of expired orders are counted as free
    events = list_events_with_tickets_left(city, district, keyword, category_id,
                                           date_from, date_to, max_price)
    locations = list_event_locations()
    return render_template(
        "orders/available.html",
        events=events,
        cities=sorted({loc["city"] for loc in locations}),
        districts=[loc["district"] for loc in locations if city is None or loc["city"] == city],
        categories=list_categories(),
        city=city or "",
        district=district or "",
        q=keyword or "",
        category_id=category_id,
        date_from=date_from.isoformat() if date_from else "",
        date_to=date_to.isoformat() if date_to else "",
        max_price=args.get("max_price", "") if max_price is not None else "",
    )
