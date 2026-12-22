-- Rules that a CHECK cannot express, because they compare a row with other rows or
-- with its own old values. db.py and init.sql run this file after all tables.
-- It can be run again at any time: functions are replaced, triggers are recreated.
--
-- The application checks the same rules first, to show a helpful message. The triggers
-- make sure that no other path (a script, psql, a forgotten check) can break them.
-- Every violation is raised as check_violation (23514) with the rule's name as the
-- constraint name, so Python sees psycopg.errors.CheckViolation.
--
-- Lock order: event -> venue -> ticket_category -> ticket_order -> ticket, the same as
-- in crud/. Two transactions that change the same event, category or order wait for
-- each other, so a rule cannot be broken by running two changes at the same time.

-- ------------------------------------------------------------- helpers ------

CREATE OR REPLACE FUNCTION rule_violation(rule TEXT, message TEXT) RETURNS VOID
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '%', message USING ERRCODE = 'check_violation', CONSTRAINT = rule;
END $$;

-- Always refuses. Arguments: rule name, message. The trigger's WHEN clause decides when.
CREATE OR REPLACE FUNCTION forbid() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM rule_violation(TG_ARGV[0], TG_ARGV[1]);
    RETURN NULL;
END $$;

-- ------------------------------------------------- allowed status changes ---

-- Arguments: the allowed changes, written as 'old>new'.
CREATE OR REPLACE FUNCTION check_status_flow() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (OLD.status || '>' || NEW.status) = ANY (TG_ARGV) THEN
        PERFORM rule_violation(TG_TABLE_NAME || '_status_flow',
            format('%s: status cannot change from %s to %s', TG_TABLE_NAME, OLD.status, NEW.status));
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER event_status_flow BEFORE UPDATE OF status ON event
    FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION check_status_flow(
        'draft>published', 'draft>cancelled', 'published>cancelled', 'published>completed');

CREATE OR REPLACE TRIGGER ticket_order_status_flow BEFORE UPDATE OF status ON ticket_order
    FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION check_status_flow('pending>paid', 'pending>cancelled', 'paid>refunded');

CREATE OR REPLACE TRIGGER ticket_status_flow BEFORE UPDATE OF status ON ticket
    FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION check_status_flow('valid>used', 'valid>cancelled');

CREATE OR REPLACE TRIGGER organizer_profile_status_flow BEFORE UPDATE OF status ON organizer_profile
    FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION check_status_flow(
        'pending>verified', 'pending>rejected', 'rejected>verified',
        'verified>suspended', 'suspended>verified');

-- --------------------------------------------------- users and organizers ---

-- Only an admin can decide on an application.
CREATE OR REPLACE FUNCTION check_decider_is_admin() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    decider INT;
BEGIN
    FOREACH decider IN ARRAY ARRAY[
        CASE WHEN TG_OP = 'INSERT' OR NEW.verified_by IS DISTINCT FROM OLD.verified_by THEN NEW.verified_by END,
        CASE WHEN TG_OP = 'INSERT' OR NEW.rejected_by IS DISTINCT FROM OLD.rejected_by THEN NEW.rejected_by END]
    LOOP
        IF decider IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM users WHERE user_id = decider AND role = 'admin') THEN
            PERFORM rule_violation('organizer_profile_decider_admin', 'only an admin can verify or reject an organizer');
        END IF;
    END LOOP;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER organizer_profile_decider_admin
    BEFORE INSERT OR UPDATE OF verified_by, rejected_by ON organizer_profile
    FOR EACH ROW EXECUTE FUNCTION check_decider_is_admin();

-- The role 'organizer' is given only to a user whose profile is verified.
CREATE OR REPLACE FUNCTION check_organizer_role() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM organizer_profile
                   WHERE organizer_id = NEW.user_id AND status = 'verified') THEN
        PERFORM rule_violation('users_organizer_verified', 'the role organizer needs a verified organizer profile');
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER users_organizer_verified BEFORE UPDATE OF role ON users
    FOR EACH ROW WHEN (NEW.role = 'organizer' AND OLD.role <> 'organizer')
    EXECUTE FUNCTION check_organizer_role();

