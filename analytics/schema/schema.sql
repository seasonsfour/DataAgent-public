\getenv reader_password READER_PASSWORD
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD %L', :'reader', :'reader_password') \gexec
SELECT format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database()) \gexec
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA :"source";
SET search_path TO :"source",pg_catalog;
CREATE TABLE products(product_id int PRIMARY KEY, category text NOT NULL, name text NOT NULL);
INSERT INTO products SELECT i,(ARRAY['数码','家居','服饰','食品','运动'])[i], '虚构商品 '||i FROM generate_series(1,5) i;
CREATE TABLE orders(order_id int PRIMARY KEY, paid_at timestamptz, status text NOT NULL, channel text NOT NULL, region text NOT NULL);
INSERT INTO orders SELECT i, (DATE '2026-01-01'+((i*17+:shift)%181))::timestamp AT TIME ZONE 'Asia/Shanghai',
  CASE i%10 WHEN 0 THEN 'cancelled' WHEN 1 THEN 'unpaid' ELSE 'paid' END,
  (ARRAY['线上','门店','经销'])[(i+:shift)%3+1],
  (ARRAY['华东','华北','华南','西南'])[(i/3+:shift)%4+1] FROM generate_series(1,100000) i;
CREATE TABLE order_items(item_id bigint PRIMARY KEY, order_id int NOT NULL REFERENCES orders, product_id int NOT NULL REFERENCES products,
 quantity int NOT NULL CHECK(quantity>0), paid_unit_price numeric(18,2) NOT NULL CHECK(paid_unit_price>=0));
INSERT INTO order_items SELECT i*3+j,i,(i+j+:shift)%5+1,(i+j)%5+1,((i*13+j*71+:shift)%45000+100)/100.0
FROM generate_series(1,100000) i CROSS JOIN generate_series(1,3) j;
CREATE TABLE refunds(refund_id int PRIMARY KEY, order_id int NOT NULL REFERENCES orders, completed_at timestamptz NOT NULL,status text NOT NULL,amount numeric(18,2) NOT NULL CHECK(amount>=0));
INSERT INTO refunds SELECT i,i,(DATE '2026-01-01'+((i*17+:shift+4)%181))::timestamp AT TIME ZONE 'Asia/Shanghai','completed',((i*19+:shift)%18000+100)/100.0
FROM generate_series(13,100000,13) i WHERE i%10 NOT IN(0,1);
CREATE VIEW v_paid_order_items AS SELECT (o.paid_at AT TIME ZONE 'Asia/Shanghai')::date AS business_date,o.order_id,p.category,o.channel,o.region,i.quantity,i.quantity*i.paid_unit_price AS line_amount
 FROM orders o JOIN order_items i USING(order_id) JOIN products p USING(product_id) WHERE o.status IN ('paid','fulfilled') AND o.paid_at IS NOT NULL;
CREATE VIEW v_completed_refunds AS SELECT (r.completed_at AT TIME ZONE 'Asia/Shanghai')::date AS business_date,r.refund_id,o.channel,o.region,r.amount AS refund_amount
 FROM refunds r JOIN orders o USING(order_id) WHERE r.status='completed';
CREATE INDEX ON orders(paid_at);
CREATE INDEX ON order_items(order_id);
CREATE INDEX ON refunds(completed_at);
REVOKE ALL ON SCHEMA :"source" FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA :"source" FROM PUBLIC;
GRANT USAGE ON SCHEMA :"source" TO :"reader";
GRANT SELECT ON v_paid_order_items,v_completed_refunds TO :"reader";
ALTER ROLE :"reader" SET default_transaction_read_only = on;
ALTER ROLE :"reader" SET statement_timeout = '5s';
ALTER ROLE :"reader" SET search_path = pg_catalog;
