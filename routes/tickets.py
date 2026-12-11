"""Flask Blueprint for `ticket_category` CRUD (FR-10) and the organizer sales
dashboard Q-06 (FR-12), with role checks (NFR-02).

Responsible member: Nagehan Raziye Dinç.
All database interactions delegate to raw-SQL functions in:
  - crud/ticket_category.py
  - crud/event.py   (event header and ownership)
  - crud/venue.py   (venue capacity shown on the page)

Access:
  - everyone can see the ticket categories of a published event;
  - the event's organizer (or an admin) can add, edit and delete them;
  - /organizer/sales shows the organizer's own events (all events for an admin).
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from crud.event import get_event
from crud.ticket_category import (
    TicketCategoryNameExists,
    create_ticket_category,
    delete_ticket_category,
    list_ticket_categories,
    sales_dashboard,
    update_ticket_category,
)
from crud.venue import get_venue
from routes._auth import current_user, roles_required
from routes.events import _can_manage_event, _format_datetime_input, _parse_local_datetime

tickets_bp = Blueprint("tickets", __name__)

EDITABLE_STATUSES = ("draft", "published")
REJECTED_MESSAGE = (
    "Ticket category was not saved. Check that: sales end before the event starts, "
    "the event's total quota stays within the venue capacity, the quota is not lower "
    "than the tickets already sold, and the event is a draft or published event you own."
)


def _owner_filter_id(user: dict) -> int | None:
    """Admins act on any event (None); organizers are scoped to their own user_id."""
    return None if user["role"] == "admin" else user["user_id"]


def _load_event_or_404(event_id: int) -> dict:
    event = get_event(event_id)
    if event is None:
        abort(404)
    return event


def _read_form() -> tuple[dict, str | None]:
    """Read and validate the ticket category form. Returns (values, error or None)."""
    values = {
        "name": (request.form.get("name") or "").strip(),
        "sales_start": _parse_local_datetime(request.form.get("sales_start")),
        "sales_end": _parse_local_datetime(request.form.get("sales_end")),
    }
    if not values["name"]:
        return values, "Name is required."
    try:
        values["price"] = Decimal((request.form.get("price") or "").replace(",", "."))
        values["quota"] = int(request.form.get("quota") or "")
    except (InvalidOperation, ValueError):
        return values, "Price must be a number and quota a whole number."
    if values["price"] < 0 or values["quota"] <= 0:
        return values, "Price cannot be negative and quota must be greater than 0."
    if values["sales_start"] is None or values["sales_end"] is None:
        return values, "Sales start and sales end are required."
    if values["sales_end"] <= values["sales_start"]:
        return values, "Sales end must be after sales start."
    return values, None


def _render_event_tickets(event: dict, form: dict, edit_category: dict | None = None):
    """Ticket page of an event: category list, capacity usage and the add/edit form."""
    user = current_user()
    categories = list_ticket_categories(event["event_id"])
    venue = get_venue(event["venue_id"])
    total_quota = sum(c["quota"] for c in categories)
    return render_template(
        "tickets/event_tickets.html",
        event=event,
        categories=categories,
        venue=venue,
        total_quota=total_quota,
        can_manage=_can_manage_event(user, event),
        is_editable=event["status"] in EDITABLE_STATUSES,
        form=form,
        edit_category=edit_category,
    )


# ---------------------------------------------------------------------------
# READ (public for published events): ticket categories + remaining tickets
# ---------------------------------------------------------------------------
@tickets_bp.get("/events/<int:event_id>/tickets")
def event_tickets_page(event_id: int):
    event = _load_event_or_404(event_id)
    if event["status"] != "published" and not _can_manage_event(current_user(), event):
        abort(404)
    default_form = {
        "sales_start": _format_datetime_input(event["created_at"]),
        "sales_end": _format_datetime_input(event["start_datetime"]),
    }
    return _render_event_tickets(event, default_form)


# ---------------------------------------------------------------------------
# CREATE
# ---------------------------------------------------------------------------
@tickets_bp.post("/events/<int:event_id>/tickets")
@roles_required("organizer", "admin")
def create_action(event_id: int):
    user = current_user()
    event = _load_event_or_404(event_id)
    if not _can_manage_event(user, event):
        abort(403)

    values, error = _read_form()
    if error:
        flash(error, "error")
        return _render_event_tickets(event, request.form)

    try:
        new_id = create_ticket_category(
            event_id=event_id, organizer_id=_owner_filter_id(user), **values
        )
    except TicketCategoryNameExists:
        flash(f"This event already has a ticket category named '{values['name']}'.", "error")
        return _render_event_tickets(event, request.form)
    except psycopg.errors.CheckViolation as exc:
        flash(f"Invalid ticket category: {exc.diag.constraint_name or exc}", "error")
        return _render_event_tickets(event, request.form)

    if new_id is None:
        flash(REJECTED_MESSAGE, "error")
        return _render_event_tickets(event, request.form)

    flash(f"Ticket category '{values['name']}' added.", "success")
    return redirect(url_for("tickets.event_tickets_page", event_id=event_id))


# ---------------------------------------------------------------------------
# UPDATE
# ---------------------------------------------------------------------------
@tickets_bp.route("/events/<int:event_id>/tickets/<int:ticket_category_id>/edit",
                  methods=["GET", "POST"])
@roles_required("organizer", "admin")
def edit_page(event_id: int, ticket_category_id: int):
    user = current_user()
    event = _load_event_or_404(event_id)
    if not _can_manage_event(user, event):
        abort(403)
    category = next((c for c in list_ticket_categories(event_id)
                     if c["ticket_category_id"] == ticket_category_id), None)
    if category is None:
        abort(404)

    if request.method == "GET":
        initial_form = {
            "name": category["name"],
            "price": category["price"],
            "quota": category["quota"],
            "sales_start": _format_datetime_input(category["sales_start"]),
            "sales_end": _format_datetime_input(category["sales_end"]),
        }
        return _render_event_tickets(event, initial_form, edit_category=category)

    values, error = _read_form()
    if error:
        flash(error, "error")
        return _render_event_tickets(event, request.form, edit_category=category)

    try:
        updated = update_ticket_category(
            ticket_category_id=ticket_category_id,
            organizer_id=_owner_filter_id(user),
            **values,
        )
    except TicketCategoryNameExists:
        flash(f"This event already has a ticket category named '{values['name']}'.", "error")
        return _render_event_tickets(event, request.form, edit_category=category)
    except psycopg.errors.CheckViolation as exc:
        flash(f"Invalid ticket category: {exc.diag.constraint_name or exc}", "error")
        return _render_event_tickets(event, request.form, edit_category=category)

    if not updated:
        flash(REJECTED_MESSAGE, "error")
        return _render_event_tickets(event, request.form, edit_category=category)

    flash("Ticket category updated.", "success")
    return redirect(url_for("tickets.event_tickets_page", event_id=event_id))


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------
@tickets_bp.post("/events/<int:event_id>/tickets/<int:ticket_category_id>/delete")
@roles_required("organizer", "admin")
def delete_action(event_id: int, ticket_category_id: int):
    user = current_user()
    if delete_ticket_category(ticket_category_id=ticket_category_id,
                              organizer_id=_owner_filter_id(user)):
        flash("Ticket category deleted.", "success")
    else:
        flash("Ticket category cannot be deleted (not yours, or tickets were already sold).",
              "error")
    return redirect(url_for("tickets.event_tickets_page", event_id=event_id))


# ---------------------------------------------------------------------------
# Q-06: organizer sales dashboard (FR-12)
# ---------------------------------------------------------------------------
@tickets_bp.get("/organizer/sales")
@roles_required("organizer", "admin")
def sales_page():
    user = current_user()
    rows = sales_dashboard(organizer_id=_owner_filter_id(user))

    # Group the per-category rows by event for the template, keeping the query order.
    events: dict[int, dict] = {}
    for row in rows:
        event = events.setdefault(row["event_id"], {
            "event_id": row["event_id"],
            "title": row["title"],
            "start_datetime": row["start_datetime"],
            "status": row["status"],
            "occupancy_pct": row["event_occupancy_pct"],
            "above_avg": row["above_organizer_avg"],
            "sold": 0,
            "quota": 0,
            "revenue": Decimal("0"),
            "categories": [],
        })
        event["categories"].append(row)
        event["sold"] += row["sold"]
        event["quota"] += row["quota"]
        event["revenue"] += row["revenue"]

    totals = {
        "events": len(events),
        "sold": sum(e["sold"] for e in events.values()),
        "revenue": sum((e["revenue"] for e in events.values()), Decimal("0")),
    }
    return render_template(
        "tickets/sales.html",
        events=list(events.values()),
        totals=totals,
        is_admin=(user["role"] == "admin"),
    )
