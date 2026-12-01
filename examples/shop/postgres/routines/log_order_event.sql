-- The source server runs on UTC, so SYSDATE converts to the current UTC time.
CREATE OR REPLACE PROCEDURE log_order_event(p_order_id numeric) LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO audit_log (order_id, logged_at) VALUES (p_order_id, date_trunc('second', statement_timestamp() AT TIME ZONE 'UTC'));
END;
$$;
