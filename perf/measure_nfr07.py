"""NFR-07: measure the real application queries with EXPLAIN ANALYZE at 10x volume.

Responsible member: Mehmet Furkan Unutan.

The SQL is not copied here. Each measured CRUD function is called as the app
calls it, with its module's get_connection() temporarily replaced by a
connection that prefixes every statement with EXPLAIN (ANALYZE, BUFFERS,
FORMAT JSON). So the measurement always matches the code in crud/.

Every query runs once to warm the cache and then RUNS times; the median
"Execution Time" is reported. The whole set is measured twice: without the
NFR-07 indexes (dropped) and with them (recreated), and the results are
written to the first section of perf/NFR07_RESULTS.md. Results of other machines, below
the KEEP_MARKER line of that file, stay as they are.

Usage (after perf.scale_nfr07, on the same local perf database; the script refuses
any other database):
    DATABASE_URL=postgresql://.../brotatos_perf python -m perf.measure_nfr07
"""
from __future__ import annotations

import json
import os
import platform
import statistics
from datetime import datetime
from pathlib import Path

import crud.category
import crud.favorite
import crud.ticket_category
import crud.ticket_order
from db import get_connection
from perf._guard import require_local_perf_db

RUNS = 5
LIMIT_MS = 300
RESULTS = Path(__file__).resolve().parent / "NFR07_RESULTS.md"
KEEP_MARKER = "<!-- Kept by measure_nfr07: results of other machines -->"

# Name -> CREATE statement, as in sql/tables/event.sql. ticket_category(event_id)
# is already covered by the unique index ticket_category_event_name_lower_uq, so it gets none.
NFR07_INDEXES = {
    "event_category_idx": "CREATE INDEX event_category_idx ON event (category_id)",
    "event_venue_idx": "CREATE INDEX event_venue_idx ON event (venue_id)",
    "event_organizer_idx": "CREATE INDEX event_organizer_idx ON event (organizer_id)",
    "event_published_start_idx":
        "CREATE INDEX event_published_start_idx ON event (start_datetime) WHERE status = 'published'",
}


class _ExplainCursor:
    def __init__(self, real, sink: list):
        self._real, self._sink = real, sink

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._real.close()

    def execute(self, sql, params=None):
        self._real.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
        self._sink.append(self._real.fetchone()[0][0])

    def fetchall(self):
        return []

    def fetchone(self):
        return None


class _ExplainConnection:
    def __init__(self, sink: list):
        self._real, self._sink = get_connection(), sink

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._real.rollback()
        self._real.close()

    def cursor(self, *args, **kwargs):
        return _ExplainCursor(self._real.cursor(), self._sink)


def explain(module, func, *args) -> dict:
    """Call func(*args) with module.get_connection swapped; return the last plan."""
    sink: list = []
    original = module.get_connection
    module.get_connection = lambda: _ExplainConnection(sink)
    try:
        func(*args)
    finally:
        module.get_connection = original
    return sink[-1]


def busiest_organizer() -> int:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT organizer_id FROM event GROUP BY organizer_id ORDER BY count(*) DESC LIMIT 1")
        return cur.fetchone()[0]


def queries() -> list[tuple[str, str, object, object, tuple]]:
    org = busiest_organizer()
    return [
        ("NFR-07", "Q-06 / FR-12 sales dashboard, one organizer (Nagehan)",
         crud.ticket_category, crud.ticket_category.sales_dashboard, (org,)),
        ("NFR-07", "Q-06 / FR-12 sales dashboard, admin view of all organizers (Nagehan)",
         crud.ticket_category, crud.ticket_category.sales_dashboard, (None,)),
        ("NFR-07", "Q-08 event search, no filter (Nusret)",
         crud.ticket_order, crud.ticket_order.list_events_with_tickets_left, (None, None)),
        ("NFR-07", "Q-08 event search, city = İstanbul (Nusret)",
         crud.ticket_order, crud.ticket_order.list_events_with_tickets_left, ("İstanbul", None)),
        ("extra", "Q-03 category usage statistics (Furkan)",
         crud.category, crud.category.category_usage_stats, ()),
        ("extra", "Q-10 favorite-to-purchase conversion (Furkan)",
         crud.favorite, crud.favorite.favorite_conversion_by_category, (1,)),
    ]


