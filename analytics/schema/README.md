# Analytics database
PostgreSQL initializes demo_a and demo_b schemas through init.sh and schema.sql.
Each schema has seeded synthetic products, orders, items and refunds.
The worker uses the respective login role and fixed semantic views.

For manual permission verification after Compose is healthy, connect as each reader and confirm:
- SELECT count(*) FROM its own v_paid_order_items succeeds.
- SELECT count(*) FROM the other schema view fails.
- SELECT count(*) FROM its own orders fails.
- CREATE TABLE and INSERT fail.
- Application Guard rejects system catalogs, subqueries, joins and non-canonical SQL.
Do not connect using the analytics admin for real application queries.

