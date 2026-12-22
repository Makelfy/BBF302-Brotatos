CREATE TABLE  IF NOT EXISTS users (
    user_id       INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email          VARCHAR(255) NOT NULL UNIQUE,
    password_hash  VARCHAR(255) NOT NULL,
    full_name      VARCHAR(100) NOT NULL,
    phone          VARCHAR(20),
    role           VARCHAR(20)  NOT NULL DEFAULT 'user',
    is_active      BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT now(),

    CONSTRAINT users_role_chk      CHECK (role IN ('user', 'organizer', 'admin')),
    CONSTRAINT users_email_lower   CHECK (email = lower(email)),
    CONSTRAINT users_email_format  CHECK (email ~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$'),
    CONSTRAINT users_phone_format  CHECK (phone ~ '^[+]?[0-9][0-9 ()-]{6,18}$'),
    CONSTRAINT users_password_not_blank CHECK (length(password_hash) > 0),
    CONSTRAINT users_name_not_blank CHECK (length(trim(full_name)) > 0)
);

-- Brings an existing database up to date (db.py / init.sql).
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_email_format;
ALTER TABLE users ADD CONSTRAINT users_email_format
    CHECK (email ~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$');
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_phone_format;
ALTER TABLE users ADD CONSTRAINT users_phone_format
    CHECK (phone ~ '^[+]?[0-9][0-9 ()-]{6,18}$');
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_password_not_blank;
ALTER TABLE users ADD CONSTRAINT users_password_not_blank
    CHECK (length(password_hash) > 0);
