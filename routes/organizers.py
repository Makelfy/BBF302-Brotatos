"""Flask Blueprint for `organizer_profile` (FR-07) and `follow` (FR-03) CRUD routes.

All database interactions delegate to raw-SQL functions in:
  - crud/organizer_profile.py
  - crud/follow.py
  - crud/users.py
"""
from __future__ import annotations

import psycopg
from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from crud.follow import (
    CannotFollowSelf,
    follow_organizer,
    get_follower_count,
    get_follower_counts,
    is_following,
    list_followed_organizers,
    list_most_followed_organizers,
    unfollow_organizer,
)
from crud.organizer_profile import (
    AlreadyApplied,
    apply_organizer,
    approve_organizer,
    get_organizer_profile,
    get_organizer_public_profile,
    list_organizer_public_events,
    list_organizers,
    list_pending_applications,
    suspend_organizer,
    update_organizer_profile,
    withdraw_application,
)
from crud.users import authenticate, get_user

organizers_bp = Blueprint("organizers", __name__)


def _require_user():
    return getattr(g, "current_user", None)


# ---------------------------------------------------------------------------
# Auth (backed by crud/users.py) + quick dev switcher for TA demo
# ---------------------------------------------------------------------------
@organizers_bp.route("/login", methods=["GET", "POST"])
def login_page():
    if request.method == "POST":
        email = request.form.get("email", "")
        password = request.form.get("password", "")
        user = authenticate(email, password)
        if user is None:
            flash("Invalid e-mail/password or inactive account.", "error")
        else:
            session["user_id"] = user["user_id"]
            flash(f"Signed in as {user['full_name']} ({user['role']}).", "success")
            return redirect(url_for("organizers.list_page"))
    return render_template("login.html")


@organizers_bp.post("/logout")
def logout_action():
    session.pop("user_id", None)
    flash("Signed out.", "info")
    return redirect(url_for("home"))


@organizers_bp.post("/dev/switch-user")
def switch_user():
    raw_id = request.form.get("user_id", "").strip()
    if not raw_id:
        session.pop("user_id", None)
        flash("Signed out (visitor mode).", "info")
    else:
        try:
            uid = int(raw_id)
        except ValueError:
            flash("Invalid user ID.", "error")
            return redirect(request.referrer or url_for("home"))

        user = get_user(uid)
        if user is None or not user["is_active"]:
            flash("Selected user does not exist or is inactive.", "error")
        else:
            session["user_id"] = user["user_id"]
            flash(f"Switched to {user['full_name']} ({user['role']}).", "success")
    return redirect(request.referrer or url_for("organizers.list_page"))


# ---------------------------------------------------------------------------
# READ: Public list of verified organizers + organizer profile page
# ---------------------------------------------------------------------------
@organizers_bp.get("/organizers")
def list_page():
    organizers = list_organizers(status="verified")
    org_ids = [o["organizer_id"] for o in organizers]
    counts = get_follower_counts(org_ids) if org_ids else {}

    user = _require_user()
    followed_ids = (
        {row["organizer_id"] for row in list_followed_organizers(user["user_id"])}
        if user
        else set()
    )

    return render_template(
        "organizers/list.html",
        organizers=organizers,
        follower_counts=counts,
        followed_ids=followed_ids,
    )


@organizers_bp.get("/organizers/<int:organizer_id>")
def detail_page(organizer_id: int):
    profile = get_organizer_public_profile(organizer_id)
    if profile is None:
        abort(404)

    user = _require_user()
    can_view_non_verified = user is not None and (
        user["role"] == "admin" or user["user_id"] == organizer_id
    )
    if profile["status"] != "verified" and not can_view_non_verified:
        abort(404)

    following = is_following(user["user_id"], organizer_id) if user else False
    events = list_organizer_public_events(organizer_id)
    upcoming_events = [ev for ev in events if ev["is_upcoming"]]
    past_events = [ev for ev in events if not ev["is_upcoming"]]

    return render_template(
        "organizers/detail.html",
        profile=profile,
        follower_count=profile["follower_count"],
        following=following,
        upcoming_events=upcoming_events,
        past_events=past_events,
    )


# ---------------------------------------------------------------------------
# FOLLOW CRUD (FR-03): Follow, Unfollow, View followed organizers
# ---------------------------------------------------------------------------
@organizers_bp.post("/organizers/<int:organizer_id>/follow")
def follow_action(organizer_id: int):
    user = _require_user()
    if user is None:
        flash("Sign in first to follow an organizer.", "error")
        return redirect(request.referrer or url_for("organizers.list_page"))

    try:
        created = follow_organizer(user["user_id"], organizer_id)
        if created:
            flash("Organizer followed.", "success")
        else:
            flash("Already following (or organizer is not verified).", "info")
    except CannotFollowSelf:
        flash("You cannot follow your own organizer profile.", "error")

    return redirect(request.referrer or url_for("organizers.detail_page", organizer_id=organizer_id))


@organizers_bp.post("/organizers/<int:organizer_id>/unfollow")
def unfollow_action(organizer_id: int):
    user = _require_user()
    if user is None:
        flash("Sign in first to unfollow an organizer.", "error")
        return redirect(request.referrer or url_for("organizers.list_page"))

    removed = unfollow_organizer(user["user_id"], organizer_id)
    if removed:
        flash("Organizer unfollowed.", "info")
    else:
        flash("You were not following this organizer.", "info")

    return redirect(request.referrer or url_for("organizers.following_page"))


@organizers_bp.get("/following")
def following_page():
    user = _require_user()
    if user is None:
        flash("Sign in first to see organizers you follow.", "error")
        return redirect(url_for("organizers.list_page"))

    followed = list_followed_organizers(user["user_id"])
    org_ids = [o["organizer_id"] for o in followed]
    counts = get_follower_counts(org_ids) if org_ids else {}

    return render_template(
        "organizers/following.html",
        followed=followed,
        follower_counts=counts,
    )


