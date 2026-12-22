CREATE TABLE IF NOT EXISTS event (
    event_id        INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    organizer_id    INT          NOT NULL REFERENCES organizer_profile (organizer_id) ON DELETE RESTRICT,
    venue_id        INT          NOT NULL REFERENCES venue (venue_id)                 ON DELETE RESTRICT,
    category_id     INT          NOT NULL REFERENCES category (category_id)           ON DELETE RESTRICT,
    title           VARCHAR(150) NOT NULL,
    description     TEXT,
    start_datetime  TIMESTAMPTZ  NOT NULL,
    end_datetime    TIMESTAMPTZ  NOT NULL,
    status          VARCHAR(20)  NOT NULL DEFAULT 'draft',
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),

    CONSTRAINT event_status_chk      CHECK (status IN ('draft', 'published', 'cancelled', 'completed')),
    CONSTRAINT event_dates_chk       CHECK (end_datetime > start_datetime),
    CONSTRAINT event_dates_finite    CHECK (isfinite(start_datetime) AND isfinite(end_datetime)),
    CONSTRAINT event_title_not_blank CHECK (length(trim(title)) > 0)
);

-- NFR-07 (Mehmet Furkan Unutan): PostgreSQL does not index foreign keys automatically.
-- These back the event search/list filters (Q-08), the organizer sales dashboard (Q-06)
-- and the category statistics (Q-03).
CREATE INDEX IF NOT EXISTS event_category_idx  ON event (category_id);
CREATE INDEX IF NOT EXISTS event_venue_idx     ON event (venue_id);
CREATE INDEX IF NOT EXISTS event_organizer_idx ON event (organizer_id);
CREATE INDEX IF NOT EXISTS event_published_start_idx ON event (start_datetime) WHERE status = 'published';

ALTER TABLE event DROP CONSTRAINT IF EXISTS event_dates_finite;
ALTER TABLE event ADD CONSTRAINT event_dates_finite
    CHECK (isfinite(start_datetime) AND isfinite(end_datetime));

-- No double booking: two published events cannot overlap at the same venue. One may start
-- when the other ends. Drafts may overlap (they are only plans); publishing then fails.
-- int4range(venue_id, venue_id, '[]') means "the same venue" without an extra extension.
-- If old data overlaps, run: python -m seed.fix_overlaps --apply
ALTER TABLE event DROP CONSTRAINT IF EXISTS event_venue_no_overlap;
ALTER TABLE event ADD CONSTRAINT event_venue_no_overlap
    EXCLUDE USING gist (
        int4range(venue_id, venue_id, '[]')     WITH &&,
        tstzrange(start_datetime, end_datetime) WITH &&
    ) WHERE (status = 'published');
