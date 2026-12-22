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
python -m perf.measure_nfr07   # writes perf/NFR07_RESULTS.md (about 30 s)
```

Both scripts refuse to run, before connecting, unless `DATABASE_URL` points at a database on
this machine (localhost) whose name contains `perf`. `measure_nfr07` drops the NFR-07 indexes
for the "without" round and always recreates them, even if a measurement fails.

## What is measured

`measure_nfr07` calls the real functions in `crud/` and swaps their connection for one
that prefixes each statement with `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`, so the
measured SQL is always the code the app runs. Each query: one warm-up run, then the
median of five runs, first without and then with the NFR-07 indexes
(`sql/tables/event.sql`: `event(category_id)`, `event(venue_id)`, `event(organizer_id)`,
partial `event(start_datetime) WHERE status = 'published'`). `ticket_category(event_id)` gets
no extra index: the existing `UNIQUE (event_id, name)` constraint already builds a B-tree whose
leading column is `event_id`, which serves every lookup and join on `event_id`.

- Q-08 uses the FR-01 search function without filters and with city set to İstanbul.
- Q-06 covers one organizer and the admin view across all organizers.
- Q-03 and Q-10 are additional diagnostics.

## Measurements on 22 December 2026

Application code from `aa0c856`, local PostgreSQL 17.12, 10x synthetic data.
Two complete executions on the same database gave the following indexed medians.
[NFR07_RESULTS.md](NFR07_RESULTS.md) contains the second execution, including the
unindexed comparison and the full one-organizer plan.

| Query | Run 1 (ms) | Run 2 (ms) |
|---|---:|---:|
| Q-06 organizer | 22.9 | 27.2 |
| Q-06 admin | 779.9 | 713.4 |
| Q-08 all | 255.3 | 289.2 |
| Q-08 İstanbul | 160.8 | 261.9 |
| Q-03 extra | 648.1 | 1008.5 |
| Q-10 extra | 368.2 | 634.0 |

The earlier indexed admin measurement was 1,813.2 ms on PostgreSQL 16.15.
The current query computes the organizer average with a window function.
The admin plan returned 12,000 rows and used WindowAgg. The machines and
PostgreSQL versions differ, so the change in timing cannot be attributed
solely to the query rewrite.

The admin view exceeded 300 ms in both runs. Repeat on the original
benchmark host before claiming a consistent pass. These are local SQL execution
times, excluding network and page rendering. No Neon data was used.
