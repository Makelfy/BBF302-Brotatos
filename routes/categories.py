"""Flask Blueprint for admin `category` CRUD (FR-14) and the category reports
(Q-03 usage statistics, Q-10 favorite-to-purchase conversion).

Responsible member: Mehmet Furkan Unutan.
All database interactions delegate to raw-SQL functions in:
  - crud/category.py
  - crud/favorite.py  (Q-10)
"""
from __future__ import annotations

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from crud.category import (
    NAME_MAX_LENGTH,
    DuplicateCategory,
    category_usage_stats,
    create_category,
    delete_category,
    get_category,
    update_category,
)
from crud.favorite import favorite_conversion_by_category
from routes._auth import roles_required

categories_bp = Blueprint("categories", __name__)

DEFAULT_MIN_FAVORITES = 1


def _read_form() -> tuple[str, str, str | None]:
    """Return (name, description, error message or None) from the posted form."""
    name = (request.form.get("name") or "").strip()
    description = (request.form.get("description") or "").strip()
    if "\x00" in name or "\x00" in description:
        return name, description, "Kategori adı ve açıklaması geçersiz karakter içeriyor."
    if not name:
        return name, description, "Kategori adı zorunlu."
    if len(name) > NAME_MAX_LENGTH:
        return name, description, f"Kategori adı en fazla {NAME_MAX_LENGTH} karakter olabilir."
    return name, description, None


def _min_favorites_arg() -> int:
    try:
        value = int(request.args.get("min_favorites", DEFAULT_MIN_FAVORITES))
    except ValueError:
        return DEFAULT_MIN_FAVORITES
    return max(value, 1)


def _render_admin_page(form: dict | None = None, status: int = 200):
    min_favorites = _min_favorites_arg()
    return render_template(
        "categories/admin.html",
        stats=category_usage_stats(),
        conversion=favorite_conversion_by_category(min_favorites),
        min_favorites=min_favorites,
        form=form or {},
        name_max_length=NAME_MAX_LENGTH,
    ), status


# ---------------------------------------------------------------------------
# READ: admin category page with Q-03 and Q-10
# ---------------------------------------------------------------------------
@categories_bp.get("/admin/categories")
@roles_required("admin")
def admin_page():
    return _render_admin_page()


# ---------------------------------------------------------------------------
# CREATE
# ---------------------------------------------------------------------------
@categories_bp.post("/admin/categories")
@roles_required("admin")
def create_action():
    name, description, error = _read_form()
    if error:
        flash(error, "error")
        return _render_admin_page(form=request.form, status=400)
    try:
        create_category(name, description)
    except DuplicateCategory:
        flash(f"'{name}' adlı bir kategori zaten var (büyük/küçük harf fark etmez).", "error")
        return _render_admin_page(form=request.form, status=409)
    except psycopg.errors.CheckViolation:
        flash("Kategori bilgileri geçersiz. Alanları kontrol edip tekrar dene.", "error")
        return _render_admin_page(form=request.form, status=400)
    flash(f"'{name}' adlı kategori eklendi.", "success")
    return redirect(url_for("categories.admin_page"))


# ---------------------------------------------------------------------------
# UPDATE
# ---------------------------------------------------------------------------
@categories_bp.route("/admin/categories/<int:category_id>/edit", methods=["GET", "POST"])
@roles_required("admin")
def edit_page(category_id: int):
    category = get_category(category_id)
    if category is None:
        abort(404)

    if request.method == "POST":
        name, description, error = _read_form()
        status = 400
        if error is None:
            try:
                if update_category(category_id, name, description):
                    flash(f"'{name}' adlı kategori güncellendi.", "success")
                    return redirect(url_for("categories.admin_page"))
                abort(404)  # deleted between the GET and the POST
            except DuplicateCategory:
                error = f"'{name}' adlı başka bir kategori zaten var (büyük/küçük harf fark etmez)."
                status = 409
            except psycopg.errors.CheckViolation:
                error = "Kategori bilgileri geçersiz. Alanları kontrol edip tekrar dene."
        flash(error, "error")
        return render_template(
            "categories/edit.html", category=category, form=request.form,
            name_max_length=NAME_MAX_LENGTH,
        ), status

    form = {"name": category["name"], "description": category["description"] or ""}
    return render_template(
        "categories/edit.html", category=category, form=form,
        name_max_length=NAME_MAX_LENGTH,
    )


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------
@categories_bp.post("/admin/categories/<int:category_id>/delete")
@roles_required("admin")
def delete_action(category_id: int):
    result = delete_category(category_id)
    if result == "deleted":
        flash(f"#{category_id} numaralı kategori silindi.", "success")
    elif result == "in_use":
        flash("Bu kategori en az bir etkinlikte kullanıldığı için silinemez.", "error")
    else:
        flash(f"#{category_id} numaralı kategori bulunamadı.", "error")
    return redirect(url_for("categories.admin_page"))
