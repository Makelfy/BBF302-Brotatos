-- ticket_order — Muhammed Nusret Yavuz (FR-04 bilet satın alma, FR-05 siparişlerim / iade)
-- Sipariş toplamı saklanmaz: SUM(ticket.price_paid) ile hesaplanır.
-- users.user_id ON DELETE RESTRICT: siparişi olan kullanıcı silinmez, pasifleştirilir.
CREATE TABLE IF NOT EXISTS ticket_order (
    order_id        INT          GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id         INT          NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    status          VARCHAR(20)  NOT NULL DEFAULT 'pending',
    payment_method  VARCHAR(20),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    paid_at         TIMESTAMPTZ,
    refunded_at     TIMESTAMPTZ,

    CONSTRAINT ticket_order_status_chk   CHECK (status IN ('pending', 'paid', 'refunded', 'cancelled')),
    CONSTRAINT ticket_order_payment_chk  CHECK (payment_method IN ('credit_card', 'debit_card', 'wallet')),
    -- iki yönlü: ödenmiş (ve sonra iade edilmiş) siparişte ödeme zamanı ve yöntemi var, diğerlerinde yok.
    CONSTRAINT ticket_order_paid_chk     CHECK ((status IN ('paid', 'refunded')) = (paid_at IS NOT NULL)),
    CONSTRAINT ticket_order_method_chk   CHECK ((payment_method IS NOT NULL) = (paid_at IS NOT NULL)),
    -- iki yönlü: iade zamanı sadece iade edilen siparişte var.
    CONSTRAINT ticket_order_refunded_chk CHECK ((status = 'refunded') = (refunded_at IS NOT NULL)),
    CONSTRAINT ticket_order_dates_chk    CHECK (paid_at >= created_at AND refunded_at >= paid_at)
);

-- eski tek yönlü kısıtlar varsa yenileriyle değiştirilir (db.py / init.sql mevcut veritabanını günceller).
ALTER TABLE ticket_order DROP CONSTRAINT IF EXISTS ticket_order_paid_chk;
ALTER TABLE ticket_order ADD CONSTRAINT ticket_order_paid_chk
    CHECK ((status IN ('paid', 'refunded')) = (paid_at IS NOT NULL));
ALTER TABLE ticket_order DROP CONSTRAINT IF EXISTS ticket_order_method_chk;
ALTER TABLE ticket_order ADD CONSTRAINT ticket_order_method_chk
    CHECK ((payment_method IS NOT NULL) = (paid_at IS NOT NULL));
ALTER TABLE ticket_order DROP CONSTRAINT IF EXISTS ticket_order_refunded_chk;
ALTER TABLE ticket_order ADD CONSTRAINT ticket_order_refunded_chk
    CHECK ((status = 'refunded') = (refunded_at IS NOT NULL));
ALTER TABLE ticket_order DROP CONSTRAINT IF EXISTS ticket_order_dates_chk;
ALTER TABLE ticket_order ADD CONSTRAINT ticket_order_dates_chk
    CHECK (paid_at >= created_at AND refunded_at >= paid_at);

-- "Siparişlerim" sayfası kullanıcıya göre arar.
CREATE INDEX IF NOT EXISTS ticket_order_user_idx ON ticket_order (user_id);

-- 15 dakika içinde ödenmeyen siparişler bu indeksle bulunur (cancel_expired_orders).
CREATE INDEX IF NOT EXISTS ticket_order_pending_idx ON ticket_order (created_at) WHERE status = 'pending';
