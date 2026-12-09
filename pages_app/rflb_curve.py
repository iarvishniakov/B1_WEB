import numpy as np
import altair as alt
import pandas as pd
import streamlit as st

from db import get_conn


# ============================================================
# SETTINGS
# ============================================================

BOND_PREFIX = "OFZ-PD "


# ============================================================
# BASIC HELPERS
# ============================================================

def clean_text(value):
    if value is None:
        return ""

    return str(value).strip()


def to_float(value):
    value = pd.to_numeric(
        value,
        errors="coerce",
    )

    if pd.isna(value):
        return None

    return float(value)


# ============================================================
# LOAD STATIC OFZ UNIVERSE
#
# b1_static_data_moex is reference/static data.
#
# Select every instrument where:
#
#     instrument_sn starts with "OFZ-PD "
#
# ============================================================

@st.cache_resource
def load_ofz_universe():
    conn = get_conn()

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                instrument_code,
                instrument_sn
            FROM public.b1_static_data_moex
            WHERE instrument_sn LIKE 'OFZ-PD %'
            ORDER BY instrument_sn
            """
        )

        rows = cur.fetchall()

    df = pd.DataFrame(
        rows,
        columns=[
            "instrument_code",
            "instrument_sn",
        ],
    )

    if df.empty:
        return df

    df["instrument_code"] = (
        df["instrument_code"]
        .fillna("")
        .astype(str)
        .str.strip()
    )

    df["instrument_sn"] = (
        df["instrument_sn"]
        .fillna("")
        .astype(str)
        .str.strip()
    )

    # --------------------------------------------------------
    # GRAPH LABEL
    #
    # OFZ-PD 26243 -> 243
    # OFZ-PD 26252 -> 252
    # --------------------------------------------------------

    df["label"] = (
        df["instrument_sn"]
        .str[-3:]
    )

    return df


# ============================================================
# LOAD LIVE DATA
#
# Current duration / yield comes from md_snap_moex.
#
# IMPORTANT:
# Matching is:
#
#     b1_static_data_moex.instrument_code
#           =
#     md_snap_moex.id
#
# ============================================================

def load_live_ofz_data(
    universe,
):
    if universe.empty:
        return pd.DataFrame(
            columns=[
                "instrument_code",
                "instrument_sn",
                "label",
                "duration",
                "yield",
            ]
        )

    instrument_codes = (
        universe[
            "instrument_code"
        ]
        .dropna()
        .astype(str)
        .str.strip()
        .tolist()
    )

    instrument_codes = [
        code
        for code
        in instrument_codes
        if code
    ]

    if not instrument_codes:
        return pd.DataFrame(
            columns=[
                "instrument_code",
                "instrument_sn",
                "label",
                "duration",
                "yield",
            ]
        )

    conn = get_conn()

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                id,
                duration,
                yield
            FROM public.md_snap_moex
            WHERE id = ANY(%s)
            """,
            (
                instrument_codes,
            ),
        )

        rows = cur.fetchall()

    live = pd.DataFrame(
        rows,
        columns=[
            "instrument_code",
            "duration",
            "yield",
        ],
    )

    if live.empty:
        return pd.DataFrame(
            columns=[
                "instrument_code",
                "instrument_sn",
                "label",
                "duration",
                "yield",
            ]
        )

    live["instrument_code"] = (
        live["instrument_code"]
        .fillna("")
        .astype(str)
        .str.strip()
    )

    live["duration"] = pd.to_numeric(
        live["duration"],
        errors="coerce",
    )

    live["yield"] = pd.to_numeric(
        live["yield"],
        errors="coerce",
    )

    # --------------------------------------------------------
    # MERGE STATIC + LIVE
    #
    # Inner join means:
    # if instrument_code is not present in md_snap_moex.id,
    # the bond is NOT included.
    # --------------------------------------------------------

    result = (
        universe.merge(
            live,
            on="instrument_code",
            how="inner",
        )
    )

    # --------------------------------------------------------
    # REMOVE ROWS WITHOUT CURVE DATA
    # --------------------------------------------------------

    # --------------------------------------------------------
    # REMOVE ROWS WITHOUT CURVE DATA
    # --------------------------------------------------------

    result = (
        result
        .dropna(
            subset=[
                "duration",
                "yield",
            ]
        )
        .copy()
    )

    # --------------------------------------------------------
    # FILTER BONDS
    #
    # 1. Keep duration >= 366 days (fit limited to 6 years)
    # 2. Exclude instrument_sn ending with "V"
    # --------------------------------------------------------

    result = (
        result[
            (result["duration"] >= 366)
            &
            (
                ~result["instrument_sn"]
                .astype(str)
                .str.strip()
                .str.upper()
                .str.endswith("V")
            )
            ]
        .copy()
    )

    # --------------------------------------------------------
    # DURATION
    #
    # md_snap_moex duration is stored in days.
    # Convert to years for the curve AFTER filtering.
    # --------------------------------------------------------

    result["duration"] = (
            result["duration"]
            / 365.0
    )

    # --------------------------------------------------------
    # YIELD
    #
    # Handle either:
    #
    # 0.1595 -> 15.95%
    # or
    # 15.95  -> 15.95%
    #
    # We keep an actual percentage-point number for Altair:
    #
    # 15.95
    # --------------------------------------------------------

    def normalize_yield(value):
        value = to_float(
            value
        )

        if value is None:
            return None

        if abs(value) <= 1:
            return value * 100.0

        return value

    result["yield"] = (
        result["yield"]
        .apply(
            normalize_yield
        )
    )

    result = (
        result
        .dropna(
            subset=[
                "duration",
                "yield",
            ]
        )
        .sort_values(
            "duration"
        )
        .reset_index(
            drop=True
        )
    )

    return result


