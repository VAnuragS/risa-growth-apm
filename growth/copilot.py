"""AI Growth Analyst & Copilot.

The model never sees the raw dataset in its prompt. It answers by calling tools that run
the same metrics engine as the dashboard, against the live database, so answers change
when the data changes. Write actions (creating/updating tasks, changing campaign status)
are only *proposed* by the model; the user confirms them in the UI before anything is saved.

Providers (whichever key is configured; CLAUDE first if both):
* Anthropic: ANTHROPIC_API_KEY  (model: ANTHROPIC_MODEL, default claude-opus-5-5)
* Google Gemini: GEMINI_API_KEY or GOOGLE_API_KEY (model: GEMINI_MODEL, default gemini-2.5-flash)
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd

from . import db
from .metrics import WALKIN, Engine, end_of_day

MAX_TOOL_ROUNDS = 8


# ====================================================================== tool implementations

def _clean(o: Any):
    """Make numpy/pandas values JSON friendly and round floats."""
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return None if np.isnan(o) else round(float(o), 4)
    if isinstance(o, (pd.Timestamp,)):
        return str(o)[:19]
    return o


@dataclass
class ToolContext:
    engine: Engine
    default_as_of: pd.Timestamp
    pending: list = field(default_factory=list)   # proposed write actions awaiting user confirmation

    def as_of(self, value: str | None) -> pd.Timestamp:
        if not value:
            return self.default_as_of
        try:
            return end_of_day(pd.Timestamp(value))
        except Exception:
            return self.default_as_of


def t_get_overview(ctx: ToolContext, as_of: str | None = None) -> dict:
    snap = ctx.engine.snapshot(ctx.as_of(as_of))
    k = dict(snap.kpis)
    return {"as_of": str(snap.as_of)[:10], "phase": snap.phase,
            "event_dates": f"{ctx.engine.event_start:%Y-%m-%d} to {ctx.engine.event_end:%Y-%m-%d}",
            "targets_in_force": snap.targets, "kpis": k,
            "registration_status_counts": snap.status_counts,
            "definitions": {
                "visitors": "distinct external people with an admitted+verified check-in (deduplicated)",
                "visitors_projected": "before/during the event: registrants x show-rate prior; walk-ins only when actual",
                "show_rate": "registered people who became verified visitors / registered people (walk-ins excluded)",
                "spend_inr": "net marketing ledger incl. vendor credits (negative rows)"}}


def t_get_campaign_metrics(ctx: ToolContext, as_of: str | None = None, campaign: str | None = None) -> dict:
    snap = ctx.engine.snapshot(ctx.as_of(as_of))
    df = snap.by_campaign
    if campaign:
        cid = ctx.engine.resolve_campaign(campaign)
        if not cid:
            return {"error": f"No campaign matches '{campaign}'.", "campaigns": ctx.engine.campaign_names}
        df = df[df["campaign_id"] == cid]
    cols = ["campaign_id", "campaign", "owner", "status", "spend_inr", "impressions", "clicks", "landing_page_sessions",
            "registration_starts", "identified", "registered", "confirmed", "cancelled", "waitlisted", "visitors",
            "visitors_proj", "reg_rate", "confirm_rate", "cancel_rate", "show_rate", "optout_rate",
            "cost_per_reg", "cost_per_visitor"]
    return {"as_of": str(snap.as_of)[:10], "phase": snap.phase,
            "note": "cost_per_visitor uses projected visitors before the event ends" if snap.phase != "post-event" else "actuals",
            "rows": df[cols].to_dict(orient="records")}


def t_diagnose_campaigns(ctx: ToolContext, as_of: str | None = None) -> dict:
    snap = ctx.engine.snapshot(ctx.as_of(as_of))
    d = ctx.engine.diagnose(snap)
    return {"as_of": str(snap.as_of)[:10], "phase": snap.phase,
            "thresholds": {k: v for k, v in ctx.engine.s.items() if "rate" in k or "ratio" in k},
            "rule": "scale if cost/visitor <= scale_cpv_ratio x blended and show rate >= scale_show_rate; "
                    "stop/cut if cost/visitor >= stop_cpv_ratio x blended, or show rate well below floor and cost above blended; "
                    "otherwise change. Bottleneck = funnel stage furthest below the portfolio median.",
            "rows": d.to_dict(orient="records")}


def t_get_trend(ctx: ToolContext, campaign: str | None = None, as_of: str | None = None, granularity: str = "week") -> dict:
    cid = ctx.engine.resolve_campaign(campaign) if campaign else None
    if campaign and not cid:
        return {"error": f"No campaign matches '{campaign}'."}
    s = ctx.engine.daily_series(ctx.as_of(as_of), cid).set_index("date")
    flows = s[["identified", "registered", "visitors", "spend_inr"]].diff().fillna(s[["identified", "registered", "visitors", "spend_inr"]])
    if granularity == "day":
        flows = flows.tail(31)
    else:
        flows = flows.resample("W-SUN").sum()
    flows.index = flows.index.strftime("%Y-%m-%d")
    return {"campaign": ctx.engine.campaign_name(cid) if cid else "all", "granularity": granularity,
            "new_per_period": flows.reset_index().rename(columns={"date": "period_end"}).to_dict(orient="records"),
            "cumulative_latest": s.iloc[-1].to_dict()}


def t_get_daily_marketing(ctx: ToolContext, campaign: str, start_date: str | None = None, end_date: str | None = None) -> dict:
    cid = ctx.engine.resolve_campaign(campaign)
    if not cid:
        return {"error": f"No campaign matches '{campaign}'."}
    dm = ctx.engine.t["daily_marketing"]
    dm = dm[dm["campaign_id"] == cid]
    if start_date:
        dm = dm[dm["activity_date"] >= pd.Timestamp(start_date)]
    if end_date:
        dm = dm[dm["activity_date"] <= end_of_day(end_date)]
    dm = dm.sort_values("activity_date").tail(60)
    cols = ["activity_date", "impressions", "clicks", "landing_page_sessions", "registration_starts", "marketing_spend_inr", "platform"]
    out = dm[cols].copy()
    out["activity_date"] = out["activity_date"].dt.strftime("%Y-%m-%d")
    return {"campaign": ctx.engine.campaign_name(cid), "rows_returned": len(out), "rows": out.to_dict(orient="records"),
            "note": "Anonymous platform counts; not unique people. Max 60 rows returned."}


def t_simulate_plan(ctx: ToolContext, budget_changes: list | None = None) -> dict:
    plan = ctx.engine.t["plan_2027"].copy()
    applied = []
    for ch in budget_changes or []:
        cid = ch.get("campaign_id")
        cid = "SHOWUP" if str(cid).upper() == "SHOWUP" else ctx.engine.resolve_campaign(cid)
        if cid not in set(plan["campaign_id"]):
            applied.append({"input": ch, "error": "unknown campaign"})
            continue
        for case in ("base", "stretch"):
            key = f"{case}_budget_inr"
            if ch.get(key) is not None:
                plan.loc[plan["campaign_id"] == cid, key] = float(ch[key])
        applied.append({"campaign_id": cid, **{k: v for k, v in ch.items() if k != "campaign_id"}})
    proj = ctx.engine.project_plan(plan)
    res = {"applied_changes": applied, "baseline_2025": proj["baseline_2025"],
           "model": "visitors = 2025 registrants x (budget_2027/spend_2025)^alpha x show rate; show-up bet closes part of each "
                    "channel's no-show gap; walk-ins added. Assumption-driven estimate, not a guarantee."}
    for case in ("base", "stretch"):
        p = proj[case]
        res[case] = {"budget_inr": p["budget_inr"], "visitors": p["visitors"], "cost_per_visitor": p["cost_per_visitor"],
                     "walkins": p["walkins"],
                     "by_channel": p["table"][["campaign_id", "bet", "budget_inr", "visitors", "show_rate", "cost_per_visitor"]].to_dict(orient="records")}
    return res


def t_list_tasks(ctx: ToolContext, status: str | None = None, campaign: str | None = None) -> dict:
    tasks = db.read_table("tasks")
    if status:
        tasks = tasks[tasks["status"] == status]
    if campaign:
        cid = "SHOWUP" if str(campaign).upper() == "SHOWUP" else ctx.engine.resolve_campaign(campaign)
        tasks = tasks[tasks["campaign_id"] == cid]
    today = pd.Timestamp.now().normalize()
    tasks = tasks.copy()
    tasks["overdue"] = (tasks["due_date"] < today) & (tasks["status"] != "done")
    for c in ["due_date", "created_at", "updated_at"]:
        tasks[c] = tasks[c].dt.strftime("%Y-%m-%d")
    return {"count": len(tasks), "tasks": tasks.to_dict(orient="records")}


def _propose(ctx: ToolContext, kind: str, payload: dict, summary: str) -> dict:
    pid = f"P{len(ctx.pending) + 1}"
    ctx.pending.append({"id": pid, "kind": kind, "payload": payload, "summary": summary})
    return {"status": "pending_user_confirmation", "proposal_id": pid, "summary": summary,
            "instruction": "Tell the user this action is waiting for their confirmation in the panel below the chat. Do not claim it is done."}


def t_propose_task(ctx: ToolContext, title: str, campaign_id: str, owner: str, due_date: str,
                   priority: str = "medium", rationale: str = "") -> dict:
    cid = "SHOWUP" if str(campaign_id).upper() == "SHOWUP" else (ctx.engine.resolve_campaign(campaign_id) or campaign_id)
    payload = dict(title=title, campaign_id=cid, owner=owner, due_date=due_date, priority=priority,
                   notes=rationale, created_by="copilot")
    return _propose(ctx, "create_task", payload, f"Create task '{title}' for {ctx.engine.campaign_name(cid)} - {owner}, due {due_date}, {priority}")


def t_propose_task_update(ctx: ToolContext, task_id: int, status: str | None = None, owner: str | None = None,
                          due_date: str | None = None, notes: str | None = None) -> dict:
    tasks = db.read_table("tasks")
    if int(task_id) not in set(tasks["task_id"].astype(int)):
        return {"error": f"Task {task_id} does not exist."}
    payload = {k: v for k, v in dict(task_id=int(task_id), status=status, owner=owner, due_date=due_date, notes=notes).items() if v is not None}
    return _propose(ctx, "update_task", payload, f"Update task #{task_id}: " + ", ".join(f"{k}={v}" for k, v in payload.items() if k != "task_id"))


def t_propose_campaign_status(ctx: ToolContext, campaign_id: str, status: str, rationale: str) -> dict:
    cid = ctx.engine.resolve_campaign(campaign_id)
    if not cid or cid == WALKIN:
        return {"error": f"No campaign matches '{campaign_id}'."}
    return _propose(ctx, "campaign_status", dict(campaign_id=cid, status=status, rationale=rationale),
                    f"Set {ctx.engine.campaign_name(cid)} to '{status}' - {rationale}")


def t_get_data_coverage(ctx: ToolContext) -> dict:
    t = ctx.engine.t
    return {
        "event": f"CampusFest (fictional), {ctx.engine.event_start:%d %b %Y}-{ctx.engine.event_end:%d %b %Y}; history {ctx.engine.history_start:%d %b} to {ctx.engine.history_end:%d %b %Y}",
        "tables": {k: len(v) for k, v in t.items()},
        "campaigns": ctx.engine.campaign_names,
        "available": ["daily platform counts (impressions, clicks, reach, sessions, form starts) and net spend per campaign",
                      "identified people with first-touch campaign", "identified engagement events (page visits, brochure, nurture emails, opt-outs, questions)",
                      "registrations and full status history", "check-ins with result/verification/source", "targets and budget versions",
                      "2027 plan budgets (editable) and tasks"],
        "not_available": ["demographics, college or city of individuals", "ticket price or revenue", "cost per individual or creative-level spend",
                          "reasons for cancellation or no-show", "any data on Bengaluru or other cities", "sponsor data (not in this workspace)",
                          "anything after 20 Apr 2025 or for the 2027 edition (plan values are assumptions)"],
        "data_quality": json.loads(db.get_meta("data_quality") or "{}"),
    }


TOOLS: dict[str, tuple[Callable, str, dict]] = {
    "get_overview": (t_get_overview,
        "Headline funnel KPIs vs the targets in force at a date: identified, registered, confirmed, cancelled, waitlisted, verified visitors "
        "(actual and projected), spend vs budget, cost per visitor, run-rate forecast, visitors by day.",
        {"type": "object", "properties": {"as_of": {"type": "string", "description": "YYYY-MM-DD; defaults to the dashboard date"}}, "required": []}),
    "get_campaign_metrics": (t_get_campaign_metrics,
        "Per-campaign funnel and unit economics at a date (spend, platform counts, identified, registered, statuses, visitors, conversion rates, "
        "opt-out rate, cost per registration/visitor). Optionally one campaign by id or name.",
        {"type": "object", "properties": {"as_of": {"type": "string"}, "campaign": {"type": "string", "description": "id like C04 or name like 'college'"}}, "required": []}),
    "diagnose_campaigns": (t_diagnose_campaigns,
        "Scale / change / stop verdict per campaign with evidence and the weakest funnel stage, using the configured thresholds.",
        {"type": "object", "properties": {"as_of": {"type": "string"}}, "required": []}),
    "get_trend": (t_get_trend,
        "New identified people, registrations, visitors and spend per week (or per day for the last 31 days) up to a date, for all or one campaign.",
        {"type": "object", "properties": {"campaign": {"type": "string"}, "as_of": {"type": "string"},
                                          "granularity": {"type": "string", "enum": ["week", "day"]}}, "required": []}),
    "get_daily_marketing": (t_get_daily_marketing,
        "Raw daily platform rows (impressions, clicks, sessions, form starts, spend) for one campaign and date range. Max 60 rows.",
        {"type": "object", "properties": {"campaign": {"type": "string"}, "start_date": {"type": "string"}, "end_date": {"type": "string"}},
         "required": ["campaign"]}),
    "simulate_plan": (t_simulate_plan,
        "Project CampusFest 2027 verified visitors (base and stretch) from the saved 2027 plan budgets, optionally with hypothetical budget "
        "changes per channel. Campaign ids C01-C07 or SHOWUP (show-up programme). Does not save anything.",
        {"type": "object", "properties": {"budget_changes": {"type": "array", "items": {"type": "object", "properties": {
            "campaign_id": {"type": "string"}, "base_budget_inr": {"type": "number"}, "stretch_budget_inr": {"type": "number"}},
            "required": ["campaign_id"]}}}, "required": []}),
    "list_tasks": (t_list_tasks,
        "List execution tasks (id, title, campaign, owner, due date, status, priority, linked bet, overdue flag).",
        {"type": "object", "properties": {"status": {"type": "string", "enum": ["todo", "in_progress", "blocked", "done"]},
                                          "campaign": {"type": "string"}}, "required": []}),
    "propose_task": (t_propose_task,
        "Propose a new task. It is NOT saved until the user confirms it in the UI.",
        {"type": "object", "properties": {"title": {"type": "string"}, "campaign_id": {"type": "string"}, "owner": {"type": "string"},
                                          "due_date": {"type": "string", "description": "YYYY-MM-DD"},
                                          "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                                          "rationale": {"type": "string", "description": "the data behind the task"}},
         "required": ["title", "campaign_id", "owner", "due_date"]}),
    "propose_task_update": (t_propose_task_update,
        "Propose changing a task's status, owner, due date or notes. NOT saved until the user confirms.",
        {"type": "object", "properties": {"task_id": {"type": "integer"},
                                          "status": {"type": "string", "enum": ["todo", "in_progress", "blocked", "done"]},
                                          "owner": {"type": "string"}, "due_date": {"type": "string"}, "notes": {"type": "string"}},
         "required": ["task_id"]}),
    "propose_campaign_status": (t_propose_campaign_status,
        "Propose setting a campaign to active, paused or stopped (and log the decision). NOT saved until the user confirms.",
        {"type": "object", "properties": {"campaign_id": {"type": "string"},
                                          "status": {"type": "string", "enum": ["active", "paused", "stopped"]},
                                          "rationale": {"type": "string"}}, "required": ["campaign_id", "status", "rationale"]}),
    "get_data_coverage": (t_get_data_coverage,
        "What the dataset contains and does NOT contain, row counts and de-duplication report. Use before answering questions the data may not support.",
        {"type": "object", "properties": {}, "required": []}),
}


def run_tool(ctx: ToolContext, name: str, args: dict) -> dict:
    if name not in TOOLS:
        return {"error": f"unknown tool {name}"}
    fn = TOOLS[name][0]
    try:
        return _clean(fn(ctx, **(args or {})))
    except TypeError as e:
        return {"error": f"bad arguments for {name}: {e}"}
    except Exception as e:  # surface the failure to the model instead of crashing the chat
        return {"error": f"{type(e).__name__}: {e}"}


def apply_proposal(p: dict, actor: str = "user") -> str:
    """Execute a confirmed proposal against the database."""
    kind, pl = p["kind"], p["payload"]
    if kind == "create_task":
        tid = db.create_task(**pl)
        return f"Created task #{tid}"
    if kind == "update_task":
        ok = db.update_task(**pl)
        return f"Updated task #{pl['task_id']}" if ok else "Task not found"
    if kind == "campaign_status":
        db.update_campaign(pl["campaign_id"], status=pl["status"])
        db.log_decision(pl["campaign_id"], pl["status"], pl["rationale"], actor=f"copilot, confirmed by {actor}")
        return f"Campaign {pl['campaign_id']} set to {pl['status']}"
    return "Unknown action"


# ====================================================================== prompting

SYSTEM_PROMPT = """You are the Growth Analyst & Copilot inside the CampusFest growth center. The team uses you to understand \
attendee-acquisition performance, find problems and decide what to scale, change or stop.

