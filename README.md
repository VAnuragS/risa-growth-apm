# CampusFest Growth Center — Challenge A: Attendee Growth

**Risa Labs · Growth APM assignment · [Your Name]**

- **Live app:** https://risa-campusfest-growth.streamlit.app
- **Code:** https://github.com/VAnuragS/risa-growth-apm
- **Strategy deck (3 slides):** [`slides/CampusFest_2027_Growth_Strategy.pdf`](slides/CampusFest_2027_Growth_Strategy.pdf)

The goal is to maximise verified attendance at **CampusFest 2027 in Bengaluru (April 2027)**. The provided CampusFest 2025 attendee dataset is the history the plan learns from. The app is the command center: it measures performance, diagnoses problems, supports decisions, manages execution, and includes an AI copilot that works from the live data.

---

## 1. The answer in one paragraph

In 2025 the festival reached **2,050 verified unique external visitors against a 2,200 goal (93%)** and spent ₹2.74L of a ₹3.0L budget. Paid social and creators took **55% of spend but delivered 25% of visitors**: ₹274 and ₹337 per visitor, with only 50% of registrants showing up. College partnerships, referrals and organic search cost ₹69–81 per visitor with 78–86% show rates. Moving budget toward those channels and fixing no-shows (575 confirmed no-shows, 88 stuck on the waitlist) gives a **base target of ~2,650 visitors (+29%) on the same ₹3.0L**, and a **stretch of ~3,230 (+57%) on ₹3.3L**.

## 2. Deliverables and how they map to the brief

| Brief requirement | Where |
|---|---|
| Part 1, Slide 1: target and quantitative model | Deck slide 1 · app **Decisions & 2027 plan → 2027 budget planner** |
| Slide 2: five ranked bets with contribution, budget, timeline, test and KPIs | Deck slide 2 · seeded tasks in **Execution** (one per bet) |
| Slide 3: risks, early signals, scale/change/stop thresholds | Deck slide 3 · **Decisions → Scale/change/stop** (same thresholds, editable) |
| Measure performance | **Overview**: point-in-time funnel, targets vs actuals, forecast, budget pacing |
| Diagnose performance | **Campaigns**: per-campaign funnel, efficiency map, budget vs visitor share, drill-down |
| Support decisions | **Decisions**: rule-based verdicts with evidence and weakest stage; budget planner; decision log |
| Manage execution | **Execution**: tasks (create/edit/status), campaign manager, data editor. Edits recompute every view |
| Embedded AI analyst & copilot | **AI Copilot**: tool-calling agent over the live DB; proposes tasks and status changes for the user to confirm |

## 3. Research, data handling and calculations

### Data sources
- `data/source/attendee_dataset.xlsx`: the provided CampusFest 2025 attendee dataset (fictional): campaigns, daily marketing, people, engagement events, registrations, registration status history, check-ins, targets.
- No external data is loaded into the app. The Bengaluru choice and audience pool sizes are **reasoned assumptions**, labelled as such on the slides.

### Cleaning (applied on import, see **Data & method** in the app)
| Table | Rows in source | Exact duplicates removed |
|---|---|---|
| Daily marketing | 483 | 2 |
| Registration history | 5,911 | 4 |
| Check-ins | 3,390 | 20 |

Other rules, all taken from the dataset's own Read me and field guide:
- Only `person_type = external` counts toward targets. Internal, staff and test records are excluded.
- A verified visitor needs a check-in that is **admitted AND verified**. Denied, pending and unverified records are excluded, and repeat admissions or both-day visits count once.
- Registration status is the **latest history version effective on or before the snapshot date**.
- Every metric is **point-in-time** (end of the selected day, IST), so no later outcome leaks into an earlier snapshot. Before the event, visitors are projected as registrants × a show-rate prior (70%, editable). The prior is deliberately not the 2025 actual, so replaying a past date doesn't use future information.
- Spend is the net ledger: negative rows are vendor credits and are netted off.
- Platform counts (impressions, clicks, sessions, form starts) are anonymous events and are never treated as people.

### 2025 baseline (computed by the app)
| | Identified | Registered | Visitors | Spend | ₹/visitor | Show rate |
|---|---|---|---|---|---|---|
| Campus Ambassadors | 600 | 520 | 390 | ₹42,000 | ₹108 | 75% |
| Paid Social | 960 | 680 | 340 | ₹93,000 | ₹274 | 50% |
| Creator Partners | 490 | 350 | 175 | ₹59,000 | ₹337 | 50% |
| College Partnerships | 500 | 450 | 385 | ₹31,000 | ₹81 | 86% |
| Student Referrals | 410 | 350 | 275 | ₹19,000 | ₹69 | 79% |
| Organic Search | 290 | 250 | 195 | ₹14,000 | ₹72 | 78% |
| Community Groups | 250 | 200 | 165 | ₹16,000 | ₹97 | 83% |
| Walk-ins (unattributed) | 125 | – | 125 | – | – | – |
| **Total** | **3,625** | **2,800** | **2,050** | **₹2.74L** | **₹134** | **69%** |

