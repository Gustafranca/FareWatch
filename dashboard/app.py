"""FareWatch dashboard: read-only views over the warehouse. Run: streamlit run app.py"""
import time

import streamlit as st

from fw.db import REFRESH_SECONDS

st.set_page_config(page_title="FareWatch", page_icon="✈️", layout="wide")
st.session_state["_last_full_run"] = time.time()


@st.fragment(run_every=REFRESH_SECONDS)
def _auto_refresh():
    """Re-run the whole page every 5 minutes so new data appears without a click."""
    if time.time() - st.session_state.get("_last_full_run", 0) >= REFRESH_SECONDS - 5:
        st.rerun(scope="app")


pages = [
    st.Page("views/overview.py", title="Overview", icon="🏠", default=True),
    st.Page("views/best_prices.py", title="Best prices", icon="💸"),
    st.Page("views/best_times.py", title="Best times", icon="🗓️"),
    st.Page("views/based_on_history.py", title="Based on history", icon="🕰️"),
    st.Page("views/trends.py", title="Trends", icon="📈"),
    st.Page("views/pipeline_health.py", title="Pipeline health", icon="🩺"),
]
nav = st.navigation(pages)
with st.sidebar:
    st.markdown("**FareWatch** · one-way fares from GRU, CNF and GIG")
    if st.button("Refresh data now", use_container_width=True):
        st.cache_data.clear()
        st.rerun()
    st.caption(f"Pages refresh themselves every {REFRESH_SECONDS // 60} minutes. Read-only view.")
    _auto_refresh()
nav.run()
