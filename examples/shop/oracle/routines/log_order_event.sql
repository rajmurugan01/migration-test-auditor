-- SYSDATE is the database server's clock, whatever the session time zone is.
CREATE OR REPLACE PROCEDURE log_order_event(p_order_id NUMBER) IS
BEGIN
  INSERT INTO audit_log (order_id, logged_at) VALUES (p_order_id, SYSDATE);
END;
/
