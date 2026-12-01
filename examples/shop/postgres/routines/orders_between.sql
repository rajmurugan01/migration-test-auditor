CREATE OR REPLACE FUNCTION orders_between(p_from timestamp, p_to timestamp) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_count bigint;
BEGIN
  SELECT count(*) INTO v_count FROM orders WHERE placed_at >= p_from AND placed_at < p_to;
  RETURN v_count;
END;
$$;
