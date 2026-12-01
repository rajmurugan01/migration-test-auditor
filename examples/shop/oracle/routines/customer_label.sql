-- Display name. Oracle treats a NULL middle name as an empty string.
CREATE OR REPLACE FUNCTION customer_label(p_id NUMBER) RETURN VARCHAR2 IS
  v_label VARCHAR2(130 CHAR);
BEGIN
  SELECT last_name || ', ' || first_name || ' ' || middle_name INTO v_label
    FROM customers WHERE id = p_id;
  RETURN v_label;
EXCEPTION
  WHEN NO_DATA_FOUND THEN RETURN 'unknown customer';
END;
/
