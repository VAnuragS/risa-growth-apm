"""Shared Streamlit helpers: cached engine, global as-of date, formatting."""
from __future__ import annotations

import math

import pandas as pd
import streamlit as st

from . import db
from .metrics import Engine, end_of_day

PALETTE = {"primary": "#3B5BDB", "good": "#2B8A3E", "warn": "#E67700", "bad": "#C92A2A", "muted": "#868E96"}
VERDICT_COLOR = {"scale": "#2B8A3E", "change": "#E67700", "hold": "#868E96", "stop / cut": "#C92A2A"}


@st.cache_resource(show_spinner="Loading campaign data...")
def _engine_for(version: str) -> Engine:
    return Engine(db.read_all(), db.get_settings())


def engine() -> Engine:
    db.ensure_db()
    return _engine_for(db.get_version())


def as_of() -> pd.Timestamp:
    return st.session_state.get("as_of_ts", end_of_day("2025-04-20"))


def sidebar_controls(e: Engine) -> None:
    presets = {
        "Mid-campaign (25 Mar)": "2025-03-25",
        "Event day 1 (12 Apr)": "2025-04-12",
        "Final (20 Apr)": "2025-04-20",
    }
    if "as_of_date" not in st.session_state:
        st.session_state["as_of_date"] = pd.Timestamp("2025-04-20").date()
    st.sidebar.markdown("**Snapshot date**")
    cols = st.sidebar.columns(3)
    for col, (label, d) in zip(cols, presets.items()):
        if col.button(label.split(" (")[0].replace("Mid-campaign", "Mid").replace("Event day 1", "Event"), key=f"preset_{d}",
                      help=label, width="stretch"):
            st.session_state["as_of_date"] = pd.Timestamp(d).date()
    st.sidebar.date_input("As of end of day (IST)", key="as_of_date",
                          min_value=e.history_start.date(), max_value=e.history_end.date(),
                          help="Every number is computed as it was known at the end of this day. Later outcomes never leak into earlier snapshots.")
    st.session_state["as_of_ts"] = end_of_day(st.session_state["as_of_date"])
    phase = e.phase(st.session_state["as_of_ts"])
    days = (e.event_start.normalize() - st.session_state["as_of_ts"].normalize()).days
    st.sidebar.caption({"pre-event": f"Pre-event: {days} days to go. Visitor numbers are projections.",
                        "event": "Event in progress: visitors are partial actuals.",
                        "post-event": "Post-event: all numbers are actuals."}[phase])


def inr(x, compact: bool = True) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "-"
    x = float(x)
    if compact and abs(x) >= 100000:
        return f"₹{x / 100000:.2f}L"
    return f"₹{x:,.0f}"


def pct(x, digits: int = 0) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "-"
    return f"{x * 100:.{digits}f}%"


def num(x) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "-"
    return f"{x:,.0f}"


def page_header(title: str, subtitle: str = "") -> None:
    st.markdown(f"## {title}")
    if subtitle:
        st.caption(subtitle)


CSS = """
<style>
[data-testid="stMetricValue"] { font-size: 1.6rem; }
[data-testid="stMetricDelta"] { font-size: 0.85rem; }
.badge { display:inline-block; padding:2px 10px; border-radius:12px; color:white; font-size:0.8rem; font-weight:600; }
.card { border:1px solid rgba(128,128,128,0.25); border-radius:10px; padding:12px 14px; margin-bottom:10px; }
.card h4 { margin:0 0 4px 0; font-size:1rem; }
.small { font-size:0.85rem; opacity:0.85; }
</style>
"""


def badge(verdict: str) -> str:
    return f'<span class="badge" style="background:{VERDICT_COLOR.get(verdict, "#868E96")}">{verdict.upper()}</span>'
