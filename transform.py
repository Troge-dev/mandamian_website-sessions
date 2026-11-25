import duckdb

lantaw = duckdb.sql("""
    SELECT *
    FROM 'bronze.parquet'
    """
)

silver = duckdb.sql("""
    SELECT DISTINCT session_id,
        COALESCE(customer_id, 0) AS customer_id,
        COALESCE(store_id, 0) AS store_id,
        SPLIT_PART(browser_os, '|', 1) AS browser_name,
        SPLIT_PART(browser_os, '|', 2) AS os_name,
        COALESCE(device_type, 'lahi-iyaha') AS device_type,
        session_purchase_made,
        COALESCE(session_duration_minutes, AVG(session_duration_minutes) over()) AS session_duration,
        COALESCE(session_pages_visited, AVG(session_pages_visited) over()) AS session_pages_visited,
        COALESCE(session_quality_score, AVG( session_quality_score) over()) AS session_quality_score
    FROM 'bronze.parquet'
    """
)

missing = duckdb.sql("""
    SELECT 
        count(*) - count(DISTINCT session_id) AS missing_sessions
    FROM 'bronze.parquet'
    """
)

summ =duckdb.sql("""
    Summarize SELECT *
    FROM 'bronze.parquet'
    """)


duckdb.sql("""
    COPY (
        SELECT DISTINCT session_id,
            COALESCE(customer_id, 0) AS customer_id,
            COALESCE(store_id, 0) AS store_id,
            SPLIT_PART(browser_os, '|', 1) AS browser_name,
            SPLIT_PART(browser_os, '|', 2) AS os_name,
            COALESCE(device_type, 'lahi-iyaha') AS device_type,
            session_purchase_made,
            COALESCE(session_duration_minutes, AVG(session_duration_minutes) over()) AS session_duration,
            COALESCE(session_pages_visited, AVG(session_pages_visited) over()) AS session_pages_visited,
            COALESCE(session_quality_score, AVG( session_quality_score) over()) AS session_quality_score
        FROM 'bronze.parquet'
    )
    TO 'silver.parquet'
    (FORMAT PARQUET);
""")