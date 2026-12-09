from datetime import timedelta
from html import escape
from math import ceil
from pathlib import Path

import altair as alt
import duckdb
import streamlit as st


st.set_page_config(
    page_title="Website Sessions Gold Warehouse | DS313 ADBMS",
    layout="wide",
)

BASE_DIR = Path(__file__).resolve().parent
BRONZE_PATH = BASE_DIR / "bronze.parquet"
SILVER_PATH = BASE_DIR / "silver.parquet"
GOLD_PATH = BASE_DIR / "gold.parquet"
CUSTOMER_PATH = BASE_DIR / "gold_customer_360.parquet"
CSS_PATH = BASE_DIR / "styles.css"

if CSS_PATH.is_file():
    st.html(f"<style>{CSS_PATH.read_text(encoding='utf-8')}</style>")

if not GOLD_PATH.is_file() or not CUSTOMER_PATH.is_file():
    st.error("Gold artifacts not found. Run `extract.py`, `transform.py`, and `gold.py` first.")
    st.stop()

gold_posix = GOLD_PATH.as_posix()
customer_posix = CUSTOMER_PATH.as_posix()

first_day, last_day = duckdb.sql(
    "SELECT MIN(session_date), MAX(session_date) FROM read_parquet(?)",
    params=[gold_posix],
).fetchall()[0]

if first_day is None:
    st.info("Gold mart contains no sessions. Regenerate after adding session data.")
    st.stop()

st.html(
    f"""
    <div class="hero-kicker">DS313 ADBMS · Medallion Gold Presentation Layer</div>
    <h1 class="hero-title">Website Sessions Analytics Warehouse</h1>
    <p class="hero-subtitle">
        Powered by DuckDB + Apache Parquet · Curated window {first_day:%b %d, %Y} – {last_day:%b %d, %Y}
    </p>
    """
)

stores_list = [
    r[0]
    for r in duckdb.sql(
        "SELECT DISTINCT store_label FROM read_parquet(?) ORDER BY store_label",
        params=[gold_posix],
    ).fetchall()
]
devices_list = [
    r[0]
    for r in duckdb.sql(
        "SELECT DISTINCT device_type FROM read_parquet(?) ORDER BY device_type",
        params=[gold_posix],
    ).fetchall()
]
browsers_list = [
    r[0]
    for r in duckdb.sql(
        "SELECT DISTINCT browser_name FROM read_parquet(?) ORDER BY browser_name",
        params=[gold_posix],
    ).fetchall()
]

f1, f2, f3, f4 = st.columns([1.3, 1, 1, 1])
with f1:
    dates = st.date_input(
        "Date range",
        value=(first_day, last_day),
        min_value=first_day,
        max_value=last_day,
    )
with f2:
    selected_stores = st.multiselect("Stores", stores_list, placeholder="All stores")
with f3:
    selected_devices = st.multiselect("Devices", devices_list, placeholder="All devices")
with f4:
    selected_browsers = st.multiselect("Browsers", browsers_list, placeholder="All browsers")

if len(dates) != 2:
    st.info("Select both a start and end date to query the Gold layer.")
    st.stop()

start_date, end_date = dates
prior_end = start_date - timedelta(days=1)
prior_start = prior_end - (end_date - start_date)


def run_gold_query(sql: str, s_date=start_date, e_date=end_date, extra_params: tuple = ()):
    """Execute a parameterized DuckDB SQL query against filtered Gold records."""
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
            gold_posix,
            s_date,
            e_date,
            selected_stores,
            selected_stores,
            selected_devices,
            selected_devices,
            selected_browsers,
            selected_browsers,
            *extra_params,
        ],
    )


def show_chart(chart: alt.Chart, height: int = 260) -> None:
    st.altair_chart(
        chart.properties(height=height).configure_view(strokeOpacity=0),
        width="stretch",
    )


