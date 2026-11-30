import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from growth import db, ui

E = ui.engine()
asof = ui.as_of()
snap = E.snapshot(asof)
d = E.diagnose(snap)

ui.page_header("Decisions & 2027 plan", "Rule-based scale / change / stop calls on live data, the 2027 budget planner, and the decision log.")

tab_board, tab_plan, tab_log = st.tabs(["Scale / change / stop", "2027 budget planner", "Decision log"])

# ================================================================== board
with tab_board:
    s = E.s
    blended = d["blended_cpv"].iloc[0] if not d.empty else np.nan
    st.caption(f"At {asof:%d %b %Y} ({snap.phase}) · blended cost per {'visitor' if snap.phase == 'post-event' else 'projected visitor'}: "
               f"**{ui.inr(blended, False)}**. Rules: scale if ≤ {s['scale_cpv_ratio']:.1f}× blended and show rate ≥ {ui.pct(s['scale_show_rate'])}; "
               f"stop / cut if ≥ {s['stop_cpv_ratio']:.1f}× blended (or show rate far below {ui.pct(s['min_show_rate'])} while above blended cost); otherwise change.")
    cols = st.columns(3)
    for i, (_, r) in enumerate(d.iterrows()):
        with cols[i % 3]:
            st.markdown(
                f"""<div class="card"><h4>{r['campaign']} {ui.badge(r['verdict'])}</h4>
                <div class="small">Owner {r['owner']} · spend {ui.inr(r['spend_inr'])} · {ui.num(r['visitors'])} visitors ·
                {ui.inr(r['cost_per_visitor'], False)}/visitor ({r['cpv_vs_blended']:.1f}× blended) · show {ui.pct(r['show_rate'])}</div>
                <div class="small"><b>Evidence:</b> {r['evidence']}</div>
                <div class="small"><b>Weakest stage:</b> {r['bottleneck']}</div></div>""",
                unsafe_allow_html=True)
            with st.popover("Act on this", width="stretch"):
                new_status = st.selectbox("Set campaign status", ["active", "paused", "stopped"], key=f"st_{r['campaign_id']}")
                why = st.text_input("Rationale", value=f"{r['verdict']}: {r['evidence'][:120]}", key=f"why_{r['campaign_id']}")
                make_task = st.checkbox("Also create a follow-up task", key=f"mt_{r['campaign_id']}")
                if st.button("Save decision", key=f"save_{r['campaign_id']}", type="primary"):
                    db.update_campaign(r["campaign_id"], status=new_status)
                    db.log_decision(r["campaign_id"], f"{r['verdict']} -> {new_status}", why)
                    if make_task:
                        db.create_task(title=f"Follow up {r['verdict']} decision on {r['campaign']}", campaign_id=r["campaign_id"],
                                       owner=r["owner"], due_date=(pd.Timestamp.now() + pd.Timedelta(days=7)).strftime("%Y-%m-%d"),
                                       priority="high", notes=why)
                    st.success("Saved. Status, decision log and tasks updated.")
                    st.rerun()

    with st.expander("Adjust decision thresholds (saved for everyone)"):
        c = st.columns(4)
        new = {
            "scale_cpv_ratio": c[0].number_input("Scale if ₹/visitor ≤ × blended", 0.1, 2.0, float(s["scale_cpv_ratio"]), 0.05),
            "stop_cpv_ratio": c[1].number_input("Stop if ₹/visitor ≥ × blended", 1.0, 5.0, float(s["stop_cpv_ratio"]), 0.1),
            "min_show_rate": c[2].number_input("Show-rate floor", 0.0, 1.0, float(s["min_show_rate"]), 0.05),
            "scale_show_rate": c[3].number_input("Show rate needed to scale", 0.0, 1.0, float(s["scale_show_rate"]), 0.05),
            "max_optout_rate": c[0].number_input("Max opt-out rate", 0.0, 1.0, float(s["max_optout_rate"]), 0.01),
            "show_rate_prior": c[1].number_input("Show-rate prior (pre-event projections)", 0.3, 1.0, float(s["show_rate_prior"]), 0.01),
        }
        if st.button("Save thresholds"):
            for key, val in new.items():
                db.set_setting(key, val)
            st.success("Thresholds saved; verdicts recomputed.")
            st.rerun()

