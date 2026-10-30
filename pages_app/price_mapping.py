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
    cols = ["contract", "bid", "ask", "src", "ratio", "src.bid", "src.ask", "src ts"]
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