-- A pending or rejected applicant has no public page, so nobody can follow them.
CREATE OR REPLACE FUNCTION check_follow() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM organizer_profile
               WHERE organizer_id = NEW.organizer_id AND status IN ('pending', 'rejected')) THEN
        PERFORM rule_violation('follow_organizer_approved', 'only an approved organizer can be followed');
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER follow_organizer_approved BEFORE INSERT OR UPDATE OF organizer_id ON follow
    FOR EACH ROW EXECUTE FUNCTION check_follow();

-- A draft is visible only to its organizer, so nobody can save it.
CREATE OR REPLACE FUNCTION check_favorite() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM event WHERE event_id = NEW.event_id AND status = 'draft') THEN
        PERFORM rule_violation('favorite_event_public', 'a draft event cannot be saved as a favorite');
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER favorite_event_public BEFORE INSERT OR UPDATE OF event_id ON favorite
    FOR EACH ROW EXECUTE FUNCTION check_favorite();

-- --------------------------------------------------------------- events -----

-- Creating and publishing need a verified organizer; only an ended event is completed.
CREATE OR REPLACE FUNCTION check_event() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF (TG_OP = 'INSERT' OR NEW.organizer_id <> OLD.organizer_id
        OR (NEW.status = 'published' AND OLD.status <> 'published')) THEN
        -- FOR SHARE: a suspension at the same moment waits, or is seen here.
        PERFORM 1 FROM organizer_profile
        WHERE organizer_id = NEW.organizer_id AND status = 'verified' FOR SHARE;
        IF NOT FOUND THEN
            PERFORM rule_violation('event_organizer_verified', 'an event needs a verified organizer');
        END IF;
    END IF;
    IF NEW.status = 'completed' AND NEW.end_datetime > now() THEN
        PERFORM rule_violation('event_completed_after_end', 'an event is completed only after it has ended');
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER event_rules
    BEFORE INSERT OR UPDATE OF organizer_id, status, end_datetime ON event
    FOR EACH ROW EXECUTE FUNCTION check_event();

-- The quotas of an event fit into its venue, and ticket sales end before it starts.
CREATE OR REPLACE FUNCTION assert_event_tickets(p_event_id INT) RETURNS VOID
LANGUAGE plpgsql AS $$
DECLARE
    ev RECORD;
    total_quota BIGINT;
    last_sale TIMESTAMPTZ;
BEGIN
    -- Two changes of the same event or venue wait for each other here.
    SELECT e.start_datetime, v.capacity INTO ev
    FROM event e JOIN venue v ON v.venue_id = e.venue_id
    WHERE e.event_id = p_event_id
    FOR NO KEY UPDATE OF e FOR SHARE OF v;

    SELECT sum(quota), max(sales_end) INTO total_quota, last_sale
    FROM ticket_category WHERE event_id = p_event_id;

    IF total_quota > ev.capacity THEN
        PERFORM rule_violation('ticket_category_venue_capacity',
            format('total ticket quota %s is above the venue capacity %s', total_quota, ev.capacity));
    END IF;
    IF last_sale > ev.start_datetime THEN
        PERFORM rule_violation('ticket_category_sales_before_event', 'ticket sales must end before the event starts');
    END IF;
END $$;

CREATE OR REPLACE FUNCTION check_ticket_category() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    taken BIGINT;
BEGIN
    PERFORM assert_event_tickets(NEW.event_id);
    IF TG_OP = 'UPDATE' AND NEW.quota < OLD.quota THEN
        SELECT count(*) INTO taken FROM ticket
        WHERE ticket_category_id = NEW.ticket_category_id AND status <> 'cancelled';
        IF taken > NEW.quota THEN
            PERFORM rule_violation('ticket_quota', format('%s tickets are taken, the quota cannot be %s', taken, NEW.quota));
        END IF;
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER ticket_category_rules
    AFTER INSERT OR UPDATE OF quota, sales_end ON ticket_category
    FOR EACH ROW EXECUTE FUNCTION check_ticket_category();