### 2027 projection model
For each channel *c*:

```
registrants_2027(c) = registrants_2025(c) × (budget_2027(c) / spend_2025(c)) ^ α
visitors_2027(c)    = registrants_2027(c) × show_rate_2027(c)
show_rate_2027(c)   = show_2025(c) + r × (0.92 − show_2025(c))     # Bet 4 closes part of each no-show gap
total               = Σ visitors_2027(c) + walk-ins
```
- α = 0.70 (base) / 0.85 (stretch): diminishing returns, so doubling a budget gives ~1.6× / 1.8× registrants.
- *r* is solved so the portfolio show rate moves from 68.75% (2025) to 75% (base) / 80% (stretch).
- Walk-ins: 150 base / 200 stretch (125 in 2025).
- Base budget ₹3.0L (same as the 2025 revised budget). Stretch ₹3.3L, assuming ₹30k of sponsor co-marketing.

| Bet | Channel | Base budget | Base visitors | Change vs 2025 |
|---|---|---|---|---|
| 1 College club alliances | C04 | ₹60,000 | 624 | +239 |
| 2 Squad referral loop | C05 | ₹35,000 | 441 | +166 |
| 3 Ambassadors paid per verified visitor | C01 | ₹60,000 | 531 | +141 |
| 4 Show-up & Day-2 programme | — | ₹20,000 | (via show rate) | +156 |
| 5 Paid social retargeting + creator codes | C02, C03 | ₹80,000 | 406 | −109 (frees ₹72k) |
| Supporting: organic + community | C06, C07 | ₹45,000 | 494 | +135 |
| Walk-ins | | | 150 | +25 |
| **Total** | | **₹3.0L** | **2,647** | **+597 (+29%)** |

Target build-up: 2,050 → +416 (reallocation) → +156 (show-up) → +25 (walk-ins) = **2,647**. Stretch = **3,227**. All of this is editable live in the budget planner.

### Prioritisation framework
**Score = incremental verified visitors (base) × confidence.** Confidence is High (0.9) when the channel already delivered at that unit cost in 2025, Medium-High (0.75) when the mechanism changes (per-visitor payout), and Medium (0.6) when the lift is purely modelled (show-up). Constraints considered: the ₹3.0L cap, six channel owners, a ~10-week acquisition window, venue capacity (assumed 3,000/day), and the overlap between referral and ambassador attribution. Bet 5 has a negative score but is an **enabler**: it funds bets 1–3, so it goes first.

### Scale / change / stop rules (used by the dashboard and the deck)
- **Scale:** cost per (projected) visitor ≤ 0.8× blended, and show rate ≥ 75%.
- **Stop / cut:** ≥ 2.0× blended, or show rate below 60% at above-blended cost.
- **Change:** anything else. The board names the weakest funnel stage and estimates the people lost there.

All thresholds are editable in the app and stored in the database.

## 4. The AI copilot

**No API key needed.** By default the copilot runs a **built-in analyst** (`growth/analyst.py`). It works out what the question is asking for and pulls dates, campaigns, budget amounts, owners and due dates from the wording. It then calls the data tools below and writes the answer from their results. There's no external AI, no cost, and nothing leaves the app. If an `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` is configured, the same page switches to an LLM agent that uses the **same tools**. `COPILOT_PROVIDER=builtin` forces the built-in mode.

What the built-in analyst can answer:

| Ask | It does |
|---|---|
| "Which campaigns should we scale, change or stop?" | Verdict table with ₹/visitor vs blended, show rate, weakest stage and people lost |
| "Why did we miss the goal? Where's the leak?" | Goal gap, losses at each stage (cancelled / waitlisted / confirmed no-shows), the biggest leaks, and whether fixing them closes the gap |
| "Compare paid social and college partnerships" | Side-by-side metrics and an efficiency verdict |
| "How is Creator Partners doing?" / "what about referrals?" | One-campaign deep dive: funnel, evidence, recent weeks, open tasks (follow-ups reuse the last campaign) |
| "Are we on track? Forecast as of 25 Mar" | Run-rate forecast vs goals and budget at that date |
| "What if we move ₹30k from paid social to college?" | 2027 plan simulation: base and stretch change by channel (nothing saved) |
| "Where is the money going?" · "weekly trend for referrals" | Spend vs visitor share · weekly flow table |
| "Create a task for Arjun to … by Friday" · "pause creators" · "mark task 2 done" | Drafts a proposal with the supporting evidence; the user must click **Confirm**. It warns if you try to pause a campaign the data rates SCALE |
| "What share of visitors are from Bengaluru colleges?" · "revenue per attendee?" · "why did people cancel?" | Says plainly that the data doesn't contain it, and offers the closest proxy the data does have |

