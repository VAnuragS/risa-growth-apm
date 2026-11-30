import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from growth import ui
from growth.metrics import WALKIN

E = ui.engine()
asof = ui.as_of()
snap = E.snapshot(asof)
k, tg = snap.kpis, snap.targets
post = snap.phase == "post-event"

ui.page_header("Overview", f"Snapshot at end of {asof:%d %b %Y} · {snap.phase} · targets: {tg['target_version']} "
               f"(effective {tg['effective_at'][:10]})")

# ------------------------------------------------------------------ KPI row
c = st.columns(6)
c[0].metric("Identified people", ui.num(k["identified"]), f"{ui.pct(k['identified_vs_goal'])} of {ui.num(tg['identified_external_people_goal'])} goal",
            delta_color="off", help="Distinct external people first seen on or before this date.")
c[1].metric("Registered people", ui.num(k["registered"]), f"{ui.pct(k['registered_vs_goal'])} of {ui.num(tg['registration_goal'])} goal",
            delta_color="off", help="Distinct external people with a registration.")
vis_label = "Verified visitors" if post else "Visitors (projected)"
vis_val = k["visitors"] if post else k["visitors_projected"]
c[2].metric(vis_label, ui.num(vis_val), f"{ui.pct(k['visitors_vs_goal'])} of {ui.num(tg['unique_external_visitors_goal'])} goal",
            delta_color="off", help="Distinct external people with an admitted + verified check-in. Before the event: registrants × show-rate prior.")
c[3].metric("Spend vs budget", ui.inr(k["spend_inr"]), f"{ui.pct(k['budget_used_pct'])} of {ui.inr(k['budget_inr'])}", delta_color="off",
            help="Net marketing ledger (vendor credits deducted).")
c[4].metric("Cost per visitor", ui.inr(k["cost_per_visitor"], compact=False), "actual" if post else "projected", delta_color="off")
c[5].metric("Registrant show rate", ui.pct(k["show_rate"]) if not np.isnan(k["show_rate"]) else "n/a",
            "registered → verified visit" if snap.phase != "pre-event" else "known after event", delta_color="off")

# ------------------------------------------------------------------ forecast / alerts
alerts = []
if snap.phase == "pre-event":
    fv, goal = k["forecast_visitors"], tg["unique_external_visitors_goal"]
    gap = fv - goal
    alerts.append(("warning" if gap < 0 else "success",
                   f"**Forecast:** {ui.num(fv)} verified visitors vs goal {ui.num(goal)} ({gap:+,}). "
                   f"Registrations forecast {ui.num(k['forecast_registered'])} vs goal {ui.num(tg['registration_goal'])}. "
                   f"Basis: {k['forecast_basis']}."))
    if k["forecast_spend_inr"] > k["budget_inr"]:
        alerts.append(("error", f"**Budget risk:** at the current run rate spend reaches {ui.inr(k['forecast_spend_inr'])}, "
                                f"{ui.inr(k['forecast_spend_inr'] - k['budget_inr'])} over the {ui.inr(k['budget_inr'])} budget."))
else:
    if "visitors_by_day" in k:
        d = k["visitors_by_day"]
        alerts.append(("info", "**Attendance by day:** " + " · ".join(f"{pd.Timestamp(x):%d %b}: {ui.num(n)}" for x, n in d.items())
                       + f" · {ui.num(k.get('visitors_both_days', 0))} people came on both days · walk-ins {ui.num(k['walkin_visitors'])}"))
lost = k["cancelled"] + k["waitlisted"]
if lost:
    alerts.append(("info", f"**Leakage after registration:** {ui.num(k['cancelled'])} cancelled and {ui.num(k['waitlisted'])} still waitlisted "
                           f"({ui.pct(lost / max(k['registered'], 1))} of registrants)."))
for kind, msg in alerts:
    getattr(st, kind)(msg)