CREATE OR REPLACE TRIGGER ticket_category_event_fixed BEFORE UPDATE OF event_id ON ticket_category
    FOR EACH ROW WHEN (OLD.event_id <> NEW.event_id)
    EXECUTE FUNCTION forbid('ticket_category_event_fixed', 'a ticket category cannot move to another event');

CREATE OR REPLACE FUNCTION check_event_move() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM assert_event_tickets(NEW.event_id);
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER event_move_rules AFTER UPDATE OF venue_id, start_datetime ON event
    FOR EACH ROW EXECUTE FUNCTION check_event_move();

-- A venue cannot become smaller than the quotas of its upcoming events.
CREATE OR REPLACE FUNCTION check_venue_capacity() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM event e JOIN ticket_category tc ON tc.event_id = e.event_id
               WHERE e.venue_id = NEW.venue_id
                 AND e.status IN ('draft', 'published') AND e.start_datetime > now()
               GROUP BY e.event_id HAVING sum(tc.quota) > NEW.capacity) THEN
        PERFORM rule_violation('venue_capacity_upcoming', 'the capacity is below the ticket quota of an upcoming event');
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER venue_capacity_upcoming AFTER UPDATE OF capacity ON venue
    FOR EACH ROW WHEN (NEW.capacity < OLD.capacity)
    EXECUTE FUNCTION check_venue_capacity();

-- ---------------------------------------------------- orders and tickets ----

-- An unpaid order holds its seats for 15 minutes (HOLD_MINUTES in crud/ticket_order.py).
CREATE OR REPLACE TRIGGER ticket_order_payment_time BEFORE UPDATE OF status ON ticket_order
    FOR EACH ROW WHEN (OLD.status = 'pending' AND NEW.status = 'paid'
                       AND OLD.created_at <= now() - INTERVAL '15 minutes')
    EXECUTE FUNCTION forbid('ticket_order_payment_time', 'the 15 minutes for the payment are over');

CREATE OR REPLACE TRIGGER ticket_order_user_fixed BEFORE UPDATE OF user_id ON ticket_order
    FOR EACH ROW WHEN (OLD.user_id <> NEW.user_id)
    EXECUTE FUNCTION forbid('ticket_order_user_fixed', 'an order cannot move to another user');

-- Paid, refunded and cancelled orders are records of a sale and are kept.
CREATE OR REPLACE TRIGGER ticket_order_delete_pending BEFORE DELETE ON ticket_order
    FOR EACH ROW WHEN (OLD.status <> 'pending')
    EXECUTE FUNCTION forbid('ticket_order_delete_pending', 'only an unpaid order can be deleted');

-- A refund or cancellation cancels the order's tickets, so their seats are free again.
-- A used ticket keeps its check-in record.
CREATE OR REPLACE FUNCTION cancel_order_tickets() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE ticket SET status = 'cancelled' WHERE order_id = NEW.order_id AND status = 'valid';
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER ticket_order_cancels_tickets AFTER UPDATE OF status ON ticket_order
    FOR EACH ROW WHEN (NEW.status IN ('refunded', 'cancelled') AND OLD.status <> NEW.status)
    EXECUTE FUNCTION cancel_order_tickets();

-- New tickets: free seats in the category, one event per order, at most 10 per order.
-- New and changed tickets: the status fits the status of the order.
CREATE OR REPLACE FUNCTION check_ticket() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    category RECORD;
    order_status TEXT;
    taken BIGINT;
