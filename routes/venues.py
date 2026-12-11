"""Flask Blueprint for `venue` CRUD routes (FR-11; admin access for FR-13, NFR-02).

Responsible member: Nagehan Raziye Dinç.
All database interactions delegate to raw-SQL functions in crud/venue.py.

Access:
  - organizers see all venues (to pick one for an event) and can add venues,
    but can only edit / delete the venues they added;
  - admins can edit / delete any venue (user_id = None in crud/venue.py).
"""
from __future__ import annotations

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from crud.venue import (
    VenueAlreadyExists,
    create_venue,
    delete_venue,
    get_venue,
    list_venues,
    update_venue,
)
from routes._auth import current_user, roles_required

venues_bp = Blueprint("venues", __name__)

FORM_FIELDS = ("name", "address", "district", "city", "capacity")


def _owner_filter_id(user: dict) -> int | None:
    """Admins act on any venue (None); organizers only on venues they created."""
    return None if user["role"] == "admin" else user["user_id"]


def _can_manage_venue(user: dict | None, venue: dict) -> bool:
    if user is None:
        return False
    if user["role"] == "admin":
        return True
    return user["role"] == "organizer" and venue["created_by"] == user["user_id"]


def _read_form() -> tuple[dict, str | None]:
    """Read and validate the venue form. Returns (values, error message or None)."""
    values = {field: (request.form.get(field) or "").strip() for field in FORM_FIELDS}
    if not all(values[field] for field in ("name", "address", "district", "city")):
        return values, "Name, address, district and city are required."
    try:
        values["capacity"] = int(values["capacity"])
    except ValueError:
        return values, "Capacity must be a whole number."
    if values["capacity"] <= 0:
        return values, "Capacity must be greater than 0."
    return values, None


# ---------------------------------------------------------------------------
# READ: venue list (search, city filter, "only my venues")
# ---------------------------------------------------------------------------
@venues_bp.get("/venues")
@roles_required("organizer", "admin")
def list_page():
    user = current_user()
    search = (request.args.get("q") or "").strip() or None
    city = (request.args.get("city") or "").strip() or None
    only_mine = request.args.get("mine") == "1"

    venues = list_venues(
        city=city,
        search=search,
        created_by=user["user_id"] if only_mine else None,
        limit=200,
    )
    return render_template(
        "venues/list.html",
        venues=venues,
        search=search or "",
        city=city or "",
        only_mine=only_mine,
        can_manage={v["venue_id"]: _can_manage_venue(user, v) for v in venues},
    )


# ---------------------------------------------------------------------------
# CREATE
# ---------------------------------------------------------------------------
@venues_bp.route("/venues/new", methods=["GET", "POST"])
@roles_required("organizer", "admin")
def create_page():
    user = current_user()
    if request.method == "GET":
        return render_template("venues/form.html", mode="create", form={"city": "İstanbul"})

    values, error = _read_form()
    if error:
        flash(error, "error")
        return render_template("venues/form.html", mode="create", form=request.form)

    try:
        venue = create_venue(created_by=user["user_id"], **values)
    except VenueAlreadyExists:
        flash(f"A venue named '{values['name']}' already exists in {values['city']}.", "error")
        return render_template("venues/form.html", mode="create", form=request.form)
    except psycopg.errors.CheckViolation as exc:
        flash(f"Invalid venue data: {exc.diag.constraint_name or exc}", "error")
        return render_template("venues/form.html", mode="create", form=request.form)

    flash(f"Venue '{venue['name']}' added.", "success")
    return redirect(url_for("venues.list_page", mine="1"))


# ---------------------------------------------------------------------------
# UPDATE
# ---------------------------------------------------------------------------
@venues_bp.route("/venues/<int:venue_id>/edit", methods=["GET", "POST"])
@roles_required("organizer", "admin")
def edit_page(venue_id: int):
    user = current_user()
    venue = get_venue(venue_id)
    if venue is None:
        abort(404)
    if not _can_manage_venue(user, venue):
        abort(403)

    if request.method == "GET":
        initial_form = {field: venue[field] for field in FORM_FIELDS}
        return render_template("venues/form.html", mode="edit", venue=venue, form=initial_form)

    values, error = _read_form()
    if error:
        flash(error, "error")
        return render_template("venues/form.html", mode="edit", venue=venue, form=request.form)

    try:
        updated = update_venue(venue_id=venue_id, user_id=_owner_filter_id(user), **values)
    except VenueAlreadyExists:
        flash(f"A venue named '{values['name']}' already exists in {values['city']}.", "error")
        return render_template("venues/form.html", mode="edit", venue=venue, form=request.form)
    except psycopg.errors.CheckViolation as exc:
        flash(f"Invalid venue data: {exc.diag.constraint_name or exc}", "error")
        return render_template("venues/form.html", mode="edit", venue=venue, form=request.form)

    if not updated:
        flash("Capacity cannot be lower than the total ticket quota of an upcoming event "
              "at this venue.", "error")
        return render_template("venues/form.html", mode="edit", venue=venue, form=request.form)

    flash("Venue updated.", "success")
    return redirect(url_for("venues.list_page"))


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------
@venues_bp.post("/venues/<int:venue_id>/delete")
@roles_required("organizer", "admin")
def delete_action(venue_id: int):
    user = current_user()
    if delete_venue(venue_id=venue_id, user_id=_owner_filter_id(user)):
        flash(f"Venue #{venue_id} deleted.", "success")
    else:
        flash("Venue cannot be deleted (not found, not yours, or used by an event).", "error")
    return redirect(request.referrer or url_for("venues.list_page"))