@organizers_bp.get("/organizers/top")
def top_page():
    """Q-09 (FR-03): Most-followed verified organizers with recent growth."""
    raw_days = request.args.get("days", "30").strip()
    try:
        days = int(raw_days)
    except ValueError:
        days = 30
    if days not in (7, 30, 90):
        days = 30

    organizers = list_most_followed_organizers(limit=25, days=days)
    user = _require_user()
    followed_ids = (
        {row["organizer_id"] for row in list_followed_organizers(user["user_id"])}
        if user
        else set()
    )
    return render_template(
        "organizers/top.html",
        organizers=organizers,
        days=days,
        followed_ids=followed_ids,
    )


# ---------------------------------------------------------------------------
# ORGANIZER PROFILE CRUD (FR-07): Apply, Edit own profile, Withdraw pending
# ---------------------------------------------------------------------------
@organizers_bp.get("/organizers/me")
def my_profile_page():
    user = _require_user()
    if user is None:
        flash("Sign in (or pick a user in the top bar) to manage your organizer profile.", "error")
        return redirect(url_for("organizers.list_page"))

    profile = get_organizer_profile(user["user_id"])
    follower_count = get_follower_count(user["user_id"]) if profile else 0
    return render_template(
        "organizers/me.html",
        profile=profile,
        follower_count=follower_count,
    )


@organizers_bp.post("/organizers/apply")
def apply_action():
    user = _require_user()
    if user is None:
        flash("You must be signed in to apply as an organizer.", "error")
        return redirect(url_for("organizers.list_page"))

    display_name = (request.form.get("display_name") or "").strip()
    if not display_name:
        flash("Display name is required.", "error")
        return redirect(url_for("organizers.my_profile_page"))

    try:
        apply_organizer(
            user_id=user["user_id"],
            display_name=display_name,
            bio=request.form.get("bio"),
            contact_email=request.form.get("contact_email"),
            website=request.form.get("website"),
        )
        flash("Organizer application submitted (status: pending).", "success")
    except AlreadyApplied:
        flash("You already have an organizer profile or pending application.", "error")
    except psycopg.errors.CheckViolation as exc:
        flash(f"Invalid profile data: {exc.diag.constraint_name or exc}", "error")

    return redirect(url_for("organizers.my_profile_page"))


@organizers_bp.post("/organizers/me/edit")
def edit_own_action():
    user = _require_user()
    if user is None:
        flash("You must be signed in to edit your organizer profile.", "error")
        return redirect(url_for("organizers.list_page"))

    display_name = (request.form.get("display_name") or "").strip()
    if not display_name:
        flash("Display name cannot be blank.", "error")
        return redirect(url_for("organizers.my_profile_page"))

    try:
        updated = update_organizer_profile(
            organizer_id=user["user_id"],
            display_name=display_name,
            bio=request.form.get("bio"),
            contact_email=request.form.get("contact_email"),
            website=request.form.get("website"),
        )
        if updated is None:
            flash("No organizer profile found for your account.", "error")
        else:
            flash("Organizer profile updated.", "success")
    except psycopg.errors.CheckViolation as exc:
        flash(f"Invalid profile data: {exc.diag.constraint_name or exc}", "error")

    return redirect(url_for("organizers.my_profile_page"))


@organizers_bp.post("/organizers/me/withdraw")
def withdraw_action():
    user = _require_user()
    if user is None:
        flash("You must be signed in to withdraw an application.", "error")
        return redirect(url_for("organizers.list_page"))

    if withdraw_application(user["user_id"]):
        flash("Your pending organizer application has been withdrawn.", "success")
    else:
        flash("Only pending applications can be withdrawn.", "error")
    return redirect(url_for("organizers.my_profile_page"))


# ---------------------------------------------------------------------------
# ADMIN (FR-07): Pending queue (oldest first), Approve (transactional), Suspend
# ---------------------------------------------------------------------------
@organizers_bp.get("/admin/organizers")
def admin_queue_page():
    user = _require_user()
    if user is None or user["role"] != "admin":
        flash("Admin access required. Sign in as an admin first.", "error")
        return redirect(url_for("organizers.list_page"))

    pending = list_pending_applications()
    all_profiles = list_organizers(status=None)
    return render_template(
        "organizers/admin.html",
        pending=pending,
        all_profiles=all_profiles,
    )


@organizers_bp.post("/admin/organizers/<int:organizer_id>/approve")
def admin_approve_action(organizer_id: int):
    user = _require_user()
    if user is None or user["role"] != "admin":
        flash("Admin access required.", "error")
        return redirect(url_for("organizers.list_page"))

    if approve_organizer(organizer_id=organizer_id, admin_id=user["user_id"]):
        flash(
            f"Organizer #{organizer_id} approved (status='verified' and users.role='organizer').",
            "success",
        )
    else:
        flash(f"Organizer #{organizer_id} could not be approved (already verified or missing).", "error")
    return redirect(url_for("organizers.admin_queue_page"))


@organizers_bp.post("/admin/organizers/<int:organizer_id>/suspend")
def admin_suspend_action(organizer_id: int):
    user = _require_user()
    if user is None or user["role"] != "admin":
        flash("Admin access required.", "error")
        return redirect(url_for("organizers.list_page"))

    if suspend_organizer(organizer_id=organizer_id):
        flash(f"Organizer #{organizer_id} suspended.", "success")
    else:
        flash(f"Organizer #{organizer_id} could not be suspended (already suspended or missing).", "error")
    return redirect(url_for("organizers.admin_queue_page"))
