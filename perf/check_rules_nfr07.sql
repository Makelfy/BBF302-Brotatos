-- NFR-07: count the rows of the 10x data that break a rule between tables or dates.
-- Run on the perf database after `python -m perf.scale_nfr07`; every count must be 0:
--     psql postgresql://.../brotatos_perf -f perf/check_rules_nfr07.sql
-- Rule 7 looks at the age of pending orders, so run it within 5 minutes of the load.
WITH cat AS (
    SELECT tc.*, e.start_datetime,
           (SELECT count(*) FROM ticket t
            WHERE t.ticket_category_id = tc.ticket_category_id AND t.status <> 'cancelled') AS sold
    FROM ticket_category tc JOIN event e USING (event_id)
),
ord AS (
    SELECT o.*, count(t.ticket_id) AS tickets, count(DISTINCT tc.event_id) AS events,
           min(tc.event_id) AS event_id
    FROM ticket_order o
    LEFT JOIN ticket t USING (order_id)
    LEFT JOIN ticket_category tc USING (ticket_category_id)
    GROUP BY o.order_id
),
tick AS (
    SELECT t.*, o.status AS order_status, e.start_datetime
    FROM ticket t
    JOIN ticket_order o USING (order_id)
    JOIN ticket_category tc USING (ticket_category_id)
    JOIN event e USING (event_id)
)
SELECT '1 events overlap at a venue' AS rule, count(*) AS violations
FROM event a JOIN event b ON b.venue_id = a.venue_id AND b.event_id > a.event_id
 AND tstzrange(a.start_datetime, a.end_datetime) && tstzrange(b.start_datetime, b.end_datetime)
WHERE a.status IN ('published', 'completed') AND b.status IN ('published', 'completed')
UNION ALL
SELECT '2 quotas above the venue capacity', count(*)
FROM (SELECT 1 FROM event e JOIN venue v USING (venue_id) JOIN ticket_category tc USING (event_id)
      GROUP BY e.event_id, v.capacity HAVING sum(tc.quota) > v.capacity) AS x
UNION ALL
SELECT '3 sales end after the event starts', count(*) FROM cat WHERE sales_end > start_datetime
UNION ALL
SELECT '4 more tickets than the quota', count(*) FROM cat WHERE sold > quota
UNION ALL
SELECT '5 order without 1-10 tickets of one event', count(*)
FROM ord WHERE tickets NOT BETWEEN 1 AND 10 OR events <> 1
UNION ALL
SELECT '6 ticket status does not fit the order', count(*)
FROM tick
WHERE (status = 'used' AND (order_status <> 'paid' OR start_datetime > now()))
   OR (status = 'cancelled') <> (order_status IN ('refunded', 'cancelled'))
UNION ALL
SELECT '7 pending order expired or not for an upcoming event', count(*)
FROM ord o JOIN event e USING (event_id)
WHERE o.status = 'pending'
  AND (o.created_at <= now() - interval '15 minutes'
       OR e.status <> 'published' OR e.start_datetime <= now())
UNION ALL
SELECT '8 event status does not fit its dates or organizer', count(*)
FROM event e JOIN organizer_profile op USING (organizer_id)
WHERE (e.status = 'completed' AND e.end_datetime >= now())
   OR (e.status = 'published' AND (e.end_datetime < now() OR op.status <> 'verified'))
UNION ALL
SELECT '9a order dates out of order', count(*)
FROM ord o JOIN event e USING (event_id)
WHERE o.paid_at < o.created_at OR o.refunded_at < o.paid_at
   OR greatest(o.created_at, o.paid_at, o.refunded_at) > now()
   OR o.created_at >= e.start_datetime
UNION ALL
SELECT '9b organizer verification wrong', count(*)
FROM organizer_profile op LEFT JOIN users a ON a.user_id = op.verified_by
WHERE op.verified_at < op.applied_at
   OR (op.status = 'verified' AND op.verified_at IS NULL)
   OR (op.verified_by IS NOT NULL AND a.role <> 'admin')
UNION ALL
SELECT 'A favorite of a draft event', count(*)
FROM favorite f JOIN event e USING (event_id) WHERE e.status = 'draft'
UNION ALL
SELECT 'B ticket code is not 8-16 letters or digits', count(*)
FROM ticket WHERE ticket_code !~ '^[0-9A-Za-z]{8,16}$'
ORDER BY rule;
