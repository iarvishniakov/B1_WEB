import os
import math
import json
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen
from urllib.parse import urlencode
from decimal import Decimal

import pandas as pd
import streamlit as st

from db import get_conn
from market_data_service import get_effective_ib_data
from formatters import fmt_auto


@st.cache_data(ttl=1)
def load_price_mapping_data():
    sql = """
        SELECT contract, bid, ask, pc1, r1, pc2, r2,
               p1_b, p2_b, map_src_c, p1_a, p2_a
        FROM public.b1_price_mapping
    """
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(sql)
        rows = cur.fetchall()
        cols = [d.name for d in cur.description]
    mapping = pd.DataFrame(rows, columns=cols)

    # Fetch all effective IB contracts, including the A1 fallback.
    md = get_effective_ib_data()
    needed = ["contract", "bid", "ask", "trade_status", "delayed"]
    if md.empty or "contract" not in md.columns:
        md = pd.DataFrame(columns=needed)
    else:
        for col in needed:
            if col not in md.columns:
                md[col] = None
        md = md[needed].copy()
    return mapping, md


def build_price_mapping(df_mapping: pd.DataFrame, df_md: pd.DataFrame) -> pd.DataFrame:
    cols = ["contract", "bid", "ask", "pc1", "pc2", "src", "ratio", "src.bid", "src.ask", "src ts"]
    if df_mapping.empty:
        return pd.DataFrame(columns=cols)

    out = df_mapping.copy()
    for col in ("contract", "pc1", "pc2", "map_src_c"):
        out[col] = out[col].fillna("").astype(str).str.strip()
    for col in ("bid", "ask", "r1", "r2", "p1_b", "p2_b", "p1_a", "p2_a"):
        out[col] = pd.to_numeric(out[col], errors="coerce")

    md = df_md.copy()
    for col in ("contract", "trade_status", "delayed"):
        if col not in md.columns:
            md[col] = ""
        md[col] = md[col].fillna("").astype(str).str.strip()
    for col in ("bid", "ask"):
        if col not in md.columns:
            md[col] = None
        md[col] = pd.to_numeric(md[col], errors="coerce")
    md = md.drop_duplicates("contract", keep="last").set_index("contract")
    quotes = md.to_dict("index")

    results = []
    for _, row in out.iterrows():
        contract = row["contract"]
        candidates = []
        for n in (1, 2):
            pc = row[f"pc{n}"]
            if not pc:
                continue
            ratio = row[f"r{n}"]
            bid, ask = row[f"p{n}_b"], row[f"p{n}_a"]
            status = ""
            if pc.startswith("IB:"):
                effective = quotes.get(pc)
                if effective is not None:
                    bid, ask = effective["bid"], effective["ask"]
                    status = (effective["trade_status"] + " " + effective["delayed"]).strip()
                    # The effective quote must be open and have a valid bid/ask.
                    valid = (
                        effective["trade_status"].lower() in ("open", "trading")
                        and pd.notna(bid) and pd.notna(ask)
                        and bid > 0 and ask > 0 and bid <= ask
                    )
                else:
                    valid = False
            else:
                # Preserve existing database-supplied mapping for non-IB sources.
                valid = (pd.notna(bid) and pd.notna(ask) and bid > 0 and ask > 0 and bid <= ask)
            if pd.isna(ratio) or ratio <= 0:
                valid = False
            candidates.append(dict(pc=pc, ratio=ratio, bid=bid, ask=ask, status=status, valid=valid))

        # Respect the upstream selected source when it remains valid.
        selected = next((c for c in candidates if c["pc"] == row["map_src_c"] and c["valid"]), None)
        if selected is None:
            selected = next((c for c in candidates if c["valid"]), None)

        if selected is not None:
            src = selected["pc"]
            ratio = selected["ratio"]
            src_bid, src_ask = selected["bid"], selected["ask"]
            bid, ask = src_bid * ratio, src_ask * ratio
            src_ts = selected["status"]
        else:
            src = "no mapping"
            ratio = None
            src_bid = src_ask = None
            bid = ask = 0.0
            src_ts = ""

        results.append({
            "contract": contract.removeprefix("MP:"),
            "pc1": row["pc1"],
            "pc2": row["pc2"],
            "bid": bid,
            "ask": ask,
            "src": src.removeprefix("IB:"),
            "ratio": ratio,
            "src.bid": src_bid,
            "src.ask": src_ask,
            "src ts": src_ts,
        })
    return pd.DataFrame(results, columns=cols)


