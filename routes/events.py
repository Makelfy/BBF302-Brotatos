"""Flask Blueprint for `event` CRUD and recommendation routes (FR-06, FR-08, NFR-02).

Responsible member: Bahadır Karadağ.
All database interactions delegate to raw-SQL functions in:
  - crud/event.py  (CRUD + Q-01 personalized feed + Q-02 co-purchase recommendations)
  - crud/venue.py
  - crud/organizer_profile.py
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import time

import psycopg
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from psycopg.rows import dict_row

from crud.event import (
    EventUpdateError,
    cancel_event,
    complete_ended_events,
    create_event,
    delete_event,
    get_event,
    list_events,
    personalized_feed,
    publish_event,
    related_events_by_copurchase,
    update_event,
)
from crud.organizer_profile import get_organizer_profile, list_organizers
from crud.ticket_category import list_ticket_categories
from crud.ticket_order import cancel_expired_orders, has_order_for_event
from crud.venue import list_venues
from db import get_connection
from routes._auth import current_user, login_required, roles_required
from routes._input import date_error, length_error, parse_id
from routes.venues import is_verified_actor

events_bp = Blueprint("events", __name__)

ISTANBUL = timezone(timedelta(hours=3))
NOT_VERIFIED_MESSAGE = ("Organizatör profilin onaylı değil (beklemede veya askıda). "
                        "Etkinlik düzenleyemez, yayınlayamaz veya silemezsin.")
VALID_STATUSES = ("draft", "published", "cancelled", "completed")
_COMPLETION_SYNC_INTERVAL = 60.0
_last_completion_sync: float = 0.0


def _sync_completed_events() -> None:
    """Mark ended published events as completed, throttled to at most once per minute."""
    global _last_completion_sync
    now_mono = time.monotonic()
    if now_mono - _last_completion_sync < _COMPLETION_SYNC_INTERVAL:
        return
    try:
        complete_ended_events()
        _last_completion_sync = now_mono
    except Exception:
        # The page still opens; the next request tries again.
        current_app.logger.exception("complete_ended_events() failed")


def _list_categories() -> list[dict]:
    """Read event categories for the event form dropdown (until crud/category.py exists)."""
    sql = "SELECT category_id, name FROM category ORDER BY name ASC"
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql)
        return cur.fetchall()


def _owner_filter_id(user: dict) -> int | None:
    """Admins act on any event (None); organizers are scoped to their own user_id."""
    return None if user["role"] == "admin" else user["user_id"]


def _parse_local_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=ISTANBUL)


def _format_datetime_input(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.astimezone(ISTANBUL).strftime("%Y-%m-%dT%H:%M")


def _input_error(title: str, start: datetime, end: datetime,
                 old_start: datetime | None = None) -> str | None:
    """Title length and date limits. The start must be in the future, except when an
    edit leaves it as it was (old_start), so the other fields can still be changed."""
    error = length_error(("Etkinlik adı", title, 150))
    if error is None and start != old_start:
        error = date_error("Başlangıç", start)
        if error is None and start <= datetime.now(timezone.utc):
            error = "Başlangıç gelecekte bir tarih olmalı."
    return error or date_error("Bitiş", end)


def _can_manage_event(user: dict | None, event: dict) -> bool:
    if user is None:
        return False
    if user["role"] == "admin":
        return True
    return user["role"] == "organizer" and event["organizer_id"] == user["user_id"]


# ---------------------------------------------------------------------------
# READ (Public & Personalized): Browse events, personalized feed & details
# ---------------------------------------------------------------------------
@events_bp.get("/events")
def list_page():
    _sync_completed_events()
    events = list_events(organizer_id=None, status="published", upcoming_only=True, verified_only=True)
    return render_template("events/list.html", events=events)


@events_bp.get("/feed")
@login_required
def feed_page():
    _sync_completed_events()
    user = current_user()
    events = personalized_feed(user["user_id"])
    is_personalized = bool(events and events[0]["is_personalized"])
    return render_template(
        "events/feed.html",
        events=events,
        is_personalized=is_personalized,
    )


@events_bp.get("/events/<int:event_id>")
def detail_page(event_id: int):
    _sync_completed_events()
    cancel_expired_orders()  # so the remaining ticket counts are up to date
    event = get_event(event_id)
    if event is None:
        abort(404)

    user = current_user()
    can_manage = _can_manage_event(user, event)
    if event["status"] != "published" and not can_manage:
        # the "my orders" page links here, so a buyer can still open it (read-only).
        if user is None or not has_order_for_event(user["user_id"], event_id):
            abort(404)

    related_events = (
        related_events_by_copurchase(event_id)
        if event["status"] == "published"
        else []
    )
    return render_template(
        "events/detail.html",
        event=event,
        can_manage=can_manage,
        can_change=can_manage and is_verified_actor(user),
        ticket_categories=list_ticket_categories(event_id),
        related_events=related_events,
    )


# ---------------------------------------------------------------------------
# ORGANIZER / ADMIN EVENT MANAGEMENT CRUD (FR-08)
# ---------------------------------------------------------------------------
@events_bp.get("/organizer/events")
@roles_required("organizer", "admin")
def manage_page():
    _sync_completed_events()
    user = current_user()
    status_filter = (request.args.get("status") or "").strip() or None
    if status_filter not in VALID_STATUSES:
        status_filter = None

    events = list_events(organizer_id=_owner_filter_id(user), status=status_filter)
    return render_template(
        "events/manage.html",
        events=events,
        status_filter=status_filter,
        valid_statuses=VALID_STATUSES,
        is_admin=(user["role"] == "admin"),
        can_change=is_verified_actor(user),
    )


@events_bp.route("/organizer/events/new", methods=["GET", "POST"])
@roles_required("organizer", "admin")
def create_page():
    user = current_user()
    is_admin = user["role"] == "admin"
    venues = list_venues(limit=None)
    categories = _list_categories()
    organizers = list_organizers(status="verified") if is_admin else []

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip() or None
        start_dt = _parse_local_datetime(request.form.get("start_datetime"))
        end_dt = _parse_local_datetime(request.form.get("end_datetime"))

        try:
            venue_id = parse_id(request.form.get("venue_id"))
            category_id = parse_id(request.form.get("category_id"))
            organizer_id = (
                parse_id(request.form.get("organizer_id"))
                if is_admin
                else user["user_id"]
            )
        except ValueError:
            flash("Geçerli bir organizatör, mekân ve kategori seç.", "error")
            return render_template(
                "events/form.html",
                mode="create",
                form=request.form,
                venues=venues,
                categories=categories,
                organizers=organizers,
                is_admin=is_admin,
            )

        if not title or start_dt is None or end_dt is None:
            flash("Etkinlik adı, başlangıç ve bitiş zamanı zorunlu.", "error")
            return render_template(
                "events/form.html",
                mode="create",
                form=request.form,
                venues=venues,
                categories=categories,
                organizers=organizers,
                is_admin=is_admin,
            )

        error = _input_error(title, start_dt, end_dt)
        if error:
            flash(error, "error")
            return render_template(
                "events/form.html",
                mode="create",
                form=request.form,
                venues=venues,
                categories=categories,
                organizers=organizers,
                is_admin=is_admin,
            )

        try:
            event_id = create_event(
                organizer_id=organizer_id,
                venue_id=venue_id,
                category_id=category_id,
                title=title,
                description=description,
                start_datetime=start_dt,
                end_datetime=end_dt,
            )
            if event_id is None:
                flash("Yalnızca onaylı organizatörler etkinlik oluşturabilir.", "error")
            else:
                flash("Etkinlik taslak olarak oluşturuldu.", "success")
                return redirect(url_for("events.detail_page", event_id=event_id))
        except EventUpdateError as exc:
            flash(str(exc), "error")
        except (psycopg.errors.CheckViolation, psycopg.errors.ForeignKeyViolation):
            flash("Etkinlik bilgileri geçersiz. Bitiş başlangıçtan sonra olmalı; mekân ve kategoriyi de kontrol et.", "error")

        return render_template(
            "events/form.html",
            mode="create",
            form=request.form,
            venues=venues,
            categories=categories,
            organizers=organizers,
            is_admin=is_admin,
        )

    if not is_admin:
        profile = get_organizer_profile(user["user_id"])
        if profile is None or profile["status"] != "verified":
            flash("Etkinlik oluşturmak için organizatör profilinin onaylanması gerekiyor.", "error")
            return redirect(url_for("organizers.my_profile_page"))

    return render_template(
        "events/form.html",
        mode="create",
        form={},
        venues=venues,
        categories=categories,
        organizers=organizers,
        is_admin=is_admin,
    )


@events_bp.route("/organizer/events/<int:event_id>/edit", methods=["GET", "POST"])
@roles_required("organizer", "admin")
def edit_page(event_id: int):
    user = current_user()
    event = get_event(event_id)
    if event is None:
        abort(404)
    if not _can_manage_event(user, event):
        abort(403)
    if not is_verified_actor(user):
        flash(NOT_VERIFIED_MESSAGE, "error")
        return redirect(url_for("events.detail_page", event_id=event_id))
    if event["status"] not in ("draft", "published"):
        flash("Yalnızca taslak veya yayında olan etkinlikler düzenlenebilir.", "error")
        return redirect(url_for("events.detail_page", event_id=event_id))

    venues = list_venues(limit=None)
    categories = _list_categories()

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip() or None
        start_dt = _parse_local_datetime(request.form.get("start_datetime"))
        end_dt = _parse_local_datetime(request.form.get("end_datetime"))

        try:
            venue_id = parse_id(request.form.get("venue_id"))
            category_id = parse_id(request.form.get("category_id"))
        except ValueError:
            flash("Geçerli bir mekân ve kategori seç.", "error")
            return render_template(
                "events/form.html",
                mode="edit",
                event=event,
                form=request.form,
                venues=venues,
                categories=categories,
                organizers=[],
                is_admin=(user["role"] == "admin"),
            )

        if not title or start_dt is None or end_dt is None:
            flash("Etkinlik adı, başlangıç ve bitiş zamanı zorunlu.", "error")
            return render_template(
                "events/form.html",
                mode="edit",
                event=event,
                form=request.form,
                venues=venues,
                categories=categories,
                organizers=[],
                is_admin=(user["role"] == "admin"),
            )

        # The form shows minutes only: a date the user did not touch keeps its exact old value.
        if request.form["start_datetime"] == _format_datetime_input(event["start_datetime"]):
            start_dt = event["start_datetime"]
        if request.form["end_datetime"] == _format_datetime_input(event["end_datetime"]):
            end_dt = event["end_datetime"]

        error = _input_error(title, start_dt, end_dt, old_start=event["start_datetime"])
        if error:
            flash(error, "error")
            return render_template(
                "events/form.html",
                mode="edit",
                event=event,
                form=request.form,
                venues=venues,
                categories=categories,
                organizers=[],
                is_admin=(user["role"] == "admin"),
            )

        try:
            updated = update_event(
                event_id=event_id,
                organizer_id=_owner_filter_id(user),
                venue_id=venue_id,
                category_id=category_id,
                title=title,
                description=description,
                start_datetime=start_dt,
                end_datetime=end_dt,
            )
            if updated:
                flash("Etkinlik güncellendi.", "success")
                return redirect(url_for("events.detail_page", event_id=event_id))
            flash("Etkinlik güncellenemedi. Taslak veya yayında olmalı ve organizatörü onaylı olmalı.", "error")
        except EventUpdateError as exc:
            flash(str(exc), "error")
        except (psycopg.errors.CheckViolation, psycopg.errors.ForeignKeyViolation):
            flash("Etkinlik bilgileri geçersiz. Bitiş başlangıçtan sonra olmalı; mekân ve kategoriyi de kontrol et.", "error")

        return render_template(
            "events/form.html",
            mode="edit",
            event=event,
            form=request.form,
            venues=venues,
            categories=categories,
            organizers=[],
            is_admin=(user["role"] == "admin"),
        )

    initial_form = {
        "title": event["title"],
        "description": event["description"] or "",
        "venue_id": str(event["venue_id"]),
        "category_id": str(event["category_id"]),
        "start_datetime": _format_datetime_input(event["start_datetime"]),
        "end_datetime": _format_datetime_input(event["end_datetime"]),
    }
    return render_template(
        "events/form.html",
        mode="edit",
        event=event,
        form=initial_form,
        venues=venues,
        categories=categories,
        organizers=[],
        is_admin=(user["role"] == "admin"),
    )


@events_bp.post("/organizer/events/<int:event_id>/publish")
@roles_required("organizer", "admin")
def publish_action(event_id: int):
    user = current_user()
    try:
        if publish_event(event_id=event_id, organizer_id=_owner_filter_id(user)):
            flash(f"#{event_id} numaralı etkinlik yayınlandı.", "success")
        else:
            flash("Etkinlik yayınlanamadı. Sana ait, yaklaşan bir taslak olmalı ve organizatörü onaylı olmalı.", "error")
    except EventUpdateError as exc:
        flash(f"Etkinlik yayınlanamadı. {exc}", "error")
    return redirect(request.referrer or url_for("events.manage_page"))


@events_bp.post("/organizer/events/<int:event_id>/cancel")
@roles_required("organizer", "admin")
def cancel_action(event_id: int):
    user = current_user()
    if cancel_event(event_id=event_id, organizer_id=_owner_filter_id(user)):
        flash(f"#{event_id} numaralı etkinlik iptal edildi. Ödenmiş siparişler iade edildi ve biletler iptal edildi.", "info")
    else:
        flash("Etkinlik iptal edilemedi. Taslak veya yayında olan, yaklaşan bir etkinlik olmalı.", "error")
    return redirect(request.referrer or url_for("events.manage_page"))


@events_bp.post("/organizer/events/<int:event_id>/delete")
@roles_required("organizer", "admin")
def delete_action(event_id: int):
    user = current_user()
    if delete_event(event_id=event_id, organizer_id=_owner_filter_id(user)):
        flash(f"#{event_id} numaralı etkinlik silindi.", "success")
        return redirect(url_for("events.manage_page"))
    flash("Etkinlik silinemedi. Bulunamadı, sana ait değil, organizatörü onaylı değil "
          "ya da etkinlik için verilmiş bir sipariş var (iptal edilen ve süresi dolan siparişler de sayılır).", "error")
    return redirect(request.referrer or url_for("events.manage_page"))
