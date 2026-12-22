"""Flask Blueprint for `organizer_profile` (FR-07) and `follow` (FR-03) CRUD routes.

All database interactions delegate to raw-SQL functions in:
  - crud/organizer_profile.py
  - crud/follow.py
  - crud/users.py
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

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
    delete_organizer_profile,
    get_organizer_profile,
    get_organizer_public_profile,
    list_organizer_public_events,
    list_organizers,
    list_pending_applications,
    reject_organizer,
    suspend_organizer,
    update_organizer_profile,
    withdraw_application,
)
from crud.users import authenticate
from routes._auth import login_required, roles_required
from routes._input import length_error

organizers_bp = Blueprint("organizers", __name__)

REJECTION_REASON_MAX_LENGTH = 500


def _require_user():
    return getattr(g, "current_user", None)


def _safe_redirect_target(fallback: str) -> str:
    """Prevent open redirects via forged Referer headers."""
    ref = request.referrer
    if not ref:
        return fallback
    parsed = urlsplit(ref)
    if parsed.scheme in ("", "http", "https") and (
        not parsed.netloc or parsed.netloc == request.host
    ):
        path = parsed.path or "/"
        if path.startswith("/") and not path.startswith("//"):
            return f"{path}?{parsed.query}" if parsed.query else path
    return fallback


# ---------------------------------------------------------------------------
# Auth (backed by crud/users.py, NFR-02)
# ---------------------------------------------------------------------------
@organizers_bp.route("/login", methods=["GET", "POST"])
def login_page():
    if request.method == "POST":
        email = request.form.get("email", "")
        password = request.form.get("password", "")
        user = authenticate(email, password)
        if user is None:
            flash("E-posta veya şifre yanlış ya da hesap aktif değil.", "error")
        else:
            session.clear()
            session["user_id"] = user["user_id"]
            flash(f"Giriş yaptın. Hoş geldin, {user['full_name']}!", "success")
            return redirect(url_for("organizers.list_page"))
    return render_template("login.html")


@organizers_bp.post("/logout")
def logout_action():
    session.clear()
    flash("Çıkış yaptın.", "info")
    return redirect(url_for("home"))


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
@login_required
def follow_action(organizer_id: int):
    user = _require_user()
    try:
        created = follow_organizer(user["user_id"], organizer_id)
        if created:
            flash("Organizatörü takip ediyorsun.", "success")
        else:
            flash("Bu organizatörü zaten takip ediyorsun veya organizatör onaylı değil.", "info")
    except CannotFollowSelf:
        flash("Kendi organizatör profilini takip edemezsin.", "error")

    return redirect(
        _safe_redirect_target(url_for("organizers.detail_page", organizer_id=organizer_id))
    )


@organizers_bp.post("/organizers/<int:organizer_id>/unfollow")
@login_required
def unfollow_action(organizer_id: int):
    user = _require_user()
    removed = unfollow_organizer(user["user_id"], organizer_id)
    if removed:
        flash("Organizatörü takip etmeyi bıraktın.", "info")
    else:
        flash("Bu organizatörü zaten takip etmiyordun.", "info")

    return redirect(_safe_redirect_target(url_for("organizers.following_page")))


@organizers_bp.get("/following")
@login_required
def following_page():
    user = _require_user()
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
def _profile_error() -> str | None:
    """Length and e-mail check of the apply / edit form (crud/organizer_profile.py trims the same way)."""
    limits = (("Görünen ad", "display_name", 100), ("İletişim e-postası", "contact_email", 255),
              ("Web sitesi", "website", 255))
    error = length_error(*((label, (request.form.get(field) or "").strip(), limit)
                           for label, field, limit in limits))
    email = (request.form.get("contact_email") or "").strip()
    if error is None and email and not re.search(r".@.+\..", email):  # organizer_profile_email_format
        error = "Geçerli bir iletişim e-postası yaz."
    return error


def _render_my_profile(form: dict):
    """form: the values just typed (after an error), or {} to show the stored profile."""
    user = _require_user()
    profile = get_organizer_profile(user["user_id"])
    follower_count = get_follower_count(user["user_id"]) if profile else 0
    return render_template(
        "organizers/me.html",
        profile=profile,
        follower_count=follower_count,
        form=form,
    )


@organizers_bp.get("/organizers/me")
@login_required
def my_profile_page():
    return _render_my_profile({})


@organizers_bp.post("/organizers/apply")
@login_required
def apply_action():
    user = _require_user()
    display_name = (request.form.get("display_name") or "").strip()
    if not display_name:
        flash("Görünen ad zorunlu.", "error")
        return redirect(url_for("organizers.my_profile_page"))

    error = _profile_error()
    if error:
        flash(error, "error")
        return _render_my_profile(request.form)

    try:
        apply_organizer(
            user_id=user["user_id"],
            display_name=display_name,
            bio=request.form.get("bio"),
            contact_email=request.form.get("contact_email"),
            website=request.form.get("website"),
        )
        flash("Organizatör başvurun gönderildi. Durum: Beklemede.", "success")
    except AlreadyApplied:
        flash("Zaten bir organizatör profilin veya bekleyen başvurun var.", "error")
    except psycopg.errors.CheckViolation:
        flash("Profil bilgileri geçersiz. Görünen adı ve iletişim e-postasını kontrol et.", "error")

    return redirect(url_for("organizers.my_profile_page"))


@organizers_bp.post("/organizers/me/edit")
@login_required
def edit_own_action():
    user = _require_user()
    display_name = (request.form.get("display_name") or "").strip()
    if not display_name:
        flash("Görünen ad boş olamaz.", "error")
        return redirect(url_for("organizers.my_profile_page"))

    error = _profile_error()
    if error:
        flash(error, "error")
        return _render_my_profile(request.form)

    try:
        updated = update_organizer_profile(
            organizer_id=user["user_id"],
            display_name=display_name,
            bio=request.form.get("bio"),
            contact_email=request.form.get("contact_email"),
            website=request.form.get("website"),
        )
        if updated is None:
            flash("Hesabına ait bir organizatör profili bulunamadı.", "error")
        else:
            flash("Organizatör profilin güncellendi.", "success")
    except psycopg.errors.CheckViolation:
        flash("Profil bilgileri geçersiz. Görünen adı ve iletişim e-postasını kontrol et.", "error")

    return redirect(url_for("organizers.my_profile_page"))


@organizers_bp.post("/organizers/me/withdraw")
@login_required
def withdraw_action():
    user = _require_user()
    if withdraw_application(user["user_id"]):
        flash("Bekleyen organizatör başvurun geri çekildi.", "success")
    else:
        flash("Yalnızca bekleyen başvurular geri çekilebilir.", "error")
    return redirect(url_for("organizers.my_profile_page"))


# ---------------------------------------------------------------------------
# ADMIN (FR-07): Pending queue (oldest first), Approve (transactional), Reject, Suspend
# ---------------------------------------------------------------------------
@organizers_bp.get("/admin/organizers")
@roles_required("admin")
def admin_queue_page():
    raw_status = (request.args.get("status") or "").strip().lower()
    status_filter = raw_status if raw_status in ("pending", "verified", "suspended", "rejected") else None

    pending = list_pending_applications()
    all_profiles = list_organizers(status=status_filter)
    return render_template(
        "organizers/admin.html",
        pending=pending,
        all_profiles=all_profiles,
        status_filter=status_filter,
    )


@organizers_bp.post("/admin/organizers/<int:organizer_id>/approve")
@roles_required("admin")
def admin_approve_action(organizer_id: int):
    user = _require_user()
    if approve_organizer(organizer_id=organizer_id, admin_id=user["user_id"]):
        flash(
            f"#{organizer_id} numaralı organizatör onaylandı ve hesaba Organizatör rolü verildi.",
            "success",
        )
    else:
        flash(f"#{organizer_id} numaralı organizatör onaylanamadı (zaten onaylı veya bulunamadı).", "error")
    return redirect(url_for("organizers.admin_queue_page"))


@organizers_bp.post("/admin/organizers/<int:organizer_id>/reject")
@roles_required("admin")
def admin_reject_action(organizer_id: int):
    reason = (request.form.get("reason") or "").strip()
    if len(reason) > REJECTION_REASON_MAX_LENGTH:
        flash(f"Ret nedeni en fazla {REJECTION_REASON_MAX_LENGTH} karakter olabilir.", "error")
    elif reject_organizer(organizer_id, admin_id=_require_user()["user_id"], reason=reason):
        flash(f"#{organizer_id} numaralı başvuru reddedildi.", "success")
    else:
        flash(f"#{organizer_id} numaralı başvuru reddedilemedi (beklemede değil veya bulunamadı).", "error")
    return redirect(url_for("organizers.admin_queue_page"))


@organizers_bp.post("/admin/organizers/<int:organizer_id>/suspend")
@roles_required("admin")
def admin_suspend_action(organizer_id: int):
    if suspend_organizer(organizer_id=organizer_id):
        flash(f"#{organizer_id} numaralı organizatör askıya alındı. Etkinliklerinin bilet satışı durduruldu.", "success")
    else:
        flash(f"#{organizer_id} numaralı organizatör askıya alınamadı (yalnızca onaylı organizatörler askıya alınabilir).", "error")
    return redirect(url_for("organizers.admin_queue_page"))


@organizers_bp.post("/admin/organizers/<int:organizer_id>/delete")
@roles_required("admin")
def admin_delete_action(organizer_id: int):
    result = delete_organizer_profile(organizer_id, admin_id=_require_user()["user_id"])
    if result == "deleted":
        flash(f"#{organizer_id} numaralı organizatör profili silindi. Kullanıcı hesabı duruyor.", "success")
    elif result == "has_events":
        flash(f"#{organizer_id} numaralı organizatörün etkinlikleri olduğu için profili silinemez. "
              "Bunun yerine askıya alabilirsin.", "error")
    else:
        flash(f"#{organizer_id} numaralı organizatör profili bulunamadı.", "error")
    return redirect(url_for("organizers.admin_queue_page"))
