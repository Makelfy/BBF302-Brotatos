"""Flask Blueprint for `venue` CRUD routes (FR-11; admin access for FR-13, NFR-02).

Responsible member: Nagehan Raziye Dinç.
All database interactions delegate to raw-SQL functions in crud/venue.py.

Access:
  - organizers see all venues (to pick one for an event) and can add venues,
    but can only edit / delete the venues they added; adding, editing and
    deleting also need a verified organizer profile (a suspended organizer
    can still see the list);
  - admins can edit / delete any venue (user_id = None in crud/venue.py).
"""
from __future__ import annotations

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from crud.venue import (
    VenueAlreadyExists,
    VenueUsedByOthers,
    create_venue,
    delete_venue,
    get_venue,
    list_venues,
    update_venue,
)
from crud.organizer_profile import get_organizer_profile
from routes._auth import current_user, roles_required
from routes._input import length_error, max_number_error
from routes._redirect import previous_page

venues_bp = Blueprint("venues", __name__)

FORM_FIELDS = ("name", "address", "district", "city", "capacity")
NOT_VERIFIED_MESSAGE = ("Organizatör profilin onaylı değil (beklemede veya askıda). "
                        "Mekân ekleyemez, düzenleyemez veya silemezsin.")


def is_verified_actor(user: dict) -> bool:
    """Admins always; organizers only with a verified organizer profile. A suspended
    organizer keeps the role 'organizer', so the role alone is not enough (FR-07).
    Also used by routes/tickets.py."""
    if user["role"] == "admin":
        return True
    profile = get_organizer_profile(user["user_id"])
    return profile is not None and profile["status"] == "verified"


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
    error = length_error(("Ad", values["name"], 150), ("Adres", values["address"], 255),
                         ("İlçe", values["district"], 50), ("Şehir", values["city"], 50))
    if error:
        return values, error
    if not all(values[field] for field in ("name", "address", "district", "city")):
        return values, "Ad, adres, ilçe ve şehir zorunlu."
    try:
        values["capacity"] = int(values["capacity"])
        error = max_number_error("Kapasite", values["capacity"])
        if error:
            return values, error
    except ValueError:
        return values, "Kapasite tam sayı olmalı."
    if values["capacity"] <= 0:
        return values, "Kapasite 0'dan büyük olmalı."
    return values, None


# ---------------------------------------------------------------------------
# READ: venue list (search, city filter, "only my venues")
# ---------------------------------------------------------------------------
@venues_bp.get("/venues")
@roles_required("organizer", "admin")
def list_page():
    user = current_user()
    verified = is_verified_actor(user)
    search = (request.args.get("q") or "").strip() or None
    city = (request.args.get("city") or "").strip() or None
    only_mine = request.args.get("mine") == "1"

    venues = list_venues(
        city=city,
        search=search,
        created_by=user["user_id"] if only_mine else None,
        limit=None,  # The summary cards aggregate the full filtered list.
    )
    return render_template(
        "venues/list.html",
        venues=venues,
        search=search or "",
        city=city or "",
        only_mine=only_mine,
        can_add=verified,
        can_manage={v["venue_id"]: verified and _can_manage_venue(user, v) for v in venues},
    )


# ---------------------------------------------------------------------------
# CREATE
# ---------------------------------------------------------------------------
@venues_bp.route("/venues/new", methods=["GET", "POST"])
@roles_required("organizer", "admin")
def create_page():
    user = current_user()
    if not is_verified_actor(user):
        flash(NOT_VERIFIED_MESSAGE, "error")
        return redirect(url_for("venues.list_page"))
    if request.method == "GET":
        return render_template("venues/form.html", mode="create", form={"city": "İstanbul"})

    values, error = _read_form()
    if error:
        flash(error, "error")
        return render_template("venues/form.html", mode="create", form=request.form)

    try:
        venue = create_venue(created_by=user["user_id"], **values)
    except VenueAlreadyExists:
        flash(f"'{values['name']}' adlı mekân bu şehirde zaten var: {values['city']}.", "error")
        return render_template("venues/form.html", mode="create", form=request.form)
    except psycopg.errors.CheckViolation:
        flash("Mekân bilgileri geçersiz. Alanları kontrol edip tekrar dene.", "error")
        return render_template("venues/form.html", mode="create", form=request.form)

    if venue is None:  # account changed in the meantime (crud/venue.create_venue checks again)
        flash(NOT_VERIFIED_MESSAGE, "error")
        return redirect(url_for("venues.list_page"))

    flash(f"'{venue['name']}' adlı mekân eklendi.", "success")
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
    if not is_verified_actor(user):
        flash(NOT_VERIFIED_MESSAGE, "error")
        return redirect(url_for("venues.list_page"))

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
        flash(f"'{values['name']}' adlı mekân bu şehirde zaten var: {values['city']}.", "error")
        return render_template("venues/form.html", mode="edit", venue=venue, form=request.form)
    except VenueUsedByOthers:
        flash("Bu mekânda başka bir organizatörün yaklaşan etkinliği var. "
              "Değişiklik için bir yöneticiye başvur.", "error")
        return render_template("venues/form.html", mode="edit", venue=venue, form=request.form)
    except psycopg.errors.CheckViolation:
        flash("Mekân bilgileri geçersiz. Alanları kontrol edip tekrar dene.", "error")
        return render_template("venues/form.html", mode="edit", venue=venue, form=request.form)

    if not updated:
        flash("Kapasite, bu mekândaki yaklaşan bir etkinliğin toplam bilet kotasından "
              "düşük olamaz.", "error")
        return render_template("venues/form.html", mode="edit", venue=venue, form=request.form)

    flash("Mekân güncellendi.", "success")
    return redirect(url_for("venues.list_page"))


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------
@venues_bp.post("/venues/<int:venue_id>/delete")
@roles_required("organizer", "admin")
def delete_action(venue_id: int):
    user = current_user()
    if not is_verified_actor(user):
        flash(NOT_VERIFIED_MESSAGE, "error")
        return redirect(url_for("venues.list_page"))
    if delete_venue(venue_id=venue_id, user_id=_owner_filter_id(user)):
        flash(f"#{venue_id} numaralı mekân silindi.", "success")
    else:
        flash("Mekân silinemedi. Mekân bulunamadı, sana ait değil veya bir etkinlikte kullanılıyor.", "error")
    return redirect(previous_page(url_for("venues.list_page")))
