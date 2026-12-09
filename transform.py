from pathlib import Path
import duckdb


BASE_DIR = Path(__file__).resolve().parent
BRONZE_PARQUET = BASE_DIR / "bronze.parquet"
SILVER_PARQUET = BASE_DIR / "silver.parquet"


def transform_silver() -> dict[str, int]:
    """
    Clean and standardize Bronze sessions into Silver Parquet.

    Fixes applied relative to initial Silver script:
    1. Deduplicates in a CTE BEFORE window AVG() imputation so duplicate rows do not skew means.
    2. Preserves session_date (DATE) for downstream dim_date and time-series Gold marts.
    3. Applies TRIM() and SPLIT_PART() cleanly, preserves INTEGER types for duration/pages,
       and flags Device-OS mismatches via is_device_os_consistent without dropping valid records.
    """
    duckdb.sql(
        f"""
        COPY (
            WITH deduped AS (
                SELECT DISTINCT
                    TRIM(session_id) AS session_id,
                    CAST(session_date AS DATE) AS session_date,
                    COALESCE(customer_id, 0) AS customer_id,
                    COALESCE(store_id, 0) AS store_id,
                    COALESCE(NULLIF(TRIM(device_type), ''), 'unknown') AS device_type,
                    TRIM(SPLIT_PART(browser_os, '|', 1)) AS browser_name,
                    TRIM(SPLIT_PART(browser_os, '|', 2)) AS os_name,
                    CAST(session_purchase_made AS BOOLEAN) AS session_purchase_made,
                    session_duration_minutes,
                    session_pages_visited,
                    session_quality_score
                FROM read_parquet('{BRONZE_PARQUET.as_posix()}')
            ),
            imputed AS (
                SELECT
                    session_id,
                    session_date,
                    CAST(customer_id AS BIGINT) AS customer_id,
                    CAST(store_id AS BIGINT) AS store_id,
                    device_type,
                    browser_name,
                    os_name,
                    session_purchase_made,
                    CAST(
                        COALESCE(
                            session_duration_minutes,
                            ROUND(AVG(session_duration_minutes) OVER ())
                        ) AS INTEGER
                    ) AS session_duration_minutes,
                    CAST(
                        COALESCE(
                            session_pages_visited,
                            ROUND(AVG(session_pages_visited) OVER ())
                        ) AS INTEGER
                    ) AS session_pages_visited,
                    ROUND(
                        COALESCE(
                            session_quality_score,
                            AVG(session_quality_score) OVER ()
                        ),
                        4
                    ) AS session_quality_score,
                    (
                        (device_type = 'desktop' AND os_name IN ('Windows', 'MacOS', 'Linux'))
                        OR (device_type IN ('mobile', 'tablet') AND os_name IN ('Android', 'iOS'))
                    ) AS is_device_os_consistent
                FROM deduped
            )
            SELECT *
            FROM imputed
            ORDER BY session_date, session_id
        )
        TO '{SILVER_PARQUET.as_posix()}'
        (FORMAT PARQUET);
        """
    )

    stats = duckdb.sql(
        f"""
        SELECT
            (SELECT COUNT(*) FROM read_parquet('{BRONZE_PARQUET.as_posix()}')) AS bronze_rows,
            COUNT(*) AS silver_rows,
            SUM(CASE WHEN session_quality_score IS NULL THEN 1 ELSE 0 END) AS remaining_null_scores,
            SUM(CASE WHEN NOT is_device_os_consistent THEN 1 ELSE 0 END) AS flagged_device_os
        FROM read_parquet('{SILVER_PARQUET.as_posix()}')
        """
    ).fetchall()[0]

    summary = {
        "bronze_rows": int(stats[0]),
        "silver_rows": int(stats[1]),
        "duplicates_removed": int(stats[0]) - int(stats[1]),
        "remaining_null_scores": int(stats[2]),
        "flagged_device_os": int(stats[3]),
    }
    print(
        f"[Silver] {summary['bronze_rows']} -> {summary['silver_rows']} rows "
        f"({summary['duplicates_removed']} duplicates removed, "
        f"{summary['remaining_null_scores']} nulls remaining, "
        f"{summary['flagged_device_os']} device-OS anomalies flagged) -> {SILVER_PARQUET.name}"
    )
    return summary


if __name__ == "__main__":
    transform_silver()
