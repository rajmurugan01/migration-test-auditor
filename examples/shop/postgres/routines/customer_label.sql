CREATE OR REPLACE FUNCTION customer_label(p_id numeric) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_label text;
BEGIN
  SELECT last_name || ', ' || first_name || ' ' || coalesce(middle_name, '') INTO STRICT v_label
    FROM customers WHERE id = p_id;
  RETURN v_label;
EXCEPTION
  WHEN no_data_found THEN RETURN 'unknown customer';
END;
$$;
