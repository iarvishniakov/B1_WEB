from __future__ import annotations

import pandas as pd
import streamlit as st

from pages_app.models import (
    ModelContext, load_reference_data, load_live_data, read_table,
    to_float, calc_mirror, calc_mirror_fx, calc_curve, calc_etf,
)
from pages_app.fair_values import (
    clean_text, load_display_settings, fmt_edge, fmt_pct, fmt_int,
)

INPUT_TABLE = 'b1_spreads_fv_input'
COLUMNS = ['Desc', 'Value', 'Edge', '| Edge % |', 't', '| Edge Ann. |', '| ROC |', '| RAR |']
CALCULATORS = {'mirror': calc_mirror, 'mirror+fx': calc_mirror_fx,
               'curve': calc_curve, 'etf': calc_etf}



def build_calendars_table() -> pd.DataFrame:
    inp = read_table(INPUT_TABLE)
    if inp.empty:
        return pd.DataFrame(columns=COLUMNS + ['_c1', '_reason'])
    missing = {'desc', 'c1', 'c2'} - set(inp.columns)
    if missing:
        raise ValueError(f'{INPUT_TABLE}: missing columns {sorted(missing)}')
    ctx = ModelContext(load_reference_data(), load_live_data())
    cache = {}

    def leg(contract):
        if contract not in cache:
            base = ctx.base(contract)
            result = {}
            reason = ''
            if base is None:
                reason = f'{contract}: static data missing'
            elif base['model'] not in CALCULATORS:
                reason = f'{contract}: unsupported model'
            else:
                try:
                    result = CALCULATORS[base['model']](ctx, base)
                    reason = result.get('status_reason') or ''
                except Exception as exc:
                    reason = f'{contract}: {exc}'
            cache[contract] = (base or {}, result, reason)
        return cache[contract]

    rows = []
    for _, item in inp.iterrows():
        c1, c2 = (clean_text(item[k]) for k in ('c1', 'c2'))
        b1, r1, reason1 = leg(c1)
        b2, r2, reason2 = leg(c2)
        m1, m2 = (to_float(r.get('MTM')) for r in (r1, r2))
        f1, f2 = (to_float(r.get('FV')) for r in (r1, r2))
        coll1, coll2 = (to_float(r.get('coll %')) for r in (r1, r2))
        exp1, exp2 = b1.get('expiration'), b2.get('expiration')
        t = (exp1 - exp2).days if exp1 and exp2 else None
        value = m1 - m2 if m1 is not None and m2 is not None else None
        edge = (f1 - f2) - value if f1 is not None and f2 is not None and value is not None else None
        pct = abs(edge / m2) if edge is not None and m2 not in (None, 0) else None
        ann = pct * 365 / t if pct is not None and t is not None and t > 0 else None
        roc = abs(ann / (coll1 + coll2)) if ann is not None and coll1 is not None and coll2 is not None and coll1 > 0 and coll2 > 0 else None
        rv = to_float(b1.get('rv'))
        rar = ann / rv if ann is not None and rv is not None and rv > 0 else None
        reasons = [x for x in (reason1, reason2) if x]
        if t is None or t <= 0:
            reasons.append('Missing or non-positive expiration interval')
        if value is None:
            reasons.append('MTM missing')
        if edge is None:
            reasons.append('FV missing')
        if roc is None and ann is not None:
            reasons.append('Collateral missing or non-positive')
        if rar is None and ann is not None:
            reasons.append('Risk volatility missing or non-positive')
        rows.append({'Desc': clean_text(item['desc']), 'Value': value,
                     'Edge': edge, '| Edge % |': pct, 't': t,
                     '| Edge Ann. |': ann, '| ROC |': roc, '| RAR |': rar,
                     '_c1': c1, '_reason': '; '.join(reasons)})
    return pd.DataFrame(rows, columns=COLUMNS + ['_c1', '_reason'])


def render_fair_values_calendars_page():
    st.title('Fair Values (Calendars)')
    raw = build_calendars_table()
    if raw.empty:
        st.info(f'No rows in {INPUT_TABLE}.')
        return
    settings = load_display_settings()
    shown = raw[COLUMNS].copy()
    for col in ('Value', 'Edge'):
        shown[col] = [fmt_edge(v, c, settings) for v, c in zip(raw[col], raw['_c1'])]
    for col in ('| Edge % |', '| Edge Ann. |', '| ROC |', '| RAR |'):
        shown[col] = shown[col].map(fmt_pct)
    shown['t'] = shown['t'].map(fmt_int)
    styler = shown.style.set_properties(subset=['Desc', '| RAR |'], **{'font-weight': 'bold'})
    st.dataframe(styler, width='content', height=38 + len(shown) * 35, hide_index=True)
    issues = raw.loc[raw['_reason'].ne(''), ['Desc', '_reason']]
    if not issues.empty:
        with st.expander('Calculation diagnostics'):
            st.dataframe(issues.rename(columns={'_reason': 'Reason'}), hide_index=True)
