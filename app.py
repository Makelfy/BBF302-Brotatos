import os

import psycopg
from dotenv import load_dotenv
from flask import Flask, g, render_template, request, session

load_dotenv()

from crud.event import complete_ended_events
from crud.users import get_user
from db import get_connection
from routes._csrf import init_csrf
from routes.admin_users import admin_users_bp
from routes.categories import categories_bp
from routes.events import events_bp
from routes.favorites import favorites_bp
from routes.orders import orders_bp
from routes.organizers import organizers_bp
from routes.tickets import tickets_bp
from routes.users import users_bp
from routes.venues import venues_bp

app = Flask(__name__)

_secret_key = (os.environ.get("FLASK_SECRET_KEY") or "").strip()
if not _secret_key:
    raise RuntimeError(
        "FLASK_SECRET_KEY environment variable is not set. "
        "Copy .env.example to .env and set a random secret key."
    )
app.secret_key = _secret_key
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Set to 1 where the site runs over HTTPS (the browser then never sends the cookie over HTTP).
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "") == "1"
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024  # 1 MB: the forms send only text

app.register_blueprint(organizers_bp)
app.register_blueprint(users_bp)
app.register_blueprint(events_bp)
app.register_blueprint(categories_bp)
app.register_blueprint(favorites_bp)
app.register_blueprint(venues_bp)
app.register_blueprint(tickets_bp)
app.register_blueprint(orders_bp)
app.register_blueprint(admin_users_bp)


@app.before_request
def load_current_user() -> None:
    g.current_user = None
    if request.endpoint == "static":
        return
    try:
        user_id = session.get("user_id")
        if user_id is not None:
            user = get_user(user_id)
            if user and user["is_active"]:
                g.current_user = user
            else:
                session.pop("user_id", None)
    except Exception:
        # The visitor continues as a guest; the reason goes to the log.
        app.logger.exception("Could not load the current user")


init_csrf(app)  # after load_current_user, so the 403 page shows the signed-in header


# These pages handle NUL characters themselves (own message, or the character is removed).
NUL_CHECKED_BY_ROUTE = ("categories.create_action", "categories.edit_page",
                        "favorites.note_action", "orders.available_page")


def _bad_request(message: str):
    return render_template("error.html", code=400, title="Geçersiz istek", message=message), 400


@app.before_request
def reject_nul_characters():
    """PostgreSQL text cannot contain NUL (0x00), so no form field or query parameter may."""
    if request.endpoint in NUL_CHECKED_BY_ROUTE:
        return None
    for source in (request.args, request.form):
        for name, value in source.items(multi=True):
            if "\x00" in name or "\x00" in value:
                return _bad_request("Gönderdiğin metinde geçersiz bir karakter var. "
                                    "Önceki sayfaya dön, metni düzelt ve tekrar dene.")
    return None


@app.context_processor
def inject_user_context() -> dict:
    return {
        "current_user": getattr(g, "current_user", None),
    }


@app.route("/")
def home():
    db_status = None
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT current_database(), version()")
            db_name, pg_version = cur.fetchone()
            db_status = f"{db_name} ({pg_version.split(',')[0]})"
    except Exception:
        app.logger.exception("Database check of the home page failed")

    return render_template("home.html", db_status=db_status)


@app.after_request
def add_security_headers(response):
    """Apply baseline HTTP security headers (NFR-02)."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.errorhandler(403)
def forbidden_error(_error):
    return (
        render_template(
            "error.html",
            code=403,
            title="Erişim yetkin yok",
            message="Bu sayfayı görme veya bu işlemi yapma yetkin yok.",
        ),
        403,
    )


@app.errorhandler(404)
def not_found_error(_error):
    return (
        render_template(
            "error.html",
            code=404,
            title="Sayfa bulunamadı",
            message="Aradığın sayfa veya içerik bulunamadı.",
        ),
        404,
    )


@app.errorhandler(405)
def method_not_allowed_error(error):
    """For example the address of a form, opened again from the address bar."""
    return (
        render_template(
            "error.html",
            code=405,
            title="Bu adres doğrudan açılamaz",
            message="Bu adres yalnızca bir form gönderilince çalışır. Ana sayfadan devam et.",
        ),
        405,
        {"Allow": ", ".join(error.valid_methods or ())},
    )


@app.errorhandler(413)
def too_large_error(_error):
    return (
        render_template(
            "error.html",
            code=413,
            title="Gönderdiğin metin çok uzun",
            message="Önceki sayfaya dön, metni kısalt ve tekrar dene.",
        ),
        413,
    )


@app.errorhandler(psycopg.DataError)
def data_error(error):
    """Safety net: PostgreSQL refused a value that the form checks let through."""
    app.logger.warning("Value rejected by the database on %s", request.path, exc_info=error)
    return _bad_request("Gönderdiğin değerlerden biri çok uzun, çok büyük veya geçersiz. "
                        "Önceki sayfaya dön, düzelt ve tekrar dene.")


@app.errorhandler(psycopg.IntegrityError)
def integrity_error(error):
    """Safety net: a constraint (UNIQUE, CHECK, foreign key) refused a change and the route
    has no message of its own for it."""
    app.logger.warning("Constraint violated on %s", request.path, exc_info=error)
    return (
        render_template(
            "error.html",
            code=409,
            title="İşlem tamamlanamadı",
            message="Bu işlem veritabanı kurallarına uymuyor, bu yüzden kaydedilmedi. Aynı kayıt "
                    "zaten var olabilir veya başka kayıtlar buna bağlı olabilir. "
                    "Önceki sayfaya dön, bilgileri kontrol et ve tekrar dene.",
        ),
        409,
    )


@app.errorhandler(500)
def unexpected_error(_error):
    """Flask has already logged the exception; the visitor never sees its text."""
    return (
        render_template(
            "error.html",
            code=500,
            title="Beklenmeyen bir hata oluştu",
            message="Bir şeyler ters gitti. Lütfen biraz sonra tekrar dene.",
        ),
        500,
    )


if __name__ == "__main__":
    try:
        complete_ended_events()
    except Exception:
        app.logger.exception("Could not complete ended events at startup")
    debug_mode = os.environ.get("FLASK_DEBUG", "").strip().lower() in ("1", "true", "yes")
    app.run(debug=debug_mode)
