-- One point per full 10 spent.
CREATE OR REPLACE FUNCTION loyalty_points(p_order_id NUMBER) RETURN NUMBER IS
  v_points NUMBER;
BEGIN
  SELECT NVL(TRUNC(SUM(qty * unit_price) / 10), 0) INTO v_points
    FROM order_lines WHERE order_id = p_order_id;
  RETURN v_points;
END;
/
