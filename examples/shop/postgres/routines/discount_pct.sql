CREATE OR REPLACE FUNCTION discount_pct(p_code text) RETURNS numeric LANGUAGE plpgsql AS $$
DECLARE
  v_pct numeric;
BEGIN
  IF nullif(p_code, '') IS NULL THEN
    RETURN 0;
  END IF;
  SELECT pct INTO STRICT v_pct FROM discounts WHERE code = p_code;
  RETURN v_pct;
EXCEPTION
  WHEN no_data_found THEN RETURN -1;
END;
$$;
