"""CampusFest Growth Center - attendee growth command center.

Run locally:  streamlit run app.py
"""
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from growth import copilot, ui  # noqa: E402  (after env is loaded)

st.set_page_config(page_title="CampusFest Growth Center", page_icon="🎪", layout="wide")
st.markdown(ui.CSS, unsafe_allow_html=True)

E = ui.engine()

st.sidebar.markdown("### 🎪 CampusFest Growth Center")
st.sidebar.caption("Challenge A: attendee growth · 2025 history · 2027 Bengaluru plan")
ui.sidebar_controls(E)

prov = copilot.available_provider()
st.sidebar.markdown("---")
st.sidebar.caption(f"Copilot: **{copilot.PROVIDER_LABEL[prov]}**")

pages = [
    st.Page("views/overview.py", title="Overview", icon="📊", default=True),
    st.Page("views/campaigns.py", title="Campaigns", icon="📣"),
    st.Page("views/decisions.py", title="Decisions & 2027 plan", icon="🧭"),
    st.Page("views/execution.py", title="Execution", icon="✅"),
    st.Page("views/copilot_page.py", title="AI Copilot", icon="🤖"),
    st.Page("views/method.py", title="Data & method", icon="📘"),
]
st.navigation(pages).run()
