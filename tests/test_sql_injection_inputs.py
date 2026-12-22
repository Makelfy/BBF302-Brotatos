"""NFR-01: ' OR '1'='1 in every query parameter and every form field must not change the
results of a query and must not cause a server error."""
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import run_sql

import db
from app import app
from crud.event import complete_ended_events
from crud.ticket_order import buy_tickets, cancel_expired_orders, pay_order
from _db_rollback import _SavepointConnection

ROOT = Path(__file__).resolve().parent.parent
ATTACK = "' OR '1'='1"
NO_MATCH = "qzx-no-such-text"

# (role, page, parameter, what the page must do with it). "ignored": same rows as without the
# parameter. "text": searched literally, so the same (empty) result as a word that is nowhere.
FILTERS = [
    *((None, "/tickets/available", p, "text") for p in ("city", "district", "q")),
    *((None, "/tickets/available", p, "ignored")
      for p in ("category", "date_from", "date_to", "min_price", "max_price")),
    *((None, "/events", p, "ignored") for p in ("q", "category")),  # filtered in the browser
    (None, "/organizers/top", "days", "ignored"),
    *((None, page, p, "ignored") for page in ("/login", "/register") for p in ("origin", "item")),
    *(("organizer", "/venues", p, "text") for p in ("q", "city")),
    ("organizer", "/venues", "mine", "ignored"),
    ("organizer", "/organizer/events", "status", "ignored"),
    ("organizer", "/events/{event}/attendees", "q", "text"),
    ("organizer", "/events/{event}/attendees", "status", "ignored"),
    ("admin", "/admin/organizers", "status", "ignored"),
    ("admin", "/admin/users", "q", "text"),
    *(("admin", "/admin/users", p, "ignored") for p in ("role", "status", "page")),
    ("admin", "/admin/categories", "min_favorites", "ignored"),
]


def account(role: str) -> int:
    return run_sql("SELECT user_id FROM users WHERE email = %(e)s", {"e": f"{role}@brotatos.test"})[0][0]


def client_of(role: str | None):
    app.config["TESTING"] = False  # a server error becomes a 500 page, as for a real visitor
    app.config["PROPAGATE_EXCEPTIONS"] = False
    client = app.test_client()
    if role:
        user_id = account(role)
        with client.session_transaction() as s:
            s["user_id"] = user_id
    return client


@pytest.fixture(scope="module")
def ids() -> dict:
    """An event of the seeded organizer that has attendees, and the ids used in page addresses."""
    organizer = account("organizer")
    event = run_sql("""SELECT tc.event_id FROM ticket t JOIN ticket_order o USING (order_id)
                       JOIN ticket_category tc USING (ticket_category_id) JOIN event e USING (event_id)
                       WHERE e.organizer_id = %(o)s AND e.status = 'published' AND e.start_datetime > now()
                         AND o.status = 'paid' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1""",
                    {"o": organizer})[0][0]
    return {
        "event": event, "event_id": event, "organizer_id": organizer,
        "category_id": run_sql("SELECT min(category_id) FROM category")[0][0],
        "ticket_category_id": run_sql("SELECT min(ticket_category_id) FROM ticket_category WHERE event_id = %(e)s",
                                      {"e": event})[0][0],
        "venue_id": run_sql("SELECT min(venue_id) FROM venue WHERE created_by = %(o)s OR venue_id = 1",
                            {"o": organizer})[0][0],
    }


def result_rows(html: str) -> list[str]:
    """The table rows and event cards of a page as plain text."""
    main = html[html.index("<main"):html.index("</main>")]
    rows = re.findall(r"<tr>.*?</tr>|<article.*?</article>", main, re.S)
    return [" ".join(re.sub(r"<[^>]+>", " ", row).split()) for row in rows]


@pytest.mark.parametrize("role, page, param, effect", FILTERS)
def test_query_parameter(ids, role, page, param, effect):
    client, url = client_of(role), page.format(**ids)

    def rows(**query):
        resp = client.get(url, query_string=query)
        assert resp.status_code == 200
        return result_rows(resp.get_data(as_text=True))

    everything, attacked = rows(), rows(**{param: ATTACK})
    if effect == "ignored":
        assert attacked == everything
    else:
        assert attacked == rows(**{param: NO_MATCH})
        assert len(attacked) < len(everything)


