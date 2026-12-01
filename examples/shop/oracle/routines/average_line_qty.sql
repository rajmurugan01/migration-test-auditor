CREATE OR REPLACE FUNCTION average_line_qty(p_order_id NUMBER) RETURN NUMBER IS
  v_avg NUMBER;
BEGIN
  SELECT ROUND(SUM(qty) / COUNT(*), 2) INTO v_avg FROM order_lines WHERE order_id = p_order_id;
  RETURN v_avg;
END;
/
