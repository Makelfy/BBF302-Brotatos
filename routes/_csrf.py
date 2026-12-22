"""Session-based CSRF protection for every POST form (NFR-02).

A random token is stored in the signed session cookie and repeated in a hidden field
of each form ({{ csrf_field() }}). Another site can make a browser send the cookie,
but it cannot read the token, so its forged POST is rejected with 403.
"""
from __future__ import annotations

import secrets

from flask import Flask, render_template, request, session
from markupsafe import Markup

FIELD = "csrf_token"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def csrf_token() -> str:
    """The token of this session (created on first use)."""
    if FIELD not in session:
        session[FIELD] = secrets.token_urlsafe(32)
    return session[FIELD]


def csrf_field() -> Markup:
    return Markup('<input type="hidden" name="{}" value="{}">').format(FIELD, csrf_token())


def init_csrf(app: Flask) -> None:
    app.config.setdefault("CSRF_ENABLED", True)
    app.jinja_env.globals["csrf_field"] = csrf_field

    @app.before_request
    def check_csrf_token():
        if request.method in SAFE_METHODS or not app.config["CSRF_ENABLED"]:
            return None
        expected = session.get(FIELD, "")
        sent = request.form.get(FIELD, "")
        if expected and secrets.compare_digest(expected.encode(), sent.encode()):
            return None
        return render_template("error.html", code=403, title="Formun süresi dolmuş", expired=True), 403