def measure_all() -> list[float]:
    times = []
    for _, _, module, func, args in queries():
        explain(module, func, *args)  # warm-up
        runs = [explain(module, func, *args)["Execution Time"] for _ in range(RUNS)]
        times.append(statistics.median(runs))
    return times


def measure_without_indexes() -> list[float]:
    """Drop the NFR-07 indexes, measure, and always recreate them, even if the
    measurement fails, so the database is never left without its indexes."""
    try:
        set_indexes(False)
        return measure_all()
    finally:
        set_indexes(True)


def set_indexes(present: bool) -> None:
    with get_connection() as conn, conn.cursor() as cur:
        for name, create in NFR07_INDEXES.items():
            cur.execute(f"DROP INDEX IF EXISTS {name}")  # names come from NFR07_INDEXES only
            if present:
                cur.execute(create)
        cur.execute("ANALYZE event")


def table_counts() -> dict[str, int]:
    tables = ["users", "event", "ticket_category", "ticket_order", "ticket", "favorite", "follow"]
    with get_connection() as conn, conn.cursor() as cur:
        out = {}
        for t in tables:
            cur.execute(f"SELECT count(*) FROM {t}")  # fixed table names
            out[t] = cur.fetchone()[0]
        return out


def main() -> None:
    require_local_perf_db()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database(), version()")
        db_name, version = cur.fetchone()

    without = measure_without_indexes()
    with_idx = measure_all()
    plan_org = explain(crud.ticket_category, crud.ticket_category.sales_dashboard, busiest_organizer())

    rows = queries()
    lines = [
        "# NFR-07 measurement results",
        "",
        "NFR-07 names two queries, the event search (Q-08) and the organizer sales dashboard",
        "(Q-06); Q-03 and Q-10 are extra diagnostics.",
        "",
        f"## This machine: {os.cpu_count()} CPU cores, {platform.system()}, local PostgreSQL",
        "",
        f"Generated by `python -m perf.measure_nfr07` on {datetime.now():%Y-%m-%d %H:%M} "
        f"({version.split(',')[0]}, database `{db_name}`).",
        "",
        "Data volume (10x the planned seed, generated by `python -m perf.scale_nfr07`):",
        "",
        "| Table | Rows |",
        "|---|---:|",
        *[f"| {t} | {n:,} |" for t, n in table_counts().items()],
        "",
        f"Median `Execution Time` of {RUNS} EXPLAIN ANALYZE runs after one warm-up run. "
        f"Target: under {LIMIT_MS} ms.",
        "",
        "Q-08 uses the FR-01 search function without filters and with the İstanbul city filter.",
        "These timings do not cover every combination of search filters.",
        "",
        "| Group | Query | Without NFR-07 indexes (ms) | With NFR-07 indexes (ms) | Under 300 ms |",
        "|---|---|---:|---:|:---:|",
    ]
    for (group, label, *_), before, after in zip(rows, without, with_idx):
        lines.append(f"| {group} | {label} | {before:.1f} | {after:.1f} | {'yes' if after < LIMIT_MS else 'NO'} |")
    lines += [
        "",
        "Local measurement (warm cache, local PostgreSQL). Absolute times on the shared Neon",
        "database may differ (smaller autoscaling compute, cold cache, network latency).",
        "",
        "### Plan of the one-organizer sales dashboard with indexes",
        "",
        "```json",
        json.dumps(plan_org["Plan"], indent=1),
        "```",
        "",
    ]
    old = RESULTS.read_text(encoding="utf-8") if RESULTS.exists() else ""
    _, marker, kept = old.partition(KEEP_MARKER)
    RESULTS.write_text("\n".join(lines) + ("\n" + marker + kept if marker else ""), encoding="utf-8")
    for (group, label, *_), before, after in zip(rows, without, with_idx):
        print(f"{label:<75} {before:8.1f} -> {after:8.1f} ms")
    print(f"written {RESULTS}")


if __name__ == "__main__":
    main()
