from pathlib import Path

import altair as alt
import duckdb
import streamlit as st


st.set_page_config(page_title="Website Sessions Dashboard", layout="wide")

BASE_DIR = Path(__file__).resolve().parent
BRONZE_PATH = BASE_DIR / "bronze.parquet"
SILVER_PATH = BASE_DIR / "silver.parquet"
GOLD_PATH = BASE_DIR / "gold.parquet"
CUSTOMER_PATH = BASE_DIR / "gold_customer_360.parquet"
CSS_PATH = BASE_DIR / "styles.css"

if CSS_PATH.is_file():
    st.html(f"<style>{CSS_PATH.read_text(encoding='utf-8')}</style>")

if not GOLD_PATH.is_file() or not CUSTOMER_PATH.is_file():
    st.error("Missing gold files. Run extract.py, transform.py, and gold.py first.")
    st.stop()

gold_file = GOLD_PATH.as_posix()
customer_file = CUSTOMER_PATH.as_posix()

first_day, last_day = duckdb.sql(
    "SELECT MIN(session_date), MAX(session_date) FROM read_parquet(?)",
    params=[gold_file],
).fetchall()[0]

if first_day is None:
    st.info("No session records found in gold.parquet.")
    st.stop()

st.title("Website Sessions Dashboard")
st.write(f"Showing data from {first_day:%B %d, %Y} to {last_day:%B %d, %Y}")

stores = [
    r[0]
    for r in duckdb.sql(
        "SELECT DISTINCT store_label FROM read_parquet(?) ORDER BY store_label",
        params=[gold_file],
    ).fetchall()
]
devices = [
    r[0]
    for r in duckdb.sql(
        "SELECT DISTINCT device_type FROM read_parquet(?) ORDER BY device_type",
        params=[gold_file],
    ).fetchall()
]
browsers = [
    r[0]
    for r in duckdb.sql(
        "SELECT DISTINCT browser_name FROM read_parquet(?) ORDER BY browser_name",
        params=[gold_file],
    ).fetchall()
]

with st.sidebar:
    st.header("Filters")
    dates = st.date_input(
        "Date range",
        value=(first_day, last_day),
        min_value=first_day,
        max_value=last_day,
    )
    selected_stores = st.multiselect("Store", stores, placeholder="All stores")
    selected_devices = st.multiselect("Device", devices, placeholder="All devices")
    selected_browsers = st.multiselect("Browser", browsers, placeholder="All browsers")

if len(dates) != 2:
    st.info("Please select both a start date and an end date.")
    st.stop()

start_date, end_date = dates


def query_gold(sql: str, extra_params: tuple = ()):
    return duckdb.sql(
        """
        WITH filtered AS (
            SELECT *
            FROM read_parquet(?)
            WHERE session_date BETWEEN ? AND ?
              AND (len(?) = 0 OR store_label IN (SELECT UNNEST(?)))
              AND (len(?) = 0 OR device_type IN (SELECT UNNEST(?)))
              AND (len(?) = 0 OR browser_name IN (SELECT UNNEST(?)))
        )
        """
        + sql,
        params=[
            gold_file,
            start_date,
            end_date,
            selected_stores,
            selected_stores,
            selected_devices,
            selected_devices,
            selected_browsers,
            selected_browsers,
            *extra_params,
        ],
    )


sessions, purchases, conv_pct, avg_dur = query_gold(
    """
    SELECT
        COALESCE(SUM(session_count), 0),
        COALESCE(SUM(purchase_session_count), 0),
        COALESCE(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 0.0),
        COALESCE(1.0 * SUM(total_duration_minutes) / NULLIF(SUM(session_count), 0), 0.0)
    FROM filtered
    """
).fetchall()[0]

