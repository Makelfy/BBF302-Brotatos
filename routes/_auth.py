"""Shared authentication and role-check decorators (NFR-02).

Unauthenticated requests to protected routes redirect to `/login`;
authenticated users lacking the required role receive HTTP 403.
"""
from __future__ import annotations

from functools import wraps

from flask import abort, flash, g, redirect, url_for


def current_user() -> dict | None:
    return getattr(g, "current_user", None)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_user() is None:
            flash("Please sign in to access this page.", "error")
            return redirect(url_for("organizers.login_page"))
        return view(*args, **kwargs)

    return wrapped


def roles_required(*allowed_roles: str):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if user is None:
                flash("Please sign in to access this page.", "error")
                return redirect(url_for("organizers.login_page"))
            if user["role"] not in allowed_roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator
