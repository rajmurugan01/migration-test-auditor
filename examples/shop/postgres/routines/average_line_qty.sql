CREATE OR REPLACE FUNCTION average_line_qty(p_order_id numeric) RETURNS numeric LANGUAGE plpgsql AS $$
DECLARE
  v_avg numeric;
BEGIN
  SELECT round(sum(qty)::numeric / count(*), 2) INTO v_avg FROM order_lines WHERE order_id = p_order_id;
  RETURN v_avg;
END;
$$;
