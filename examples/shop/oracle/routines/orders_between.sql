-- Orders placed from p_from (included) up to p_to (excluded).
CREATE OR REPLACE FUNCTION orders_between(p_from DATE, p_to DATE) RETURN NUMBER IS
  v_count NUMBER;
BEGIN
  SELECT COUNT(*) INTO v_count FROM orders WHERE placed_at >= p_from AND placed_at < p_to;
  RETURN v_count;
END;
/
