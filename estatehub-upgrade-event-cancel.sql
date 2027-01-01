-- EstateHub upgrade for an EXISTING database (new installs get all this from database/estatehub.sql).
-- Run BEFORE deploying the new code:  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f estatehub-upgrade-event-cancel.sql
BEGIN;
ALTER TABLE events ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMP;
ALTER TABLE events ADD COLUMN IF NOT EXISTS cancelled_by INT;

CREATE OR REPLACE FUNCTION fn_events_list(
    p_society_id INT, p_search TEXT DEFAULT NULL, p_status VARCHAR DEFAULT NULL
)
RETURNS TABLE (
    id INT, title VARCHAR(200), description TEXT, event_date DATE, event_time VARCHAR(20),
    venue VARCHAR(200), open_to VARCHAR(20), account_id INT,
    ticket_name VARCHAR(20), ticket_price NUMERIC(10,2),
    ticket_name2 VARCHAR(20), ticket_price2 NUMERIC(10,2),
    created_at TIMESTAMP
)
LANGUAGE plpgsql STABLE AS $$
BEGIN
    RETURN QUERY
    SELECT
        e.id::INT, e.title::VARCHAR(200), e.description::TEXT, e.event_date::DATE,
        e.event_time::VARCHAR(20), e.venue::VARCHAR(200), e.open_to::VARCHAR(20),
        e.account_id::INT,
        e.ticket_name::VARCHAR(20), e.ticket_price::NUMERIC(10,2),
        e.ticket_name2::VARCHAR(20), e.ticket_price2::NUMERIC(10,2),
        e.created_at::TIMESTAMP
    FROM events e
    WHERE e.society_id = p_society_id
      AND (p_search IS NULL OR e.title ILIKE '%'||p_search||'%')
      AND e.event_date >= CURRENT_DATE
      AND e.cancelled_at IS NULL
    ORDER BY e.event_date ASC;
END;
$$;

CREATE OR REPLACE FUNCTION fn_cancel_event(p_event_id INT, p_society_id INT, p_user_id INT)
RETURNS TABLE (ok BOOLEAN, msg TEXT, buyer_ids INT[])
LANGUAGE plpgsql AS $$
DECLARE
    v_event    events%ROWTYPE;
    v_receipts TEXT;
    v_buyers   INT[];
BEGIN
    SELECT * INTO v_event FROM events e WHERE e.id = p_event_id AND e.society_id = p_society_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN QUERY SELECT FALSE, 'Event not found'::TEXT, NULL::INT[]; RETURN;
    END IF;
    IF v_event.cancelled_at IS NOT NULL THEN
        RETURN QUERY SELECT FALSE, 'This event is already cancelled'::TEXT, NULL::INT[]; RETURN;
    END IF;
    IF v_event.event_date < fn_today_ist() THEN
        RETURN QUERY SELECT FALSE, 'A past event cannot be cancelled'::TEXT, NULL::INT[]; RETURN;
    END IF;

    SELECT array_agg(DISTINCT t.user_id) INTO v_buyers
      FROM event_tickets t WHERE t.event_id = p_event_id AND t.status <> 'cancelled';
    SELECT string_agg(COALESCE(r.receipt_number, 'id ' || r.id) || ' (' || r.status || ')', ', ' ORDER BY r.id)
      INTO v_receipts
      FROM receipts r
     WHERE r.society_id = p_society_id AND r.status <> 'cancelled'
       AND r.id IN (SELECT t.receipt_id FROM event_tickets t WHERE t.event_id = p_event_id);

    UPDATE events SET cancelled_at = NOW(), cancelled_by = p_user_id WHERE id = p_event_id;
    UPDATE event_ticket_items i SET status = 'cancelled'
     WHERE i.status <> 'used'
       AND i.event_ticket_id IN (SELECT t.id FROM event_tickets t WHERE t.event_id = p_event_id);
    UPDATE event_tickets SET status = 'cancelled' WHERE event_id = p_event_id;

    RETURN QUERY SELECT TRUE,
        'Event cancelled.' || COALESCE(' Refund / cancel these receipts: ' || v_receipts, ''), v_buyers;
END;
$$;

CREATE OR REPLACE FUNCTION fn_trg_event_ticket_not_cancelled()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    -- FOR SHARE: a sale racing a cancellation waits for it, then is refused.
    DECLARE v_cancelled TIMESTAMP;
    BEGIN
        SELECT e.cancelled_at INTO v_cancelled FROM events e WHERE e.id = NEW.event_id FOR SHARE;
        IF v_cancelled IS NOT NULL THEN RAISE EXCEPTION 'This event has been cancelled'; END IF;
    END;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_event_ticket_not_cancelled ON event_tickets;
CREATE TRIGGER trg_event_ticket_not_cancelled BEFORE INSERT ON event_tickets
    FOR EACH ROW EXECUTE FUNCTION fn_trg_event_ticket_not_cancelled();

CREATE OR REPLACE FUNCTION fn_trg_receipt_confirm_activate_tickets()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status = 'confirmed' AND OLD.status = 'pending' THEN
        -- A receipt confirmed after the event was cancelled must not revive its tickets.
        UPDATE event_tickets SET status = 'active' WHERE receipt_id = NEW.id AND status <> 'cancelled';
        UPDATE event_ticket_items SET status = 'active'
        WHERE status <> 'cancelled'
          AND event_ticket_id IN (SELECT id FROM event_tickets WHERE receipt_id = NEW.id);
        UPDATE vendor_passes SET status = 'confirmed' WHERE receipt_id = NEW.id;
    END IF;
    RETURN NEW;
END;
$$;

COMMIT;
