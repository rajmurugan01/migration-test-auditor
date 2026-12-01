CREATE OR REPLACE FUNCTION order_placed_text(p_order_id NUMBER) RETURN VARCHAR2 IS
  v_text VARCHAR2(20);
BEGIN
  SELECT TO_CHAR(placed_at, 'YYYY-MM-DD HH24:MI') INTO v_text FROM orders WHERE id = p_order_id;
  RETURN v_text;
EXCEPTION
  WHEN NO_DATA_FOUND THEN RETURN 'no such order';
END;
/
