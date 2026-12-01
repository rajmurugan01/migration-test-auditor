CREATE OR REPLACE FUNCTION order_total_with_tax(p_order_id NUMBER) RETURN NUMBER IS
  v_total NUMBER;
BEGIN
  SELECT ROUND(SUM(qty * unit_price) * 1.1, 2) INTO v_total
    FROM order_lines WHERE order_id = p_order_id;
  RETURN v_total;
END;
/
