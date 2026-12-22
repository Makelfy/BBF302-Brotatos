"""Flask Blueprint for `ticket_category` CRUD (FR-10), the organizer sales
dashboard Q-06 and daily sales (FR-12) and the attendee list / door check-in Q-04 (FR-09),
with role checks (NFR-02).

Responsible member: Nagehan Raziye Dinç.
All database interactions delegate to raw-SQL functions in:
  - crud/ticket_category.py
  - crud/attendee.py (attendee list and check-in)
  - crud/event.py   (event header and ownership)
  - crud/venue.py   (venue capacity shown on the page)

Access:
  - everyone can see the ticket categories of a published event;
  - the event's organizer (or an admin) can add, edit and delete them;
  - /organizer/sales shows the organizer's own events (all events for an admin);
  - /events/<id>/sales (daily sales) is for the event's organizer or an admin;
  - /events/<id>/attendees (list + check-in) is for the event's organizer or an admin.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from crud import attendee
from crud.event import get_event
from crud.ticket_category import (
    TicketCategoryNameExists,
    create_ticket_category,
    daily_sales,
    delete_ticket_category,
    list_ticket_categories,
    sales_dashboard,
    update_ticket_category,
)
from crud.ticket_order import cancel_expired_orders
from crud.venue import get_venue
from routes._auth import current_user, roles_required
from routes._input import date_error, length_error, max_number_error, price_error
from routes.venues import is_verified_actor
from routes.events import ISTANBUL, _can_manage_event, _format_datetime_input, _parse_local_datetime

tickets_bp = Blueprint("tickets", __name__)

EDITABLE_STATUSES = ("draft", "published")
REJECTED_MESSAGE = (
    "Bilet türü kaydedilmedi. Şunları kontrol et: satış, etkinlik başlamadan bitmeli; "
    "toplam kota mekân kapasitesini aşmamalı; kota, alınmış bilet sayısından "
    "düşük olmamalı; etkinlik sana ait, yaklaşan bir taslak veya yayında olan "
    "bir etkinlik olmalı."
)
NOT_VERIFIED_MESSAGE = ("Organizatör profilin onaylı değil (beklemede veya askıda). "
                        "Bilet türü ekleyemez, düzenleyemez veya silemezsin.")
STARTED_MESSAGE = "Bu etkinlik başladığı için bilet türleri artık değiştirilemez."


def _change_blocked(user: dict, event: dict) -> str | None:
    """Why ticket categories of this event cannot be changed now (None = allowed)."""
    if not is_verified_actor(user):
        return NOT_VERIFIED_MESSAGE
    if event["start_datetime"] <= datetime.now(timezone.utc):
        return STARTED_MESSAGE
    return None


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
        return values, "Ad zorunlu."
    try:
        values["price"] = Decimal((request.form.get("price") or "").replace(",", "."))
        values["quota"] = int(request.form.get("quota") or "")
        error = (length_error(("Ad", values["name"], 50))
                 or price_error(values["price"])
                 or max_number_error("Kota", values["quota"])
                 or date_error("Satış başlangıcı", values["sales_start"])
                 or date_error("Satış bitişi", values["sales_end"]))
        if error:
            return values, error
    except (InvalidOperation, ValueError):
        return values, "Fiyat sayı, kota tam sayı olmalı."
    if values["price"] < 0 or values["quota"] <= 0:
        return values, "Fiyat negatif olamaz ve kota 0'dan büyük olmalı."
    if values["sales_start"] is None or values["sales_end"] is None:
        return values, "Satış başlangıcı ve satış bitişi zorunlu."
    if values["sales_end"] <= values["sales_start"]:
        return values, "Satış bitişi satış başlangıcından sonra olmalı."
    return values, None


def _render_event_tickets(event: dict, form: dict, edit_category: dict | None = None):
    """Ticket page of an event: category list, capacity usage and the add/edit form."""
    user = current_user()
    categories = list_ticket_categories(event["event_id"])
    venue = get_venue(event["venue_id"])
    total_quota = sum(c["quota"] for c in categories)
    can_manage = _can_manage_event(user, event)
    return render_template(
        "tickets/event_tickets.html",
        event=event,
        categories=categories,
        venue=venue,
        total_quota=total_quota,
        can_manage=can_manage,
        is_editable=(can_manage and event["status"] in EDITABLE_STATUSES
                     and _change_blocked(user, event) is None),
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
    cancel_expired_orders()  # so the counts match the event page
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
    blocked = _change_blocked(user, event)
    if blocked:
        flash(blocked, "error")
        return redirect(url_for("tickets.event_tickets_page", event_id=event_id))

    values, error = _read_form()
    if error:
        flash(error, "error")
        return _render_event_tickets(event, request.form)

    try:
        new_id = create_ticket_category(
            event_id=event_id, organizer_id=_owner_filter_id(user), **values
        )
    except TicketCategoryNameExists:
        flash(f"Bu etkinlikte '{values['name']}' adlı bir bilet türü zaten var.", "error")
        return _render_event_tickets(event, request.form)
    except psycopg.errors.CheckViolation:
        flash("Bilet türü bilgileri geçersiz. Alanları kontrol edip tekrar dene.", "error")
        return _render_event_tickets(event, request.form)

    if new_id is None:
        flash(REJECTED_MESSAGE, "error")
        return _render_event_tickets(event, request.form)

    flash(f"'{values['name']}' adlı bilet türü eklendi.", "success")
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
    blocked = _change_blocked(user, event)
    if blocked:
        flash(blocked, "error")
        return redirect(url_for("tickets.event_tickets_page", event_id=event_id))
    cancel_expired_orders()  # their seats do not block a lower quota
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
        flash(f"Bu etkinlikte '{values['name']}' adlı bir bilet türü zaten var.", "error")
        return _render_event_tickets(event, request.form, edit_category=category)
    except psycopg.errors.CheckViolation:
        flash("Bilet türü bilgileri geçersiz. Alanları kontrol edip tekrar dene.", "error")
        return _render_event_tickets(event, request.form, edit_category=category)

    if not updated:
        flash(REJECTED_MESSAGE, "error")
        return _render_event_tickets(event, request.form, edit_category=category)

    flash("Bilet türü güncellendi.", "success")
    return redirect(url_for("tickets.event_tickets_page", event_id=event_id))


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------
@tickets_bp.post("/events/<int:event_id>/tickets/<int:ticket_category_id>/delete")
@roles_required("organizer", "admin")
def delete_action(event_id: int, ticket_category_id: int):
    user = current_user()
    event = _load_event_or_404(event_id)
    if not _can_manage_event(user, event):
        abort(403)
    blocked = _change_blocked(user, event)
    if blocked:
        flash(blocked, "error")
        return redirect(url_for("tickets.event_tickets_page", event_id=event_id))
    if all(c["ticket_category_id"] != ticket_category_id for c in list_ticket_categories(event_id)):
        abort(404)
    if delete_ticket_category(ticket_category_id=ticket_category_id,
                              organizer_id=_owner_filter_id(user)):
        flash("Bilet türü silindi.", "success")
    else:
        flash("Bilet türü silinemedi. Sana ait değil ya da bu türden sipariş verilmiş "
              "(iptal edilen ve süresi dolan siparişler de sayılır).", "error")
    return redirect(url_for("tickets.event_tickets_page", event_id=event_id))


# ---------------------------------------------------------------------------
# Q-06: organizer sales dashboard (FR-12)
# ---------------------------------------------------------------------------
@tickets_bp.get("/organizer/sales")
@roles_required("organizer", "admin")
def sales_page():
    user = current_user()
    cancel_expired_orders()  # so 'reserved' only counts orders that can still be paid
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


# ---------------------------------------------------------------------------
# Daily sales of one event (FR-12)
# ---------------------------------------------------------------------------
@tickets_bp.get("/events/<int:event_id>/sales")
@roles_required("organizer", "admin")
def daily_sales_page(event_id: int):
    user = current_user()
    event = _load_event_or_404(event_id)
    if not _can_manage_event(user, event):
        abort(403)
    days = daily_sales(event_id, organizer_id=_owner_filter_id(user))
    totals = {
        "orders": sum(d["orders"] for d in days),
        "sold": sum(d["sold"] for d in days),
        "revenue": sum((d["revenue"] for d in days), Decimal("0")),
    }
    return render_template("tickets/daily_sales.html", event=event, days=days, totals=totals)


# ---------------------------------------------------------------------------
# Q-04 + FR-09: attendee list and door check-in
# ---------------------------------------------------------------------------
CHECKIN_MESSAGES = {
    attendee.NOT_FOUND: ("error", "{code} kodlu bilet bulunamadı."),
    attendee.OTHER_EVENT: ("error", "{code} kodlu bilet bu etkinliğe ait değil."),
    attendee.ALREADY_USED: ("error", "{code} kodlu bilet zaten kullanıldı. Giriş saati: {time} ({name})."),
    attendee.TICKET_CANCELLED: ("error", "{code} kodlu bilet iptal edilmiş (sipariş iade edilmiş veya etkinlik iptal edilmiş)."),
    attendee.NOT_PAID: ("error", "{code} kodlu biletin siparişi henüz ödenmemiş."),
    attendee.EVENT_CLOSED: ("error", "Giriş kapalı. Giriş, yayında olan etkinliklerde başlangıçtan "
                                     "3 saat önce açılır ve etkinlik bitince kapanır."),
    attendee.NOT_ALLOWED: ("error", "Bu etkinlikte bilet kontrolü yapma yetkin yok."),
}


@tickets_bp.get("/events/<int:event_id>/attendees")
@roles_required("organizer", "admin")
def attendees_page(event_id: int):
    user = current_user()
    summary = attendee.attendee_summary(event_id, organizer_id=_owner_filter_id(user))
    if summary is None:
        abort(404 if get_event(event_id) is None else 403)

    status = request.args.get("status") or ""
    search = (request.args.get("q") or "").strip()
    attendees = attendee.list_attendees(
        event_id, organizer_id=_owner_filter_id(user), status=status or None, search=search,
    )
    return render_template(
        "tickets/attendees.html",
        summary=summary,
        attendees=attendees,
        status=status,
        search=search,
        limit=attendee.ATTENDEE_LIST_LIMIT,
        local=lambda dt: dt.astimezone(ISTANBUL),
    )


@tickets_bp.post("/events/<int:event_id>/attendees/check-in")
@roles_required("organizer", "admin")
def check_in_action(event_id: int):
    user = current_user()
    event = _load_event_or_404(event_id)
    if not _can_manage_event(user, event):
        abort(403)
    code = (request.form.get("ticket_code") or "").strip().lower()
    if not code:
        flash("Bir bilet kodu yaz.", "error")
        return redirect(url_for("tickets.attendees_page", event_id=event_id))

    result, ticket = attendee.check_in_ticket(event_id, organizer_id=_owner_filter_id(user),
                                              ticket_code=code)
    if result == attendee.CHECKED_IN:
        flash(f"Giriş kaydedildi: {ticket['attendee_name']} ({ticket['ticket_category']}).", "success")
    else:
        category, template = CHECKIN_MESSAGES[result]
        time = (ticket["checked_in_at"].astimezone(ISTANBUL).strftime("%H:%M")
                if ticket and ticket.get("checked_in_at") else "")
        name = ticket["attendee_name"] if ticket else ""
        flash(template.format(code=code, time=time, name=name), category)
    return redirect(url_for("tickets.attendees_page", event_id=event_id))

