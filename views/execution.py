import pandas as pd
import streamlit as st

from growth import db, ui

E = ui.engine()
ui.page_header("Execution", "Manage tasks, campaigns and the underlying data. Every save updates the dashboard, decisions and the AI copilot.")

tab_tasks, tab_camp, tab_data = st.tabs(["Tasks", "Campaigns", "Data editor"])

camp_ids = list(E.t["campaigns"]["campaign_id"]) + ["SHOWUP", "ALL"]
owners = sorted(set(E.t["campaigns"]["owner_name"]))

# ================================================================== tasks
with tab_tasks:
    tasks = db.read_table("tasks")
    today = pd.Timestamp.now().normalize()
    c = st.columns(5)
    for col, stt in zip(c, ["todo", "in_progress", "blocked", "done"]):
        col.metric(stt.replace("_", " ").title(), int((tasks["status"] == stt).sum()))
    overdue = tasks[(tasks["due_date"] < today) & (tasks["status"] != "done")]
    c[4].metric("Overdue", len(overdue))

    f1, f2 = st.columns(2)
    fc = f1.multiselect("Filter by campaign", camp_ids)
    fs = f2.multiselect("Filter by status", ["todo", "in_progress", "blocked", "done"])
    view = tasks.copy()
    if fc:
        view = view[view["campaign_id"].isin(fc)]
    if fs:
        view = view[view["status"].isin(fs)]
    view = view.sort_values(["status", "due_date"])
    cols = ["task_id", "title", "campaign_id", "owner", "due_date", "priority", "status", "linked_bet", "notes", "created_by", "updated_at"]
    edited = st.data_editor(
        view[cols], hide_index=True, width="stretch", disabled=["task_id", "created_by", "updated_at"],
        column_config={
            "task_id": st.column_config.NumberColumn("#", width="small"),
            "title": st.column_config.TextColumn("Task", width="large"),
            "campaign_id": st.column_config.SelectboxColumn("Campaign", options=camp_ids),
            "owner": st.column_config.TextColumn("Owner"),
            "due_date": st.column_config.DateColumn("Due"),
            "priority": st.column_config.SelectboxColumn("Priority", options=["low", "medium", "high"]),
            "status": st.column_config.SelectboxColumn("Status", options=["todo", "in_progress", "blocked", "done"]),
            "updated_at": st.column_config.DatetimeColumn("Updated", format="DD MMM HH:mm"),
        }, key="task_editor")
    if st.button("Save task changes", type="primary"):
        n = 0
        orig = view.set_index("task_id")
        for _, r in edited.iterrows():
            o = orig.loc[r["task_id"]]
            changes = {}
            for f in ["title", "campaign_id", "owner", "priority", "status", "notes"]:
                if str(r[f]) != str(o[f]):
                    changes[f] = r[f]
            if pd.Timestamp(r["due_date"]) != pd.Timestamp(o["due_date"]):
                changes["due_date"] = pd.Timestamp(r["due_date"]).strftime("%Y-%m-%d")
            if changes:
                db.update_task(int(r["task_id"]), **changes)
                n += 1
        st.success(f"Saved {n} task(s).")
        st.rerun()

    with st.form("new_task", clear_on_submit=True):
        st.markdown("**Add a task**")
        a, b, c3, d = st.columns([3, 1, 1, 1])
        title = a.text_input("Task")
        cid = b.selectbox("Campaign", camp_ids)
        owner = c3.selectbox("Owner", owners + ["Unassigned"])
        due = d.date_input("Due", value=today + pd.Timedelta(days=7))
        e1, e2, e3 = st.columns([1, 1, 4])
        prio = e1.selectbox("Priority", ["medium", "high", "low"])
        bet = e2.selectbox("Linked bet", ["", "Bet 1", "Bet 2", "Bet 3", "Bet 4", "Bet 5"])
        notes = e3.text_input("Notes")
        if st.form_submit_button("Add task") and title:
            tid = db.create_task(title, cid, owner, pd.Timestamp(due).strftime("%Y-%m-%d"), prio, bet, notes)
            st.success(f"Task #{tid} added.")
            st.rerun()

