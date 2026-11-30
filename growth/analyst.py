"""Built-in Growth Analyst: works with no API key.

It reads the question, picks an intent, calls the same data tools the LLM copilot uses
(so every number comes from the live database), and writes the answer from templates.
It never invents a number: if a tool can't supply it, the answer says the data doesn't
contain it. Write actions are proposals the user must confirm, exactly as in the LLM path.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import pandas as pd

from .metrics import end_of_day

# ---------------------------------------------------------------- vocabulary

ALIASES = {
    "C01": ["campus ambassador", "ambassador"],
    "C02": ["paid social", "paid-social", "social ads", "meta ads", "instagram ads", "facebook ads", "paid ads", "paid"],
    "C03": ["creator partner", "creators", "creator", "influencer"],
    "C04": ["college partnership", "college partner", "college club", "colleges partnership", "college"],
    "C05": ["student referral", "referrals", "referral", "refer"],
    "C06": ["organic search", "organic", "seo", "search"],
    "C07": ["community group", "communities", "community"],
    "SHOWUP": ["show-up", "show up programme", "show-up programme", "reminder", "bet 4"],
    "WALKIN": ["walk-in", "walk in", "walkin", "unattributed"],
}

UNSUPPORTED = [
    (r"\b(city|cities|bengaluru|bangalore|mumbai|delhi|hyderabad|pune|chennai|location|area|pincode)\b",
     "which city or area people came from",
     "The dataset has no location fields. The closest proxy is the channel: College Partnerships and Community Groups "
     "are campus/community-led, so their share of visitors hints at local reach."),
    (r"\b(which|what|top)\s+colleges?\b|\bfrom\s+(which\s+)?(\w+\s+)?colleges?\b|\bcolleges?\s+(they|people|visitors)\b",
     "which college a person belongs to",
     "There is no college field on people or registrations. The proxy is the College Partnerships campaign (C04), "
     "which tracks group sign-ups through college clubs."),
    (r"\b(age|gender|male|female|demograph\w*|income|year of study|course|branch)\b",
     "demographics (age, gender, course)",
     "People records only carry a display name, person type and first-touch campaign."),
    (r"\b(revenue|ticket price|ticket sales|profit|roi|pricing|paid tickets?)\b",
     "ticket prices or revenue",
     "Only marketing spend is recorded, so I can give cost per registration and per verified visitor, not revenue or ROI."),
    (r"\b(sponsor\w*)\b",
     "sponsor deals",
     "This workspace is built on the attendee dataset only. Sponsor activations are not loaded here."),
    (r"\bwhy\b.*\b(cancel\w*|no[- ]?shows?|didn'?t (come|attend|show)|drop(ped)? out)\b",
     "the reasons people cancelled or didn't show up",
     "Status history records *what* happened (cancelled, waitlisted, confirmed-but-absent), not *why*. "
     "I can tell you where and how many, by campaign."),
    (r"\b(weather|satisfaction|nps|rating|feedback|review|sentiment)\b",
     "attendee feedback or external conditions",
     "There are no survey or feedback tables in the dataset."),
    (r"\b(competitor|other fest|rival)\b", "competitor events", "No competitor data is included."),
]

STATUS_WORDS = {"done": "done", "complete": "done", "completed": "done", "finished": "done", "closed": "done",
                "in progress": "in_progress", "in_progress": "in_progress", "started": "in_progress", "start": "in_progress",
                "blocked": "blocked", "stuck": "blocked", "todo": "todo", "to do": "todo", "reopen": "todo"}

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


# ---------------------------------------------------------------- formatting

def inr(x) -> str:
    if x is None:
        return "n/a"
    x = float(x)
    if abs(x) >= 100000:
        return f"₹{x / 100000:.2f}L"
    return f"₹{x:,.0f}"


def pct(x, d: int = 0) -> str:
    return "n/a" if x is None else f"{x * 100:.{d}f}%"


def num(x) -> str:
    return "n/a" if x is None else f"{x:,.0f}"


def table(rows: list[list], header: list[str]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


# ---------------------------------------------------------------- parsing helpers

def find_campaigns(text: str) -> list[str]:
    t = text.lower()
    hits = []
    for cid, words in ALIASES.items():
        for w in words:
            m = re.search(r"(?<![a-z])" + re.escape(w) + r"(?:s|es)?(?![a-z])", t)
            if m:
                hits.append((m.start(), cid))
                break
    for m in re.finditer(r"\b(c0[1-7])\b", t):
        hits.append((m.start(), m.group(1).upper()))
    seen, out = set(), []
    for _, cid in sorted(hits):
        if cid not in seen:
            seen.add(cid)
            out.append(cid)
    # "paid" alone is too greedy when another campaign word owns it (e.g. "paid per visitor")
    if "C02" in out and not re.search(r"paid[- ]social|social|meta|instagram|facebook|paid ads|paid media", t) and len(out) > 1:
        out.remove("C02")
    return out


def parse_amount(text: str) -> float | None:
    t = text.lower().replace("₹", " ₹")
    for m in re.finditer(r"(₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|l|lakh|lakhs|lac)?\b", t):
        cur, val, unit = m.group(1), m.group(2), m.group(3)
        v = float(val.replace(",", ""))
        if unit in ("k", "thousand"):
            v *= 1000
        elif unit in ("l", "lakh", "lakhs", "lac"):
            v *= 100000
        elif not cur and (v < 1000 or 1900 <= v <= 2100):
            continue  # a bare small number or a year is not an amount
        return v
    return None


def parse_as_of(text: str, engine) -> pd.Timestamp | None:
    t = text.lower()
    if re.search(r"mid[- ]?campaign", t):
        return end_of_day("2025-03-25")
    if re.search(r"event day|day 1|day one", t):
        return end_of_day("2025-04-12")
    m = re.search(r"(2025-\d{2}-\d{2})", t)
    if m:
        d = pd.Timestamp(m.group(1))
    else:
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr)[a-z]*\b|\b(jan|feb|mar|apr)[a-z]*\s+(\d{1,2})\b", t)
        if not m or not re.search(r"\b(as of|on|at|by|before|until|till|snapshot)\b", t):
            return None
        day, mon = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        d = pd.Timestamp(year=2025, month=MONTHS[mon[:3]], day=int(day))
    d = min(max(d, engine.history_start), engine.history_end)
    return end_of_day(d)


def parse_due(text: str, today: pd.Timestamp) -> tuple[str, str]:
    """Return (YYYY-MM-DD, matched phrase)."""
    t = text.lower()
    m = re.search(r"\b(?:by|before|on|due)?\s*(next\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", t)
    if m:
        target = WEEKDAYS.index(m.group(2))
        delta = (target - today.weekday()) % 7 or 7
        if m.group(1) and delta < 7:
            delta += 7 if delta <= 2 else 0
        return (today + pd.Timedelta(days=delta)).strftime("%Y-%m-%d"), m.group(0)
    m = re.search(r"\b(?:by|before|on|due)?\s*tomorrow\b", t)
    if m:
        return (today + pd.Timedelta(days=1)).strftime("%Y-%m-%d"), m.group(0)
    m = re.search(r"\b(?:by|before|within|in)\s+(\d+)\s+days?\b", t)
    if m:
        return (today + pd.Timedelta(days=int(m.group(1)))).strftime("%Y-%m-%d"), m.group(0)
    m = re.search(r"\b(?:by|before|within)?\s*(next week|end of (?:the )?week|eow)\b", t)
    if m:
        return (today + pd.Timedelta(days=7)).strftime("%Y-%m-%d"), m.group(0)
    m = re.search(r"\b(?:by|before|on|due)?\s*(\d{4}-\d{2}-\d{2})\b", t)
    if m:
        return m.group(1), m.group(0)
    m = re.search(r"\b(?:by|before|on|due)?\s*(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", t)
    if m:
        d = pd.Timestamp(year=today.year, month=MONTHS[m.group(2)], day=int(m.group(1)))
        if d < today:
            d = d.replace(year=today.year + 1)
        return d.strftime("%Y-%m-%d"), m.group(0)
    return (today + pd.Timedelta(days=7)).strftime("%Y-%m-%d"), ""


# ---------------------------------------------------------------- the analyst

@dataclass
class Analyst:
    ctx: object                     # copilot.ToolContext
    run_tool: object                # copilot.run_tool
    calls: list = field(default_factory=list)

    def call(self, name: str, **args) -> dict:
        out = self.run_tool(self.ctx, name, args)
        s = json.dumps(out, default=str)
        self.calls.append({"name": name, "args": args, "result_preview": s[:600] + ("..." if len(s) > 600 else "")})
        return out

    @property
    def E(self):
        return self.ctx.engine

    def name(self, cid: str) -> str:
        return "Show-up programme" if cid == "SHOWUP" else self.E.campaign_name(cid)

    # ------------------------------------------------------------ router
    def answer(self, history: list[dict], msg: str) -> str:
        text = self._route(history, msg)
        # evidence strings from the engine use ASCII; tidy them for the chat
        return text.replace("INR ", "₹").replace(" -> ", " → ").replace("x blended", "× blended")

    def _route(self, history: list[dict], msg: str) -> str:
        t = msg.lower().strip()
        camps = find_campaigns(msg)
        prev_user = [h["content"] for h in history if h["role"] == "user"]
        follow_camps = find_campaigns(prev_user[-1]) if prev_user else []
        asof = parse_as_of(msg, self.E)
        asof_s = f"{asof:%Y-%m-%d}" if asof is not None else None

        # write actions first
        if re.search(r"\b(create|add|make|assign|open|log|set up|raise)\b.*\btask\b|\bremind\b.*\bto\b", t):
            return self.create_task(msg, camps or follow_camps)
        m = re.search(r"\btask\s*#?\s*(\d+)\b", t)
        if m and re.search(r"\b(mark|set|move|change|update|close|complete|reopen|block)\b", t):
            return self.update_task(int(m.group(1)), t)
        if re.search(r"\b(pause|stop|kill|halt|resume|reactivate|restart|turn off|switch off)\b", t) and camps \
                and not re.search(r"\b(should|would|could|why|what if|whether)\b", t):
            return self.campaign_status(camps[0], t)

        if re.search(r"\btasks?\b|\bto-?dos?\b|\boverdue\b|\bbacklog\b", t):
            return self.tasks(camps)
        if (parse_amount(msg) and re.search(r"\b(move|shift|reallocat\w*|put|add|cut|increase|decrease|reduce|boost|take|spend|what if|if we)\b", t)) \
                or re.search(r"\b(simulat\w*|2027|next (year|edition)|plan(ner)?|projection for)\b", t):
            return self.simulate(msg, camps)
        for pattern, topic, proxy in UNSUPPORTED:
            if re.search(pattern, t):
                return self.unsupported(topic, proxy, msg)
        if re.search(r"\bcompare\b|\bvs\.?\b|\bversus\b|\bdifference between\b", t) or len(camps) >= 2:
            cs = camps if len(camps) >= 2 else (camps + [c for c in follow_camps if c not in camps])
            if len(cs) >= 2:
                return self.compare(cs, asof_s)
        if re.search(r"\b(scale|stop|cut|kill|change|recommend\w*|should we|what should|priorit\w*|double down|invest|reallocat\w*|verdict|decision|what to do|next step|action)\b", t):
            return self.campaign(camps[0], asof_s) if len(camps) == 1 else self.diagnose(asof_s)
        if re.search(r"\b(why|miss\w*|leak\w*|bottleneck|funnel|drop[- ]?off|lose|losing|lost|gap|fall short|shortfall|problem|underperform\w*|wrong)\b", t):
            return self.campaign(camps[0], asof_s) if len(camps) == 1 else self.why(asof_s)
        if re.search(r"\b(forecast|on track|projected|projection|will we|hit (the|our) (goal|target)|pace|pacing|predict)\b", t):
            return self.forecast(asof_s)
        if re.search(r"\b(trend|weekly|week|over time|daily|momentum|growth rate|timeline)\b", t):
            return self.trend(camps[0] if camps else None, asof_s)
        if re.search(r"\b(spend|spent|budget|cost|cac|cpa|efficien\w*|cheap\w*|expensive|money|roi)\b", t) and not camps:
            return self.spend(asof_s)
        if camps:
            return self.campaign(camps[0], asof_s)
        if re.search(r"^(what about|and|how about)\b", t) and follow_camps:
            return self.campaign(follow_camps[0], asof_s)
        if re.search(r"\b(overview|summary|summari[sz]e|how are we|how did we|status|kpis?|doing|performance|headline|numbers|result)\b", t):
            return self.overview(asof_s)
        if re.search(r"\b(data|dataset|what can you|help|capabilit\w*|what do you know)\b", t):
            return self.coverage()
        return self.fallback(asof_s)

    # ------------------------------------------------------------ helpers
    def _stamp(self, ov_or_res: dict) -> str:
        return f"_Snapshot: end of {ov_or_res.get('as_of', '')} ({ov_or_res.get('phase', '')}). Every number above comes from the live database._"

    def _vis_word(self, phase: str) -> str:
        return "verified visitors" if phase == "post-event" else "projected visitors"

    # ------------------------------------------------------------ intents
    def overview(self, asof):
        ov = self.call("get_overview", as_of=asof)
        k, tg, ph = ov["kpis"], ov["targets_in_force"], ov["phase"]
        vis = k["visitors"] if ph == "post-event" else k["visitors_projected"]
        lead = (f"**{num(vis)} {self._vis_word(ph)} against a {num(tg['unique_external_visitors_goal'])} goal "
                f"({pct(k['visitors_vs_goal'])})**, with {inr(k['spend_inr'])} spent of {inr(k['budget_inr'])} ({pct(k['budget_used_pct'])}).")
        lines = [lead, "",
                 f"- Identified people: {num(k['identified'])} vs {num(tg['identified_external_people_goal'])} goal ({pct(k['identified_vs_goal'])}).",
                 f"- Registered: {num(k['registered'])} vs {num(tg['registration_goal'])} goal ({pct(k['registered_vs_goal'])}); "
                 f"{num(k['confirmed'])} currently confirmed, {num(k['cancelled'])} cancelled, {num(k['waitlisted'])} waitlisted.",
                 f"- Cost per {'visitor' if ph == 'post-event' else 'projected visitor'}: {inr(k['cost_per_visitor'])}."]
        if ph != "pre-event" and k.get("show_rate") is not None:
            lines.append(f"- Registrant show rate: {pct(k['show_rate'])} ({num(k['registered_visitors'])} of {num(k['registered'])}), plus {num(k['walkin_visitors'])} walk-ins.")
        if ph == "pre-event":
            lines.append(f"- Forecast: **{num(k['forecast_visitors'])} visitors** and {num(k['forecast_registered'])} registrations at the current pace "
                         f"({k['forecast_basis']}).")
            if k["forecast_spend_inr"] > k["budget_inr"]:
                lines.append(f"- ⚠️ Budget risk: spend heads to {inr(k['forecast_spend_inr'])} vs the {inr(k['budget_inr'])} budget.")
        if k.get("visitors_by_day"):
            lines.append("- By day: " + ", ".join(f"{pd.Timestamp(d):%d %b} {num(n)}" for d, n in k["visitors_by_day"].items())
                         + f"; {num(k.get('visitors_both_days', 0))} came both days.")
        lines += ["", "**Next step:** ask *which campaigns should we scale, change or stop* for the per-channel view.", "", self._stamp(ov)]
        return "\n".join(lines)

    def diagnose(self, asof):
        d = self.call("diagnose_campaigns", as_of=asof)
        rows, ph = d["rows"], d["phase"]
        blended = rows[0]["blended_cpv"] if rows else None
        tab = table([[r["campaign"], r["verdict"].upper(), f"{inr(r['cost_per_visitor'])} ({r['cpv_vs_blended']:.1f}×)" if r["cpv_vs_blended"] else "n/a",
                      pct(r["show_rate"]), r["bottleneck"]] for r in rows],
                    ["Campaign", "Verdict", "₹/visitor (× blended)", "Show rate", "Weakest stage"])
        scale = [r for r in rows if r["verdict"] == "scale"]
        stop = [r for r in rows if r["verdict"] == "stop / cut"]
        change = [r for r in rows if r["verdict"] == "change"]
        lead = []
        if scale:
            lead.append(f"**Scale:** {', '.join(r['campaign'] for r in scale)}")
        if change:
            lead.append(f"**Change:** {', '.join(r['campaign'] for r in change)}")
        if stop:
            lead.append(f"**Stop / cut:** {', '.join(r['campaign'] for r in stop)}")
        lines = [" · ".join(lead) + f". Blended cost is {inr(blended)} per {self._vis_word(ph)[:-1]}.", "", tab, ""]
        for r in stop:
            lines.append(f"- **{r['campaign']}** ({r['owner']}): {r['evidence']}.")
        if stop and scale:
            freed = sum(r["spend_inr"] for r in stop)
            best = min(scale, key=lambda r: r["cost_per_visitor"] or 1e9)
            lines.append(f"- The stop/cut campaigns absorbed {inr(freed)}. {best['campaign']} delivers a visitor for "
                         f"{inr(best['cost_per_visitor'])}, so that money buys several times more attendance there (before diminishing returns).")
        if ph != "post-event":
            lines.append("- Before the event, visitors are projected with a flat show-rate prior, so show-rate problems only surface on event day. "
                         "Treat cost ratios as the early signal.")
        nxt = f"ask me to *pause {stop[0]['campaign']}* or *create a task* for its owner" if stop else "open the Decisions page to log a decision"
        th = d["thresholds"]
        rule = (f"scale if ₹/visitor ≤ {th['scale_cpv_ratio']:.1f}× blended and show rate ≥ {th['scale_show_rate']:.0%}; "
                f"stop/cut if ≥ {th['stop_cpv_ratio']:.1f}× blended, or show rate under {th['min_show_rate']:.0%} at above-blended cost; otherwise change")
        lines += ["", f"**Next step:** {nxt}.", f"_Rules: {rule}. Thresholds are editable on the Decisions page._", "", self._stamp(d)]
        return "\n".join(lines)

    def why(self, asof):
        ov = self.call("get_overview", as_of=asof)
        d = self.call("diagnose_campaigns", as_of=asof)
        k, tg, ph = ov["kpis"], ov["targets_in_force"], ov["phase"]
        goal = tg["unique_external_visitors_goal"]
        vis = k["visitors"] if ph == "post-event" else k["forecast_visitors"]
        gap = vis - goal
        lines = []
        if ph == "post-event":
            lines.append(f"**We finished {num(abs(gap))} {'short of' if gap < 0 else 'above'} the {num(goal)} visitor goal ({num(vis)} verified).** "
                         "The funnel filled at the top but leaked after registration.")
        else:
            lines.append(f"**At the current pace we land at ~{num(vis)} visitors, {num(abs(gap))} {'short of' if gap < 0 else 'above'} the {num(goal)} goal.**")
        lines += ["", "Where people were lost:",
                  f"- Identified → registered: {num(k['identified'])} → {num(k['registered'])} "
                  f"({num(k['identified'] - k['registered'])} never registered; identified is {pct(k['identified_vs_goal'])} of goal but registered only {pct(k['registered_vs_goal'])})."]
        if ph != "pre-event":
            no_show = k["confirmed"] - k["registered_visitors"]
            lines.append(f"- After registering: {num(k['cancelled'])} cancelled, {num(k['waitlisted'])} were left on the waitlist, "
                         f"and {num(max(no_show, 0))} confirmed people never checked in. Registrant show rate: **{pct(k['show_rate'])}**.")
        else:
            lines.append(f"- After registering so far: {num(k['cancelled'])} cancelled and {num(k['waitlisted'])} waitlisted.")
        leaks = sorted([r for r in d["rows"] if (r.get("people_lost") or 0) > 0], key=lambda r: -r["people_lost"])
        if leaks:
            lines.append("- Biggest leaks vs the portfolio median: " + "; ".join(f"**{r['campaign']}** at {r['bottleneck']}" for r in leaks[:3]) + ".")
            lost = sum(r["people_lost"] for r in leaks if "visitor" in r["bottleneck"])
            if lost and gap < 0:
                lines.append(f"- If those campaigns had converted registrants at the median show rate, that is ~{num(lost)} more visitors"
                             f"{', enough to close the gap' if lost >= abs(gap) else ''}.")
        lines += ["", "**What the data can't tell you:** *why* people cancelled or didn't come. There are no reasons or feedback fields. "
                      "It does show *where* (by campaign) and *how many*.",
                  "", "**Next step:** reconfirm-or-release reminders before the event (Bet 4), and move budget out of the leakiest channels.", "", self._stamp(ov)]
        return "\n".join(lines)

    def compare(self, cids, asof):
        cids = [c for c in cids if c != "SHOWUP"][:4]
        res = self.call("get_campaign_metrics", as_of=asof)
        d = self.call("diagnose_campaigns", as_of=asof)
        rows = {r["campaign_id"]: r for r in res["rows"]}
        verdict = {r["campaign_id"]: r for r in d["rows"]}
        rs = [rows[c] for c in cids if c in rows]
        if len(rs) < 2:
            return self.fallback(asof)
        vkey = "visitors" if res["phase"] == "post-event" else "visitors_proj"
        metrics = [("Spend", lambda r: inr(r["spend_inr"])), ("Identified", lambda r: num(r["identified"])),
                   ("Registered", lambda r: num(r["registered"])), ("Visitors" + ("" if res["phase"] == "post-event" else " (proj.)"), lambda r: num(r[vkey])),
                   ("Identified → registered", lambda r: pct(r["reg_rate"])), ("Show rate", lambda r: pct(r["show_rate"])),
                   ("₹ per registration", lambda r: inr(r["cost_per_reg"])), ("₹ per visitor", lambda r: inr(r["cost_per_visitor"])),
                   ("Opt-out rate", lambda r: pct(r["optout_rate"])),
                   ("Verdict", lambda r: verdict.get(r["campaign_id"], {}).get("verdict", "-").upper())]
        tab = table([[m] + [f(r) for r in rs] for m, f in metrics], ["Metric"] + [r["campaign"] for r in rs])
        a, b = sorted(rs[:2], key=lambda r: r["cost_per_visitor"] or 1e9)
        lead = f"**{a['campaign']} is the more efficient channel**"
        if a["cost_per_visitor"] and b["cost_per_visitor"]:
            lead += f": {inr(a['cost_per_visitor'])} vs {inr(b['cost_per_visitor'])} per visitor ({b['cost_per_visitor'] / a['cost_per_visitor']:.1f}× cheaper)"
        if a.get("show_rate") is not None and b.get("show_rate") is not None:
            lead += f", and {pct(a['show_rate'])} vs {pct(b['show_rate'])} of registrants showed up"
        lines = [lead + ".", "", tab, ""]
        if b["spend_inr"] > a["spend_inr"]:
            lines.append(f"- {b['campaign']} got {b['spend_inr'] / max(a['spend_inr'], 1):.1f}× the budget of {a['campaign']} "
                         f"but delivered {b[vkey] / max(a[vkey], 1):.1f}× the visitors.")
        lines += [f"- {b['campaign']}: {verdict.get(b['campaign_id'], {}).get('evidence', '')}.",
                  "", f"**Next step:** shift budget toward {a['campaign']} in steps and watch its ₹/visitor; try "
                      f"*what if we move ₹20k from {b['campaign']} to {a['campaign']}?*", "", self._stamp(res)]
        return "\n".join(lines)

    def campaign(self, cid, asof):
        if cid == "SHOWUP":
            return self.simulate("", ["SHOWUP"])
        res = self.call("get_campaign_metrics", as_of=asof, campaign=cid)
        if "error" in res or not res.get("rows"):
            return f"I couldn't find that campaign. Campaigns: {', '.join(self.E.campaign_names.values())}."
        r = res["rows"][0]
        ph = res["phase"]
        vkey = "visitors" if ph == "post-event" else "visitors_proj"
        if cid == "WALKIN":
            return (f"**Walk-ins / unattributed: {num(r['visitors'])} verified visitors** with no campaign or registration. "
                    "They add to total attendance but can't be attributed to spend, so they're excluded from registrant show rate.\n\n" + self._stamp(res))
        d = self.call("diagnose_campaigns", as_of=asof)
        v = next((x for x in d["rows"] if x["campaign_id"] == cid), {})
        tr = self.call("get_trend", campaign=cid, as_of=asof)
        weeks = [w for w in tr.get("new_per_period", []) if w["registered"] or w["spend_inr"]][-3:]
        tasks = self.call("list_tasks", campaign=cid)
        open_t = [x for x in tasks.get("tasks", []) if x["status"] != "done"]
        lines = [f"**{r['campaign']}** ({r['owner']}, {r['status']}): **{v.get('verdict', 'n/a').upper()}**. "
                 f"{num(r[vkey])} {self._vis_word(ph)} for {inr(r['spend_inr'])}, so {inr(r['cost_per_visitor'])} per visitor.", "",
                 f"- Funnel: {num(r['landing_page_sessions'])} landing sessions → {num(r['identified'])} identified → {num(r['registered'])} registered "
                 f"({pct(r['reg_rate'])}) → {num(r['confirmed'])} confirmed → {num(r[vkey])} visitors" + (f" ({pct(r['show_rate'])} show rate)." if r.get("show_rate") is not None else "."),
                 f"- Leakage: {num(r['cancelled'])} cancelled, {num(r['waitlisted'])} waitlisted; opt-out rate {pct(r['optout_rate'])} of nurture emails.",
                 f"- Evidence: {v.get('evidence', '-')}. Weakest stage: {v.get('bottleneck', '-')}."]
        if weeks:
            lines.append("- Last weeks: " + "; ".join(f"w/e {w['period_end'][5:]}: {num(w['registered'])} regs, {inr(w['spend_inr'])}" for w in weeks) + ".")
        lines.append(f"- Open tasks: {len(open_t)}" + (": " + "; ".join(f"#{x['task_id']} {x['title']}" for x in open_t[:3]) if open_t else "."))
        nxt = {"scale": f"add budget in steps and keep ₹/visitor under {d['thresholds'].get('scale_cpv_ratio', 0.8):.1f}× blended.",
               "stop / cut": f"pause cold spend or restructure. Say *pause {r['campaign']}* and I'll draft it for you to confirm.",
               "change": f"fix the weakest stage ({v.get('bottleneck', '-')}) before adding money.",
               "hold": "wait for more data."}.get(v.get("verdict"), "")
        lines += ["", f"**Next step:** {nxt}", "", self._stamp(res)]
        return "\n".join(lines)

    def simulate(self, msg, camps):
        plan = self.E.t["plan_2027"].set_index("campaign_id")
        amt = parse_amount(msg) if msg else None
        t = msg.lower()
        changes, note = [], ""
        if amt and camps:
            src = dst = None
            m_from = re.search(r"\bfrom\b(.*?)(\bto\b|\binto\b|$)", t)
            m_to = re.search(r"\b(?:to|into|towards?)\b(.*)$", t)
            if m_from:
                fc = find_campaigns(m_from.group(1))
                src = fc[0] if fc else None
            if m_to:
                tc = [c for c in find_campaigns(m_to.group(1)) if c != src]
                dst = tc[0] if tc else None
            if not src and not dst:
                if re.search(r"\b(cut|reduce|decrease|less|remove|take)\b", t):
                    src = camps[0]
                else:
                    dst = camps[0]
            for cid, sign in [(src, -1), (dst, +1)]:
                if cid and cid in plan.index:
                    nb = max(float(plan.loc[cid, "base_budget_inr"]) + sign * amt, 0)
                    ns = max(float(plan.loc[cid, "stretch_budget_inr"]) + sign * amt, 0)
                    changes.append({"campaign_id": cid, "base_budget_inr": nb, "stretch_budget_inr": ns})
            note = " and ".join(f"{'−' if c['campaign_id'] == src else '+'}{inr(amt)} {self.name(c['campaign_id'])}" for c in changes)
        base = self.call("simulate_plan")
        if not changes:
            b, s, b25 = base["base"], base["stretch"], base["baseline_2025"]
            rows = [[c["bet"], inr(c["budget_inr"]), num(c["visitors"]) if c["visitors"] else "via show rate", inr(c["cost_per_visitor"]) if c["cost_per_visitor"] else "-"]
                    for c in b["by_channel"]]
            return "\n".join([
                f"**The saved 2027 plan projects {num(b['visitors'])} verified visitors (base, {inr(b['budget_inr'])}) and {num(s['visitors'])} (stretch, {inr(s['budget_inr'])})**, "
                f"vs {num(b25['visitors'])} in 2025 on {inr(b25['spend_inr'])}.", "",
                table(rows, ["Channel / bet", "Base budget", "Base visitors", "₹/visitor"]), "",
                f"- Includes {num(b['walkins'])} walk-ins (base). {base['model']}",
                "- To test a change, ask e.g. *what if we move ₹30k from paid social to college partnerships?*",
                "", "_Projection from the saved plan; assumption-driven, not observed data._"])
        sim = self.call("simulate_plan", budget_changes=changes)
        b0, b1, s0, s1 = base["base"], sim["base"], base["stretch"], sim["stretch"]
        by0 = {c["campaign_id"]: c for c in b0["by_channel"]}
        rows = []
        for c in b1["by_channel"]:
            if c["campaign_id"] in [x["campaign_id"] for x in changes]:
                o = by0[c["campaign_id"]]
                rows.append([self.name(c["campaign_id"]), f"{inr(o['budget_inr'])} → {inr(c['budget_inr'])}",
                             f"{num(o['visitors'])} → {num(c['visitors'])}", f"{c['visitors'] - o['visitors']:+,.0f}"])
        dv = b1["visitors"] - b0["visitors"]
        lead = (f"**{note}: base case moves from {num(b0['visitors'])} to {num(b1['visitors'])} visitors ({dv:+,.0f})**, "
                f"stretch {num(s0['visitors'])} → {num(s1['visitors'])} ({s1['visitors'] - s0['visitors']:+,.0f}). "
                f"Total base budget {inr(b0['budget_inr'])} → {inr(b1['budget_inr'])}.")
        verdict = ("Worth doing: the receiving channel turns money into visitors more cheaply." if dv > 5 else
                   "Not worth it: the move loses visitors." if dv < -5 else "Roughly neutral: diminishing returns cancel out the gain.")
        return "\n".join([lead, "", table(rows, ["Channel", "Base budget", "Base visitors", "Δ"]), "", f"- {verdict}",
                          f"- Model: {sim['model']}",
                          "- Nothing was saved. To keep it, edit the budgets in **Decisions & 2027 plan → 2027 budget planner** and press Save."])

    def forecast(self, asof):
        ov = self.call("get_overview", as_of=asof)
        k, tg, ph = ov["kpis"], ov["targets_in_force"], ov["phase"]
        if ph == "pre-event":
            gap = k["forecast_visitors"] - tg["unique_external_visitors_goal"]
            lines = [f"**Forecast: ~{num(k['forecast_visitors'])} verified visitors vs the {num(tg['unique_external_visitors_goal'])} goal ({gap:+,}).** "
                     f"{'On track.' if gap >= 0 else 'Behind plan.'}", "",
                     f"- Registrations: {num(k['registered'])} now, forecast {num(k['forecast_registered'])} vs {num(tg['registration_goal'])} goal.",
                     f"- Spend: {inr(k['spend_inr'])} now, forecast {inr(k['forecast_spend_inr'])} vs {inr(k['budget_inr'])} budget"
                     + (" ⚠️ over budget." if k["forecast_spend_inr"] > k["budget_inr"] else "."),
                     f"- Basis: {k['forecast_basis']}. The show-rate prior is a planning assumption, editable on the Decisions page."]
        else:
            lines = [f"The event has {'ended' if ph == 'post-event' else 'started'}, so this is actuals, not a forecast: "
                     f"**{num(k['visitors'])} verified visitors** vs a {num(tg['unique_external_visitors_goal'])} goal.",
                     "", "- Pick an earlier snapshot date (e.g. *forecast as of 25 Mar*) to see what the forecast said then.",
                     "- For next year, ask *what does the 2027 plan project?*"]
        return "\n".join(lines + ["", self._stamp(ov)])

    def trend(self, cid, asof):
        tr = self.call("get_trend", campaign=cid, as_of=asof)
        w = [x for x in tr["new_per_period"] if x["identified"] or x["registered"] or x["spend_inr"] or x["visitors"]]
        if not w:
            return "No activity recorded up to that date."
        rows = [[x["period_end"], num(x["identified"]), num(x["registered"]), num(x["visitors"]), inr(x["spend_inr"])] for x in w[-8:]]
        peak = max(w, key=lambda x: x["registered"])
        lines = [f"**Weekly trend for {tr['campaign']}:** registrations peaked in the week ending {peak['period_end']} ({num(peak['registered'])}).", ""]
        active = [x for x in w if x["registered"]]
        if len(active) >= 2 and active[-2]["registered"]:
            ch = active[-1]["registered"] / active[-2]["registered"] - 1
            lines[0] += f" The latest week with registrations ({active[-1]['period_end']}) is {ch:+.0%} vs the week before."
        lines += [table(rows, ["Week ending", "Identified", "Registered", "Visitors", "Spend"]), "",
                  f"Cumulative: {num(tr['cumulative_latest']['registered'])} registered, {num(tr['cumulative_latest']['visitors'])} visitors, "
                  f"{inr(tr['cumulative_latest']['spend_inr'])} spent."]
        return "\n".join(lines)

    def spend(self, asof):
        ov = self.call("get_overview", as_of=asof)
        res = self.call("get_campaign_metrics", as_of=asof)
        k, ph = ov["kpis"], ov["phase"]
        vkey = "visitors" if ph == "post-event" else "visitors_proj"
        rows = [r for r in res["rows"] if r["campaign_id"] != "WALKIN"]
        tot_s = sum(r["spend_inr"] for r in rows) or 1
        tot_v = sum(r[vkey] for r in rows) or 1
        rows.sort(key=lambda r: -(r["spend_inr"]))
        tab = table([[r["campaign"], inr(r["spend_inr"]), pct(r["spend_inr"] / tot_s), pct(r[vkey] / tot_v), inr(r["cost_per_visitor"])] for r in rows],
                    ["Campaign", "Spend", "Share of spend", "Share of visitors", "₹/visitor"])
        worst = max(rows, key=lambda r: (r["spend_inr"] / tot_s) - (r[vkey] / tot_v))
        return "\n".join([f"**{inr(k['spend_inr'])} spent of {inr(k['budget_inr'])} ({pct(k['budget_used_pct'])})**, "
                          f"{inr(k['cost_per_visitor'])} per {self._vis_word(ph)[:-1]} overall.", "", tab, "",
                          f"- Most over-funded relative to results: **{worst['campaign']}**, with {pct(worst['spend_inr'] / tot_s)} of spend "
                          f"for {pct(worst[vkey] / tot_v)} of visitors.",
                          "- Spend is the net ledger: vendor credits (negative rows) are already deducted.", "", self._stamp(ov)])

    def tasks(self, camps):
        res = self.call("list_tasks", campaign=camps[0] if camps else None)
        ts = res["tasks"]
        if not ts:
            return "No tasks match. Ask me to *create a task for <owner> to <action> by <date>*."
        open_t = [x for x in ts if x["status"] != "done"]
        overdue = [x for x in ts if x.get("overdue")]
        rows = [[f"#{x['task_id']}", x["title"], x["campaign_id"], x["owner"], x["due_date"], x["priority"], x["status"] + (" ⚠️" if x.get("overdue") else "")]
                for x in sorted(ts, key=lambda x: (x["status"] == "done", x["due_date"]))]
        return "\n".join([f"**{len(open_t)} open task(s), {len(overdue)} overdue**" + (f" for {self.name(camps[0])}" if camps else "") + ".", "",
                          table(rows, ["#", "Task", "Campaign", "Owner", "Due", "Priority", "Status"]), "",
                          "Say *mark task 3 as done* or *create a task for Meera to …* and I'll draft it for you to confirm."])

    def create_task(self, msg, camps):
        today = pd.Timestamp.now().normalize()
        owners = sorted(set(self.E.t["campaigns"]["owner_name"]))
        owner = next((o for o in owners if re.search(r"\b" + re.escape(o.split()[0].lower()) + r"\b", msg.lower())), None)
        due, due_phrase = parse_due(msg, today)
        cid = camps[0] if camps else None
        if not cid and owner:
            owned = self.E.t["campaigns"][self.E.t["campaigns"]["owner_name"] == owner]["campaign_id"].tolist()
            cid = owned[0] if len(owned) == 1 else "ALL"
        cid = cid or "ALL"
        if not owner:
            camp = self.E.t["campaigns"].set_index("campaign_id")
            owner = camp.loc[cid, "owner_name"] if cid in camp.index else "Unassigned"
        title = msg
        m = re.search(r"\bto\s+(.+)$", msg, flags=re.I | re.S)
        if m:
            title = m.group(1)
        else:
            title = re.sub(r"^.*?\btask\b\s*(?:for\s+\w+\s*)?(?::|-|to)?\s*", "", msg, flags=re.I)
        if due_phrase:
            title = re.sub(re.escape(due_phrase.strip()), "", title, flags=re.I)
        title = re.sub(r"[,;]?\s*\b(urgent(ly)?|asap|high priority|low priority|critical|immediately|please)\b", "", title, flags=re.I)
        title = re.sub(r"\s+,", ",", title)
        title = re.sub(r"\s+(by|before|on|due)\s*$", "", title.strip(" .!?,"), flags=re.I).strip(" .,")
        title = (title[:1].upper() + title[1:]) if title else "Follow up"
        prio = "high" if re.search(r"\b(urgent|asap|high|critical|immediately)\b", msg.lower()) else \
               "low" if re.search(r"\blow\b", msg.lower()) else "medium"
        rationale = ""
        if cid not in ("ALL", "SHOWUP", "WALKIN"):
            d = self.call("diagnose_campaigns")
            v = next((x for x in d["rows"] if x["campaign_id"] == cid), None)
            if v:
                rationale = f"{v['campaign']} is {v['verdict']}: {v['evidence']}"
        res = self.call("propose_task", title=title, campaign_id=cid, owner=owner, due_date=due, priority=prio, rationale=rationale)
        if "error" in res:
            return f"I couldn't draft that task: {res['error']}"
        return "\n".join([f"I've drafted **{res['proposal_id']}**: *{title}* for **{owner}** ({self.name(cid) if cid != 'ALL' else 'all campaigns'}), "
                          f"due **{due}**, priority {prio}.", "",
                          f"- Why: {rationale}" if rationale else "- No campaign-specific evidence attached.",
                          "- **It isn't saved yet.** Click **Confirm** below to add it to Execution → Tasks, or Reject to discard it."])

    def update_task(self, task_id, t):
        status = next((v for k, v in sorted(STATUS_WORDS.items(), key=lambda kv: -len(kv[0])) if re.search(r"\b" + re.escape(k) + r"\b", t)), None)
        if not status:
            return f"What should task #{task_id} become: todo, in progress, blocked or done?"
        res = self.call("propose_task_update", task_id=task_id, status=status)
        if "error" in res:
            return res["error"]
        return f"Drafted **{res['proposal_id']}**: {res['summary']}. **Not saved yet**: click **Confirm** below."

    def campaign_status(self, cid, t):
        if cid in ("SHOWUP", "WALKIN"):
            return "That isn't a campaign with a status I can change."
        status = "active" if re.search(r"\b(resume|reactivate|restart)\b", t) else \
                 "stopped" if re.search(r"\b(stop|kill|halt)\b", t) else "paused"
        d = self.call("diagnose_campaigns")
        v = next((x for x in d["rows"] if x["campaign_id"] == cid), {})
        rationale = f"{v.get('verdict', '')}: {v.get('evidence', '')}".strip(": ")
        res = self.call("propose_campaign_status", campaign_id=cid, status=status, rationale=rationale or "requested in copilot")
        if "error" in res:
            return res["error"]
        warn = ""
        if status != "active" and v.get("verdict") == "scale":
            warn = f"\n- ⚠️ Note: the data rates {self.name(cid)} as **SCALE** ({v.get('evidence')}). Pausing it would likely cost visitors."
        return (f"Drafted **{res['proposal_id']}**: set **{self.name(cid)}** to **{status}**.\n\n- Evidence: {rationale or 'n/a'}{warn}\n"
                f"- **Not saved yet.** Confirm below; the change is written to the decision log.")

    def unsupported(self, topic, proxy, msg):
        cov = self.call("get_data_coverage")
        return "\n".join([f"**The data can't answer that.** It doesn't record {topic}.", "",
                          f"- What it does offer: {proxy}",
                          "- Not in the dataset: " + "; ".join(cov["not_available"][:5]) + ".",
                          "- In the dataset: daily campaign platform counts and spend, identified people with first-touch campaign, "
                          "engagement events, registrations with status history, and verified check-ins.",
                          "", "I won't estimate a number the data doesn't support."])

    def coverage(self):
        cov = self.call("get_data_coverage")
        return "\n".join(["**I'm the built-in analyst.** I answer from the live database with the same tools the dashboard uses. No external AI is involved.", "",
                          f"- Data: {cov['event']}. Tables: " + ", ".join(f"{k} {v:,}" for k, v in cov["tables"].items() if k in
                                                                       ("people", "registrations", "checkins", "daily_marketing", "interactions")) + ".",
                          "- Ask about: overview · scale/change/stop · why we missed the goal · compare two campaigns · one campaign · "
                          "weekly trend · spend efficiency · forecast (e.g. *as of 25 Mar*) · 2027 what-ifs (*move ₹30k from X to Y*) · tasks.",
                          "- I can draft actions: *create a task for Arjun to … by Friday*, *pause creators*, *mark task 2 done*. You confirm each one.",
                          "- Not in the data: " + "; ".join(cov["not_available"][:4]) + "."])

    def fallback(self, asof):
        ov = self.call("get_overview", as_of=asof)
        k, tg, ph = ov["kpis"], ov["targets_in_force"], ov["phase"]
        vis = k["visitors"] if ph == "post-event" else k["visitors_projected"]
        return "\n".join(["I didn't match that to an analysis I can run. Here's the headline, and what I can do:", "",
                          f"- {num(vis)} {self._vis_word(ph)} vs {num(tg['unique_external_visitors_goal'])} goal; {inr(k['spend_inr'])} of {inr(k['budget_inr'])} spent.",
                          "- Try: *Which campaigns should we scale or stop?* · *Why did we miss the goal?* · *Compare paid social and referrals* · "
                          "*How is Creator Partners doing?* · *Forecast as of 20 Mar* · *What if we move ₹30k from paid social to college?* · "
                          "*Create a task for Nisha to brief creators by Monday*", "", self._stamp(ov)])
