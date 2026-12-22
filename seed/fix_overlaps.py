"""One-off repair for an existing database: separate events that overlap at one venue.

Usage (from the repository root):
    python -m seed.fix_overlaps            # dry run: only prints what it would change
    python -m seed.fix_overlaps --apply    # writes the changes, in one transaction

Of two overlapping events (cancelled ones do not count) the later one is moved by whole
weeks to the first week in which its venue is free, together with the end of its ticket
sales. Only published or draft events that have not started yet are moved. Overlaps in
the past are only counted. A second run finds nothing left to move.
"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import combinations

from db import get_connection
from seed.event import overlaps, weeks_to_free_slot

MAX_WEEKS = 8  # long enough to pass a 30-day exhibition

LOAD_SQL = """
    SELECT e.event_id, e.venue_id, e.title, e.status, e.start_datetime, e.end_datetime,
           (SELECT count(*)
            FROM ticket t
            JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
            WHERE tc.event_id = e.event_id AND t.status <> 'cancelled')
    FROM event e
    WHERE e.status <> 'cancelled'
    ORDER BY e.start_datetime, e.event_id
"""

MOVE_EVENT_SQL = """
    UPDATE event
    SET start_datetime = start_datetime + %(delta)s, end_datetime = end_datetime + %(delta)s
    WHERE event_id = %(event_id)s AND start_datetime > now()
"""

# Runs after MOVE_EVENT_SQL, so e.start_datetime is the new start.
MOVE_SALES_SQL = """
    UPDATE ticket_category tc
    SET sales_end = LEAST(tc.sales_end + %(delta)s, e.start_datetime)
    FROM event e
    WHERE e.event_id = tc.event_id AND e.event_id = %(event_id)s
      AND tc.sales_end > now()  -- a closed sale (Early Bird) does not open again
"""


def _movable(event: dict, now: datetime) -> bool:
    return event["status"] in ("published", "draft") and event["start"] > now


def plan_moves(events: list[dict], now: datetime) -> tuple[list[tuple[dict, int]], list[dict], int]:
    """Return (moves, stuck, past_pairs) for events with the keys event_id, venue_id,
    status, start and end. moves holds (event, weeks) in the order they must be written;
    stuck are events without a free week within MAX_WEEKS; past_pairs is the number of
    overlapping pairs in which no event may be moved."""
    by_venue = defaultdict(list)
    for event in sorted(events, key=lambda e: (e["start"], e["event_id"])):
        by_venue[event["venue_id"]].append(event)

    moves, stuck, past_pairs = [], [], 0
    for venue_events in by_venue.values():
        past_pairs += sum(
            1 for a, b in combinations(venue_events, 2)
            if not _movable(a, now) and not _movable(b, now)
            and overlaps(a["start"], a["end"], b["start"], b["end"])
        )
        slots = {e["event_id"]: (e["start"], e["end"]) for e in venue_events}
        for index, event in enumerate(venue_events):
            if not _movable(event, now):
                continue
            start, end = slots[event["event_id"]]
            # Clashes with a later event are solved when it is that event's turn,
            # unless the later event may not be moved.
            clash = any(
                overlaps(start, end, *slots[other["event_id"]])
                for position, other in enumerate(venue_events)
                if other is not event and (position < index or not _movable(other, now))
            )
            if not clash:
                continue
            others = [slot for event_id, slot in slots.items() if event_id != event["event_id"]]
            weeks = weeks_to_free_slot(start, end, others, max_weeks=MAX_WEEKS)
            if weeks is None:
                stuck.append(event)
                continue
            delta = timedelta(weeks=weeks)
            slots[event["event_id"]] = (start + delta, end + delta)
            moves.append((event, weeks))
    return moves, stuck, past_pairs


def fix_overlaps(cur, apply: bool = False) -> tuple[list[tuple[dict, int]], list[dict], int]:
    """Print the plan and, with apply=True, write it. The caller commits."""
    if apply:
        # No event may be added or changed between reading and writing.
        cur.execute("LOCK TABLE event IN SHARE ROW EXCLUSIVE MODE")
        # Same as crud/event.complete_ended_events: ended events no longer block a venue.
        cur.execute("UPDATE event SET status = 'completed' WHERE status = 'published' AND end_datetime < now()")
    cur.execute("SELECT now()")
    now = cur.fetchone()[0]
    cur.execute(LOAD_SQL)
    keys = ("event_id", "venue_id", "title", "status", "start", "end", "sold")
    events = [dict(zip(keys, row)) for row in cur.fetchall()]
    moves, stuck, past_pairs = plan_moves(events, now)

    for event, weeks in moves:
        delta = timedelta(weeks=weeks)
        print(f"event {event['event_id']:>5} ({event['status']}, venue {event['venue_id']}): "
              f"{event['start']:%Y-%m-%d %H:%M} -> {event['start'] + delta:%Y-%m-%d %H:%M} "
              f"(+{weeks} weeks), {event['sold']} tickets sold: {event['title']}")
        if apply:
            cur.execute(MOVE_EVENT_SQL, {"delta": delta, "event_id": event["event_id"]})
            cur.execute(MOVE_SALES_SQL, {"delta": delta, "event_id": event["event_id"]})
    for event in stuck:
        print(f"event {event['event_id']:>5} ({event['status']}, venue {event['venue_id']}): "
              f"no free week within {MAX_WEEKS} weeks, change it by hand: {event['title']}")

    print(f"{len(moves)} events {'moved' if apply else 'to move'}, {len(stuck)} without a free week, "
          f"{past_pairs} overlapping pairs in the past (not changed)")
    return moves, stuck, past_pairs


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m seed.fix_overlaps",
                                     description="Separate events that overlap at one venue.")
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    apply = parser.parse_args(argv).apply

    with get_connection() as conn, conn.cursor() as cur:  # commits at the end, rolls back on an error
        print(f"Database {conn.info.dbname} on {conn.info.host}")
        fix_overlaps(cur, apply)
    if not apply:
        print("Dry run, nothing was written. Run again with --apply to write the changes.")


if __name__ == "__main__":
    main()
