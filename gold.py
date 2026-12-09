from pathlib import Path
import duckdb


BASE_DIR = Path(__file__).resolve().parent
SILVER_PARQUET = BASE_DIR / "silver.parquet"
GOLD_PARQUET = BASE_DIR / "gold.parquet"
GOLD_CUSTOMER_PARQUET = BASE_DIR / "gold_customer_360.parquet"
WAREHOUSE_DB = BASE_DIR / "gold_warehouse.duckdb"


def build_gold() -> None:
    """
    Build the Gold presentation layer strictly from silver.parquet:
    1. Persistent DuckDB Star Schema warehouse (gold_warehouse.duckdb) with hybrid BIGINT + UUID keys,
       reusable SQL macros, and OLAP views (ROLLUP, LAG, HAVING).
    2. Multi-dimensional daily OLAP mart (gold.parquet) with additive numerators/denominators.
    3. Customer 360 mart (gold_customer_360.parquet) with UUID public IDs and behavioral tiers.
    """
    con = duckdb.connect(str(WAREHOUSE_DB))
    silver_path = SILVER_PARQUET.as_posix()

    try:
        # Reusable SQL Macros (5 Stored procedures, functions, triggers.pptx)
        con.execute(
            """
            CREATE OR REPLACE MACRO calc_conversion_pct(purchases, sessions) AS
                ROUND(100.0 * purchases / NULLIF(sessions, 0), 2);
            """
        )
        con.execute(
            """
            CREATE OR REPLACE MACRO classify_engagement_tier(duration_min, pages) AS
                CASE
                    WHEN duration_min >= 60 AND pages >= 12 THEN 'High'
                    WHEN duration_min >= 35 OR pages >= 8 THEN 'Medium'
                    ELSE 'Low'
                END;
            """
        )

        # Dimension: Date
        con.execute(
            f"""
            CREATE OR REPLACE TABLE dim_date AS
            SELECT DISTINCT
                CAST(strftime(session_date, '%Y%m%d') AS BIGINT) AS date_key,
                session_date,
                CAST(EXTRACT(YEAR FROM session_date) AS INTEGER) AS year,
                CAST(EXTRACT(QUARTER FROM session_date) AS INTEGER) AS quarter,
                CAST(EXTRACT(MONTH FROM session_date) AS INTEGER) AS month,
                strftime(session_date, '%Y-%m') AS year_month,
                strftime(session_date, '%b %Y') AS month_name,
                CAST(EXTRACT(ISODOW FROM session_date) AS INTEGER) AS day_of_week,
                strftime(session_date, '%A') AS day_name,
                EXTRACT(ISODOW FROM session_date) IN (6, 7) AS is_weekend
            FROM read_parquet('{silver_path}')
            ORDER BY session_date;
            """
        )

        # Dimension: Store
        con.execute(
            f"""
            CREATE OR REPLACE TABLE dim_store AS
            SELECT
                ROW_NUMBER() OVER (ORDER BY store_id) AS store_key,
                store_id,
                CONCAT('Store ', CAST(store_id AS VARCHAR)) AS store_label
            FROM (
                SELECT DISTINCT store_id
                FROM read_parquet('{silver_path}')
            )
            ORDER BY store_id;
            """
        )

        # Dimension: Technology (Device x Browser x OS)
        con.execute(
            f"""
            CREATE OR REPLACE TABLE dim_technology AS
            SELECT
                ROW_NUMBER() OVER (ORDER BY device_type, browser_name, os_name) AS tech_key,
                device_type,
                browser_name,
                os_name,
                CONCAT(browser_name, ' / ', os_name) AS browser_os_label
            FROM (
                SELECT DISTINCT device_type, browser_name, os_name
                FROM read_parquet('{silver_path}')
            )
            ORDER BY device_type, browser_name, os_name;
            """
        )

        # Dimension: Customer (Hybrid BIGINT surrogate key + UUID public identifier — 8 uuid.pptx Option 3)
        con.execute(
            f"""
            CREATE OR REPLACE TABLE dim_customer AS
            SELECT
                ROW_NUMBER() OVER (ORDER BY customer_id) AS customer_key,
                customer_id,
                CAST(uuid() AS VARCHAR) AS customer_uuid
            FROM (
                SELECT DISTINCT customer_id
                FROM read_parquet('{silver_path}')
            )
            ORDER BY customer_id;
            """
        )

        # Central Fact Table: fact_sessions
        con.execute(
            f"""
            CREATE OR REPLACE TABLE fact_sessions AS
            SELECT
                ROW_NUMBER() OVER (ORDER BY s.session_id) AS session_key,
                CAST(uuid() AS VARCHAR) AS session_uuid,
                s.session_id,
                dd.date_key,
                ds.store_key,
                dt.tech_key,
                dc.customer_key,
                s.session_purchase_made,
                s.session_duration_minutes,
                s.session_pages_visited,
                s.session_quality_score,
                ROUND(
                    s.session_duration_minutes * 1.0 / NULLIF(s.session_pages_visited, 0),
                    2
                ) AS minutes_per_page,
                classify_engagement_tier(
                    s.session_duration_minutes,
                    s.session_pages_visited
                ) AS engagement_tier,
                s.session_quality_score > (
                    SELECT AVG(session_quality_score)
                    FROM read_parquet('{silver_path}')
                ) AS is_above_avg_quality,
                s.is_device_os_consistent
            FROM read_parquet('{silver_path}') s
            INNER JOIN dim_date dd
                ON s.session_date = dd.session_date
            INNER JOIN dim_store ds
                ON s.store_id = ds.store_id
            INNER JOIN dim_technology dt
                ON s.device_type = dt.device_type
               AND s.browser_name = dt.browser_name
               AND s.os_name = dt.os_name
            INNER JOIN dim_customer dc
                ON s.customer_id = dc.customer_id
            ORDER BY s.session_id;
            """
        )

        # OLAP View 1: Monthly KPIs with LAG() MoM Delta and Cumulative Purchases
        con.execute(
            """
            CREATE OR REPLACE VIEW v_gold_monthly_kpis AS
            WITH monthly AS (
                SELECT
                    dd.year_month,
                    dd.month_name,
                    CAST(COUNT(*) AS BIGINT) AS total_sessions,
                    CAST(COUNT(DISTINCT fs.customer_key) AS BIGINT) AS unique_customers,
                    CAST(SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END) AS BIGINT) AS total_purchases,
                    calc_conversion_pct(
                        SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END),
                        COUNT(*)
                    ) AS conversion_rate_pct,
                    ROUND(AVG(fs.session_duration_minutes), 2) AS avg_duration_minutes,
                    ROUND(AVG(fs.session_pages_visited), 2) AS avg_pages_visited,
                    ROUND(AVG(fs.session_quality_score), 4) AS avg_quality_score
                FROM fact_sessions fs
                INNER JOIN dim_date dd ON fs.date_key = dd.date_key
                GROUP BY dd.year_month, dd.month_name
            )
            SELECT
                year_month,
                month_name,
                total_sessions,
                unique_customers,
                total_purchases,
                conversion_rate_pct,
                ROUND(
                    conversion_rate_pct - LAG(conversion_rate_pct) OVER (ORDER BY year_month),
                    2
                ) AS mom_conversion_delta_pct,
                SUM(total_purchases) OVER (
                    ORDER BY year_month
                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                ) AS cumulative_purchases,
                avg_duration_minutes,
                avg_pages_visited,
                avg_quality_score
            FROM monthly
            ORDER BY year_month;
            """
        )

        # OLAP View 2: Store x Device ROLLUP (DS313 Week 10-11 OLAP Extension)
        con.execute(
            """
            CREATE OR REPLACE VIEW v_gold_store_device_rollup AS
            SELECT
                CASE WHEN GROUPING(ds.store_label) = 1 THEN 'All Stores' ELSE ds.store_label END AS store_label,
                CASE WHEN GROUPING(dt.device_type) = 1 THEN 'All Devices' ELSE dt.device_type END AS device_type,
                GROUPING(ds.store_label) AS is_store_total,
                GROUPING(dt.device_type) AS is_device_total,
                CAST(COUNT(*) AS BIGINT) AS total_sessions,
                CAST(SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END) AS BIGINT) AS total_purchases,
                calc_conversion_pct(
                    SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END),
                    COUNT(*)
                ) AS conversion_rate_pct,
                ROUND(AVG(fs.session_duration_minutes), 2) AS avg_duration_minutes,
                ROUND(AVG(fs.session_pages_visited), 2) AS avg_pages_visited,
                ROUND(AVG(fs.session_quality_score), 4) AS avg_quality_score,
                CASE
                    WHEN GROUPING(ds.store_label) = 0 AND GROUPING(dt.device_type) = 0
                    THEN DENSE_RANK() OVER (
                        PARTITION BY GROUPING(ds.store_label), GROUPING(dt.device_type)
                        ORDER BY calc_conversion_pct(
                            SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END),
                            COUNT(*)
                        ) DESC
                    )
                    ELSE NULL
                END AS segment_conversion_rank
            FROM fact_sessions fs
            INNER JOIN dim_store ds ON fs.store_key = ds.store_key
            INNER JOIN dim_technology dt ON fs.tech_key = dt.tech_key
            GROUP BY ROLLUP(ds.store_label, dt.device_type)
            ORDER BY is_store_total, store_label, is_device_total, conversion_rate_pct DESC;
            """
        )

        # OLAP View 3: Statistically Reliable Tech Stacks (HAVING >= 10 sessions)
        con.execute(
            """
            CREATE OR REPLACE VIEW v_gold_tech_stack_reliable AS
            SELECT
                dt.device_type,
                dt.browser_name,
                dt.os_name,
                dt.browser_os_label,
                CAST(COUNT(*) AS BIGINT) AS total_sessions,
                CAST(SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END) AS BIGINT) AS total_purchases,
                calc_conversion_pct(
                    SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END),
                    COUNT(*)
                ) AS conversion_rate_pct,
                ROUND(AVG(fs.session_quality_score), 4) AS avg_quality_score,
                CAST(SUM(CASE WHEN NOT fs.is_device_os_consistent THEN 1 ELSE 0 END) AS BIGINT) AS anomaly_sessions
            FROM fact_sessions fs
            INNER JOIN dim_technology dt ON fs.tech_key = dt.tech_key
            GROUP BY dt.device_type, dt.browser_name, dt.os_name, dt.browser_os_label
            HAVING COUNT(*) >= 10
            ORDER BY conversion_rate_pct DESC, total_sessions DESC;
            """
        )

        # Primary Gold Parquet Mart (additive daily x store x device x browser x OS grain)
        con.execute(
            f"""
            COPY (
                SELECT
                    dd.session_date,
                    dd.year_month,
                    dd.month_name,
                    dd.day_name,
                    dd.is_weekend,
                    ds.store_id,
                    ds.store_label,
                    dt.device_type,
                    dt.browser_name,
                    dt.os_name,
                    dt.browser_os_label,
                    CAST(COUNT(*) AS BIGINT) AS session_count,
                    CAST(SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END) AS BIGINT) AS purchase_session_count,
                    CAST(SUM(fs.session_duration_minutes) AS BIGINT) AS total_duration_minutes,
                    CAST(SUM(fs.session_pages_visited) AS BIGINT) AS total_pages_visited,
                    CAST(SUM(fs.session_quality_score) AS DOUBLE) AS total_quality_score,
                    CAST(SUM(CASE WHEN NOT fs.is_device_os_consistent THEN 1 ELSE 0 END) AS BIGINT) AS inconsistent_device_os_count,
                    calc_conversion_pct(
                        SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END),
                        COUNT(*)
                    ) AS conversion_rate_pct,
                    ROUND(AVG(fs.session_duration_minutes), 2) AS avg_duration_minutes,
                    ROUND(AVG(fs.session_pages_visited), 2) AS avg_pages_visited,
                    ROUND(AVG(fs.session_quality_score), 4) AS avg_quality_score
                FROM fact_sessions fs
                INNER JOIN dim_date dd ON fs.date_key = dd.date_key
                INNER JOIN dim_store ds ON fs.store_key = ds.store_key
                INNER JOIN dim_technology dt ON fs.tech_key = dt.tech_key
                GROUP BY
                    dd.session_date,
                    dd.year_month,
                    dd.month_name,
                    dd.day_name,
                    dd.is_weekend,
                    ds.store_id,
                    ds.store_label,
                    dt.device_type,
                    dt.browser_name,
                    dt.os_name,
                    dt.browser_os_label
                ORDER BY dd.session_date, ds.store_id, dt.device_type, dt.browser_name, dt.os_name
            )
            TO '{GOLD_PARQUET.as_posix()}'
            (FORMAT PARQUET);
            """
        )

        # Customer 360 Gold Parquet Mart (112 customers with UUID public IDs & tiers)
        con.execute(
            f"""
            COPY (
                WITH cust_agg AS (
                    SELECT
                        dc.customer_id,
                        dc.customer_uuid,
                        CAST(COUNT(*) AS BIGINT) AS total_sessions,
                        CAST(SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END) AS BIGINT) AS total_purchases,
                        calc_conversion_pct(
                            SUM(CASE WHEN fs.session_purchase_made THEN 1 ELSE 0 END),
                            COUNT(*)
                        ) AS conversion_rate_pct,
                        CAST(COUNT(DISTINCT fs.store_key) AS BIGINT) AS stores_visited_count,
                        MODE(dt.device_type) AS preferred_device,
                        MIN(dd.session_date) AS first_session_date,
                        MAX(dd.session_date) AS last_session_date,
                        ROUND(AVG(fs.session_duration_minutes), 2) AS avg_duration_minutes,
                        ROUND(AVG(fs.session_pages_visited), 2) AS avg_pages_visited,
                        ROUND(AVG(fs.session_quality_score), 4) AS avg_quality_score
                    FROM fact_sessions fs
                    INNER JOIN dim_customer dc ON fs.customer_key = dc.customer_key
                    INNER JOIN dim_date dd ON fs.date_key = dd.date_key
                    INNER JOIN dim_technology dt ON fs.tech_key = dt.tech_key
                    GROUP BY dc.customer_id, dc.customer_uuid
                )
                SELECT
                    customer_id,
                    customer_uuid,
                    total_sessions,
                    total_purchases,
                    conversion_rate_pct,
                    stores_visited_count,
                    preferred_device,
                    first_session_date,
                    last_session_date,
                    avg_duration_minutes,
                    avg_pages_visited,
                    avg_quality_score,
                    CASE
                        WHEN total_purchases >= 3 THEN 'VIP Converter'
                        WHEN total_purchases = 2 THEN 'Repeat Buyer'
                        WHEN total_purchases = 1 THEN 'One-Time Buyer'
                        WHEN total_sessions >= 5 THEN 'High-Intent Browser'
                        ELSE 'Casual Visitor'
                    END AS customer_tier
                FROM cust_agg
                ORDER BY total_purchases DESC, total_sessions DESC, customer_id
            )
            TO '{GOLD_CUSTOMER_PARQUET.as_posix()}'
            (FORMAT PARQUET);
            """
        )

        gold_rows, total_sessions, total_purchases = con.execute(
            f"""
            SELECT COUNT(*), SUM(session_count), SUM(purchase_session_count)
            FROM read_parquet('{GOLD_PARQUET.as_posix()}')
            """
        ).fetchone()
        cust_rows = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{GOLD_CUSTOMER_PARQUET.as_posix()}')"
        ).fetchone()[0]
        print(
            f"[Gold] Built {WAREHOUSE_DB.name} (fact_sessions=700) | "
            f"{GOLD_PARQUET.name}: {gold_rows} mart rows covering {total_sessions} sessions, "
            f"{total_purchases} purchases ({100.0 * total_purchases / total_sessions:.2f}%) | "
            f"{GOLD_CUSTOMER_PARQUET.name}: {cust_rows} customers"
        )
    finally:
        con.close()


if __name__ == "__main__":
    build_gold()
