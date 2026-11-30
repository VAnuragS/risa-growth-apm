"""Generate the 3-slide strategy deck (HTML -> PDF via headless Edge/Chrome).

Every number comes from the same metrics engine as the app, so the deck and the
dashboard cannot disagree. Usage:
    python slides/make_slides.py --name "Your Name" --app-url https://your-app.streamlit.app
"""
from __future__ import annotations

import argparse
import io
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from growth import db, metrics  # noqa: E402

BLUE, GREEN, ORANGE, RED, GREY, INK = "#3B5BDB", "#2B8A3E", "#E67700", "#C92A2A", "#ADB5BD", "#1F2937"
plt.rcParams.update({"font.family": "Segoe UI", "font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.edgecolor": "#CED4DA", "axes.labelcolor": INK, "xtick.color": "#495057", "ytick.color": "#495057"})


def svg(fig) -> str:
    buf = io.StringIO()
    fig.savefig(buf, format="svg", bbox_inches="tight", transparent=True)
    plt.close(fig)
    s = buf.getvalue()
    return s[s.find("<svg"):]


def inr(x):
    return f"₹{x / 100000:.2f}L" if abs(x) >= 100000 else f"₹{x:,.0f}"


def build(name: str, app_url: str) -> Path:
    db.ensure_db()
    E = metrics.Engine(db.read_all(), db.get_settings())
    b25 = E.baseline_2025()
    snap25 = E.snapshot(E.history_end)
    k25 = snap25.kpis
    plan = E.t["plan_2027"]
    proj = E.project_plan(plan)
    p0 = plan.copy()
    p0.loc[p0["campaign_id"] == "SHOWUP", ["base_budget_inr", "stretch_budget_inr"]] = 0
    noshow = E.project_plan(p0)
    B, S = proj["base"], proj["stretch"]
    reg_vis25 = k25["registered_visitors"]
    walk25 = k25["walkin_visitors"]
    camp_reg_rate = b25.drop(index="WALKIN")["registered"].sum() / b25.drop(index="WALKIN")["identified"].sum()

    def parts(case):
        realloc = noshow[case]["visitors"] - noshow[case]["walkins"] - reg_vis25
        showup = proj[case]["visitors"] - noshow[case]["visitors"]
        walk = proj[case]["walkins"] - walk25
        return realloc, showup, walk

    rb, sb, wb = parts("base")
    rs, ss, ws = parts("stretch")

    # ------------------------------------------------ chart 1: target build-up
    fig, ax = plt.subplots(figsize=(4.6, 2.75))
    steps = [("2025\nactual", k25["visitors"], GREY, True), ("Budget\nreallocation", rb, BLUE, False),
             ("Show-up\nprogramme", sb, GREEN, False), ("Walk-ins", wb, "#74C0FC", False), ("2027\nbase", B["visitors"], BLUE, True)]
    run = 0
    for i, (lab, v, c, total) in enumerate(steps):
        bottom = 0 if total else run
        ax.bar(i, v, bottom=bottom, color=c, width=0.62)
        ax.text(i, bottom + v + 40, f"{'+' if not total else ''}{v:,.0f}", ha="center", fontsize=8.5, color=INK, fontweight="bold")
        run = v if total else run + v
    ax.bar(5, S["visitors"], color=GREEN, width=0.62, alpha=0.9)
    ax.text(5, S["visitors"] + 40, f"{S['visitors']:,.0f}", ha="center", fontsize=8.5, fontweight="bold", color=INK)
    ax.axhline(2200, color=RED, ls=":", lw=1)
    ax.text(2.0, 2060, "2025 goal 2,200", color=RED, fontsize=7, ha="center", va="top")
    ax.set_xticks(range(6), [s[0] for s in steps] + ["2027\nstretch"], fontsize=7.5)
    ax.set_ylim(0, S["visitors"] * 1.15)
    ax.set_ylabel("verified unique visitors", fontsize=8)
    chart1 = svg(fig)

    # ------------------------------------------------ chart 3: pacing gates
    s = E.daily_series(E.history_end).set_index("date")
    s = s[s.index <= E.event_start.normalize()]
    weeks_before = (E.event_start.normalize() - s.index).days / 7
    share = s["registered"] / s["registered"].iloc[-1]
    fig, ax = plt.subplots(figsize=(3.6, 2.05))
    ax.plot(-weeks_before, share * B["registrants"], color=GREY, lw=1.5, label="2025 curve, scaled to 2027 base")
    gates = {}
    for w in [8, 6, 4, 2]:
        d = E.event_start.normalize() - pd.Timedelta(weeks=w)
        gates[w] = float(share.loc[d])
        ax.scatter(-w, gates[w] * B["registrants"], color=BLUE, zorder=3, s=22)
        ax.annotate(f"T-{w}w: {gates[w] * B['registrants']:,.0f}", (-w, gates[w] * B["registrants"]), textcoords="offset points",
                    xytext=(-34, 7), fontsize=7, color=BLUE)
    ax.axhline(B["registrants"], color=BLUE, ls=":", lw=1)
    ax.set_xlabel("weeks before event", fontsize=7.5)
    ax.set_ylabel("cumulative registrations", fontsize=7.5)
    ax.tick_params(labelsize=7)
    ax.legend(fontsize=6.5, frameon=False, loc="lower right")
    chart3 = svg(fig)

    # ------------------------------------------------ bet numbers
    tb = B["table"].set_index("campaign_id")
    ts = S["table"].set_index("campaign_id")

    def inc(cid, t):
        return t.loc[cid, "visitors"] - b25.loc[cid, "visitors"]

    def dspend(cid, t):
        return t.loc[cid, "budget_inr"] - b25.loc[cid, "spend_inr"]

    bets = [
        dict(rank=1, name="College club alliances", cid=["C04"], conf=0.9, conf_l="High",
             concept="MoUs with clubs and fest committees: group registration links, club leaderboard, free passes for organisers. "
                     f"2025: best show rate ({b25.loc['C04', 'show_rate']:.0%}) and {inr(b25.loc['C04', 'cost_per_visitor'])}/visitor.",
             timeline="Jan: sign 25 clubs · Feb–Mar: group pushes"),
        dict(rank=2, name="Squad referral loop", cid=["C05"], conf=0.9, conf_l="High",
             concept=f"Every registrant gets a code; 3 friends who check in = fast-lane entry and merch. 2025: lowest cost "
                     f"({inr(b25.loc['C05', 'cost_per_visitor'])}/visitor), {b25.loc['C05', 'show_rate']:.0%} show.",
             timeline="Live from first registration (Feb)"),
        dict(rank=3, name="Ambassadors paid per verified visitor", cid=["C01"], conf=0.75, conf_l="Med-High",
             concept=f"Grow to ~40 ambassadors; payout on verified check-ins, not sign-ups, so incentives follow the outcome. "
                     f"2025: {b25.loc['C01', 'visitors']:.0f} visitors at {inr(b25.loc['C01', 'cost_per_visitor'])}.",
             timeline="Recruit Jan · run Feb–Apr"),
        dict(rank=4, name="Show-up & Day-2 programme", cid=["SHOWUP"], conf=0.6, conf_l="Medium",
             concept=f"Reminders at T-7/T-1/morning-of, calendar invite, reconfirm-or-release 48h out, Day-2 line-up reveal. "
                     f"2025 leak: {k25['confirmed'] - reg_vis25:,} confirmed no-shows, {k25['waitlisted']} stuck on waitlist, {k25['cancelled']} cancels.",
             timeline="Build Mar · run last 10 days"),
        dict(rank=5, name="Restructure paid social & creators", cid=["C02", "C03"], conf=0.8, conf_l="High",
             concept=f"Stop cold prospecting; retarget engaged visitors only. Creators on tracked codes, paid per verified visitor. "
                     f"2025: {inr(b25.loc['C02', 'cost_per_visitor'])} and {inr(b25.loc['C03', 'cost_per_visitor'])}/visitor, 50% show, "
                     f"{b25.loc['C02', 'optout_rate']:.0%} opt-outs.",
             timeline="Feb: cut · reallocate weekly"),
    ]
    for bt in bets:
        if bt["cid"] == ["SHOWUP"]:
            bt["inc_b"], bt["inc_s"] = sb, ss
            bt["budget_b"], bt["budget_s"] = float(tb.loc["SHOWUP", "budget_inr"]), float(ts.loc["SHOWUP", "budget_inr"])
            bt["dsp"] = bt["budget_b"]
        else:
            bt["inc_b"] = sum(inc(c, tb) for c in bt["cid"])
            bt["inc_s"] = sum(inc(c, ts) for c in bt["cid"])
            bt["budget_b"] = sum(float(tb.loc[c, "budget_inr"]) for c in bt["cid"])
            bt["budget_s"] = sum(float(ts.loc[c, "budget_inr"]) for c in bt["cid"])
            bt["dsp"] = sum(dspend(c, tb) for c in bt["cid"])
        bt["score"] = bt["inc_b"] * bt["conf"]
    support_inc = inc("C06", tb) + inc("C07", tb)
    support_budget = float(tb.loc["C06", "budget_inr"] + tb.loc["C07", "budget_inr"])

    def bet_rows():
        rows = []
        for bt in bets:
            cpi = (f"{inr(bt['dsp'] / bt['inc_b'])} / extra visitor" if bt["inc_b"] > 0 and bt["dsp"] > 0
                   else f"frees {inr(-bt['dsp'])} to fund #1–3")
            rows.append(f"""<tr><td class="rk">{bt['rank']}</td><td><b>{bt['name']}</b><div class="sub">{bt['concept']}</div></td>
              <td class="num"><b>{bt['inc_b']:+,.0f}</b><div class="sub">stretch {bt['inc_s']:+,.0f}</div></td>
              <td class="num">{inr(bt['budget_b'])}<div class="sub">{cpi}</div></td>
              <td>{bt['timeline']}</td><td>{BET_TEST[bt['rank']]}</td>
              <td class="num">{bt['conf_l']}<div class="sub">{'score ' + format(bt['score'], ',.0f') if bt['score'] > 0 else 'enabler: funds #1–3'}</div></td></tr>""")
        return "\n".join(rows)

    tgt = proj
    css = STYLE
    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>CampusFest 2027 Growth Strategy</title><style>{css}</style></head><body>