- **Grounded answers:** neither mode has data in its prompt or templates. Answers come from 11 tools that run the same metrics engine as the dashboard against the live database: `get_overview`, `get_campaign_metrics`, `diagnose_campaigns`, `get_trend`, `get_daily_marketing`, `simulate_plan`, `list_tasks`, `get_data_coverage`, and three `propose_*` write tools. If you edit the data, the answers change.
- **Connected to execution:** `propose_task`, `propose_task_update` and `propose_campaign_status` only create a proposal. The user clicks **Confirm** before anything is written, and confirmed status changes are written to the decision log.
- **Handles uncertainty:** `get_data_coverage` lists what the dataset does *not* contain (demographics, city, revenue, no-show reasons). The system prompt requires the model to say when the data can't answer, and to label projections as assumptions.
- **Transparency:** every answer has an expandable list of the tool calls and results behind it.
- **Optional LLM providers:** Claude (`claude-opus-5-5`, with server-side refusal fallback) or Google Gemini (`gemini-2.5-flash` by default), whichever key is configured. Override the model with `ANTHROPIC_MODEL` / `GEMINI_MODEL`. The LLM path was not tested live for this submission; the built-in analyst was.

Example workflow to demo:
1. "Which campaigns should we scale, change or stop, and why?"
2. Follow-up: "What would happen in 2027 if we moved another ₹20k from paid social to referrals?"
3. "Create a task for Arjun to pause cold prospecting by Friday." Confirm it, then open **Execution** and see the task.
4. "What share of our visitors come from Bengaluru colleges?" The copilot should say the data has no city or college fields.

## 5. Setup

### Local
```bash
cd app
pip install -r requirements.txt
streamlit run app.py        # works as-is; optional: cp .env.example .env and add an LLM key
```
The SQLite database (`data/campusfest.db`) is built from the workbook on first run (~10 s). To reset it, use **Execution → Data editor → Reset**.

### Streamlit Community Cloud
1. Push this folder to a GitHub repo. `.env` and the database are git-ignored.
2. On share.streamlit.io, create an app with entry point `app.py`.
3. No secrets are required. Optionally, under **Settings → Secrets**, add `ANTHROPIC_API_KEY = "..."` or `GEMINI_API_KEY = "..."` to switch the copilot to an LLM.
4. Optional, for durable storage: add `DATABASE_URL` pointing at a free Supabase Postgres database. Without it, SQLite works but resets whenever the container restarts.

### Regenerating the deck
```bash
python slides/make_slides.py --name "Your Name" --app-url https://your-app.streamlit.app
```
This needs Edge or Chrome installed. The numbers on the slides come from the same engine as the app.

## 6. Tools used
- **Python, Streamlit, pandas, Plotly, SQLAlchemy (SQLite or Postgres):** app, metrics engine, persistence.
- **Built-in analyst (Python, regex intent parsing + templates):** the default keyless copilot.
- **Anthropic Claude API / Google Gemini API (optional):** LLM copilot over the same tools.
- **matplotlib + headless Edge:** generating the slide charts and the PDF.
- **Claude Code** was used as an AI pair-programmer for the data profiling, the code and the first draft of this README. All numbers were checked against the source data by recomputation.

## 7. Known limitations
- **Projections are assumption-driven:** α, the show-rate target, walk-ins, pool sizes and venue capacity are not observed in the data. They are labelled on the slides and editable in the app.
- **No city, college or demographic fields exist in the data**, so the Bengaluru choice and audience sizing rest on reasoning, not on this dataset.
- **Some leading indicators on slide 3 can't be measured from this dataset** (referral codes, ambassador-level and college-level registrations, reminder reconfirmations). The app would need those fields once the 2027 programmes run. Today it measures channel-level cost, conversion and show rate.
- **Pre-event visitor projections use a flat show-rate prior.** In 2025 this hid paid social's 50% show rate until event day, which is why Bet 4 adds a reconfirmation signal.
- **Single shared workspace with no login.** Edits by one reviewer are visible to all. Copilot proposals live in the browser session until confirmed.
- **Persistence:** SQLite on Streamlit Cloud resets when the container restarts. Set `DATABASE_URL` for durable storage.
- **The built-in analyst follows patterns, not open-ended reasoning.** It covers the question types in section 4. Anything else gets the headline numbers and a list of what it can do. Unusual phrasing can be misrouted; the tool calls behind every answer are shown so you can check.
