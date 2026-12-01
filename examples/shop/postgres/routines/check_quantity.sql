CREATE OR REPLACE FUNCTION check_quantity(p_qty numeric) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  BEGIN
    IF p_qty IS NULL OR p_qty <= 0 THEN
      RAISE EXCEPTION 'quantity must be positive';
    END IF;
  EXCEPTION
    WHEN others THEN
      RAISE DEBUG '%', SQLERRM;
      RAISE;
  END;
  RETURN 'accepted';
EXCEPTION
  WHEN others THEN RETURN 'rejected';
END;
$$;
