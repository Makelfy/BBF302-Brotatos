"""Flask Blueprint for admin user management (FR-15).

Responsible member: Mehmet Furkan Unutan.
All database interactions delegate to raw-SQL functions in crud/admin_users.py.

  GET  /admin/users                      list, search (q), filter (role, status), page
  POST /admin/users/<id>/role            change role (form field: role)
  POST /admin/users/<id>/activate        reactivate an account
  POST /admin/users/<id>/deactivate      deactivate an account
  POST /admin/users/<id>/delete          delete, or deactivate if the user has orders/events

Every POST form also sends the current filters (q, role_filter, status, page) so
the admin lands back on the same list after the action.
"""
from __future__ import annotations

import math

from flask import Blueprint, flash, redirect, render_template, request, url_for

from crud.admin_users import (
    ROLES,
    change_role,
    count_users_admin,
    delete_user,
    list_users_admin,
    set_active,
    user_summary,
)
from routes._auth import current_user, roles_required

admin_users_bp = Blueprint("admin_users", __name__)

PAGE_SIZE = 50
STATUSES = {"active": True, "inactive": False}

# Result codes from crud/admin_users.py -> (flash category, message).
MESSAGES = {
    "ok": ("success", "Kullanıcı güncellendi."),
    "demoted": ("success", "Kullanıcı güncellendi. Organizatör profili askıya alındı ve "
                           "etkinliklerinin bilet satışı durduruldu."),
    "ok_suspended": ("success", "Kullanıcı pasife alındı. Organizatör profili de askıya alındı ve "
                                "etkinliklerinin bilet satışı durduruldu."),
    "unchanged": ("info", "Değişiklik yapılmadı: kullanıcı zaten bu durumda."),
    "not_found": ("error", "Kullanıcı bulunamadı."),
    "invalid_role": ("error", "Şu rollerden birini seç: Katılımcı, Organizatör veya Yönetici."),
    "self": ("error", "Kendi hesabını değiştiremez, pasife alamaz veya silemezsin."),
    "last_admin": ("error", "Son aktif yöneticinin rolü değiştirilemez ve hesabı pasife alınamaz."),
    "not_verified": ("error", "Organizatör rolü yalnızca organizatör profili onaylı kullanıcılara verilebilir."),
    "forbidden": ("error", "Yönetici yetkin değişti. Sayfayı yenile."),
    "admin_target": ("error", "Yönetici hesapları silinemez. Önce rolü değiştir."),
    "deleted": ("success", "Kullanıcı silindi."),
    "deactivated": ("info", "Kullanıcının siparişi veya etkinliği olduğu için hesap silinmedi, pasife alındı."),
    "deactivated_suspended": ("info", "Kullanıcının siparişi veya etkinliği olduğu için hesap silinmedi, pasife alındı. "
                                      "Organizatör profili de askıya alındı ve etkinliklerinin bilet satışı durduruldu."),
}


def _filters(source) -> dict:
    """Clean filters from request.args (list page) or request.form (actions)."""
    role = (source.get("role_filter") if source is request.form else source.get("role")) or ""
    status = source.get("status") or ""
    try:
        page = max(int(source.get("page", 1)), 1)
    except (TypeError, ValueError):
        page = 1
    return {
        "q": (source.get("q") or "").strip()[:100],
        "role": role if role in ROLES else "",
        "status": status if status in STATUSES else "",
        "page": page,
    }


def _back(filters: dict):
    args = {k: v for k, v in (("q", filters["q"]), ("role", filters["role"]),
                              ("status", filters["status"])) if v}
    if filters["page"] > 1:
        args["page"] = filters["page"]
    return redirect(url_for("admin_users.list_page", **args))


def _finish(code: str, messages: dict | None = None):
    category, message = (messages or {}).get(code) or MESSAGES.get(code, ("error", "Beklenmeyen bir sonuç oluştu."))
    flash(message, category)
    return _back(_filters(request.form))


@admin_users_bp.get("/admin/users")
@roles_required("admin")
def list_page():
    filters = _filters(request.args)
    is_active = STATUSES.get(filters["status"])
    total = count_users_admin(filters["q"], filters["role"] or None, is_active)
    page_count = max(math.ceil(total / PAGE_SIZE), 1)
    page = min(filters["page"], page_count)
    users = list_users_admin(filters["q"], filters["role"] or None, is_active,
                             limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
    return render_template(
        "users/admin.html",
        users=users,
        summary=user_summary(),
        filters=filters,
        total=total,
        page=page,
        page_count=page_count,
        roles=ROLES,
        me_id=current_user()["user_id"],
    )


@admin_users_bp.post("/admin/users/<int:user_id>/role")
@roles_required("admin")
def role_action(user_id: int):
    new_role = (request.form.get("role") or "").strip()
    return _finish(change_role(user_id, new_role, current_user()["user_id"]))


@admin_users_bp.post("/admin/users/<int:user_id>/activate")
@roles_required("admin")
def activate_action(user_id: int):
    return _finish(set_active(user_id, True, current_user()["user_id"]))


@admin_users_bp.post("/admin/users/<int:user_id>/deactivate")
@roles_required("admin")
def deactivate_action(user_id: int):
    return _finish(set_active(user_id, False, current_user()["user_id"]))


@admin_users_bp.post("/admin/users/<int:user_id>/delete")
@roles_required("admin")
def delete_action(user_id: int):
    return _finish(delete_user(user_id, current_user()["user_id"]), {
        "unchanged": ("info", "Kullanıcının siparişi veya etkinliği var ve hesabı zaten pasif. Değişiklik yapılmadı."),
    })