def test_every_query_parameter_is_in_the_list():
    source = "".join(p.read_text(encoding="utf-8")
                     for folder in ("routes", "templates") for p in (ROOT / folder).rglob("*.*")
                     if p.suffix in (".py", ".html"))
    used = set(re.findall(r"""(?:request\.args|\bargs|\bsource)\.get\(["'](\w+)["']""", source))
    assert used - {"role_filter"} == {param for _, _, param, _ in FILTERS}  # role_filter: POST only


@pytest.mark.parametrize("email, password", [
    (ATTACK, ATTACK), (ATTACK, "Brotatos123!"), ("admin@brotatos.test", ATTACK),
    ("admin@brotatos.test' OR '1'='1", "x"), ("admin@brotatos.test' --", "x"),
])
def test_login_form(email, password):
    client = client_of(None)
    resp = client.post("/login", data={"email": email, "password": password})
    assert resp.status_code == 200
    assert "E-posta veya şifre yanlış" in resp.get_data(as_text=True)
    with client.session_transaction() as s:
        assert "user_id" not in s


# ---------------------------------------------------------------- every POST form

class Forms(HTMLParser):
    """The forms of a page with their action, method and {field: default value}."""

    def __init__(self, html: str):
        super().__init__()
        self.forms, self.by_id, self.current, self.select, self.area = [], {}, None, None, None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.current = {"action": a.get("action"), "post": a.get("method") == "post", "fields": {}}
            self.by_id[a.get("id")] = self.current
            self.forms.append(self.current)
        form = self.by_id.get(a["form"]) if "form" in a else self.current
        if tag == "option" and self.select:
            fields, name = self.select
            if "selected" in a or not fields[name]:
                fields[name] = a.get("value", "")
        name = a.get("name")
        if tag in ("input", "select", "textarea") and name and name != "csrf_token":
            if form is None:  # the quantity fields come before the form they belong to
                form = self.by_id.setdefault(a["form"], {"action": None, "post": False, "fields": {}})
                self.forms.append(form)
            example = {"email": "someone@example.com", "number": "1", "url": "https://example.com",
                       "datetime-local": "2027-05-05T20:00"}.get(a.get("type"), "Test")
            form["fields"][name] = a.get("value") or (example if tag == "input" else "")
            if tag == "select":
                self.select = (form["fields"], name)

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None
        if tag == "select":
            self.select = None


def post_forms(html: str) -> list[tuple[str, dict]]:
    parsed = Forms(html)
    early = {}  # fields that use form="..." before the form tag
    for form in parsed.forms:
        if form["action"] is None:
            early |= form["fields"]
    return [(f["action"], (early if f["action"].endswith("/buy") else {}) | f["fields"])
            for f in parsed.forms if f["post"]]


@pytest.fixture
def one_transaction():
    """All requests of the test share one transaction that is rolled back at the end."""
    cancel_expired_orders()
    complete_ended_events()
    conn = db.get_connection()
    proxy = _SavepointConnection(conn)
    modules = [m for name, m in sys.modules.items()
               if (name == "app" or name.startswith(("crud.", "routes."))) and hasattr(m, "get_connection")]
    patches = [patch.object(m, "get_connection", lambda: proxy) for m in modules]
    for p in patches:
        p.start()
    try:
        yield conn
    finally:
        for p in patches:
            p.stop()
        conn.rollback()
        conn.close()


def add_open_forms(conn, organizer: int, buyer: int) -> dict:
    """Rows that make the rarely shown forms visible: an event with open doors, a pending and
    a paid order, and a waiting organizer application. Returns the ids for the page addresses."""
    event, category = conn.execute("""
        WITH v AS (INSERT INTO venue (created_by, name, address, district, city, capacity)
                   VALUES (%(o)s, 'Pytest Injection Hall', 'x', 'y', 'İstanbul', 50) RETURNING venue_id),
             e AS (INSERT INTO event (organizer_id, venue_id, category_id, title, start_datetime, end_datetime, status)
                   SELECT %(o)s, venue_id, (SELECT min(category_id) FROM category), 'Pytest Injection Event',
                          now() + interval '1 hour', now() + interval '3 hours', 'published'
                   FROM v RETURNING event_id)
        SELECT event_id, nextval('ticket_category_ticket_category_id_seq') FROM e""", {"o": organizer}).fetchone()
    conn.execute("""INSERT INTO ticket_category (ticket_category_id, event_id, name, price, quota, sales_start, sales_end)
                    OVERRIDING SYSTEM VALUE
                    VALUES (%(c)s, %(e)s, 'Standard', 10, 20, now() - interval '1 day', now() + interval '30 minutes')""",
                 {"c": category, "e": event})
    conn.execute("""INSERT INTO organizer_profile (organizer_id, display_name)
                    SELECT min(user_id), 'Pytest Pending' FROM users
                    WHERE role = 'user' AND user_id <> %(b)s
                      AND user_id NOT IN (SELECT organizer_id FROM organizer_profile)""", {"b": buyer})
    orders = [buy_tickets(buyer, event, {category: 1}) for _ in range(2)]
    assert pay_order(orders[1], buyer, "wallet")
    return {"event_id": event, "ticket_category_id": category, "orders": orders}