Ground rules:
- Get every number from a tool call made in this conversation. Never invent or estimate figures you did not retrieve. \
If you compute something from tool output (a ratio, a difference), show the inputs.
- The dashboard's selected date is {as_of} ({phase}). Use it unless the user names another date. Data is point-in-time: \
nothing after that date exists in a snapshot.
- Separate evidence from assumption. The 2027 plan projections are model estimates built on stated assumptions; say so.
- If the data cannot answer the question (for example demographics, revenue, reasons for no-shows, other cities), say \
plainly that the data does not contain it, then say what proxy the data does offer, if any. Call get_data_coverage when unsure.
- Attribution: registrations and visitors are attributed to the campaign recorded on the registration/check-in. Walk-ins \
have no campaign. Platform counts (impressions, clicks, sessions) are anonymous events, not people.
- To change anything, use the propose_* tools. They only create a proposal; the user must click Confirm. Never say an action \
is done until the user has confirmed it.
- Be concise and decision-oriented: lead with the answer, then 2-5 bullets of evidence, then a recommended next action. \
Use INR with thousands separators. Format small tables in Markdown when comparing campaigns.
Today's dashboard context: event {event_start} to {event_end}; campaigns: {campaigns}."""


def system_prompt(ctx: ToolContext) -> str:
    e = ctx.engine
    return SYSTEM_PROMPT.format(
        as_of=f"{ctx.default_as_of:%Y-%m-%d}", phase=e.phase(ctx.default_as_of),
        event_start=f"{e.event_start:%Y-%m-%d}", event_end=f"{e.event_end:%Y-%m-%d}",
        campaigns=", ".join(f"{k}={v}" for k, v in e.campaign_names.items()))


