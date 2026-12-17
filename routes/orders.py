"""routes for buying tickets and managing orders (FR-04, FR-05).
author: nusret yavuz
"""
from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from crud.ticket_order import (
    PAYMENT_METHODS,
    PurchaseError,
    buy_tickets,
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

    try:
        order_id = buy_tickets(current_user()["user_id"], event_id, quantities)
    except PurchaseError as exc:
        flash(str(exc), "error")
        return redirect(url_for("events.detail_page", event_id=event_id))

    flash(f"Order #{order_id} created and your seats are reserved. Pay to confirm it.", "success")
    return redirect(url_for("orders.detail_page", order_id=order_id))


# ---------------------------------------------------------------- r ----------

@orders_bp.get("/orders")
@login_required
def list_page():
    orders = list_orders(current_user()["user_id"])
    return render_template("orders/list.html", orders=orders)


@orders_bp.get("/orders/<int:order_id>")
@login_required
def detail_page(order_id: int):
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
        flash("This order cannot be paid (already paid, deleted, or the event is no longer on sale).", "error")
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

@orders_bp.get("/tickets/available")
def available_page():
    """public page: events that still have tickets, filtered by city and district."""
    city = (request.args.get("city") or "").strip() or None
    district = (request.args.get("district") or "").strip() or None
    events = list_events_with_tickets_left(city, district)
    locations = list_event_locations()
    return render_template(
        "orders/available.html",
        events=events,
        cities=sorted({loc["city"] for loc in locations}),
        districts=[loc["district"] for loc in locations if city is None or loc["city"] == city],
        city=city or "",
        district=district or "",
    )
