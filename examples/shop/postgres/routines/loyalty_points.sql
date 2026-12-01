CREATE OR REPLACE FUNCTION loyalty_points(p_order_id numeric) RETURNS numeric LANGUAGE plpgsql AS $$
DECLARE
  v_points numeric;
BEGIN
  SELECT coalesce(trunc(sum(qty * unit_price) / 10), 0) INTO v_points
    FROM order_lines WHERE order_id = p_order_id;
  RETURN v_points;
END;
$$;
