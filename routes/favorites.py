"""Flask Blueprint for `favorite` CRUD routes (FR-03).

Responsible member: Mehmet Furkan Unutan.
All database interactions delegate to raw-SQL functions in crud/favorite.py.
The user always comes from the session (g.current_user), never from the form,
so a user can only change their own favorites.
"""
from __future__ import annotations

from urllib.parse import urlparse

from flask import Blueprint, flash, redirect, render_template, request, url_for

from crud.favorite import (
    NOTES_MAX_LENGTH,
    add_favorite,
    get_favorite_status,
    list_user_favorites,
    remove_favorite,
    update_favorite_note,
)
from routes._auth import current_user, login_required

favorites_bp = Blueprint("favorites", __name__)


def _back(default_endpoint: str, **values):
    """Redirect to the page the form was posted from, if it is on this site."""
    target = request.referrer
    if target:
        parsed = urlparse(target)
        if parsed.scheme in ("http", "https") and parsed.netloc == request.host:
            return redirect(target)
    return redirect(url_for(default_endpoint, **values))


@favorites_bp.app_template_global("favorite_status")
def favorite_status(event_id: int) -> dict:
    """Used by templates/favorites/_button.html on the event page."""
    user = current_user()
    return get_favorite_status(event_id, user["user_id"] if user else None)


# ---------------------------------------------------------------------------
# READ: My Favorites
# ---------------------------------------------------------------------------
@favorites_bp.get("/favorites")
@login_required
def list_page():
    favorites = list_user_favorites(current_user()["user_id"])
    return render_template(
        "favorites/list.html",
        favorites=favorites,
        notes_max_length=NOTES_MAX_LENGTH,
    )


# ---------------------------------------------------------------------------
# CREATE: save an event
# ---------------------------------------------------------------------------
@favorites_bp.post("/events/<int:event_id>/favorite")
@login_required
def add_action(event_id: int):
    if add_favorite(current_user()["user_id"], event_id):
        flash("Event saved to your favorites.", "success")
    else:
        flash("Event is already in your favorites, or it is not published.", "info")
    return _back("events.list_page")


# ---------------------------------------------------------------------------
# UPDATE: personal note
# ---------------------------------------------------------------------------
@favorites_bp.post("/favorites/<int:favorite_id>/note")
@login_required
def note_action(favorite_id: int):
    notes = (request.form.get("notes") or "").strip()
    if "\x00" in notes:
        flash("Notes cannot contain NUL characters.", "error")
    elif len(notes) > NOTES_MAX_LENGTH:
        flash(f"Notes can be at most {NOTES_MAX_LENGTH} characters.", "error")
    elif update_favorite_note(favorite_id, current_user()["user_id"], notes):
        flash("Note saved." if notes else "Note cleared.", "success")
    else:
        flash("Favorite not found.", "error")
    return redirect(url_for("favorites.list_page"))


# ---------------------------------------------------------------------------
# DELETE: remove a favorite
# ---------------------------------------------------------------------------
@favorites_bp.post("/events/<int:event_id>/unfavorite")
@login_required
def remove_action(event_id: int):
    if remove_favorite(current_user()["user_id"], event_id):
        flash("Event removed from your favorites.", "success")
    else:
        flash("This event was not in your favorites.", "info")
    return _back("favorites.list_page")