totals_sql = """
    SELECT
        COALESCE(SUM(session_count), 0) AS sessions,
        COALESCE(SUM(purchase_session_count), 0) AS purchases,
        COALESCE(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 0.0) AS conv_pct,
        COALESCE(1.0 * SUM(total_duration_minutes) / NULLIF(SUM(session_count), 0), 0.0) AS avg_dur,
        COALESCE(1.0 * SUM(total_pages_visited) / NULLIF(SUM(session_count), 0), 0.0) AS avg_pages,
        COALESCE(SUM(total_quality_score) / NULLIF(SUM(session_count), 0), 0.0) AS avg_qual
    FROM filtered
"""

cur_vals = run_gold_query(totals_sql).fetchall()[0]
sessions, purchases, conv_pct, avg_dur, avg_pages, avg_qual = cur_vals

prior_vals = run_gold_query(totals_sql, prior_start, prior_end).fetchall()[0]
p_sessions, p_purchases, p_conv_pct, p_avg_dur, p_avg_pages, p_avg_qual = prior_vals
has_prior = p_sessions > 0

if has_prior:
    partial_tag = " (partial prior window)" if prior_start < first_day else ""
    st.caption(
        f"Comparing {start_date:%b %d, %Y} – {end_date:%b %d, %Y} vs "
        f"{prior_start:%b %d, %Y} – {prior_end:%b %d, %Y}{partial_tag}"
    )


def fmt_delta(diff: float, suffix: str, invert_good: bool = False) -> tuple[str, str]:
    if not has_prior:
        return "Full selected window", ""
    cls = "pos" if (diff < 0 if invert_good else diff > 0) else ("neg" if diff != 0 else "")
    return f"{diff:+.2f}{suffix} vs prior", cls


d_sess_txt = f"{sessions - p_sessions:+,} vs prior" if has_prior else "Full selected window"
d_sess_cls = "pos" if (has_prior and sessions > p_sessions) else ("neg" if (has_prior and sessions < p_sessions) else "")
d_pur_txt = f"{purchases - p_purchases:+,} vs prior" if has_prior else "Full selected window"
d_pur_cls = "pos" if (has_prior and purchases > p_purchases) else ("neg" if (has_prior and purchases < p_purchases) else "")
d_conv_txt, d_conv_cls = fmt_delta(conv_pct - p_conv_pct, " pp")
d_dur_txt, d_dur_cls = fmt_delta(avg_dur - p_avg_dur, " min")
d_page_txt, d_page_cls = fmt_delta(avg_pages - p_avg_pages, " pgs")
d_qual_txt, d_qual_cls = fmt_delta(avg_qual - p_avg_qual, "")

st.html(
    f"""
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Total Sessions</div>
        <div class="kpi-value">{sessions:,}</div>
        <div class="kpi-delta {d_sess_cls}">{escape(d_sess_txt)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Purchase Sessions</div>
        <div class="kpi-value">{purchases:,}</div>
        <div class="kpi-delta {d_pur_cls}">{escape(d_pur_txt)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Conversion Rate</div>
        <div class="kpi-value">{conv_pct:.2f}%</div>
        <div class="kpi-delta {d_conv_cls}">{escape(d_conv_txt)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Avg Duration</div>
        <div class="kpi-value">{avg_dur:.1f} min</div>
        <div class="kpi-delta {d_dur_cls}">{escape(d_dur_txt)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Avg Pages / Session</div>
        <div class="kpi-value">{avg_pages:.2f}</div>
        <div class="kpi-delta {d_page_cls}">{escape(d_page_txt)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Avg Quality Score</div>
        <div class="kpi-value">{avg_qual:.3f}</div>
        <div class="kpi-delta {d_qual_cls}">{escape(d_qual_txt)}</div>
      </div>
    </div>
    """
)

if sessions == 0:
    st.info("No sessions match the active filter combination. Broaden your date or dimension filters.")
    st.stop()

device_rows = run_gold_query(
    """
    SELECT
        device_type,
        CAST(SUM(session_count) AS BIGINT) AS sessions,
        CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
        ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion
    FROM filtered
    GROUP BY device_type
    ORDER BY conversion DESC, device_type
    """
).fetchall()