def style_price_mapping(df: pd.DataFrame):
    def style_src(value):
        if str(value).strip().lower() == "no mapping":
            return "color: red; text-align: center;"
        return "color: green; text-align: center;"

    return (
        df.style
        .format({
            "bid": lambda x: "" if pd.isna(x) else f"{x:,.2f}",
            "ask": lambda x: "" if pd.isna(x) else f"{x:,.2f}",
            "ratio": fmt_auto,
            "src.bid": fmt_auto,
            "src.ask": fmt_auto,
        })
        .set_properties(**{"text-align": "center"})
        .set_properties(subset=["contract"], **{"font-weight": "bold", "text-align": "center"})
        .set_table_styles([{"selector": "th", "props": [("text-align", "center")]}])
        .map(style_src, subset=["src"])
    )


def render_price_mapping_page():
    df_mapping, df_md = load_price_mapping_data()
    df_price_mapping = build_price_mapping(df_mapping, df_md)
    st.dataframe(style_price_mapping(df_price_mapping), width="stretch", hide_index=True)

    render_metals_calibration(df_mapping)


METALS = {"MP:XPTUSD": "platinum", "MP:XPDUSD": "palladium"}
SNAP_KEY = "pm_metals_snapshot"


def _positive(value):
    try:
        v = float(value)
        return v if math.isfinite(v) and v > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _read_metals(key):
    if not key:
        raise ValueError("Set METALS_DEV_API_KEY in Streamlit secrets or environment.")
    url = "https://api.metals.dev/v1/latest?" + urlencode({
        "api_key": key, "currency": "USD", "unit": "toz"})
    try:
        with urlopen(url, timeout=12) as response:
            data = json.load(response)
    except Exception:
        raise ValueError("Metals.dev request failed. Check API key, quota and connection.") from None
    if data.get("status") != "success" or data.get("currency") != "USD" or data.get("unit") != "toz":
        raise ValueError("Unexpected Metals.dev response (expected USD/toz).")
    prices = {c: _positive(data.get("metals", {}).get(m)) for c, m in METALS.items()}
    if any(v is None for v in prices.values()):
        raise ValueError("Missing or invalid metal spot price.")
    return prices


def _read_calibration_quotes():
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute("SELECT contract, pc1, pc2, r1, r2 FROM public.b1_price_mapping WHERE contract IN (%s, %s)", tuple(METALS))
        mapping = pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
    mapping = mapping[mapping.contract.isin(METALS)].set_index("contract")
    if not mapping.index.is_unique or set(mapping.index) != set(METALS):
        raise ValueError("Expected one mapping row for each metal.")
    contracts = list({str(mapping.at[c, p]) for c in METALS for p in ("pc1", "pc2")})
    md = get_effective_ib_data(contracts)
    quotes = md.drop_duplicates("contract", keep="last").set_index("contract").to_dict("index") if not md.empty else {}
    return mapping, quotes, pd.Timestamp.now(tz="UTC")


def _capture_metals(target):
    key = os.environ.get("METALS_DEV_API_KEY") or st.secrets.get("METALS_DEV_API_KEY")
    if not key:
        raise ValueError("Set METALS_DEV_API_KEY in Streamlit secrets or environment.")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_read_metals, key)
        mapping, quotes, now = _read_calibration_quotes()
        prices = future.result()
    rows = []
    for c in METALS:
        row = mapping.loc[c]
        item = {"contract": c, "Mid": prices[c]}
        for n in (1, 2):
            pc = str(row[f"pc{n}"])
            q = quotes.get(pc, {})
            b, a = _positive(q.get("bid")), _positive(q.get("ask"))
            qt = pd.to_datetime(q.get("snapshot_at"), utc=True, errors="coerce")
            valid = (b is not None and a is not None and b <= a
                     and str(q.get("trade_status", "")).lower() in ("open", "trading")
                     and str(q.get("delayed", "")).lower() != "d"
                     and pd.notna(qt) and -5 <= (now-qt).total_seconds() <= 90)
            mid = (b+a)/2 if valid else None
            item.update({f"pc{n}": pc, f"Mid Pc{n}": mid,
                         f"r{n} Current": prices[c]/mid if mid else None,
                         f"r{n} original": row[f"r{n}"],
                         f"pc{n} timestamp": str(qt),
                         f"pc{n} source": str(q.get("effective_source", "IB"))})
        rows.append(item)
    return {"rows": rows, "captured": str(now), "target": str(target)}


def _push_metals(snapshot, edited):
    if set(edited.index) != set(METALS):
        raise ValueError("Unexpected assets in editor.")
    saved = {}
    conn = get_conn()
    with conn.transaction():
        with conn.cursor() as cur:
            for row in snapshot["rows"]:
                c = row["contract"]
                if any(row[f"Mid Pc{n}"] is None for n in (1, 2)):
                    raise ValueError("Missing valid source quotes; take a new snapshot.")
                vals = [_positive(edited.at[c, f"r{n} Current"]) for n in (1, 2)]
                if any(v is None for v in vals):
                    raise ValueError("All ratios must be positive finite numbers.")
                cur.execute("""UPDATE public.b1_price_mapping SET r1=%s, r2=%s
                    WHERE contract=%s AND pc1=%s AND pc2=%s
                    RETURNING r1, r2""",
                    (Decimal(str(vals[0])), Decimal(str(vals[1])), c, row["pc1"], row["pc2"]))
                if cur.rowcount != 1:
                    raise ValueError("Source contracts changed or mapping row missing. Get a new snapshot.")
                saved[c] = cur.fetchone()
    load_price_mapping_data.clear()
    return saved


