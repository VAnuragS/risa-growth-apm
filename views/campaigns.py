import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from growth import ui
from growth.metrics import WALKIN

E = ui.engine()
asof = ui.as_of()
snap = E.snapshot(asof)
post = snap.phase == "post-event"
g = snap.by_campaign.copy()

ui.page_header("Campaigns", f"Per-campaign funnel and unit economics at end of {asof:%d %b %Y} ({snap.phase}). "
               + ("Cost per visitor uses actual verified visitors." if post else "Cost per visitor uses projected visitors (registrants × show-rate prior)."))

vis_col = "visitors" if post else "visitors_proj"
table = g[["campaign_id", "campaign", "owner", "status", "spend_inr", "landing_page_sessions", "identified", "registered",
           "confirmed", "cancelled", "waitlisted", vis_col, "reg_rate", "show_rate", "optout_rate", "cost_per_reg", "cost_per_visitor"]].copy()
table = table.rename(columns={vis_col: "visitors"})
paid = table[table["campaign_id"] != WALKIN]
tot = paid[["spend_inr", "landing_page_sessions", "identified", "registered", "confirmed", "cancelled", "waitlisted", "visitors"]].sum()
table["budget_share"] = table["spend_inr"] / max(tot["spend_inr"], 1)
table["visitor_share"] = table["visitors"] / max(table["visitors"].sum(), 1)

st.dataframe(
    table,
    hide_index=True, width="stretch",
    column_config={
        "campaign_id": st.column_config.TextColumn("ID", width="small"),
        "spend_inr": st.column_config.NumberColumn("Spend ₹", format="%,d"),
        "landing_page_sessions": st.column_config.NumberColumn("Sessions", format="%,d"),
        "identified": st.column_config.NumberColumn("Identified", format="%d"),
        "registered": st.column_config.NumberColumn("Registered", format="%d"),
        "confirmed": st.column_config.NumberColumn("Confirmed", format="%d"),
        "cancelled": st.column_config.NumberColumn("Cancelled", format="%d"),
        "waitlisted": st.column_config.NumberColumn("Waitlisted", format="%d"),
        "visitors": st.column_config.NumberColumn("Visitors" if post else "Visitors (proj.)", format="%d"),
        "reg_rate": st.column_config.ProgressColumn("Ident.→Reg", format="percent", min_value=0, max_value=1),
        "show_rate": st.column_config.ProgressColumn("Show rate", format="percent", min_value=0, max_value=1),
        "optout_rate": st.column_config.NumberColumn("Opt-out", format="percent"),
        "cost_per_reg": st.column_config.NumberColumn("₹ / reg", format="%,.0f"),
        "cost_per_visitor": st.column_config.NumberColumn("₹ / visitor", format="%,.0f"),
        "budget_share": st.column_config.NumberColumn("Budget share", format="percent"),
        "visitor_share": st.column_config.NumberColumn("Visitor share", format="percent"),
    },
)

left, right = st.columns(2)
with left:
    st.markdown("#### Efficiency map")
    m = paid.copy()
    m["show_or_reg"] = m["show_rate"] if post or snap.phase == "event" else m["reg_rate"]
    ylab = "Registrant show rate" if (post or snap.phase == "event") else "Identified → registered rate"
    fig = px.scatter(m, x="cost_per_visitor", y="show_or_reg", size=m["spend_inr"].clip(lower=1), text="campaign",
                     color="campaign", size_max=55, labels={"cost_per_visitor": "₹ per visitor" + ("" if post else " (proj.)"), "show_or_reg": ylab})
    blended = paid["spend_inr"].sum() / max(paid["visitors"].sum(), 1)
    fig.add_vline(x=blended, line=dict(dash="dot", color="#868E96"), annotation_text=f"blended ₹{blended:,.0f}")
    fig.update_traces(textposition="top center")
    fig.update_layout(height=380, showlegend=False, margin=dict(l=10, r=10, t=10, b=10), yaxis_tickformat=".0%")
    st.plotly_chart(fig, width="stretch")
    st.caption("Bubble size = spend. Bottom-right = expensive and leaky; top-left = efficient. Bubble area shows where the money went.")