# ------------------------------------------------------------------ funnel + trend
left, right = st.columns([1, 1.6])
with left:
    st.markdown("#### People funnel")
    reg_vis = k["registered_visitors"] if snap.phase != "pre-event" else round(k["registered"] * E.s["show_rate_prior"])
    stages = ["Identified", "Registered", "Confirmed (current)", "Verified visitors" if post else "Visitors (proj.)"]
    vals = [k["identified"], k["registered"], k["confirmed"], reg_vis]
    fig = go.Figure(go.Funnel(y=stages, x=vals, textinfo="value+percent previous",
                              marker={"color": ["#4C6EF5", "#5C7CFA", "#748FFC", "#2B8A3E"]}))
    fig.update_layout(height=330, margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig, width="stretch")
    st.caption(f"Registered-campaign visitors only; plus {ui.num(k['walkin_visitors'])} walk-ins. "
               f"Top of funnel: {ui.num(k['impressions'])} impressions → {ui.num(k['clicks'])} clicks → "
               f"{ui.num(k['landing_page_sessions'])} landing sessions (anonymous events, not people).")

with right:
    st.markdown("#### Cumulative progress vs goals")
    s = E.daily_series(asof)
    fig = go.Figure()
    for col, color, name in [("identified", "#ADB5BD", "Identified"), ("registered", "#3B5BDB", "Registered"),
                             ("visitors", "#2B8A3E", "Verified visitors")]:
        fig.add_scatter(x=s["date"], y=s[col], name=name, line=dict(color=color, width=2.5))
    for goal, color, name in [(tg["registration_goal"], "#3B5BDB", "Registration goal"),
                              (tg["unique_external_visitors_goal"], "#2B8A3E", "Visitor goal")]:
        fig.add_hline(y=goal, line=dict(color=color, dash="dot", width=1), annotation_text=f"{name} {goal:,}",
                      annotation_position="top left")
    fig.add_vrect(x0=E.event_start, x1=E.event_end, fillcolor="#FAB005", opacity=0.15, line_width=0,
                  annotation_text="Event", annotation_position="top right")
    fig.update_layout(height=330, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=-0.15))
    st.plotly_chart(fig, width="stretch")

# ------------------------------------------------------------------ spend pacing + insights
left, right = st.columns([1.6, 1])
with left:
    st.markdown("#### Weekly registrations and spend")
    w = s.set_index("date")[["registered", "spend_inr"]].diff().fillna(s.set_index("date")[["registered", "spend_inr"]]).resample("W-SUN").sum()
    fig = go.Figure()
    fig.add_bar(x=w.index, y=w["registered"], name="New registrations", marker_color="#5C7CFA")
    fig.add_scatter(x=w.index, y=w["spend_inr"], name="Spend (₹)", yaxis="y2", line=dict(color="#E67700", width=2.5))
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=-0.2),
                      yaxis=dict(title="registrations"), yaxis2=dict(title="₹ spend", overlaying="y", side="right", showgrid=False))
    st.plotly_chart(fig, width="stretch")

with right:
    st.markdown("#### What needs attention")
    d = E.diagnose(snap)
    if not d.empty:
        best = d.sort_values("cost_per_visitor").iloc[0]
        worst = d.sort_values("cost_per_visitor").iloc[-1]
        share_bad = d[d["verdict"] == "stop / cut"]["spend_inr"].sum() / max(d["spend_inr"].sum(), 1)
        st.markdown(f"- **{worst['campaign']}** costs {ui.inr(worst['cost_per_visitor'], False)} per visitor vs "
                    f"{ui.inr(best['cost_per_visitor'], False)} for **{best['campaign']}** ({worst['cost_per_visitor'] / best['cost_per_visitor']:.1f}×).")
        if share_bad > 0:
            st.markdown(f"- {ui.pct(share_bad)} of spend sits in campaigns flagged **stop / cut**.")
        bn = d[d["people_lost"] > 0].sort_values("people_lost", ascending=False)
        if not bn.empty:
            r = bn.iloc[0]
            st.markdown(f"- Biggest funnel leak: **{r['campaign']}** at {r['bottleneck']}.")
        scale = d[d["verdict"] == "scale"]["campaign"].tolist()
        if scale:
            st.markdown(f"- Scale candidates: {', '.join(scale)}.")
    st.page_link("views/decisions.py", label="Open scale / change / stop board →", icon="🧭")
    st.page_link("views/copilot_page.py", label="Ask the AI copilot why →", icon="🤖")
