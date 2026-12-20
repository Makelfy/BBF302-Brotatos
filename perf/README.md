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

- Event search: Q-08 `list_events_with_tickets_left` (the app's search/filter page;
  a full FR-01 keyword/category/date/price search is not in the code yet).
- Organizer sales dashboard: Q-06 `sales_dashboard(organizer_id)`, plus the admin view
  `sales_dashboard(None)`.
- Extra: Furkan's Q-03 and Q-10.

## Findings (20 December 2026, PostgreSQL 16, see NFR07_RESULTS.md)

- Event search (Q-08): about 30 ms. Passes.
- Organizer sales dashboard for one organizer: 66–89 ms across runs. Passes.
- Q-03 about 130 ms and Q-10 74–77 ms. Pass.
- **Admin view of the sales dashboard (all organizers): about 1,800 ms. Fails.** The cause
  is the nested query `oc.rate > (SELECT avg(o2.rate) FROM occupancy o2 WHERE
  o2.organizer_id = oc.organizer_id)`: it runs once per result row (12,000 times),
  each time scanning the 5,000-row `occupancy` CTE. Computing the organizer average once
  with a window function in the `occupancy` CTE,
  `avg(sum(s.sold)::numeric / NULLIF(sum(s.quota), 0)) OVER (PARTITION BY e.organizer_id) AS org_avg`,
  and comparing `oc.rate > oc.org_avg` returns exactly the same 12,000 rows in about
  74 ms. This is Nagehan's query, so it is left unchanged here and suggested to her.
- The NFR-07 indexes change these timings by about 10% or less: at this volume every
  measured query aggregates whole tables (all ticket categories or all tickets) before
  filtering, so PostgreSQL chooses sequential scans. The indexes still matter for
  single-event and single-organizer lookups (event detail, organizer pages, deleting a
  category or venue checks `event.category_id` / `event.venue_id`).
- These are local measurements (warm cache); absolute times on the shared Neon database
  may differ.
- The 10x data is generated with SQL instead of running the team seeders with a scale
  factor (the proposal's wording), so no member's seeder had to change.
