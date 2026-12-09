# Website Sessions — Medallion Gold Warehouse & Dashboard (DS313 ADBMS)

**Student:** Rogelio Q. Mandamian III — BSDS 3A  
**Course:** DS313 Advanced Database Management Systems  

---

## Architecture Overview (Bronze → Silver → Gold)

```text
website_sessions.csv (714 rows)
        │
        ▼  extract.py (7 PARQUET.pptx)
bronze.parquet (714 rows, raw lossless Parquet)
        │
        ▼  transform.py (9 data cleaning.pptx)
silver.parquet (700 rows, deduped-first, trimmed, NULL-imputed, Device-OS flagged)
        │
        ├──► gold.py ──► gold_warehouse.duckdb (Star Schema + Hybrid BIGINT/UUID + OLAP Views)
        ├──► gold.py ──► gold.parquet (631 additive daily × store × device × browser × OS rows)
        └──► gold.py ──► gold_customer_360.parquet (112 customer profiles with UUID public IDs)
                                │
                                ▼
                     app.py (Interactive Streamlit + DuckDB + Altair Dashboard)
```

---

## ADBMS PPT & Syllabus Traceability

| Module / Deck | Concept Implemented |
| :--- | :--- |
| **`6 etl.pptx`** | Medallion Architecture & Kimball Presentation Area separation (`silver.parquet` -> `gold.parquet`) |
| **`7 PARQUET.pptx`** | Columnar Apache Parquet outputs + persistent DuckDB database (`gold_warehouse.duckdb`) |
| **`8 uuid.pptx`** | Hybrid Option 3 Keys: `BIGINT` surrogate keys internally + `UUID` (`customer_uuid`, `session_uuid`) externally |
| **`9 data cleaning.pptx`** | `DISTINCT`, `SPLIT_PART()`, `TRIM()`, `CONCAT()`, `IS NULL`, `COALESCE()` in `transform.py` & `gold.py` |
| **`2–4` SQL PPTs** | Multi-table Star Schema `INNER JOIN`, `GROUP BY ... HAVING`, scalar subquery (`is_above_avg_quality`) |
| **`5` Procedures & Functions** | Reusable DuckDB SQL macros (`calc_conversion_pct`, `classify_engagement_tier`) |
| **DS313 Week 10–11 OLAP** | `GROUP BY ROLLUP(store_label, device_type)` + `GROUPING()` + `LAG()` MoM deltas + `DENSE_RANK()` |

---

## How to Run

```powershell
python -m pip install -r requirements.txt
python extract.py
python transform.py
python gold.py
python verify.py
python -m streamlit run app.py
```

---

## Verified Baseline Metrics (Full Date Range: Mar 01 – Jun 30, 2024)

- **Raw Bronze Rows:** `714` (`14` exact duplicates, `21` missing `session_quality_score` values)
- **Cleaned Silver Rows:** `700` (`0` NULLs, `15` Device–OS mismatch anomalies flagged via `is_device_os_consistent`)
- **Gold Sessions / Purchases / Conversion:** **`700` sessions · `137` purchases · `19.57%` conversion**
- **Customer 360:** **`112` customers** (`68` converters, `44` non-converters; `8` High-Intent Browsers with ≥5 sessions and 0 purchases)
