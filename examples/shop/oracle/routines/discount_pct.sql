-- 0 when no code is given, -1 when the code does not exist.
CREATE OR REPLACE FUNCTION discount_pct(p_code VARCHAR2) RETURN NUMBER IS
  v_pct NUMBER;
BEGIN
  IF p_code IS NULL THEN
    RETURN 0;
  END IF;
  SELECT pct INTO v_pct FROM discounts WHERE code = p_code;
  RETURN v_pct;
EXCEPTION
  WHEN NO_DATA_FOUND THEN RETURN -1;
END;
/
