"""NFR-07: indexes on event and ticket_category, created by db.init_db()."""
from conftest import run_sql

import db

EXPECTED = {
    "event_category_idx",
    "event_venue_idx",
    "event_organizer_idx",
    "event_published_start_idx",
    "ticket_category_event_idx",
}


def test_indexes_exist_and_init_is_idempotent():
    for _ in range(2):
        _, failed = db.init_db(strict=True)
        assert failed == []
    names = {r[0] for r in run_sql(
        "SELECT indexname FROM pg_indexes WHERE tablename IN ('event', 'ticket_category')")}
    assert EXPECTED <= names, EXPECTED - names
    predicate = run_sql("SELECT indexdef FROM pg_indexes WHERE indexname = 'event_published_start_idx'")[0][0]
    assert "WHERE" in predicate and "published" in predicate
