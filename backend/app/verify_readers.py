"""Run in the worker container against both actual PostgreSQL reader accounts."""
import psycopg
from psycopg.errors import InsufficientPrivilege

from .analytics import compile_plan, execute
from .config import LOCAL, SOURCES
from .provider import MockProvider


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def main():
    require(not LOCAL, "Run this check in the Docker worker")
    # Only the two synthetic fixtures have predetermined row counts and base tables.
    for source in ("demo_a", "demo_b"):
        dsn = SOURCES[source]
        require(dsn, "Reader DSN missing")
        other = "demo_b" if source == "demo_a" else "demo_a"
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT current_user, rolsuper, rolcreaterole, rolcreatedb,
                               rolbypassrls, rolreplication FROM pg_roles WHERE rolname=current_user""")
                role, *privileges = cur.fetchone()
                require(role == source + "_reader" and not any(privileges), "Unexpected role or privileges")
                cur.execute("SHOW transaction_read_only")
                require(cur.fetchone()[0] == "on", "Expected default read-only transactions")
                cur.execute("SELECT setting::bigint FROM pg_settings WHERE name='statement_timeout'")
                require(0 < cur.fetchone()[0] <= 5000, "Expected bounded SQL timeout")
                cur.execute(f"SELECT count(*) FROM {source}.v_paid_order_items")
                require(cur.fetchone()[0] == 240000, "Unexpected sales seed size")
                cur.execute(f"SELECT count(*) FROM {source}.v_completed_refunds")
                require(cur.fetchone()[0] > 0, "Refund seed missing")
                for table in ("orders", "order_items", "products", "refunds"):
                    cur.execute("SELECT has_table_privilege(current_user, %s, 'SELECT,INSERT,UPDATE,DELETE')",
                                (f"{source}.{table}",))
                    require(not cur.fetchone()[0], "Reader has base-table permissions")
                cur.execute("SELECT has_schema_privilege(current_user, %s, 'CREATE')", (source,))
                require(not cur.fetchone()[0], "Reader has schema creation permission")

        for query in (
            f"SELECT * FROM {other}.v_paid_order_items LIMIT 1",
            f"SELECT * FROM {other}.v_completed_refunds LIMIT 1",
            f"SELECT order_id FROM {source}.orders LIMIT 1",
            f"CREATE TABLE {source}.test_permission(id integer)",
            f"INSERT INTO {source}.orders(order_id) VALUES (-1)",
        ):
            # Prove ACL denial independently of the read-only default. Always roll back.
            with psycopg.connect(dsn, connect_timeout=3) as conn:
                conn.execute("SET TRANSACTION READ WRITE")
                try:
                    conn.execute(query)
                except InsufficientPrivilege:
                    pass
                else:
                    raise RuntimeError("Reader could perform a forbidden operation")
                finally:
                    conn.rollback()
        for question, expected_rows in (
            ("2026年6月各渠道销售额排名", 3),
            ("2026年4月每周销售额趋势", 5),
            ("最近7天订单数", 1),
            ("2026年6月华东地区客单价", 1),
            ("2026年6月各地区退款额", 4),
        ):
            plan = MockProvider().generate_structured(question)
            rows, _ = execute(compile_plan(plan, source), plan, source)
            require(len(rows) == expected_rows, "Unexpected grouped result")
        print(f"{source}: ACL, role, timeout, seed, five canonical queries passed")


if __name__ == "__main__":
    main()
