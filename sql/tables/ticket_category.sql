CREATE TABLE IF NOT EXISTS ticket_category (
    ticket_category_id  INT            GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id            INT            NOT NULL REFERENCES event (event_id) ON DELETE CASCADE,
    name                VARCHAR(50)    NOT NULL,
    price               NUMERIC(10,2)  NOT NULL,
    quota               INT            NOT NULL,
    sales_start         TIMESTAMPTZ    NOT NULL,
    sales_end           TIMESTAMPTZ    NOT NULL,

    CONSTRAINT ticket_category_price_chk      CHECK (price >= 0),
    CONSTRAINT ticket_category_quota_chk      CHECK (quota > 0),
    CONSTRAINT ticket_category_sales_chk      CHECK (sales_end > sales_start),
    CONSTRAINT ticket_category_sales_finite   CHECK (isfinite(sales_start) AND isfinite(sales_end)),
    CONSTRAINT ticket_category_name_not_blank CHECK (length(trim(name)) > 0)
);

ALTER TABLE ticket_category DROP CONSTRAINT IF EXISTS ticket_category_sales_finite;
ALTER TABLE ticket_category ADD CONSTRAINT ticket_category_sales_finite
    CHECK (isfinite(sales_start) AND isfinite(sales_end));

-- One category per event and name, whatever the letter case ("VIP" = "vip"). event_id is the
-- first column, so this index also finds the categories of an event (NFR-07).
ALTER TABLE ticket_category DROP CONSTRAINT IF EXISTS ticket_category_event_name_uq;
CREATE UNIQUE INDEX IF NOT EXISTS ticket_category_event_name_lower_uq ON ticket_category (
    event_id, lower(translate(name, 'Iİı', 'iii') COLLATE "tr-TR-x-icu"));
