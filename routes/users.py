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

PASSWORD_MIN_LENGTH = 8  # new passwords only; also minlength in the forms


def _password_error(password: str) -> str | None:
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Şifre en az {PASSWORD_MIN_LENGTH} karakter olmalı."
    return None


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
            flash("E-posta, ad soyad ve şifre zorunlu.", "error")
            return render_template("users/register.html", form=request.form)

        if password != confirm_password:
            flash("Şifreler eşleşmiyor.", "error")
            return render_template("users/register.html", form=request.form)

        error = length_error(("Ad soyad", full_name, 100), ("E-posta", email, 255), ("Telefon", phone, 20))
        error = error or _password_error(password)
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
            flash(f"Hesabın oluşturuldu. Hoş geldin, {user['full_name']}!", "success")
            return redirect(url_for("users.profile_page"))
        except EmailAlreadyExists:
            flash("Bu e-posta ile açılmış bir hesap zaten var.", "error")
        except psycopg.errors.CheckViolation:
            flash("Kayıt bilgileri geçersiz. E-posta adresini ve telefonu kontrol et (örnek telefon: +905551234567).", "error")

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
        flash("Ad soyad boş olamaz.", "error")
        return redirect(url_for("users.profile_page"))

    error = length_error(("Ad soyad", full_name, 100), ("Telefon", phone, 20))
    if error:
        flash(error, "error")
        return render_template("users/profile.html", user=user, form=request.form)

    try:
        updated = update_profile(user["user_id"], full_name=full_name, phone=phone)
        if updated is None:
            flash("Hesap bulunamadı.", "error")
        else:
            flash("Profilin güncellendi.", "success")
    except psycopg.errors.CheckViolation:
        flash("Telefon geçersiz. Örnek: +905551234567", "error")
        return render_template("users/profile.html", user=user, form=request.form)

    return redirect(url_for("users.profile_page"))


@users_bp.post("/profile/password")
@login_required
def change_password_action():
    user = current_user()
    old_password = request.form.get("old_password") or ""
    new_password = request.form.get("new_password") or ""
    confirm_password = request.form.get("confirm_password") or ""

    if not old_password or not new_password:
        flash("Mevcut şifre ve yeni şifre zorunlu.", "error")
        return redirect(url_for("users.profile_page"))

    if new_password != confirm_password:
        flash("Yeni şifreler eşleşmiyor.", "error")
        return redirect(url_for("users.profile_page"))

    error = _password_error(new_password)
    if error:
        flash(error, "error")
        return redirect(url_for("users.profile_page"))

    if change_password(user["user_id"], old_password=old_password, new_password=new_password):
        flash("Şifren değiştirildi.", "success")
    else:
        flash("Mevcut şifre yanlış.", "error")

    return redirect(url_for("users.profile_page"))