# ================================================================== planner
with tab_plan:
    st.markdown("Project **CampusFest 2027 (Bengaluru)** verified unique external visitors from per-channel budgets. "
                "Model: `visitors = 2025 registrants × (2027 budget ÷ 2025 spend)^α × show rate`. α < 1 builds in diminishing returns; "
                "the show-up programme (Bet 4) closes part of every channel's no-show gap. Edit the budgets and save.")
    plan = E.t["plan_2027"].copy()
    edited = st.data_editor(
        plan, hide_index=True, width="stretch", disabled=["campaign_id"],
        column_config={
            "campaign_id": st.column_config.TextColumn("ID", width="small"),
            "bet": st.column_config.TextColumn("Channel / bet", width="large"),
            "base_budget_inr": st.column_config.NumberColumn("Base ₹", min_value=0, step=5000, format="%,d"),
            "stretch_budget_inr": st.column_config.NumberColumn("Stretch ₹", min_value=0, step=5000, format="%,d"),
            "alpha_base": st.column_config.NumberColumn("α base", min_value=0.0, max_value=1.2, step=0.05),
            "alpha_stretch": st.column_config.NumberColumn("α stretch", min_value=0.0, max_value=1.2, step=0.05),
            "note": st.column_config.TextColumn("Note", width="large"),
        }, key="plan_editor")
    proj = E.project_plan(edited)
    b, st_, base25 = proj["base"], proj["stretch"], proj["baseline_2025"]
    c = st.columns(4)
    c[0].metric("2025 actual", ui.num(base25["visitors"]), f"on {ui.inr(base25['spend_inr'])}", delta_color="off")
    c[1].metric("2027 base case", ui.num(b["visitors"]), f"{b['visitors'] / base25['visitors'] - 1:+.0%} on {ui.inr(b['budget_inr'])}")
    c[2].metric("2027 stretch case", ui.num(st_["visitors"]), f"{st_['visitors'] / base25['visitors'] - 1:+.0%} on {ui.inr(st_['budget_inr'])}")
    c[3].metric("₹ per visitor (base / stretch)", f"{ui.inr(b['cost_per_visitor'], False)} / {ui.inr(st_['cost_per_visitor'], False)}",
                f"2025: {ui.inr(base25['spend_inr'] / base25['visitors'], False)}", delta_color="off")
    cap = E.s.get("venue_capacity_per_day", 3000)
    day1 = st_["visitors"] * 0.70
    (st.warning if day1 > cap else st.caption)(
        f"Capacity check: stretch case implies ~{ui.num(day1)} Day-1 visitors (70% attend Day 1, as in 2025) vs assumed venue capacity {ui.num(cap)}/day.")

    t = b["table"].merge(st_["table"][["campaign_id", "visitors"]], on="campaign_id", suffixes=("_base", "_stretch"))
    base_df = E.baseline_2025()
    t["visitors_2025"] = t["campaign_id"].map(base_df["visitors"]).fillna(0)
    fig = go.Figure()
    fig.add_bar(y=t["bet"], x=t["visitors_2025"], name="2025 actual", orientation="h", marker_color="#ADB5BD")
    fig.add_bar(y=t["bet"], x=t["visitors_base"], name="2027 base", orientation="h", marker_color="#3B5BDB")
    fig.add_bar(y=t["bet"], x=t["visitors_stretch"], name="2027 stretch", orientation="h", marker_color="#2B8A3E")
    fig.update_layout(barmode="group", height=420, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=-0.1),
                      xaxis_title="verified visitors")
    st.plotly_chart(fig, width="stretch")
    st.caption("Bet 4 (show-up programme) adds no reach of its own; its effect appears as higher show rates across channels. "
               f"Walk-ins assumed: {int(b['walkins'])} base / {int(st_['walkins'])} stretch.")
    if st.button("Save plan", type="primary"):
        db.replace_table("plan_2027", edited)
        db.log_decision("ALL", "plan update", f"2027 plan saved: base {ui.inr(b['budget_inr'])} → {ui.num(b['visitors'])} visitors; "
                                              f"stretch {ui.inr(st_['budget_inr'])} → {ui.num(st_['visitors'])}.")
        st.success("Plan saved and logged.")
        st.rerun()

# ================================================================== log
with tab_log:
    log = db.read_table("decision_log").sort_values("created_at", ascending=False)
    st.dataframe(log, hide_index=True, width="stretch")