def render_metals_calibration(mapping):
    st.divider()
    st.subheader("Metals Ratio Calibration")
    pending = "pm_metals_target"
    if st.button("Get Snapshot", key="pm_metals_get", disabled=pending in st.session_state):
        st.session_state[pending] = pd.Timestamp.now(tz="UTC").floor("min") + pd.Timedelta(seconds=67)
    if pending in st.session_state:
        target = st.session_state[pending]
        countdown = st.empty()
        try:
            while True:
                remaining = (target - pd.Timestamp.now(tz="UTC")).total_seconds()
                if remaining <= 0:
                    break
                countdown.info(f"Waiting for synchronized snapshot: {math.ceil(remaining)} s | {target:%H:%M:%S} UTC")
                time.sleep(min(1, remaining))
            countdown.info("Capturing IBKR and Metals.dev quotes...")
            st.session_state.pop(pending, None)
            if (pd.Timestamp.now(tz="UTC") - target).total_seconds() > 5:
                raise ValueError("Capture window missed. Get a new snapshot.")
            snapshot = _capture_metals(target)
            st.session_state[SNAP_KEY] = snapshot
            st.session_state.pop("pm_metals_notice", None)
        except Exception as exc:
            st.session_state.pop(SNAP_KEY, None)
            st.error(str(exc) if isinstance(exc, ValueError) else "Snapshot failed. Check database connection.")
        finally:
            countdown.empty()
    if st.session_state.get("pm_metals_notice"):
        st.success(st.session_state["pm_metals_notice"])
    snap = st.session_state.get(SNAP_KEY)
    if not snap:
        st.caption("Get Snapshot to capture both metals and calculate ratios.")
        return
    st.caption(f"Snapshot captured: {snap['captured']} | Metals.dev: USD/toz")
    target = pd.to_datetime(snap.get("target"), utc=True, errors="coerce")
    if pd.notna(target):
        st.caption(f"Scheduled capture: {target:%H:%M:%S} UTC")
        for row in snap["rows"]:
            for n in (1, 2):
                qt = pd.to_datetime(row.get(f"pc{n} timestamp"), utc=True, errors="coerce")
                if pd.notna(qt):
                    delta = (qt - target.floor("min")).total_seconds()
                    st.caption(f"{row['contract']} | {row[f'pc{n}']} | {row.get(f'pc{n} source', 'IB')} | {qt:%H:%M:%S} UTC ({delta:+.1f} s vs minute)")
                    if delta < 0:
                        st.warning(f"{row[f'pc{n}']}: quote predates target minute.")
    # Stable editor input across global refreshes; live used ratios shown separately if changed.
    df = pd.DataFrame(snap["rows"]).set_index("contract")
    df["Asset"] = df.index.map(lambda c: c.removeprefix("MP:"))
    for n in (1, 2):
        df[f"r{n} used"] = pd.to_numeric(df[f"r{n} original"], errors="coerce")
    cols = ["Asset", "Mid", "Mid Pc1", "Mid Pc2", "r1 Current", "r2 Current", "r1 used", "r2 used"]
    df = df[cols]
    for c in cols[1:]:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    invalid = df[["Mid Pc1", "Mid Pc2"]].isna().any().any()
    if invalid:
        st.warning("One or more source quotes are closed, stale or invalid. Push disabled.")
    edited = st.data_editor(df, hide_index=True, width="stretch", num_rows="fixed",
        key="pm_metals_editor_" + snap["captured"] + "_" + str(snap.get("revision", 0)),
        disabled=[c for c in cols if c not in ("r1 Current", "r2 Current")],
        column_config={c: st.column_config.NumberColumn(c, format="%.8f" if c.startswith("r") else "%.4f") for c in cols[1:]})
    st.caption("Only r1 Current and r2 Current are editable. Push checks source contracts, not previous ratios.")
    if st.button("Push", type="primary", disabled=bool(invalid), key="pm_metals_push"):
        try:
            saved = _push_metals(snap, edited)
            for row in snap["rows"]:
                c = row["contract"]
                for n in (1, 2):
                    row[f"r{n} original"] = saved[c][n-1]
                    row[f"r{n} Current"] = float(saved[c][n-1])
            snap["revision"] = snap.get("revision", 0) + 1
            st.session_state[SNAP_KEY] = snap
            st.session_state["pm_metals_notice"] = "Ratios updated successfully."
            st.rerun()
        except Exception as exc:
            st.error(str(exc) if isinstance(exc, ValueError) else "Push failed; transaction rolled back.")