BEGIN
    IF TG_OP = 'INSERT' THEN
        -- Locks the category: two buyers of the last seat wait for each other.
        SELECT event_id, quota INTO category FROM ticket_category
        WHERE ticket_category_id = NEW.ticket_category_id FOR NO KEY UPDATE;

        SELECT count(*) INTO taken FROM ticket
        WHERE ticket_category_id = NEW.ticket_category_id AND status <> 'cancelled';
        IF NEW.status <> 'cancelled' AND taken >= category.quota THEN
            PERFORM rule_violation('ticket_quota', format('all %s tickets of this category are taken', category.quota));
        END IF;

        -- Different categories have different locks. Serialize additions to the
        -- same order before reading its tickets, including the one-event check.
        PERFORM 1 FROM ticket_order WHERE order_id = NEW.order_id FOR NO KEY UPDATE;

        IF EXISTS (SELECT 1 FROM ticket t
                   JOIN ticket_category tc ON tc.ticket_category_id = t.ticket_category_id
                   WHERE t.order_id = NEW.order_id AND tc.event_id <> category.event_id) THEN
            PERFORM rule_violation('ticket_order_one_event', 'all tickets of an order are for the same event');
        END IF;

        IF (SELECT count(*) FROM ticket WHERE order_id = NEW.order_id) >= 10 THEN
            PERFORM rule_violation('ticket_order_max_tickets', 'an order has at most 10 tickets');
        END IF;
    END IF;

    SELECT status INTO order_status FROM ticket_order WHERE order_id = NEW.order_id;
    IF (NEW.status = 'used' AND order_status <> 'paid')
       OR (NEW.status = 'valid' AND order_status NOT IN ('pending', 'paid'))
       OR (NEW.status = 'cancelled' AND order_status NOT IN ('refunded', 'cancelled')) THEN
        PERFORM rule_violation('ticket_matches_order',
            format('a ticket cannot be %s while its order is %s', NEW.status, order_status));
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER ticket_rules BEFORE INSERT OR UPDATE OF status ON ticket
    FOR EACH ROW EXECUTE FUNCTION check_ticket();

-- What was bought does not change later; only the attendee name and the status do.
CREATE OR REPLACE TRIGGER ticket_purchase_fixed
    BEFORE UPDATE OF order_id, ticket_category_id, ticket_code, price_paid ON ticket
    FOR EACH ROW WHEN ((OLD.order_id, OLD.ticket_category_id, OLD.ticket_code, OLD.price_paid)
                       IS DISTINCT FROM (NEW.order_id, NEW.ticket_category_id, NEW.ticket_code, NEW.price_paid))
    EXECUTE FUNCTION forbid('ticket_purchase_fixed', 'order, category, code and price of a sold ticket cannot change');

-- When an order is deleted, its row is already gone here, so ON DELETE CASCADE works.
CREATE OR REPLACE FUNCTION check_ticket_delete() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM ticket_order WHERE order_id = OLD.order_id AND status <> 'pending') THEN
        PERFORM rule_violation('ticket_delete_pending', 'only tickets of an unpaid order can be deleted');
    END IF;
    RETURN OLD;
END $$;

CREATE OR REPLACE TRIGGER ticket_delete_pending BEFORE DELETE ON ticket
    FOR EACH ROW EXECUTE FUNCTION check_ticket_delete();

-- An order has at least one ticket (1..N in the ER diagram). Checked at COMMIT, because
-- the order row must exist before its tickets can be added.
CREATE OR REPLACE FUNCTION check_order_has_ticket() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    checked_order INT := CASE WHEN TG_OP = 'DELETE' THEN OLD.order_id ELSE NEW.order_id END;
BEGIN
    IF EXISTS (SELECT 1 FROM ticket_order WHERE order_id = checked_order)
       AND NOT EXISTS (SELECT 1 FROM ticket WHERE order_id = checked_order) THEN
        PERFORM rule_violation('ticket_order_has_ticket', 'an order needs at least one ticket');
    END IF;
    RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS ticket_order_has_ticket ON ticket_order;
CREATE CONSTRAINT TRIGGER ticket_order_has_ticket AFTER INSERT ON ticket_order
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_order_has_ticket();

DROP TRIGGER IF EXISTS ticket_last_of_order ON ticket;
CREATE CONSTRAINT TRIGGER ticket_last_of_order AFTER DELETE ON ticket
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_order_has_ticket();