st.html(
    f"""
    <div class="card-row">
      <div class="card">
        <div class="card-label">Total Sessions</div>
        <div class="card-value">{sessions:,}</div>
      </div>
      <div class="card">
        <div class="card-label">Purchases</div>
        <div class="card-value">{purchases:,}</div>
      </div>
      <div class="card">
        <div class="card-label">Conversion Rate</div>
        <div class="card-value">{conv_pct:.2f}%</div>
      </div>
      <div class="card">
        <div class="card-label">Avg Duration</div>
        <div class="card-value">{avg_dur:.1f} min</div>
      </div>
    </div>
    """
)

if sessions == 0:
    st.info("No sessions match the selected filters.")
    st.stop()

st.divider()
st.subheader("Monthly Trend")

monthly_df = query_gold(
    """
    SELECT
        year_month,
        month_name,
        CAST(SUM(session_count) AS BIGINT) AS sessions,
        CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
        ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct,
        ROUND(1.0 * SUM(total_duration_minutes) / NULLIF(SUM(session_count), 0), 2) AS avg_duration_min
    FROM filtered
    GROUP BY year_month, month_name
    ORDER BY year_month
    """
).df()

col_m1, col_m2 = st.columns(2)
with col_m1:
    st.caption("Monthly Conversion Rate (%)")
    conv_chart = (
        alt.Chart(monthly_df)
        .mark_bar(color="#0F766E")
        .encode(
            x=alt.X("year_month:O", title="Month", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("conversion_pct:Q", title="Conversion (%)"),
            tooltip=["month_name", "sessions", "purchases", "conversion_pct"],
        )
        .properties(height=250)
    )
    st.altair_chart(conv_chart, width="stretch")

with col_m2:
    st.caption("Monthly Average Duration (minutes)")
    dur_chart = (
        alt.Chart(monthly_df)
        .mark_line(point=True, color="#D97706", strokeWidth=3)
        .encode(
            x=alt.X("year_month:O", title="Month", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("avg_duration_min:Q", title="Avg Duration (min)"),
            tooltip=["month_name", "avg_duration_min", "sessions"],
        )
        .properties(height=250)
    )
    st.altair_chart(dur_chart, width="stretch")

st.divider()
st.subheader("Device and Store Performance")

device_df = query_gold(
    """
    SELECT
        device_type,
        CAST(SUM(session_count) AS BIGINT) AS sessions,
        CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
        ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct
    FROM filtered
    GROUP BY device_type
    ORDER BY conversion_pct DESC
    """
).df()

rollup_df = query_gold(
    """
    SELECT
        CASE WHEN GROUPING(store_label) = 1 THEN 'All Stores' ELSE store_label END AS store,
        CASE WHEN GROUPING(device_type) = 1 THEN 'All Devices' ELSE device_type END AS device,
        CAST(SUM(session_count) AS BIGINT) AS sessions,
        CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
        ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct
    FROM filtered
    GROUP BY ROLLUP(store_label, device_type)
    ORDER BY GROUPING(store_label), store, GROUPING(device_type), conversion_pct DESC
    """
).df()

col_d1, col_d2 = st.columns(2)
with col_d1:
    st.caption("Conversion Rate by Device")
    dev_chart = (
        alt.Chart(device_df)
        .mark_bar(color="#0F766E")
        .encode(
            y=alt.Y("device_type:N", sort="-x", title="Device"),
            x=alt.X("conversion_pct:Q", title="Conversion (%)"),
            tooltip=["device_type", "sessions", "purchases", "conversion_pct"],
        )
        .properties(height=250)
    )
    st.altair_chart(dev_chart, width="stretch")

with col_d2:
    st.caption("Store and Device Summary (SQL ROLLUP)")
    st.dataframe(rollup_df, width="stretch", hide_index=True, height=250)

st.divider()
st.subheader("Browser and OS")

min_sessions = st.slider("Minimum sessions", 1, 50, 10, 1)
tech_df = query_gold(
    """
    SELECT
        device_type,
        browser_os_label,
        CAST(SUM(session_count) AS BIGINT) AS sessions,
        CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
        ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct
    FROM filtered
    GROUP BY device_type, browser_os_label
    HAVING SUM(session_count) >= ?
    ORDER BY conversion_pct DESC, sessions DESC
    """,
    extra_params=(min_sessions,),
).df()

col_t1, col_t2 = st.columns(2)
with col_t1:
    if tech_df.empty:
        st.info("No browser and OS combinations meet the minimum session count.")
    else:
        tech_chart = (
            alt.Chart(tech_df)
            .mark_bar(color="#0F766E")
            .encode(
                y=alt.Y("browser_os_label:N", sort="-x", title="Browser / OS"),
                x=alt.X("conversion_pct:Q", title="Conversion (%)"),
                color=alt.Color("device_type:N", title="Device"),
                tooltip=["device_type", "browser_os_label", "sessions", "purchases", "conversion_pct"],
            )
            .properties(height=260)
        )
        st.altair_chart(tech_chart, width="stretch")

with col_t2:
    st.dataframe(tech_df, width="stretch", hide_index=True, height=260)

st.divider()
st.subheader("Customer Summary")

tier_df = duckdb.sql(
    """
    SELECT
        customer_tier,
        CAST(COUNT(*) AS BIGINT) AS customers,
        CAST(SUM(total_sessions) AS BIGINT) AS sessions,
        CAST(SUM(total_purchases) AS BIGINT) AS purchases
    FROM read_parquet(?)
    GROUP BY customer_tier
    ORDER BY customers DESC
    """,
    params=[customer_file],
).df()

non_buyers_df = duckdb.sql(
    """
    SELECT
        customer_uuid,
        total_sessions,
        preferred_device,
        stores_visited_count
    FROM read_parquet(?)
    WHERE total_purchases = 0 AND total_sessions >= 5
    ORDER BY total_sessions DESC
    """,
    params=[customer_file],
).df()

col_c1, col_c2 = st.columns(2)
with col_c1:
    st.caption("Customers by Tier")
    tier_chart = (
        alt.Chart(tier_df)
        .mark_bar(color="#D97706")
        .encode(
            y=alt.Y("customer_tier:N", sort="-x", title="Tier"),
            x=alt.X("customers:Q", title="Customers"),
            tooltip=["customer_tier", "customers", "sessions", "purchases"],
        )
        .properties(height=240)
    )
    st.altair_chart(tier_chart, width="stretch")

with col_c2:
    st.caption("Frequent Browsers with 0 Purchases (5+ sessions)")
    st.dataframe(non_buyers_df, width="stretch", hide_index=True, height=240)

st.divider()
st.subheader("Pipeline Summary")

bronze_rows = (
    duckdb.sql(f"SELECT COUNT(*) FROM read_parquet('{BRONZE_PATH.as_posix()}')").fetchall()[0][0]
    if BRONZE_PATH.is_file()
    else 0
)
silver_rows = (
    duckdb.sql(f"SELECT COUNT(*) FROM read_parquet('{SILVER_PATH.as_posix()}')").fetchall()[0][0]
    if SILVER_PATH.is_file()
    else 0
)
gold_sessions, gold_purchases = duckdb.sql(
    "SELECT SUM(session_count), SUM(purchase_session_count) FROM read_parquet(?)",
    params=[gold_file],
).fetchall()[0]

st.html(
    f"""
    <div class="card-row">
      <div class="card">
        <div class="card-label">Bronze</div>
        <div class="card-value">{bronze_rows:,} rows</div>
        <div class="card-sub">Raw CSV ingested into bronze.parquet</div>
      </div>
      <div class="card">
        <div class="card-label">Silver</div>
        <div class="card-value">{silver_rows:,} rows</div>
        <div class="card-sub">Duplicates removed and missing values cleaned</div>
      </div>
      <div class="card">
        <div class="card-label">Gold</div>
        <div class="card-value">{gold_sessions:,} sessions</div>
        <div class="card-sub">{gold_purchases:,} purchases summarized for reporting</div>
      </div>
    </div>
    """
)
