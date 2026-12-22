CREATE TABLE IF NOT EXISTS organizer_profile (
    organizer_id   INT          PRIMARY KEY REFERENCES users (user_id) ON DELETE CASCADE,
    display_name   VARCHAR(100) NOT NULL,
    bio            TEXT,
    contact_email  VARCHAR(255),
    website        VARCHAR(255),
    status         VARCHAR(20)  NOT NULL DEFAULT 'pending',
    applied_at     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    verified_at    TIMESTAMPTZ,
    verified_by    INT          REFERENCES users (user_id) ON DELETE SET NULL,
    rejected_at      TIMESTAMPTZ,
    rejected_by      INT        REFERENCES users (user_id) ON DELETE SET NULL,
    rejection_reason VARCHAR(500),

    CONSTRAINT organizer_profile_status_chk     CHECK (status IN ('pending', 'verified', 'suspended', 'rejected')),
    CONSTRAINT organizer_profile_name_not_blank CHECK (length(trim(display_name)) > 0),
    CONSTRAINT organizer_profile_email_format   CHECK (contact_email ~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$'),
    CONSTRAINT organizer_profile_rejected_chk   CHECK (status <> 'rejected' OR rejected_at IS NOT NULL),
    -- a verified (or later suspended) profile has a verification time, the others do not.
    CONSTRAINT organizer_profile_website_format
        CHECK (website ~* '^https?://[^[:space:]]+$'),
    CONSTRAINT organizer_profile_verified_chk
        CHECK ((status IN ('verified', 'suspended')) = (verified_at IS NOT NULL)),
    CONSTRAINT organizer_profile_pending_chk
        CHECK (status <> 'pending' OR rejected_at IS NULL),
    CONSTRAINT organizer_profile_decision_chk
        CHECK ((verified_by IS NULL OR verified_at IS NOT NULL)
           AND (rejected_by IS NULL OR rejected_at IS NOT NULL)
           AND (rejection_reason IS NULL OR rejected_at IS NOT NULL)),
    CONSTRAINT organizer_profile_dates_chk
        CHECK (verified_at >= applied_at AND rejected_at >= applied_at),
    CONSTRAINT organizer_profile_not_self
        CHECK (verified_by <> organizer_id AND rejected_by <> organizer_id)
);

-- FR-07 rejection (M4): brings an existing database up to date (db.py / init.sql).
-- rejected_at / rejected_by / rejection_reason stay filled if an admin approves the
-- organizer later, so the earlier decision is kept.
ALTER TABLE organizer_profile ADD COLUMN IF NOT EXISTS rejected_at TIMESTAMPTZ;
ALTER TABLE organizer_profile ADD COLUMN IF NOT EXISTS rejected_by INT REFERENCES users (user_id) ON DELETE SET NULL;
ALTER TABLE organizer_profile ADD COLUMN IF NOT EXISTS rejection_reason VARCHAR(500);
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_status_chk;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_status_chk
    CHECK (status IN ('pending', 'verified', 'suspended', 'rejected'));
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_rejected_chk;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_rejected_chk
    CHECK (status <> 'rejected' OR rejected_at IS NOT NULL);
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_email_format;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_email_format
    CHECK (contact_email ~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$');
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_website_format;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_website_format
    CHECK (website ~* '^https?://[^[:space:]]+$');
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_verified_chk;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_verified_chk
    CHECK ((status IN ('verified', 'suspended')) = (verified_at IS NOT NULL));
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_pending_chk;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_pending_chk
    CHECK (status <> 'pending' OR rejected_at IS NULL);
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_decision_chk;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_decision_chk
    CHECK ((verified_by IS NULL OR verified_at IS NOT NULL)
           AND (rejected_by IS NULL OR rejected_at IS NOT NULL)
           AND (rejection_reason IS NULL OR rejected_at IS NOT NULL));
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_dates_chk;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_dates_chk
    CHECK (verified_at >= applied_at AND rejected_at >= applied_at);
ALTER TABLE organizer_profile DROP CONSTRAINT IF EXISTS organizer_profile_not_self;
ALTER TABLE organizer_profile ADD CONSTRAINT organizer_profile_not_self
    CHECK (verified_by <> organizer_id AND rejected_by <> organizer_id);
