"""FR-08: the event form lists every venue, also when there are more than 200."""
import uuid

from conftest import run_sql
from test_nagehan_tickets_venues import login, make_event  # noqa: F401

from app import app


def test_event_forms_list_more_than_200_venues(make_user, make_profile, make_event):  # noqa: F811
    organizer = make_user(role="organizer")["user_id"]
    make_profile(organizer)
    event_id, _ = make_event(organizer)
    tag = uuid.uuid4().hex[:8]
    # 'zz' cities come last in the list, so a limit would cut them off
    run_sql("""INSERT INTO venue (created_by, name, address, district, city, capacity)
               SELECT %(by)s, %(tag)s || '-' || n, 'x', 'y', 'zz', 10 FROM generate_series(1, 210) n""",
            {"by": organizer, "tag": tag})
    try:
        app.config["TESTING"] = True
        client = app.test_client()
        login(client, organizer)
        with app.test_request_context():
            from flask import url_for
            pages = [url_for("events.create_page"), url_for("events.edit_page", event_id=event_id)]
        for page in pages:
            resp = client.get(page)
            assert resp.status_code == 200
            assert resp.get_data(as_text=True).count(f"{tag}-") >= 210
        listing = client.get("/venues", query_string={"q": tag})
        assert listing.status_code == 200
        html = listing.get_data(as_text=True)
        assert html.count(f"{tag}-") == 210
        assert "<strong>210</strong><span>Mekân</span>" in html
        assert "<strong>2100</strong><span>Toplam kapasite</span>" in html
    finally:
        run_sql("DELETE FROM venue WHERE name LIKE %(p)s", {"p": f"{tag}-%"})