lead_dev, lead_sess, lead_pur, lead_conv = device_rows[0]
if has_prior:
    banner_msg = (
        f"<strong>Period Shift:</strong> Sessions changed by <strong>{sessions - p_sessions:+,}</strong> "
        f"and conversion shifted by <strong>{conv_pct - p_conv_pct:+.2f} percentage points</strong> versus the prior window."
    )
else:
    caveat = " (small sample: under 10 purchases)" if lead_pur < 10 else ""
    banner_msg = (
        f"<strong>Key Takeaway:</strong> <strong>{escape(lead_dev.capitalize())}</strong> leads conversion at "
        f"<strong>{lead_conv:.2f}%</strong> ({lead_pur:,} purchases across {lead_sess:,} sessions){caveat}."
    )
st.html(f'<div class="insight-banner">{banner_msg}</div>')

TEAL = "#0F766E"
AMBER = "#D97706"
CRIMSON = "#C84B31"
SLATE = "#64748B"

tab1, tab2, tab3, tab4 = st.tabs(
    [
        "1. Overview & Funnel Trends",
        "2. Store & Device OLAP",
        "3. Tech Stack & Medallion Audit",
        "4. Customer 360 & Retention",
    ]
)

with tab1:
    monthly_df = run_gold_query(
        """
        SELECT
            year_month,
            month_name,
            CAST(SUM(session_count) AS BIGINT) AS sessions,
            CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
            ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct,
            ROUND(1.0 * SUM(total_duration_minutes) / NULLIF(SUM(session_count), 0), 2) AS avg_duration_min,
            ROUND(1.0 * SUM(total_pages_visited) / NULLIF(SUM(session_count), 0), 2) AS avg_pages
        FROM filtered
        GROUP BY year_month, month_name
        ORDER BY year_month
        """
    ).df()

    m_left, m_right = st.columns(2, gap="large")
    with m_left:
        st.subheader("Monthly Conversion Rate (%)")
        st.caption("Tracks purchase conversion across curated months.")
        c_conv = (
            alt.Chart(monthly_df)
            .mark_line(point=alt.OverlayMarkDef(size=85, filled=True), color=TEAL, strokeWidth=3)
            .encode(
                x=alt.X("year_month:O", title="Month", axis=alt.Axis(labelAngle=0)),
                y=alt.Y("conversion_pct:Q", title="Conversion (%)", scale=alt.Scale(zero=True)),
                tooltip=[
                    alt.Tooltip("month_name:N", title="Month"),
                    alt.Tooltip("sessions:Q", title="Sessions"),
                    alt.Tooltip("purchases:Q", title="Purchases"),
                    alt.Tooltip("conversion_pct:Q", title="Conversion (%)", format=".2f"),
                ],
            )
        )
        show_chart(c_conv, height=245)

    with m_right:
        st.subheader("Monthly Avg Session Duration (min)")
        st.caption("Shorter, higher-intent visits correlate with higher conversion.")
        c_dur = (
            alt.Chart(monthly_df)
            .mark_bar(color=AMBER, cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
            .encode(
                x=alt.X("year_month:O", title="Month", axis=alt.Axis(labelAngle=0)),
                y=alt.Y("avg_duration_min:Q", title="Avg Duration (min)"),
                tooltip=[
                    alt.Tooltip("month_name:N", title="Month"),
                    alt.Tooltip("avg_duration_min:Q", title="Avg Duration (min)", format=".2f"),
                    alt.Tooltip("avg_pages:Q", title="Avg Pages", format=".2f"),
                ],
            )
        )
        show_chart(c_dur, height=245)

    daily_df = run_gold_query(
        """
        , calendar AS (
            SELECT CAST(day AS DATE) AS day
            FROM generate_series(CAST(? AS DATE), CAST(? AS DATE), INTERVAL 1 DAY) AS t(day)
        ),
        daily_agg AS (
            SELECT
                c.day,
                COALESCE(SUM(f.session_count), 0) AS sessions
            FROM calendar c
            LEFT JOIN filtered f ON c.day = f.session_date
            GROUP BY c.day
        )
        SELECT
            CAST(day AS VARCHAR) AS day,
            CAST(sessions AS BIGINT) AS sessions,
            CASE
                WHEN COUNT(*) OVER w = 7 THEN ROUND(AVG(sessions) OVER w, 2)
                ELSE NULL
            END AS rolling_7d_avg
        FROM daily_agg
        WINDOW w AS (ORDER BY day ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)
        ORDER BY day
        """,
        extra_params=(start_date, end_date),
    ).df()

    weekly_df = run_gold_query(
        """
        SELECT
            CAST(DATE_TRUNC('week', session_date) AS VARCHAR) AS week,
            CAST(SUM(session_count) AS BIGINT) AS sessions,
            CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
            ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct,
            CASE
                WHEN DATE_TRUNC('week', session_date) < CAST(? AS DATE)
                  OR DATE_TRUNC('week', session_date) + INTERVAL 6 DAY > CAST(? AS DATE)
                THEN 'Partial week' ELSE 'Full week'
            END AS coverage,
            CASE
                WHEN SUM(purchase_session_count) < 10 THEN 'Small sample (<10)'
                ELSE '10+ purchases'
            END AS sample_flag
        FROM filtered
        GROUP BY DATE_TRUNC('week', session_date)
        ORDER BY week
        """,
        extra_params=(start_date, end_date),
    ).df()

    d_col, w_col = st.columns([3, 2], gap="large")
    with d_col:
        st.subheader("Daily Sessions & 7-Day Rolling Average")
        st.caption("Zero-session days preserved via DuckDB generate_series() calendar join.")
        base_d = alt.Chart(daily_df).encode(x=alt.X("day:T", title=None, axis=alt.Axis(format="%b %d")))
        l_raw = base_d.mark_line(color=SLATE, opacity=0.45).encode(
            y=alt.Y("sessions:Q", title="Sessions"),
            tooltip=[alt.Tooltip("day:T", title="Date"), alt.Tooltip("sessions:Q", title="Sessions")],
        )
        l_avg = base_d.mark_line(color=TEAL, strokeWidth=2.6).encode(
            y=alt.Y("rolling_7d_avg:Q", title="Sessions"),
            tooltip=[
                alt.Tooltip("day:T", title="Date"),
                alt.Tooltip("rolling_7d_avg:Q", title="7-day Avg", format=".2f"),
            ],
        )
        show_chart(l_raw + l_avg, height=240)

    with w_col:
        st.subheader("Weekly Conversion Stability")
        st.caption("Triangles = <10 purchases; hollow points = partial boundary weeks.")
        w_base = alt.Chart(weekly_df).encode(
            x=alt.X("week:T", title=None, axis=alt.Axis(format="%b %d")),
            y=alt.Y("conversion_pct:Q", title="Conversion (%)"),
        )
        w_line = w_base.mark_line(color=TEAL)
        w_pts = w_base.mark_point(color=TEAL, size=75, opacity=1).encode(
            shape=alt.Shape(
                "sample_flag:N",
                scale=alt.Scale(domain=["10+ purchases", "Small sample (<10)"], range=["circle", "triangle"]),
                legend=None,
            ),
            fill=alt.Fill(
                "coverage:N",
                scale=alt.Scale(domain=["Full week", "Partial week"], range=[TEAL, "#F8F6F1"]),
                legend=None,
            ),
            tooltip=[
                alt.Tooltip("week:T", title="Week of"),
                alt.Tooltip("sessions:Q", title="Sessions"),
                alt.Tooltip("purchases:Q", title="Purchases"),
                alt.Tooltip("conversion_pct:Q", title="Conversion (%)", format=".2f"),
                alt.Tooltip("coverage:N", title="Coverage"),
                alt.Tooltip("sample_flag:N", title="Sample"),
            ],
        )
        show_chart(w_line + w_pts, height=240)

with tab2:
    olap_left, olap_right = st.columns([1.1, 1.3], gap="large")
    with olap_left:
        st.subheader("Conversion by Device")
        scale_max = max(10, ceil(float(device_rows[0][3]) / 10) * 10)
        st.caption(f"Shared 0%–{scale_max}% scale across filtered traffic.")
        bars_html = []
        for dev, cnt, pur, rate in device_rows:
            small = " · Small sample (<10 purchases)" if pur < 10 else ""
            bars_html.append(
                f"""
                <div class="device-row">
                  <div class="device-label">
                    <strong>{escape(dev.capitalize())}</strong>
                    <strong>{rate:.2f}%</strong>
                  </div>
                  <div class="device-track"><span style="width:{float(rate) / scale_max * 100:.2f}%"></span></div>
                  <div class="device-detail">{cnt:,} sessions · {pur:,} purchases{small}</div>
                </div>
                """
            )
        st.html("".join(bars_html))

    with olap_right:
        st.subheader("Store × Device Conversion Heatmap")
        st.caption("Identifies device bottlenecks per store location.")
        heat_df = run_gold_query(
            """
            SELECT
                store_label,
                device_type,
                CAST(SUM(session_count) AS BIGINT) AS sessions,
                CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
                ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct
            FROM filtered
            GROUP BY store_label, device_type
            ORDER BY store_label, device_type
            """
        ).df()
        rect = (
            alt.Chart(heat_df)
            .mark_rect(cornerRadius=4)
            .encode(
                x=alt.X("device_type:N", title="Device"),
                y=alt.Y("store_label:N", title="Store"),
                color=alt.Color(
                    "conversion_pct:Q",
                    title="Conv %",
                    scale=alt.Scale(range=["#FDE68A", "#0F766E"]),
                ),
                tooltip=[
                    alt.Tooltip("store_label:N", title="Store"),
                    alt.Tooltip("device_type:N", title="Device"),
                    alt.Tooltip("sessions:Q", title="Sessions"),
                    alt.Tooltip("purchases:Q", title="Purchases"),
                    alt.Tooltip("conversion_pct:Q", title="Conversion (%)", format=".2f"),
                ],
            )
        )
        labels = (
            alt.Chart(heat_df)
            .mark_text(fontWeight="bold", fontSize=13)
            .encode(
                x="device_type:N",
                y="store_label:N",
                text=alt.Text("conversion_pct:Q", format=".1f"),
                color=alt.condition(
                    alt.datum.conversion_pct > 20,
                    alt.value("#FFFFFF"),
                    alt.value("#1D1A16"),
                ),
            )
        )
        show_chart(rect + labels, height=250)

    st.subheader("SQL OLAP ROLLUP(store_label, device_type)")
    st.caption("Store subtotals and grand total computed dynamically via GROUP BY ROLLUP + GROUPING().")
    rollup_df = run_gold_query(
        """
        SELECT
            CASE WHEN GROUPING(store_label) = 1 THEN 'All Stores (Grand Total)' ELSE store_label END AS store,
            CASE WHEN GROUPING(device_type) = 1 THEN 'All Devices (Subtotal)' ELSE device_type END AS device,
            CAST(SUM(session_count) AS BIGINT) AS sessions,
            CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
            ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct,
            ROUND(1.0 * SUM(total_duration_minutes) / NULLIF(SUM(session_count), 0), 2) AS avg_duration_min,
            ROUND(SUM(total_quality_score) / NULLIF(SUM(session_count), 0), 3) AS avg_quality
        FROM filtered
        GROUP BY ROLLUP(store_label, device_type)
        ORDER BY GROUPING(store_label), store, GROUPING(device_type), conversion_pct DESC
        """
    ).df()
    st.dataframe(rollup_df, width="stretch", hide_index=True)

with tab3:
    min_sessions = st.slider(
        "Minimum sessions filter (SQL HAVING SUM(session_count) >= N)",
        min_value=1,
        max_value=50,
        value=10,
        step=1,
    )
    tech_df = run_gold_query(
        """
        SELECT
            device_type,
            browser_os_label,
            CAST(SUM(session_count) AS BIGINT) AS sessions,
            CAST(SUM(purchase_session_count) AS BIGINT) AS purchases,
            ROUND(100.0 * SUM(purchase_session_count) / NULLIF(SUM(session_count), 0), 2) AS conversion_pct,
            ROUND(SUM(total_quality_score) / NULLIF(SUM(session_count), 0), 3) AS avg_quality,
            CAST(SUM(inconsistent_device_os_count) AS BIGINT) AS device_os_anomalies
        FROM filtered
        GROUP BY device_type, browser_os_label
        HAVING SUM(session_count) >= ?
        ORDER BY conversion_pct DESC, sessions DESC
        """,
        extra_params=(min_sessions,),
    ).df()

    t_left, t_right = st.columns([1.15, 1], gap="large")
    with t_left:
        st.subheader("Browser / OS Conversion Matrix")
        if tech_df.empty:
            st.info("No tech stacks meet the selected minimum session threshold.")
        else:
            tech_chart = (
                alt.Chart(tech_df)
                .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
                .encode(
                    y=alt.Y("browser_os_label:N", sort="-x", title=None),
                    x=alt.X("conversion_pct:Q", title="Conversion (%)"),
                    color=alt.Color(
                        "device_type:N",
                        title="Device",
                        scale=alt.Scale(domain=["mobile", "desktop", "tablet"], range=[TEAL, AMBER, CRIMSON]),
                    ),
                    tooltip=[
                        alt.Tooltip("device_type:N", title="Device"),
                        alt.Tooltip("browser_os_label:N", title="Browser / OS"),
                        alt.Tooltip("sessions:Q", title="Sessions"),
                        alt.Tooltip("purchases:Q", title="Purchases"),
                        alt.Tooltip("conversion_pct:Q", title="Conversion (%)", format=".2f"),
                    ],
                )
            )
            show_chart(tech_chart, height=280)

    with t_right:
        st.subheader("Tech Stack Breakdown")
        st.dataframe(tech_df, width="stretch", hide_index=True, height=280)

    st.subheader("Medallion Data Lineage & Quality Audit")
    bronze_rows = (
        duckdb.sql(f"SELECT COUNT(*) FROM read_parquet('{BRONZE_PATH.as_posix()}')").fetchall()[0][0]
        if BRONZE_PATH.is_file()
        else 0
    )
    silver_rows, silver_anomalies = (
        duckdb.sql(
            f"""
            SELECT
                COUNT(*),
                SUM(CASE WHEN NOT is_device_os_consistent THEN 1 ELSE 0 END)
            FROM read_parquet('{SILVER_PATH.as_posix()}')
            """
        ).fetchall()[0]
        if SILVER_PATH.is_file()
        else (0, 0)
    )
    gold_total_sess, gold_total_pur = duckdb.sql(
        "SELECT SUM(session_count), SUM(purchase_session_count) FROM read_parquet(?)",
        params=[gold_posix],
    ).fetchall()[0]

    st.html(
        f"""
        <div class="lineage-grid">
          <div class="lineage-card">
            <span class="lineage-badge badge-bronze">Bronze · Raw Parquet</span>
            <div class="lineage-metric">{bronze_rows:,} rows</div>
            <div class="lineage-note">
              Lossless ingestion from <code>website_sessions.csv</code>.<br>
              Contains 14 exact duplicate rows and 21 NULL quality scores.
            </div>
          </div>
          <div class="lineage-card">
            <span class="lineage-badge badge-silver">Silver · Cleaned Parquet</span>
            <div class="lineage-metric">{silver_rows:,} rows</div>
            <div class="lineage-note">
              Deduplicated prior to window mean imputation (0 NULLs remaining).<br>
              <code>{silver_anomalies:,}</code> Device–OS mismatches flagged via <code>is_device_os_consistent</code>.
            </div>
          </div>
          <div class="lineage-card">
            <span class="lineage-badge badge-gold">Gold · Star Schema & Marts</span>
            <div class="lineage-metric">{gold_total_sess:,} sessions · {gold_total_pur:,} buys</div>
            <div class="lineage-note">
              4 dimensions + <code>fact_sessions</code> in <code>gold_warehouse.duckdb</code>.<br>
              Weighted conversion reconciled at <strong>{100.0 * gold_total_pur / gold_total_sess:.2f}%</strong>.
            </div>
          </div>
        </div>
        """
    )

with tab4:
    c_left, c_right = st.columns(2, gap="large")
    tier_df = duckdb.sql(
        """
        SELECT
            customer_tier,
            CAST(COUNT(*) AS BIGINT) AS customers,
            CAST(SUM(total_sessions) AS BIGINT) AS sessions,
            CAST(SUM(total_purchases) AS BIGINT) AS purchases
        FROM read_parquet(?)
        GROUP BY customer_tier
        ORDER BY purchases DESC, sessions DESC
        """,
        params=[customer_posix],
    ).df()

    loyalty_df = duckdb.sql(
        """
        SELECT
            CAST(stores_visited_count AS VARCHAR) || ' Store(s)' AS stores_visited,
            CAST(COUNT(*) AS BIGINT) AS customers,
            ROUND(100.0 * SUM(total_purchases) / NULLIF(SUM(total_sessions), 0), 2) AS conversion_pct
        FROM read_parquet(?)
        GROUP BY stores_visited_count
        ORDER BY stores_visited_count
        """,
        params=[customer_posix],
    ).df()

    with c_left:
        st.subheader("Customer Behavioral Tiers (112 Customers)")
        tier_chart = (
            alt.Chart(tier_df)
            .mark_bar(color=TEAL, cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
            .encode(
                y=alt.Y("customer_tier:N", sort="-x", title=None),
                x=alt.X("customers:Q", title="Customers"),
                tooltip=[
                    alt.Tooltip("customer_tier:N", title="Tier"),
                    alt.Tooltip("customers:Q", title="Customers"),
                    alt.Tooltip("sessions:Q", title="Sessions"),
                    alt.Tooltip("purchases:Q", title="Purchases"),
                ],
            )
        )
        show_chart(tier_chart, height=230)

    with c_right:
        st.subheader("Cross-Store Shopping Loyalty")
        loyalty_chart = (
            alt.Chart(loyalty_df)
            .mark_bar(color=AMBER, cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
            .encode(
                x=alt.X("stores_visited:O", title="Distinct Stores Visited", axis=alt.Axis(labelAngle=0)),
                y=alt.Y("customers:Q", title="Customers"),
                tooltip=[
                    alt.Tooltip("stores_visited:N", title="Stores Visited"),
                    alt.Tooltip("customers:Q", title="Customers"),
                    alt.Tooltip("conversion_pct:Q", title="Conversion (%)", format=".2f"),
                ],
            )
        )
        show_chart(loyalty_chart, height=230)

    st.subheader("Retargeting Queue: High-Intent Non-Converters")
    st.caption("Customers exposed via public UUID identifiers (8 uuid.pptx Hybrid Key Option 3) with 0 purchases.")
    min_cust_sessions = st.slider("Minimum sessions per non-converter", 1, 15, 5, 1)
    retarget_df = duckdb.sql(
        """
        SELECT
            customer_uuid,
            customer_tier,
            total_sessions,
            stores_visited_count,
            preferred_device,
            avg_duration_minutes,
            avg_pages_visited,
            avg_quality_score,
            last_session_date
        FROM read_parquet(?)
        WHERE total_purchases = 0
          AND total_sessions >= ?
        ORDER BY total_sessions DESC, avg_quality_score DESC
        """,
        params=[customer_posix, min_cust_sessions],
    ).df()
    st.dataframe(retarget_df, width="stretch", hide_index=True)