# ============================================================
# BUILD CURVE CHART
# ============================================================

def fit_rflb_curve(df, threshold_bps=25):
    data = df.copy()
    x = data["duration"].to_numpy(dtype=float)
    y = data["yield"].to_numpy(dtype=float)
    finite = np.isfinite(x) & np.isfinite(y)
    valid = finite & (x <= 6.0)
    data["outside_fit_range"] = finite & (x > 6.0)
    data["outlier"] = False
    data["residual_bps"] = np.nan
    empty = pd.DataFrame(columns=["duration", "yield"])
    if valid.sum() < 5 or len(np.unique(x[valid])) < 4:
        return data, empty
    x0, scale = x[valid].mean(), x[valid].std()
    z = (x - x0) / scale
    design = np.vander(z, 4)
    a, b = design[valid], y[valid]
    # Upper expectile pilot: low yields have less influence.
    coef = np.linalg.lstsq(a, b, rcond=None)[0]
    for _ in range(100):
        w = np.sqrt(np.where(b >= a @ coef, 0.85, 0.15))
        nxt = np.linalg.lstsq(a * w[:, None], b * w, rcond=None)[0]
        if np.max(np.abs(nxt - coef)) < 1e-9:
            coef = nxt
            break
        coef = nxt
    keep = valid.copy()
    for _ in range(len(data) + 1):
        nxt = keep & (y - design @ coef >= -threshold_bps / 100.0)
        if nxt.sum() < 5 or len(np.unique(x[nxt])) < 4:
            return data, empty
        new_coef = np.linalg.lstsq(design[nxt], y[nxt], rcond=None)[0]
        stable = np.array_equal(nxt, keep) and np.max(np.abs(new_coef - coef)) < 1e-9
        keep, coef = nxt, new_coef
        if stable:
            break
    data["outlier"] = valid & ~keep
    data["residual_bps"] = np.where(valid, (y - design @ coef) * 100, np.nan)
    grid = np.linspace(x[keep].min(), x[keep].max(), 200)
    curve = pd.DataFrame({"duration": grid, "yield": np.polyval(coef, (grid-x0)/scale)})
    return data, curve


