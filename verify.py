from pathlib import Path
import duckdb


BASE_DIR = Path(__file__).resolve().parent
BRONZE_PARQUET = BASE_DIR / "bronze.parquet"
SILVER_PARQUET = BASE_DIR / "silver.parquet"
GOLD_PARQUET = BASE_DIR / "gold.parquet"
GOLD_CUSTOMER_PARQUET = BASE_DIR / "gold_customer_360.parquet"
WAREHOUSE_DB = BASE_DIR / "gold_warehouse.duckdb"


def verify_pipeline() -> None:
    """Reopen gold_warehouse.duckdb and verify Bronze -> Silver -> Gold integrity + 5 business insights."""
    con = duckdb.connect(str(WAREHOUSE_DB), read_only=True)
    try:
        bronze_n = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{BRONZE_PARQUET.as_posix()}')"
        ).fetchone()[0]
        silver_n = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{SILVER_PARQUET.as_posix()}')"
        ).fetchone()[0]
        fact_n = con.execute("SELECT COUNT(*) FROM fact_sessions").fetchone()[0]

        assert bronze_n == 714, f"Expected 714 bronze rows, got {bronze_n}"
        assert silver_n == 700, f"Expected 700 silver rows, got {silver_n}"
        assert fact_n == 700, f"Expected 700 fact_sessions rows, got {fact_n}"

        # Gold mart reconciliation
        g_sessions, g_purchases, g_conv = con.execute(
            f"""
            SELECT
                SUM(session_count),
                SUM(purchase_session_count),
                ROUND(100.0 * SUM(purchase_session_count) / SUM(session_count), 2)
            FROM read_parquet('{GOLD_PARQUET.as_posix()}')
            """
        ).fetchone()
        assert g_sessions == 700, f"Expected 700 gold sessions, got {g_sessions}"
        assert g_purchases == 137, f"Expected 137 gold purchases, got {g_purchases}"
        assert float(g_conv) == 19.57, f"Expected 19.57% conversion, got {g_conv}"

        # Check zero NULLs across gold.parquet
        gold_cols = [
            row[0]
            for row in con.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{GOLD_PARQUET.as_posix()}')"
            ).fetchall()
        ]
        for col in gold_cols:
            null_cnt = con.execute(
                f"SELECT COUNT(*) FROM read_parquet('{GOLD_PARQUET.as_posix()}') WHERE {col} IS NULL"
            ).fetchone()[0]
            assert null_cnt == 0, f"Found {null_cnt} NULLs in gold.parquet.{col}"

        # Customer 360 reconciliation
        c_rows, c_sessions, c_purchases, converters, non_converters = con.execute(
            f"""
            SELECT
                COUNT(*),
                SUM(total_sessions),
                SUM(total_purchases),
                SUM(CASE WHEN total_purchases > 0 THEN 1 ELSE 0 END),
                SUM(CASE WHEN total_purchases = 0 THEN 1 ELSE 0 END)
            FROM read_parquet('{GOLD_CUSTOMER_PARQUET.as_posix()}')
            """
        ).fetchone()
        assert c_rows == 112, f"Expected 112 customers, got {c_rows}"
        assert c_sessions == 700, f"Expected 700 customer sessions, got {c_sessions}"
        assert c_purchases == 137, f"Expected 137 customer purchases, got {c_purchases}"
        assert converters == 68 and non_converters == 44, (
            f"Expected 68 converters / 44 non-converters, got {converters} / {non_converters}"
        )

        # Star Schema FK integrity check (0 orphans)
        orphans = con.execute(
            """
            SELECT COUNT(*)
            FROM fact_sessions fs
            LEFT JOIN dim_date dd ON fs.date_key = dd.date_key
            LEFT JOIN dim_store ds ON fs.store_key = ds.store_key
            LEFT JOIN dim_technology dt ON fs.tech_key = dt.tech_key
            LEFT JOIN dim_customer dc ON fs.customer_key = dc.customer_key
            WHERE dd.date_key IS NULL
               OR ds.store_key IS NULL
               OR dt.tech_key IS NULL
               OR dc.customer_key IS NULL
            """
        ).fetchone()[0]
        assert orphans == 0, f"Found {orphans} orphan rows in fact_sessions"

        # OLAP ROLLUP grand total check
        rollup_tot = con.execute(
            """
            SELECT total_sessions, total_purchases
            FROM v_gold_store_device_rollup
            WHERE is_store_total = 1 AND is_device_total = 1
            """
        ).fetchone()
        assert rollup_tot == (700, 137), f"ROLLUP grand total mismatch: {rollup_tot}"

        print("ALL RECONCILIATION & INTEGRITY ASSERTIONS PASSED.")
        print("\n=== 5 DATA-BACKED GOLD INSIGHTS ===")

        monthly = con.execute("SELECT * FROM v_gold_monthly_kpis").fetchall()
        print("1. Monthly Funnel Efficiency:")
        for row in monthly:
            print(
                f"   - {row[0]}: {row[2]} sessions, {row[4]} purchases ({row[5]}%, "
                f"MoM delta={row[6]}), avg_dur={row[8]} min, avg_pages={row[9]}"
            )

        devices = con.execute(
            """
            SELECT
                dt.device_type,
                CAST(COUNT(*) AS BIGINT) AS total_sessions,
                CAST(SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END) AS BIGINT) AS total_purchases,
                calc_conversion_pct(
                    SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END),
                    COUNT(*)
                ) AS conversion_rate_pct,
                ROUND(AVG(fs.session_duration_minutes), 2) AS avg_duration_minutes
            FROM fact_sessions fs
            INNER JOIN dim_technology dt ON fs.tech_key = dt.tech_key
            GROUP BY dt.device_type
            ORDER BY conversion_rate_pct DESC
            """
        ).fetchall()
        print("2. Device Conversion Split:")
        for d in devices:
            print(
                f"   - {d[0]}: {d[1]} sessions, {d[2]} purchases ({d[3]}%), avg_dur={d[4]} min"
            )

        stores = con.execute(
            """
            SELECT store_label, total_sessions, total_purchases, conversion_rate_pct
            FROM v_gold_store_device_rollup
            WHERE is_store_total = 0 AND is_device_total = 1
            ORDER BY conversion_rate_pct DESC
            """
        ).fetchall()
        print("3. Store Performance & Cross-Store Loyalty:")
        for s in stores:
            print(f"   - {s[0]}: {s[1]} sessions, {s[2]} purchases ({s[3]}%)")
        avg_stores = con.execute(
            f"SELECT ROUND(AVG(stores_visited_count), 2) FROM read_parquet('{GOLD_CUSTOMER_PARQUET.as_posix()}')"
        ).fetchone()[0]
        print(f"   - Average distinct stores visited per customer: {avg_stores}")

        techs = con.execute(
            """
            SELECT browser_os_label, device_type, total_sessions, total_purchases, conversion_rate_pct
            FROM v_gold_tech_stack_reliable
            ORDER BY conversion_rate_pct DESC
            LIMIT 5
            """
        ).fetchall()
        print("4. Top Reliable Tech Stacks (HAVING >= 10 sessions):")
        for t in techs:
            print(f"   - {t[1]} | {t[0]}: {t[2]} sessions, {t[3]} purchases ({t[4]}%)")

        high_intent = con.execute(
            f"""
            SELECT COUNT(*), SUM(total_sessions)
            FROM read_parquet('{GOLD_CUSTOMER_PARQUET.as_posix()}')
            WHERE customer_tier = 'High-Intent Browser'
            """
        ).fetchone()
        anomalies = con.execute(
            f"SELECT SUM(inconsistent_device_os_count) FROM read_parquet('{GOLD_PARQUET.as_posix()}')"
        ).fetchone()[0]
        print("5. Retargeting & Telemetry Audit:")
        print(
            f"   - {high_intent[0]} High-Intent Browsers (>=5 sessions, 0 purchases) generated "
            f"{high_intent[1]} sessions; {anomalies} sessions flagged for Device-OS mismatch."
        )
    finally:
        con.close()


if __name__ == "__main__":
    verify_pipeline()