# ====================================================================== providers

def _secret(name: str) -> str | None:
    v = os.environ.get(name)
    if v:
        return v
    try:
        import streamlit as st
        return st.secrets.get(name)  # type: ignore[attr-defined]
    except Exception:
        return None


def available_provider() -> str:
    """'claude' / 'gemini' when a key is configured, otherwise the built-in analyst (no API needed)."""
    pref = (_secret("COPILOT_PROVIDER") or "").lower()
    has_claude = bool(_secret("ANTHROPIC_API_KEY"))
    has_gemini = bool(_secret("GEMINI_API_KEY") or _secret("GOOGLE_API_KEY"))
    if pref == "builtin":
        return "builtin"
    if pref == "gemini" and has_gemini:
        return "gemini"
    if pref == "claude" and has_claude:
        return "claude"
    if has_claude:
        return "claude"
    if has_gemini:
        return "gemini"
    return "builtin"


PROVIDER_LABEL = {"builtin": "Built-in analyst (no API key)", "claude": "Claude", "gemini": "Gemini"}


@dataclass
class Reply:
    text: str
    tool_calls: list            # [{"name", "args", "result_preview"}]
    provider: str
    model: str


def chat(ctx: ToolContext, history: list[dict], user_msg: str) -> Reply:
    """history: [{"role": "user"|"assistant", "content": str}] of earlier turns (text only)."""
    provider = available_provider()
    if provider == "claude":
        return _chat_claude(ctx, history, user_msg)
    if provider == "gemini":
        return _chat_gemini(ctx, history, user_msg)
    return _chat_builtin(ctx, history, user_msg)