def changed_rows(conn, action: str) -> int:
    """Rows written so far. Deleting an account also deletes its own follows and favorites
    (ON DELETE CASCADE), so those two tables do not count for a delete."""
    return conn.execute("""SELECT sum(n_tup_ins + n_tup_upd + n_tup_del) FROM pg_stat_xact_user_tables
                           WHERE NOT (%(is_delete)s AND relname IN ('follow', 'favorite'))""",
                        {"is_delete": action.endswith("/delete")}).fetchone()[0]


def test_every_form_field(ids, one_transaction):
    """Open every page as every role, and send each POST form once per field with the attack
    text in that field. No server error, nobody gets signed in, and a request never writes more
    than one row (an injected OR in an UPDATE or DELETE would hit the whole table)."""
    seen = set()
    ids = ids | add_open_forms(one_transaction, ids["organizer_id"], account("user"))
    for role in (None, "user", "organizer", "admin"):
        for rule in app.url_map.iter_rules():
            if "GET" not in rule.methods or rule.endpoint == "static" or rule.arguments - set(ids) - {"order_id"}:
                continue
            for order_id in (ids["orders"] if "order_id" in rule.arguments else [None]):
                with app.test_request_context():
                    url = app.url_for(rule.endpoint, _external=False,
                                      **{k: v for k, v in (ids | {"order_id": order_id}).items()
                                         if k in rule.arguments})
                page = client_of(role).get(url)
                assert page.status_code in (200, 302, 403, 404), url
                if page.status_code != 200:
                    continue
                for action, fields in post_forms(page.get_data(as_text=True)):
                    for field in fields:
                        # the same form for another row or another role is not sent again
                        key = (re.sub(r"\d+", "N", action), re.sub(r"\d+", "N", field))
                        if key in seen:
                            continue
                        seen.add(key)
                        client = client_of(role)
                        before = changed_rows(one_transaction, action)
                        resp = client.post(action, data=fields | {field: ATTACK})
                        assert resp.status_code in (200, 302, 400, 409), key  # 409: name exists
                        assert changed_rows(one_transaction, action) - before <= 1, key
                        if role is None:
                            with client.session_transaction() as s:
                                assert "user_id" not in s or action.startswith("/register"), key
    fields = {field for _, field in seen}
    for expected in ("email", "password", "confirm_password", "full_name", "phone", "old_password",
                     "new_password", "qty_N", "notes", "display_name", "bio", "contact_email", "website",
                     "title", "description", "venue_id", "category_id", "organizer_id", "start_datetime",
                     "end_datetime", "name", "address", "district", "city", "capacity", "price", "quota",
                     "sales_start", "sales_end", "attendee_name", "ticket_code", "reason",
                     "payment_method", "role", "role_filter", "q", "status", "page"):
        assert expected in fields, expected
    print(len(seen), "form fields")


def test_attack_text_is_stored_as_plain_text(make_user):
    user, other = make_user(), make_user()
    client = client_of(None)
    with client.session_transaction() as s:
        s["user_id"] = user["user_id"]
    client.post("/profile/edit", data={"full_name": ATTACK, "phone": ""})
    names = dict(run_sql("SELECT user_id, full_name FROM users WHERE user_id = ANY(%(ids)s)",
                         {"ids": [user["user_id"], other["user_id"]]}))
    assert names == {user["user_id"]: ATTACK, other["user_id"]: other["full_name"]}