def build_rflb_chart(data, curve, history=None):
    x = alt.X("duration:Q", title="Duration, years", scale=alt.Scale(zero=False), axis=alt.Axis(format=".1f"))
    y = alt.Y("yield:Q", title="Yield", scale=alt.Scale(zero=False), axis=alt.Axis(labelExpr="format(datum.value, '.2f') + '%'") )
    points = alt.Chart(data).mark_circle(size=140, opacity=0.8).encode(
        x=x, y=y,
        color=alt.condition(alt.datum.outlier | alt.datum.outside_fit_range, alt.value("#888888"), alt.value("#79add5")),
        tooltip=[alt.Tooltip("instrument_sn:N", title="Bond"), alt.Tooltip("duration:Q", format=".2f"), alt.Tooltip("yield:Q", format=".2f"), alt.Tooltip("residual_bps:Q", title="Deviation, bps", format=".1f"), alt.Tooltip("outlier:N"), alt.Tooltip("outside_fit_range:N", title="Duration > 6 years")])
    labels = alt.Chart(data).mark_text(align="left", dx=8, dy=-7, fontSize=12, color="#999999").encode(x=x,y=y,text="label:N")
    line = alt.Chart(curve).mark_line(color="#79add5", strokeWidth=2.5).encode(x=x,y=y,tooltip=[alt.Tooltip("duration:Q",format=".2f"),alt.Tooltip("yield:Q",title="Fitted yield",format=".2f")])
    chart = line + points + labels
    if history:
        hist = pd.concat(history, ignore_index=True)
        historical = alt.Chart(hist).mark_line(strokeWidth=2).encode(
            x=x, y=y, color=alt.Color("series:N", title="Historical curves", scale=alt.Scale(range=["#f59e0b", "#a78bfa", "#2ca58d"])),
            tooltip=["series:N", alt.Tooltip("duration:Q", format=".2f"), alt.Tooltip("yield:Q", format=".2f")])
        chart = historical + chart
    return chart.properties(width=850,height=560)


def load_snapshots():
    with get_conn().cursor() as cur:
        cur.execute("""SELECT snapshot_date, is_weekly, curve FROM public.b1_rflb_snapshots
            WHERE snapshot_date < (now() AT TIME ZONE 'Europe/Moscow')::date
            ORDER BY snapshot_date DESC""")
        return cur.fetchall()



def render_rflb_curve_page():
    st.subheader("RFLB Curve")
    universe = load_ofz_universe()
    data = load_live_ofz_data(universe)
    if data.empty:
        st.warning("No matching OFZ-PD instruments with duration/yield.")
        return
    threshold = st.number_input("Low-yield outlier threshold (bps)", min_value=5, max_value=200, value=25, step=5, key="rflb_threshold")
    data, curve = fit_rflb_curve(data, threshold)
    if curve.empty:
        st.warning("Insufficient observations for a stable cubic fit.")
    else:
        st.caption(f"Included: {(~data['outlier'] & ~data['outside_fit_range']).sum()} | Low-yield outliers: {data['outlier'].sum()} | Duration > 6y: {data['outside_fit_range'].sum()}")
    history = []
    try:
        snapshots = load_snapshots()
    except Exception as exc:
        snapshots = []
        st.warning(f"Historical snapshots unavailable: {exc}")
    if snapshots:
        previous = snapshots[0]
        history.append(pd.DataFrame(previous[2]).assign(series=f"Previous: {previous[0]}"))
        weekly = {str(d): points for d, weekly_flag, points in snapshots if weekly_flag and d != previous[0]}
        selected = st.multiselect("Weekly curves (up to 2)", list(weekly), max_selections=2, key="rflb_weekly")
        for d in selected:
            history.append(pd.DataFrame(weekly[d]).assign(series=d))
        st.caption(f"Current: blue | Previous snapshot: {previous[0]} | Historical fits: 25 bps")
    else:
        st.caption("No previous snapshot available yet.")
    st.altair_chart(build_rflb_chart(data, curve, history), use_container_width=False)
    if st.toggle("Show data", value=False, key="rflb_show_data"):
        display = data[["instrument_sn", "duration", "yield", "residual_bps", "outlier", "outside_fit_range"]].copy()
        st.dataframe(display, hide_index=True, column_config={"duration": st.column_config.NumberColumn(format="%.2f"), "yield": st.column_config.NumberColumn(format="%.2f%%"), "residual_bps": st.column_config.NumberColumn(format="%.1f")})
