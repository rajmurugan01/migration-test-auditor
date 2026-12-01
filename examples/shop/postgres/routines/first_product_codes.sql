CREATE OR REPLACE FUNCTION first_product_codes(p_n numeric) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_codes text;
BEGIN
  SELECT string_agg(code, ',' ORDER BY code COLLATE "C") INTO v_codes
    FROM (SELECT code FROM products ORDER BY code COLLATE "C" LIMIT greatest(floor(coalesce(p_n, 0)), 0)) AS first_codes;
  RETURN v_codes;
END;
$$;
