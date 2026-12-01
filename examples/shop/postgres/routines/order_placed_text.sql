CREATE OR REPLACE FUNCTION order_placed_text(p_order_id numeric) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_text text;
BEGIN
  SELECT to_char(placed_at, 'YYYY-MM-DD HH24:MI') INTO STRICT v_text FROM orders WHERE id = p_order_id;
  RETURN v_text;
EXCEPTION
  WHEN no_data_found THEN RETURN 'no such order';
END;
$$;
