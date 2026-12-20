import os

from flask import Flask, g, render_template, request, session
from psycopg.rows import dict_row

from crud.users import get_user
from db import get_connection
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
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-brotatos-secret")

app.register_blueprint(organizers_bp)
app.register_blueprint(users_bp)
app.register_blueprint(events_bp)
app.register_blueprint(categories_bp)
app.register_blueprint(favorites_bp)
app.register_blueprint(venues_bp)
app.register_blueprint(tickets_bp)
app.register_blueprint(orders_bp)
app.register_blueprint(admin_users_bp)


def _list_switchable_users(limit: int = 15) -> list[dict]:
    """Small active-user list for the dev navbar switcher (demo accounts first)."""
    sql = """
        SELECT user_id, email, full_name, role
        FROM users
        WHERE is_active = TRUE
        ORDER BY
            (email LIKE '%%@brotatos.test') DESC,
            CASE role WHEN 'admin' THEN 1 WHEN 'organizer' THEN 2 ELSE 3 END,
            user_id ASC
        LIMIT %(limit)s
    """
    with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, {"limit": limit})
        return cur.fetchall()


@app.before_request
def load_current_user() -> None:
    g.current_user = None
    g.switchable_users = []
    if request.endpoint == "static":
        return
    try:
        g.switchable_users = _list_switchable_users()
        user_id = session.get("user_id")
        if user_id is not None:
            user = get_user(user_id)
            if user and user["is_active"]:
                g.current_user = user
            else:
                session.pop("user_id", None)
    except Exception:
        pass


@app.context_processor
def inject_user_context() -> dict:
    return {
        "current_user": getattr(g, "current_user", None),
        "switchable_users": getattr(g, "switchable_users", []),
    }


@app.route("/")
def home():
    db_status = None
    db_error = None
    try:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT current_database(), version()")
            db_name, pg_version = cur.fetchone()
            db_status = f"{db_name} ({pg_version.split(',')[0]})"
    except Exception as exc:
        db_error = str(exc)

    return render_template("home.html", db_status=db_status, db_error=db_error)


if __name__ == "__main__":
    app.run(debug=True)
