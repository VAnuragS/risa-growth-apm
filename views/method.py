import json

import pandas as pd
import streamlit as st

from growth import db, ui

E = ui.engine()
ui.page_header("Data & method", "How every number is defined, what was cleaned, and which figures are assumptions.")

st.markdown("""
#### Metric definitions (point-in-time, end of selected day IST)
| Metric | Definition |
|---|---|
| Identified people | Distinct `person_id` with `person_type = external` and `first_seen_at` ≤ snapshot. Attributed to `first_campaign_id`. |
| Registered people | Distinct external people with a registration created ≤ snapshot. Attributed to the registration's campaign. |
| Status | Latest `Registration History` version effective ≤ snapshot, per registration (confirmed / cancelled / waitlisted / interested). |
| Verified visitors | Distinct external people with a check-in that is **admitted AND verified** ≤ snapshot. Repeat admissions and both-day visits count once. Denied, pending, unverified, internal, staff and test records are excluded. |
| Walk-ins | Verified visitors with no campaign / registration (unattributed). Counted in total visitors, excluded from registrant show rate. |
| Spend | Net posted ledger by activity date ≤ snapshot. Negative rows are vendor credits and are netted off. |
| Show rate | Registered people who became verified visitors ÷ registered people. |
| Projected visitors | Before the event: registrants × show-rate prior (default 70%, editable). No 2025 outcome is used, so replaying a past date never leaks the future. |
| Forecast | Registrations to date + last-14-day daily run rate × days to event, × show-rate prior, + assumed walk-ins. |
| Cost per visitor | Spend ÷ verified visitors (actual after the event, projected before). |
""")

st.markdown("#### Cleaning applied on import")
dq = json.loads(db.get_meta("data_quality") or "{}")
if dq:
    st.dataframe(pd.DataFrame(dq).T, width="stretch")
st.caption("Exact repeated rows from import retries are removed and stable IDs de-duplicated, as the dataset's Read me instructs. "
           "Platform metrics (impressions, clicks, reach, sessions, form starts) are anonymous events and are never summed into people.")

st.markdown("""
#### 2027 projection model (assumptions)
* **Per channel:** `visitors = 2025 registrants × (2027 budget ÷ 2025 spend)^α × show rate`. α = 0.70 base / 0.85 stretch: doubling a budget yields ~1.6×/1.8× registrants, not 2×.
* **Show-up programme (Bet 4):** closes a share of every channel's no-show gap to a 92% ceiling, so the portfolio moves from 68.75% (2025) to 75% base / 80% stretch.
* **Walk-ins:** 150 base / 200 stretch (125 in 2025).
* **City:** Bengaluru. The dataset has no city data. The city choice rests on external reasoning (college density, creator and startup ecosystem, April weather), not on this data.
* **Venue capacity:** assumed 3,000 per day; the stretch case puts about 2,250 people in on Day 1.
All of these are editable in **Decisions & 2027 plan** or **Execution → Data editor**.
""")