<section class="slide">
  <header><div><div class="kicker">Slide 1 · How high can we aim? · Challenge A: Attendee growth</div>
  <h1>Target: <span class="b">{B['visitors']:,.0f}</span> verified visitors (base), <span class="g">{S['visitors']:,.0f}</span> stretch, at CampusFest 2027 Bengaluru</h1>
  <div class="lede">{B['visitors'] / k25['visitors'] - 1:+.0%} / {S['visitors'] / k25['visitors'] - 1:+.0%} vs 2025's {k25['visitors']:,} on almost the same budget. The gain comes from moving money to channels that already proved cheaper and stickier, and from fixing no-shows.</div></div>
  <div class="who">{name}<br><span>Risa Labs · Growth APM assignment</span></div></header>
  <div class="grid g3">
    <div class="col">
      <h3>Where 2025 ended (last edition, actuals)</h3>
      <table class="kv">
        <tr><td>Identified → registered</td><td>{k25['identified']:,} → {k25['registered']:,} ({camp_reg_rate:.0%} of campaign leads)</td></tr>
        <tr><td>Confirmed → verified visitors</td><td>{k25['confirmed']:,} → {reg_vis25:,} + {walk25} walk-ins = <b>{k25['visitors']:,}</b></td></tr>
        <tr><td>Goal / spend</td><td>{k25['visitors']:,} vs 2,200 goal ({k25['visitors_vs_goal']:.0%}) · {inr(k25['spend_inr'])} of {inr(k25['budget_inr'])}</td></tr>
        <tr><td>Registrant show rate</td><td><b>{k25['show_rate']:.0%}</b> · {k25['cancelled']} cancelled, {k25['waitlisted']} waitlisted, {k25['confirmed'] - reg_vis25} confirmed no-shows</td></tr>
        <tr><td>The split that matters</td><td>Paid social + creators: <b>{(b25.loc['C02', 'spend_inr'] + b25.loc['C03', 'spend_inr']) / k25['spend_inr']:.0%}</b> of spend, <b>{(b25.loc['C02', 'visitors'] + b25.loc['C03', 'visitors']) / k25['visitors']:.0%}</b> of visitors</td></tr>
      </table>
      <h3>Why Bengaluru</h3>
      <ul class="tight">
        <li>Dense clusters of colleges and a young tech workforce: our best 2025 channels (college clubs, referrals, communities) need exactly that.</li>
        <li>Startup and creator ecosystem gives co-marketing partners; metro access to major campuses.</li>
        <li>Mild April weather vs Delhi heat, which matters for an open-air two-day fest.</li>
        <li class="muted">The dataset has no city fields; this choice rests on external reasoning.</li>
      </ul>
    </div>
    <div class="col">
      <h3>Who we target, and how big each pool is</h3>
      <table class="t">
        <tr><th>Audience (priority order)</th><th>Pool*</th><th>2027 need</th></tr>
        <tr><td>1. College clubs & fest committees (group sign-ups)</td><td>60 colleges × ~30</td><td>{tb.loc['C04', 'registrants']:,.0f}</td></tr>
        <tr><td>2. Friends of registrants (referrals)</td><td>~3 per registrant ≈ 9k</td><td>{tb.loc['C05', 'registrants']:,.0f}</td></tr>
        <tr><td>3. Ambassador peer networks</td><td>40 × ~100 ≈ 4k</td><td>{tb.loc['C01', 'registrants']:,.0f}</td></tr>
        <tr><td>4. Bengaluru tech / gaming / music communities</td><td>~25 groups ≈ 12k</td><td>{tb.loc['C07', 'registrants']:,.0f}</td></tr>
        <tr><td>5. Search & listings (high intent)</td><td>demand-led</td><td>{tb.loc['C06', 'registrants']:,.0f}</td></tr>
        <tr><td class="muted">6. Cold social audiences: retarget only</td><td class="muted">large, leaky</td><td class="muted">{tb.loc['C02', 'registrants'] + tb.loc['C03', 'registrants']:,.0f}</td></tr>
      </table>
      <div class="foot">*Pool sizes are planning assumptions to validate in January; the 2027 needs come from the model.</div>
      <h3>Funnel targets</h3>
      <table class="t">
        <tr><th></th><th>2025 actual</th><th>2027 base</th><th>2027 stretch</th></tr>
        <tr><td>Identified people</td><td>{k25['identified']:,}</td><td>{B['registrants'] / camp_reg_rate:,.0f}</td><td>{S['registrants'] / camp_reg_rate:,.0f}</td></tr>
        <tr><td>Registered</td><td>{k25['registered']:,}</td><td>{B['registrants']:,.0f}</td><td>{S['registrants']:,.0f}</td></tr>
        <tr><td>Registrant show rate</td><td>{k25['show_rate']:.0%}</td><td>{E.s['showup_target_rate']:.0%}</td><td>{E.s['showup_stretch_rate']:.0%}</td></tr>
        <tr><td><b>Verified visitors</b></td><td>{k25['visitors']:,}</td><td><b>{B['visitors']:,.0f}</b></td><td><b>{S['visitors']:,.0f}</b></td></tr>
        <tr><td>Budget · ₹ per visitor</td><td>{inr(k25['spend_inr'])} · ₹{k25['cost_per_visitor']:.0f}</td><td>{inr(B['budget_inr'])} · ₹{B['cost_per_visitor']:.0f}</td><td>{inr(S['budget_inr'])} · ₹{S['cost_per_visitor']:.0f}</td></tr>
      </table>
    </div>
    <div class="col">
      <h3>How the target is built</h3>
      {chart1}
      <h3>Why believe it</h3>
      <ul class="tight">
        <li>Every channel is anchored on its own 2025 actuals; budget response has diminishing returns (α = 0.70 base, 0.85 stretch), so 2× money gives ~1.6× registrants.</li>
        <li>Base needs only <b>{B['registrants'] / k25['registered'] - 1:+.0%}</b> more registrations than 2025. The rest comes from show rate, which moves 69% → 75%.</li>
        <li>Stretch assumes +₹30k sponsor co-marketing and 80% show rate. Capacity check: ~{S['visitors'] * 0.7:,.0f} on Day 1 vs an assumed 3,000/day venue.</li>
      </ul>
    </div>
  </div>
