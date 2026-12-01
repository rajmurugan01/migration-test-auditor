-- The first p_n product codes in Oracle's default binary order.
CREATE OR REPLACE FUNCTION first_product_codes(p_n NUMBER) RETURN VARCHAR2 IS
  v_codes VARCHAR2(4000);
BEGIN
  SELECT LISTAGG(code, ',') WITHIN GROUP (ORDER BY code) INTO v_codes
    FROM (SELECT code FROM products ORDER BY code)
   WHERE ROWNUM <= p_n;
  RETURN v_codes;
END;
/