with right:
    st.markdown("#### Budget share vs visitor share")
    bs = table[table["campaign_id"] != WALKIN].melt(id_vars="campaign", value_vars=["budget_share", "visitor_share"])
    bs["variable"] = bs["variable"].map({"budget_share": "Share of spend", "visitor_share": "Share of visitors"})
    fig = px.bar(bs, y="campaign", x="value", color="variable", barmode="group", orientation="h",
                 color_discrete_map={"Share of spend": "#E67700", "Share of visitors": "#2B8A3E"})
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=10, b=10), xaxis_tickformat=".0%", legend=dict(orientation="h", y=-0.15, title=None),
                      yaxis_title=None, xaxis_title=None)
    st.plotly_chart(fig, width="stretch")

# ------------------------------------------------------------------ drill-down
st.markdown("---")
st.markdown("#### Campaign drill-down")
names = {r["campaign"]: r["campaign_id"] for _, r in g.iterrows()}
pick = st.selectbox("Campaign", list(names.keys()), index=0)
cid = names[pick]
r = g[g["campaign_id"] == cid].iloc[0]
c = st.columns(6)
c[0].metric("Spend", ui.inr(r["spend_inr"]))
c[1].metric("Identified", ui.num(r["identified"]))
c[2].metric("Registered", ui.num(r["registered"]), ui.pct(r["reg_rate"]) + " of identified", delta_color="off")
c[3].metric("Visitors" if post else "Visitors (proj.)", ui.num(r[vis_col]))
c[4].metric("₹ / visitor", ui.inr(r["cost_per_visitor"], False))
c[5].metric("Opt-out rate", ui.pct(r["optout_rate"]))

a, b = st.columns(2)
with a:
    camp_meta = E.t["campaigns"].set_index("campaign_id")
    if cid in camp_meta.index:
        cm = camp_meta.loc[cid]
        st.markdown(f"**Channel:** {cm['channel']} · **Owner:** {cm['owner_name']} · **Status:** {cm.get('status', 'active')}  \n"
                    f"**Audience:** {cm['target_audience']}  \n**Objective:** {cm['objective']}  \n"
                    f"**Planned:** {cm['planned_start_at']:%d %b} → {cm['planned_end_at']:%d %b %Y}")
    stages = ["Landing sessions", "Form starts", "Identified", "Registered", "Confirmed", "Visitors"]
    vals = [r["landing_page_sessions"], r["registration_starts"], r["identified"], r["registered"], r["confirmed"], r[vis_col]]
    fig = go.Figure(go.Funnel(y=stages, x=vals, textinfo="value+percent previous", marker={"color": "#5C7CFA"}))
    fig.update_layout(height=320, margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig, width="stretch")
    st.caption("Sessions and form starts are anonymous platform events; identified onward are distinct people.")
with b:
    s = E.daily_series(asof, cid).set_index("date")
    w = s[["registered", "spend_inr"]].diff().fillna(s[["registered", "spend_inr"]]).resample("W-SUN").sum()
    fig = go.Figure()
    fig.add_bar(x=w.index, y=w["registered"], name="New registrations", marker_color="#5C7CFA")
    fig.add_scatter(x=w.index, y=w["spend_inr"], name="Spend ₹", yaxis="y2", line=dict(color="#E67700"))
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10), title="Weekly registrations and spend",
                      legend=dict(orientation="h", y=-0.2), yaxis2=dict(overlaying="y", side="right", showgrid=False))
    st.plotly_chart(fig, width="stretch")
    if cid != WALKIN:
        ev = E.t["interactions"]
        ev = ev[(ev["campaign_id"] == cid) & (ev["occurred_at"] <= asof)]
        st.markdown("**Identified engagement events**")
        st.dataframe(ev["event_type"].value_counts().rename("events").to_frame(), width="stretch")