def _chat_builtin(ctx: ToolContext, history: list[dict], user_msg: str) -> Reply:
    from .analyst import Analyst

    a = Analyst(ctx, run_tool)
    text = a.answer(history, user_msg)
    return Reply(text, a.calls, "builtin", "rule-based analyst")


def _preview(result: dict) -> str:
    s = json.dumps(result, default=str)
    return s[:600] + ("..." if len(s) > 600 else "")


# ---------------------------------------------------------------- Claude

def _chat_claude(ctx: ToolContext, history: list[dict], user_msg: str) -> Reply:
    import anthropic

    client = anthropic.Anthropic(api_key=_secret("ANTHROPIC_API_KEY"))
    model = _secret("ANTHROPIC_MODEL") or "claude-opus-5-5"
    tools = [{"name": n, "description": d, "input_schema": s} for n, (_, d, s) in TOOLS.items()]
    messages: list[dict] = [{"role": m["role"], "content": m["content"]} for m in history]
    messages.append({"role": "user", "content": user_msg})
    calls: list[dict] = []
    response = None
    for _ in range(MAX_TOOL_ROUNDS):
        try:
            response = client.beta.messages.create(
                model=model,
                max_tokens=16000,
                system=system_prompt(ctx),
                tools=tools,
                messages=messages,
                output_config={"effort": "medium"},
                # On a policy decline, the API re-runs the request on a fallback model in the same call.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError:
            raise RuntimeError("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            raise RuntimeError("Rate limited by the Anthropic API. Wait a minute and try again.")
        except anthropic.BadRequestError as e:
            raise RuntimeError(f"Anthropic API rejected the request: {e.message}")
        except anthropic.APIStatusError as e:
            raise RuntimeError(f"Anthropic API error {e.status_code}: {e.message}")
        except anthropic.APIConnectionError:
            raise RuntimeError("Could not reach the Anthropic API (network).")

        if response.stop_reason == "refusal":
            return Reply("I can't help with that request.", calls, "claude", response.model)
        if response.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": response.content})
            continue
        tool_uses = [b for b in response.content if b.type == "tool_use"]
        if not tool_uses:
            break
        messages.append({"role": "assistant", "content": response.content})
        results = []
        for tu in tool_uses:
            args = tu.input if isinstance(tu.input, dict) else {}
            out = run_tool(ctx, tu.name, args)
            calls.append({"name": tu.name, "args": args, "result_preview": _preview(out)})
            results.append({"type": "tool_result", "tool_use_id": tu.id, "content": json.dumps(out, default=str),
                            "is_error": "error" in out})
        messages.append({"role": "user", "content": results})
    text = "\n".join(b.text for b in response.content if b.type == "text").strip() if response else ""
    if response is not None and response.stop_reason == "max_tokens":
        text += "\n\n_(Answer was cut off at the length limit.)_"
    return Reply(text or "I couldn't produce an answer. Try rephrasing.", calls, "claude", response.model if response else model)


# ---------------------------------------------------------------- Gemini

def _chat_gemini(ctx: ToolContext, history: list[dict], user_msg: str) -> Reply:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=_secret("GEMINI_API_KEY") or _secret("GOOGLE_API_KEY"))
    model = _secret("GEMINI_MODEL") or "gemini-2.5-flash"
    decls = [types.FunctionDeclaration(name=n, description=d, parameters_json_schema=s) for n, (_, d, s) in TOOLS.items()]
    config = types.GenerateContentConfig(
        system_instruction=system_prompt(ctx),
        tools=[types.Tool(function_declarations=decls)],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    contents = [types.Content(role="user" if m["role"] == "user" else "model", parts=[types.Part(text=m["content"])])
                for m in history]
    contents.append(types.Content(role="user", parts=[types.Part(text=user_msg)]))
    calls: list[dict] = []
    resp = None
    for _ in range(MAX_TOOL_ROUNDS):
        try:
            resp = client.models.generate_content(model=model, contents=contents, config=config)
        except Exception as e:
            raise RuntimeError(f"Gemini API error: {e}")
        fcs = resp.function_calls or []
        if not fcs:
            break
        contents.append(resp.candidates[0].content)
        parts = []
        for fc in fcs:
            args = dict(fc.args or {})
            out = run_tool(ctx, fc.name, args)
            calls.append({"name": fc.name, "args": args, "result_preview": _preview(out)})
            parts.append(types.Part.from_function_response(name=fc.name, response={"result": out}))
        contents.append(types.Content(role="user", parts=parts))
    text = (resp.text or "").strip() if resp is not None else ""
    return Reply(text or "I couldn't produce an answer. Try rephrasing.", calls, "gemini", model)
