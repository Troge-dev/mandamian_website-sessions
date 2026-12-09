from pathlib import Path
import duckdb


BASE_DIR = Path(__file__).resolve().parent
RAW_CSV = BASE_DIR / "website_sessions.csv"
BRONZE_PARQUET = BASE_DIR / "bronze.parquet"


def extract_bronze() -> int:
    """Ingest raw website_sessions.csv into lossless Bronze Parquet storage."""
    duckdb.sql(
        f"""
        COPY (
            SELECT *
            FROM read_csv_auto('{RAW_CSV.as_posix()}')
        )
        TO '{BRONZE_PARQUET.as_posix()}'
        (FORMAT PARQUET);
        """
    )
    row_count = duckdb.sql(
        f"SELECT COUNT(*) FROM read_parquet('{BRONZE_PARQUET.as_posix()}')"
    ).fetchall()[0][0]
    print(f"[Bronze] Extracted {row_count} rows -> {BRONZE_PARQUET.name}")
    return row_count


if __name__ == "__main__":
    extract_bronze()