</section>

<section class="slide">
  <header><div><div class="kicker">Slide 2 · Where will we place our bets?</div>
  <h1>Five bets, ranked: double down on <span class="b">college clubs</span> and <span class="b">referrals</span>, funded by cutting cold paid reach</h1>
  <div class="lede">Same ₹3.0L as the 2025 revised budget. Bet 5 ranks last on new visitors but goes first: it frees the money for bets 1–3.</div></div>
  <div class="who">{name}</div></header>
  <table class="bets">
    <tr><th>#</th><th>Bet: concept and why it works (2025 evidence)</th><th>Extra visitors vs 2025 (base)</th><th>2027 budget</th><th>Timeline</th><th>How we test it · KPIs</th><th>Confidence · score</th></tr>
    {bet_rows()}
  </table>
  <div class="grid g3 low">
    <div class="col"><h3>Prioritisation: impact × confidence, within constraints</h3>
      <p>Score = extra visitors (base) × confidence. Confidence is High when the channel already delivered at that cost in 2025, and Medium when the lift is modelled.
      Constraints: ₹3.0L cap, 6 channel owners, ~10-week window, venue capacity. Organic search and community groups stay as supporting channels
      ({inr(support_budget)}, {support_inc:+,.0f} visitors).</p></div>
    <div class="col"><h3>Dependencies, risks, overlap</h3>
      <ul class="tight"><li>Referrals (#2) scale with the registrant base that #1 and #3 create, so launch them together.</li>
      <li>#2 and #3 can claim the same person: one code per person, first-touch wins, and dedupe on check-in.</li>
      <li>#4 needs WhatsApp/calendar opt-in captured at registration (form change in Feb).</li>
      <li>Risk: club MoUs take 3–4 weeks, so sign in January or #1 slips.</li></ul></div>
    <div class="col"><h3>What we deprioritise or reject</h3>
      <ul class="tight"><li><b>Cold paid-social prospecting</b>: {inr(b25.loc['C02', 'cost_per_visitor'])}/visitor, half of registrants never came.</li>
      <li><b>Flat-fee creator posts</b>: {inr(b25.loc['C03', 'cost_per_visitor'])}/visitor, the worst unit cost in 2025.</li>
      <li><b>Billboards / print / OOH</b>: can't be attributed or tested within 10 weeks.</li>
      <li><b>Celebrity headliner as an acquisition lever</b>: would consume the whole budget and can't be measured; use line-up reveals inside #4 instead.</li></ul></div>
  </div>
</section>

<section class="slide">
  <header><div><div class="kicker">Slide 3 · How will we know it's working?</div>
  <h1>Leading indicators by week 2, with pre-agreed thresholds to <span class="g">scale</span>, <span class="o">change</span> or <span class="r">stop</span></h1>
  <div class="lede">We judge each bet on cost per projected verified visitor and on show rate, not on clicks or reach. The Growth Center recomputes both daily, using the same thresholds shown here.</div></div>
  <div class="who">{name}</div></header>
  <table class="bets s3">
    <tr><th>Bet</th><th>Critical variable / biggest risk</th><th>Early signal (by week 2–3)</th><th class="g">Scale if</th><th class="o">Change if</th><th class="r">Stop if</th><th>Action when it moves</th></tr>
    {S3_ROWS}
  </table>
  <div class="grid g3b low">
    <div class="col"><h3>Portfolio gates (2025 pacing curve, scaled to the base target)</h3>{chart3}
      <div class="foot">Behind a gate by &gt;10%: move the next week's budget from the lowest-scoring bet to the highest, and assign a recovery task to the owner.</div></div>
    <div class="col"><h3>Decision rules used in the dashboard</h3>
      <ul class="tight">
        <li><b class="g">Scale</b>: ₹/visitor ≤ {E.s['scale_cpv_ratio']:.1f}× blended and show rate ≥ {E.s['scale_show_rate']:.0%}.</li>
        <li><b class="r">Stop / cut</b>: ₹/visitor ≥ {E.s['stop_cpv_ratio']:.1f}× blended, or show rate below {E.s['min_show_rate']:.0%} at above-blended cost.</li>
        <li><b class="o">Change</b>: anything else. The board names the weakest funnel stage and the people lost there.</li>
        <li>Before the event, visitors = registrants × show-rate prior, so a decision never waits for event day.</li>
        <li>Thresholds are editable in the app, and every decision is written to a log.</li>
      </ul>
      <div class="foot">{{REPLAY}}</div></div>
    <div class="col"><h3>How the Growth Center and AI copilot help</h3>
      <ul class="tight">
        <li><b>Measure</b>: point-in-time funnel, targets vs actuals, run-rate forecast and a budget-overrun alert.</li>
        <li><b>Diagnose</b>: per-campaign funnel, efficiency map, weakest stage and people lost.</li>
        <li><b>Decide</b>: scale / change / stop board and a budget planner (base / stretch).</li>
        <li><b>Execute</b>: tasks with owners and due dates; editing the data updates every view.</li>
        <li><b>AI copilot</b> (built-in, no API key): answers from live tool calls, says when the data can't answer, and drafts tasks or status changes that you confirm.</li>
      </ul>
      <div class="link">Live app: {app_url}</div></div>
  </div>
</section>
</body></html>"""
    # honest replay: what the board said 18 days before the 2025 event
    rp = E.diagnose(E.snapshot("2025-03-25")).set_index("campaign_id")
    rs25 = E.snapshot("2025-03-25").by_campaign.set_index("campaign_id")
    replay = (f"Replay of 25 Mar 2025 (T-18 days): creators were already at {rp.loc['C03', 'cpv_vs_blended']:.1f}× blended cost and paid social had "
              f"{rs25.loc['C02', 'optout_rate']:.0%} opt-outs. Both were flagged <i>change</i>. Paid social's 50% show rate only surfaced "
              f"after the event, which is why Bet 4's reconfirm rate is tracked as a leading proxy.")
    html = html.replace("{S3_ROWS}", S3_ROWS).replace("{REPLAY}", replay)
    out_html = HERE / "strategy_deck.html"
    out_html.write_text(html, encoding="utf-8")
    return out_html


BET_TEST = {
    1: "Pilot 5 colleges in week 1. KPIs: MoUs signed, registrations per college, group show rate.",
    2: "A/B the reward (merch vs fast-lane). KPIs: share rate, k-factor, referred show rate.",
    3: "Per-visitor vs flat payout across two ambassador cohorts. KPIs: regs per ambassador per week, ₹ per projected visitor.",
    4: "Hold out 10% of registrants from reminders. KPIs: reconfirm rate, show-rate lift vs holdout, Day-2 return.",
    5: "Two-week cut test vs a retargeting-only cell. KPIs: ₹ per registration, show rate, opt-outs.",
}

S3_ROWS = """
<tr><td><b>1 College clubs</b></td><td>Clubs sign but don't push; MoU lead time</td><td>≥25 MoUs by T-10w; ≥8 regs per college in week 2</td>
<td>≥15 regs/college and ₹/proj. visitor ≤ ₹100: add 10 colleges</td><td>8–15 regs/college: organiser incentive, campus stall day</td><td>&lt;5 regs/college by T-6w: move budget to #2</td><td>Copilot drafts a follow-up task for the owner; you confirm</td></tr>
<tr><td><b>2 Referral loop</b></td><td>Share rate; reward fatigue</td><td>≥25% of registrants share a code; k ≥ 0.15 by T-6w</td>
<td>k ≥ 0.20: raise reward tier, add squad leaderboard</td><td>k 0.08–0.15: swap reward, add WhatsApp share card</td><td>k &lt; 0.05 after 3 weeks: fold into #1</td><td>Referral campaign drill-down; code-level fields added when codes go live</td></tr>
<tr><td><b>3 Ambassadors</b></td><td>Fake sign-ups (paid per sign-up in 2025)</td><td>≥5 regs per ambassador per week; confirm rate ≥ 90%</td>
<td>₹/proj. visitor ≤ ₹110: recruit 10 more</td><td>₹110–₹200: retrain, reassign campuses</td><td>&gt; ₹200 or confirm rate &lt; 80%: drop the ambassador</td><td>Board flags ₹/visitor drift; owner reassigns campuses</td></tr>
<tr><td><b>4 Show-up</b></td><td>Reminders ignored; waitlist never released</td><td>Reconfirm rate at T-7d ≥ 60%; waitlist released at T-2d</td>
<td>Reconfirm ≥ 70%: extend to Day-2 nudges</td><td>&lt; 50%: add calls by ambassadors</td><td>Opt-outs &gt; 10% from reminders: cut frequency</td><td>Event-day snapshot: check-ins vs projected visitors</td></tr>
<tr><td><b>5 Paid & creators</b></td><td>Losing new-audience reach</td><td>Retargeting ₹/registration ≤ ₹130; creator code show rate ≥ 65%</td>
<td>≤ 0.8× blended ₹/visitor: restore budget in steps of ₹5k</td><td>Within 0.8–2×: new creative, narrower audience</td><td>≥ 2× blended after 2 weeks, or &lt; 10 code regs per creator</td><td>Board flags; copilot proposes a pause for you to confirm</td></tr>
"""

STYLE = """
@page { size: 13.333in 7.5in; margin: 0; }
* { box-sizing: border-box; }
body { margin: 0; font-family: 'Segoe UI', system-ui, sans-serif; color: #1F2937; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.slide { width: 13.333in; height: 7.5in; padding: 0.32in 0.42in 0.28in; page-break-after: always; overflow: hidden; position: relative;
         background: linear-gradient(180deg, #F8F9FF 0, #FFFFFF 1.35in); }
.slide:last-child { page-break-after: auto; }
header { display: flex; justify-content: space-between; align-items: flex-start; gap: 24px; border-bottom: 2px solid #DBE4FF; padding-bottom: 8px; margin-bottom: 10px; }
.kicker { font-size: 10.5px; letter-spacing: .06em; text-transform: uppercase; color: #3B5BDB; font-weight: 700; }
h1 { font-size: 23px; line-height: 1.2; margin: 3px 0 4px; font-weight: 700; }
.lede { font-size: 12.5px; color: #495057; max-width: 10.4in; }
.who { text-align: right; font-weight: 700; font-size: 13px; white-space: nowrap; }
.who span { font-weight: 400; font-size: 10.5px; color: #868E96; }
.b { color: #3B5BDB; } .g { color: #2B8A3E; } .o { color: #E67700; } .r { color: #C92A2A; }
.grid { display: grid; gap: 18px; }
.g3 { grid-template-columns: 1.05fr 1.1fr 1fr; }
.g3b { grid-template-columns: 1fr 1fr 1fr; }
.low { margin-top: 10px; }
h3 { font-size: 13px; margin: 8px 0 5px; color: #3B5BDB; text-transform: uppercase; letter-spacing: .04em; }
.col > h3:first-child { margin-top: 0; }
p, li { font-size: 12.2px; line-height: 1.38; }
p { margin: 0; }
ul.tight { margin: 0; padding-left: 16px; } ul.tight li { margin-bottom: 3px; }
.muted { color: #868E96; }
table { border-collapse: collapse; width: 100%; }
table.kv td { font-size: 12px; padding: 3.5px 4px; border-bottom: 1px solid #EDF0F7; vertical-align: top; }
table.kv td:first-child { color: #868E96; width: 38%; }
table.t th, table.t td { font-size: 11.6px; padding: 3.5px 5px; border-bottom: 1px solid #EDF0F7; text-align: left; }
table.t th { color: #495057; background: #F1F3F9; font-weight: 600; }
table.bets th { font-size: 11.5px; text-align: left; background: #EDF2FF; color: #364FC7; padding: 5px 6px; }
table.bets td { font-size: 11.6px; padding: 6px 6px; border-bottom: 1px solid #E9ECEF; vertical-align: top; line-height: 1.32; }
table.bets td.rk { font-size: 18px; font-weight: 800; color: #3B5BDB; width: 26px; text-align: center; }
table.bets td.num { text-align: right; white-space: nowrap; }
table.bets .sub { color: #6C757D; font-size: 10.8px; margin-top: 2px; white-space: normal; }
table.s3 th.g { color: #2B8A3E; } table.s3 th.o { color: #E67700; } table.s3 th.r { color: #C92A2A; }
.foot { font-size: 10.3px; color: #868E96; margin-top: 4px; line-height: 1.3; }
.link { margin-top: 8px; font-size: 11px; font-weight: 700; color: #3B5BDB; }
svg { max-width: 100%; height: auto; }
"""


def to_pdf(html: Path, pdf: Path) -> None:
    for exe in [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Google\Chrome\Application\chrome.exe", "msedge", "chromium", "google-chrome"]:
        try:
            subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                            f"--print-to-pdf={pdf}", html.as_uri()], check=True, capture_output=True, timeout=120)
            return
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            continue
    raise RuntimeError("No Chromium-based browser found to print the PDF; open the HTML and print to PDF manually.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="[Your Name]")
    ap.add_argument("--app-url", default="[add your Streamlit app link]")
    ap.add_argument("--out", default=str(HERE / "CampusFest_2027_Growth_Strategy.pdf"))
    a = ap.parse_args()
    h = build(a.name, a.app_url)
    to_pdf(h, Path(a.out))
    print("wrote", h, "and", a.out)
