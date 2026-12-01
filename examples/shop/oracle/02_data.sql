INSERT INTO customers VALUES (1, 'Ana', NULL, 'Silva')
/
INSERT INTO customers VALUES (2, 'John', 'Paul', 'Nguyen')
/
INSERT INTO products VALUES (1, 'Z-10')
/
INSERT INTO products VALUES (2, 'a-20')
/
INSERT INTO products VALUES (3, 'B_30')
/
INSERT INTO products VALUES (4, 'b-40')
/
INSERT INTO products VALUES (5, 'A-50')
/
INSERT INTO discounts VALUES ('SPRING', '7.50')
/
INSERT INTO orders VALUES (1, 1, TO_DATE('2026-01-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
/
INSERT INTO orders VALUES (2, 1, TO_DATE('2026-01-15 14:45:00', 'YYYY-MM-DD HH24:MI:SS'))
/
INSERT INTO orders VALUES (3, 2, TO_DATE('2026-02-01 00:00:00', 'YYYY-MM-DD HH24:MI:SS'))
/
INSERT INTO orders VALUES (4, 2, TO_DATE('2026-02-01 09:30:00', 'YYYY-MM-DD HH24:MI:SS'))
/
INSERT INTO order_lines VALUES (1, 1, 1, 1, '10.95')
/
INSERT INTO order_lines VALUES (2, 1, 2, 3, '13.95')
/
INSERT INTO order_lines VALUES (2, 2, 3, 4, '6.50')
/
INSERT INTO order_lines VALUES (3, 1, 4, 2, '0.33')
/
INSERT INTO order_lines VALUES (3, 2, 5, 2, '2.00')
/
INSERT INTO order_lines VALUES (3, 3, 1, 1, '1.00')
/
INSERT INTO order_lines VALUES (4, 1, 2, 5, '19.99')
/
