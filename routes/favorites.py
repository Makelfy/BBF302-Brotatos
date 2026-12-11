"""Flask Blueprint for `favorite` CRUD routes (FR-03).

Responsible member: Mehmet Furkan Unutan.
All database interactions delegate to raw-SQL functions in crud/favorite.py.
The user always comes from the session (g.current_user), never from the form,
so a user can only change their own favorites.
"""
from __future__ import annotations

from urllib.parse import urlparse

from flask import Blueprint, flash, redirect, render_template, request, url_for

from crud.event import get_event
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


def _event_state(event_id: int) -> str:
    """'published', 'unpublished' (draft/cancelled/completed) or 'missing'.
    The form usually comes from the event page, which returns 404 for an
    event that was deleted or is no longer published, so the routes below
    only redirect back there while the event is still published."""
    event = get_event(event_id)
    if event is None:
        return "missing"
    return "published" if event["status"] == "published" else "unpublished"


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
        return _back("events.list_page")
    if _event_state(event_id) != "published":
        # Deleted or unpublished (possibly a moment ago): its page would 404.
        flash("This event is no longer available, so it cannot be saved.", "error")
        return redirect(url_for("events.list_page"))
    flash("Event is already in your favorites.", "info")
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
    removed = remove_favorite(current_user()["user_id"], event_id)
    state = _event_state(event_id)
    if removed:
        flash("Event removed from your favorites.", "success")
    elif state == "missing":
        # Deleting an event also deletes its favorites (ON DELETE CASCADE).
        flash("This event no longer exists, so it is no longer in your favorites.", "info")
    else:
        flash("This event was not in your favorites.", "info")
    if state == "published":
        return _back("favorites.list_page")
    return redirect(url_for("favorites.list_page"))
