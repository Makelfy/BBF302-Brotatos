"""Flask Blueprint for `users` CRUD routes (FR-02, NFR-02).

Responsible member: Bahadır Karadağ.
All database interactions delegate to raw-SQL functions in `crud/users.py`.
(Sign-in and sign-out live in `routes/organizers.py` under `/login` and `/logout`.)
"""
from __future__ import annotations

import psycopg
from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from crud.users import (
    EmailAlreadyExists,
    change_password,
    register_user,
    update_profile,
)
from routes._auth import current_user, login_required
from routes._input import length_error

users_bp = Blueprint("users", __name__)


# ---------------------------------------------------------------------------
# CREATE (FR-02): Guest registration
# ---------------------------------------------------------------------------
@users_bp.route("/register", methods=["GET", "POST"])
def register_page():
    if current_user() is not None:
        return redirect(url_for("users.profile_page"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        full_name = (request.form.get("full_name") or "").strip()
        phone = (request.form.get("phone") or "").strip() or None
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if not email or not full_name or not password:
            flash("E-mail, full name, and password are required.", "error")
            return render_template("users/register.html", form=request.form)

        if password != confirm_password:
            flash("Passwords do not match.", "error")
            return render_template("users/register.html", form=request.form)

        error = length_error(("Ad soyad", full_name, 100), ("E-posta", email, 255), ("Telefon", phone, 20))
        if error:
            flash(error, "error")
            return render_template("users/register.html", form=request.form)

        try:
            user = register_user(
                email=email,
                password=password,
                full_name=full_name,
                phone=phone,
            )
            session.clear()
            session["user_id"] = user["user_id"]
            flash(f"Account created. Welcome, {user['full_name']}!", "success")
            return redirect(url_for("users.profile_page"))
        except EmailAlreadyExists:
            flash("An account with this e-mail already exists.", "error")
        except psycopg.errors.CheckViolation as exc:
            flash(f"Invalid registration data: {exc.diag.constraint_name or exc}", "error")

        return render_template("users/register.html", form=request.form)

    return render_template("users/register.html", form={})


# ---------------------------------------------------------------------------
# READ & UPDATE (FR-02): Own profile view, edit profile, change password
# ---------------------------------------------------------------------------
@users_bp.get("/profile")
@login_required
def profile_page():
    return render_template("users/profile.html", user=current_user(), form={})


@users_bp.post("/profile/edit")
@login_required
def edit_profile_action():
    user = current_user()
    full_name = (request.form.get("full_name") or "").strip()
    phone = (request.form.get("phone") or "").strip() or None

    if not full_name:
        flash("Full name cannot be blank.", "error")
        return redirect(url_for("users.profile_page"))

    error = length_error(("Ad soyad", full_name, 100), ("Telefon", phone, 20))
    if error:
        flash(error, "error")
        return render_template("users/profile.html", user=user, form=request.form)

    try:
        updated = update_profile(user["user_id"], full_name=full_name, phone=phone)
        if updated is None:
            flash("Account not found.", "error")
        else:
            flash("Profile updated.", "success")
    except psycopg.errors.CheckViolation as exc:
        flash(f"Invalid profile data: {exc.diag.constraint_name or exc}", "error")

    return redirect(url_for("users.profile_page"))


@users_bp.post("/profile/password")
@login_required
def change_password_action():
    user = current_user()
    old_password = request.form.get("old_password") or ""
    new_password = request.form.get("new_password") or ""
    confirm_password = request.form.get("confirm_password") or ""

    if not old_password or not new_password:
        flash("Current and new passwords are required.", "error")
        return redirect(url_for("users.profile_page"))

    if new_password != confirm_password:
        flash("New passwords do not match.", "error")
        return redirect(url_for("users.profile_page"))

    if change_password(user["user_id"], old_password=old_password, new_password=new_password):
        flash("Password changed successfully.", "success")
    else:
        flash("Current password is incorrect.", "error")

    return redirect(url_for("users.profile_page"))
