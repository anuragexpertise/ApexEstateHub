-- For an EXISTING database. Safe to run more than once. Keep this file outside the repository.
BEGIN;
CREATE OR REPLACE FUNCTION fn_trg_polls_keep_voted()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM societies s WHERE s.id = OLD.society_id)
       AND (EXISTS (SELECT 1 FROM poll_participation x WHERE x.poll_id = OLD.id)
            OR EXISTS (SELECT 1 FROM poll_ballots b WHERE b.poll_id = OLD.id)) THEN
        RAISE EXCEPTION 'Poll % has votes and cannot be deleted', OLD.id;
    END IF;
    RETURN OLD;
END;
$$;

DROP TRIGGER IF EXISTS trg_polls_keep_voted ON polls;
CREATE TRIGGER trg_polls_keep_voted BEFORE DELETE ON polls
    FOR EACH ROW EXECUTE FUNCTION fn_trg_polls_keep_voted();

COMMIT;
