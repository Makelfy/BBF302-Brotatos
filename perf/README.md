# NFR-07 scalability check

Responsible member: Mehmet Furkan Unutan.

> NFR-07 (proposal): the system keeps working correctly with 10 times the planned seed
> data (10,000 accounts, 5,000 events, 60,000 tickets). At this volume, the event search
> query and the organizer sales dashboard query each run in under 300 ms in EXPLAIN ANALYZE.

## How to run (local PostgreSQL only, never the shared Neon database)

```bash
createdb brotatos_perf
export DATABASE_URL=postgresql://USER:PASSWORD@localhost/brotatos_perf
python -c "import db; db.init_db(strict=True)"
python -m seed category        # the 8 real categories
python -m perf.scale_nfr07     # 10x volume with generate_series (about 2 s)
psql "$DATABASE_URL" -f perf/check_rules_nfr07.sql   # every count must be 0
python -m perf.measure_nfr07   # writes perf/NFR07_RESULTS.md (3-30 s)
```

Both scripts refuse to run, before connecting, unless `DATABASE_URL` points at a database on
this machine (localhost) whose name contains `perf`. `measure_nfr07` drops the NFR-07 indexes
for the "without" round and always recreates them, even if a measurement fails. It rewrites
only the first section of `NFR07_RESULTS.md`; the results of other machines below it stay.

## Generated data and the rules between tables

The database checks these rules itself (`sql/rules.sql`), so the generated rows must follow
them. `check_rules_nfr07.sql` counts the rows that break one:

- published and completed events never overlap at a venue, and published events have a
  verified organizer; an event is completed only after its end;
- the quotas of an event fit the venue's capacity, sales end before the event starts, and the
  tickets of a category fit its quota;
- an order has 1-10 tickets of one event; a ticket is cancelled exactly when its order is
  refunded or cancelled, and used only when the order is paid and the event started;
- only 30 orders are pending; they are 0-10 minutes old and for upcoming published events;
- created, paid and refunded times are in order, and organizers are verified by an admin;
- favorites never point to a draft event, and ticket codes are 8-16 letters or digits.

Checked on 22 December 2026 on a fresh database: 0 violations of every rule. The load took
2.7 s with the triggers of `sql/rules.sql` and 1.6 s without them; the query times did not change. The same check on data of the previous generator found violations in 8 of its 12 counts
(for example 29,998 orders with tickets of two events), so the check does detect them.

## What is measured

`measure_nfr07` calls the real functions in `crud/` and swaps their connection for one
that prefixes each statement with `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`, so the
measured SQL is always the code the app runs. Each query: one warm-up run, then the
median of five runs, first without and then with the NFR-07 indexes
(`sql/tables/event.sql`: `event(category_id)`, `event(venue_id)`, `event(organizer_id)`,
partial `event(start_datetime) WHERE status = 'published'`). `ticket_category(event_id)` gets
no extra index: the unique index on `(event_id, lower(name))` is already a B-tree whose
leading column is `event_id`, which serves every lookup and join on `event_id`.

- Q-08 uses the FR-01 search function without filters and with city set to İstanbul.
- Q-06 covers one organizer and the admin view across all organizers.
- Q-03 and Q-10 are additional diagnostics.

## Measurements on 22 December 2026

NFR-07 names two queries, the event search (Q-08) and the organizer sales dashboard (Q-06);
the other two are extra diagnostics. Full output: [NFR07_RESULTS.md](NFR07_RESULTS.md).

### This machine: 24 cores, local PostgreSQL 17.12, data that follows the rules

Intel Core Ultra 7 270K Plus, default PostgreSQL settings. Two complete executions on the
same fresh database; `NFR07_RESULTS.md` contains the second one.

| Query | Run 1, with indexes (ms) | Run 2, with indexes (ms) | Run 2, without indexes (ms) |
|---|---:|---:|---:|
| Q-06 organizer | 1.8 | 1.7 | 1.9 |
| Q-06 admin | 57.9 | 58.2 | 61.5 |
| Q-08 all | 18.8 | 18.6 | 20.8 |
| Q-08 İstanbul | 19.5 | 18.0 | 18.2 |
| Q-03 extra | 79.0 | 81.8 | 79.9 |
| Q-10 extra | 42.6 | 42.9 | 42.4 |

All queries are under 300 ms, so no new index or rewrite is proposed. The NFR-07 indexes make
no measurable difference for these queries at this volume.

The data changed too, so the previous generator's data was measured once on this machine as
well: Q-06 admin 66.4 ms, Q-08 19.5 ms, Q-03 78.4 ms, Q-10 51.1 ms. The large difference from
the results below therefore comes from the machine, not from the new data.

### Teammate's slower machine (Mehmet Furkan Unutan), older generated data

Application code from `aa0c856`, local PostgreSQL 17.12, 10x synthetic data.
Two complete executions on the same database gave the following indexed medians.
The second section of [NFR07_RESULTS.md](NFR07_RESULTS.md) contains the second execution,
including the unindexed comparison and the full one-organizer plan.

| Query | Run 1 (ms) | Run 2 (ms) |
|---|---:|---:|
| Q-06 organizer | 22.9 | 27.2 |
| Q-06 admin | 779.9 | 713.4 |
| Q-08 all | 255.3 | 289.2 |
| Q-08 İstanbul | 160.8 | 261.9 |
| Q-03 extra | 648.1 | 1008.5 |
| Q-10 extra | 368.2 | 634.0 |

**Before the rewrite of Q-06** the indexed admin measurement was 1,813.2 ms on PostgreSQL
16.15; this old number does not describe the current code. The current query
computes the organizer average with a window function.
The admin plan returned 12,000 rows and used WindowAgg. The machines and
PostgreSQL versions differ, so the change in timing cannot be attributed
solely to the query rewrite.

On that machine the Q-06 admin view, Q-03 and Q-10 exceeded 300 ms in both runs, so the
pass above holds for this machine and is not a guarantee for slower ones. These are local SQL execution
times, excluding network and page rendering. No Neon data was used.
