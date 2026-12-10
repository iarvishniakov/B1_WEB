import hmac
import streamlit as st

# ============================================================
# PAGE CONFIG
# ============================================================

st.set_page_config(
    page_title="B1 Dashboard",
    layout="wide",
)


# ============================================================
# PASSWORD GATE
# ============================================================

def require_password():
    try:
        expected = st.secrets["APP_PASSWORD"]
        if not isinstance(expected, str) or not expected:
            raise ValueError("Invalid password configuration")
    except Exception:
        st.error("Access password is not configured. Contact the administrator.")
        st.stop()

    if st.session_state.get("_b1_authenticated", False):
        return

    st.title("B1_WEB")
    st.caption("Restricted access")
    with st.form("_b1_login", clear_on_submit=True):
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in")
    if submitted:
        if hmac.compare_digest(password.encode("utf-8"), expected.encode("utf-8")):
            st.session_state["_b1_authenticated"] = True
            st.rerun()
        else:
            st.error("Incorrect password.")
    st.stop()


require_password()

if st.sidebar.button("Logout", key="_b1_logout"):
    st.session_state.clear()
    st.rerun()


from streamlit_autorefresh import (
    st_autorefresh,
)

from config import REFRESH_RATE

from pages_app.spreads import (
    render_spreads_page,
)

from pages_app.status_bar import (
    render_market_status_bar,
)

from pages_app.fair_values import (
    render_fair_values_page,
)

from pages_app.fair_values_calendars import (
    render_fair_values_calendars_page,
)

from pages_app.yields_graphs import (
    render_yields_graphs_page,
)

from pages_app.index_arb import (
    render_index_arb_page,
)

from pages_app.open_interest import (
    render_open_interest_page,
)

from pages_app.curves import (
    render_curves_page,
)

from pages_app.price_mapping import (
    render_price_mapping_page,
)

from pages_app.market_data import (
    render_market_data_page,
)

from pages_app.ru_ssf_rates import (
    render_ru_ssf_rates_page,
)

from pages_app.rflb_curve import (
    render_rflb_curve_page,
)

from pages_app.models import (
    render_models_page,
)

from pages_app.settings import (
    render_settings_page,
)


# ============================================================
# GLOBAL AUTO REFRESH
# ============================================================

st_autorefresh(
    interval=REFRESH_RATE * 1000,
    key="global_refresh",
)


# ============================================================
# GLOBAL MARKET DATA STATUS
# ============================================================

render_market_status_bar()


# ============================================================
# SIDEBAR
# ============================================================

st.sidebar.header(
    "Tables"
)

page = st.sidebar.radio(
    "Select table",
    [
        "Spreads",
        "Fair Values",
        "Fair Values (Calendars)",
        "Yields Graphs",
        "Index Arb",
        "Russian SSF Rates",
        "Open Interest",
        "Curves",
        "RFLB Curve",
        "Price Mapping",
        "Market Data",
        "Models",
        "Settings",
    ],
    index=0,
)


# ============================================================
# PAGE ROUTING
# ============================================================

try:

    if page == "Spreads":

        render_spreads_page()

    elif page == "Fair Values":

        render_fair_values_page()

    elif page == "Fair Values (Calendars)":

        render_fair_values_calendars_page()

    elif page == "Yields Graphs":

        render_yields_graphs_page()

    elif page == "Index Arb":

        render_index_arb_page()

    elif page == "Russian SSF Rates":

        render_ru_ssf_rates_page()

    elif page == "Open Interest":

        render_open_interest_page()

    elif page == "Curves":

        render_curves_page()

    elif page == "RFLB Curve":

        render_rflb_curve_page()

    elif page == "Price Mapping":

        render_price_mapping_page()

    elif page == "Market Data":

        render_market_data_page()

    elif page == "Models":

        render_models_page()

    elif page == "Settings":

        render_settings_page()


except Exception as e:

    st.error(
        "Failed to load page."
    )

    st.exception(e)


# ============================================================
# FOOTER
# ============================================================

st.caption(
    f"Auto-refresh: "
    f"{REFRESH_RATE} seconds"
)