# ================================================================== campaigns
with tab_camp:
    st.caption("Change owner, status or notes, or add a new campaign. Status feeds the decision board and copilot.")
    camps = E.t["campaigns"].copy()
    cols = ["campaign_id", "campaign_name", "channel", "owner_name", "status", "planned_start_at", "planned_end_at", "target_audience", "objective", "notes"]
    ed = st.data_editor(camps[cols], hide_index=True, width="stretch", num_rows="dynamic",
                        column_config={
                            "status": st.column_config.SelectboxColumn("Status", options=["active", "paused", "stopped", "planned"]),
                            "planned_start_at": st.column_config.DatetimeColumn("Planned start"),
                            "planned_end_at": st.column_config.DatetimeColumn("Planned end"),
                        }, key="camp_editor")
    if st.button("Save campaigns", type="primary"):
        ed = ed.dropna(subset=["campaign_id"])
        ed = ed[ed["campaign_id"].astype(str).str.strip() != ""]
        if ed["campaign_id"].duplicated().any():
            st.error("Campaign IDs must be unique.")
        else:
            full = ed.merge(camps.drop(columns=[c for c in cols if c != "campaign_id"]), on="campaign_id", how="left")
            full["owner_id"] = full["owner_id"].fillna("NEW")
            full["created_at"] = full["created_at"].fillna(pd.Timestamp.now())
            full["status"] = full["status"].fillna("planned")
            db.replace_table("campaigns", full)
            st.success("Campaigns saved.")
            st.rerun()

# ================================================================== data editor
with tab_data:
    st.caption("Edit or add daily marketing rows and targets. Reviewers can change numbers here and watch every page and the copilot update. "
               "**Reset** restores the original dataset.")
    which = st.radio("Table", ["Daily marketing", "Targets"], horizontal=True)
    if which == "Daily marketing":
        dm = E.t["daily_marketing"].copy()
        pick = st.selectbox("Campaign", list(E.t["campaigns"]["campaign_id"]),
                            format_func=lambda c: f"{c} - {E.campaign_name(c)}")
        sub = dm[dm["campaign_id"] == pick].sort_values("activity_date").reset_index(drop=True)
        ed = st.data_editor(sub, hide_index=True, width="stretch", num_rows="dynamic",
                            disabled=["campaign_name", "owner_name", "campaign_id", "owner_id"],
                            column_config={"activity_date": st.column_config.DateColumn("Date"),
                                           "marketing_spend_inr": st.column_config.NumberColumn("Spend ₹", help="Negative = vendor credit")},
                            key=f"dm_editor_{pick}")
        st.caption(f"{len(sub)} rows · spend {ui.inr(sub['marketing_spend_inr'].sum())} · new rows get the campaign filled in automatically.")
        if st.button("Save daily marketing", type="primary"):
            camp = E.t["campaigns"].set_index("campaign_id").loc[pick]
            ed = ed.dropna(subset=["activity_date"]).copy()
            ed["campaign_id"] = pick
            ed["campaign_name"] = camp["campaign_name"]
            ed["owner_name"] = camp["owner_name"]
            ed["owner_id"] = camp["owner_id"]
            ed["platform"] = ed["platform"].fillna("manual entry")
            for col in ["impressions", "clicks", "reported_reach", "landing_page_sessions", "registration_starts", "marketing_spend_inr"]:
                ed[col] = pd.to_numeric(ed[col], errors="coerce").fillna(0).astype(int)
            missing = ed["activity_id"].isna() | (ed["activity_id"].astype(str).str.strip() == "")
            ed.loc[missing, "activity_id"] = [f"MANUAL-{pick}-{pd.Timestamp(d):%m%d}-{i}" for i, d in enumerate(ed.loc[missing, "activity_date"])]
            full = pd.concat([dm[dm["campaign_id"] != pick], ed], ignore_index=True)
            db.replace_table("daily_marketing", full)
            st.success("Saved. All analytics recomputed.")
            st.rerun()
    else:
        tg = E.t["targets"].copy()
        ed = st.data_editor(tg, hide_index=True, width="stretch", num_rows="dynamic",
                            column_config={"effective_at": st.column_config.DatetimeColumn("Effective from")}, key="tg_editor")
        if st.button("Save targets", type="primary"):
            db.replace_table("targets", ed.dropna(subset=["effective_at"]))
            st.success("Targets saved.")
            st.rerun()

    st.markdown("---")
    with st.popover("Reset all data to the original dataset"):
        st.warning("This discards every edit, task and decision made in the app and rebuilds from the source workbook.")
        if st.button("Yes, reset", type="primary"):
            with st.spinner("Rebuilding database..."):
                db.reset_database()
            st.success("Reset complete.")
            st.rerun()
