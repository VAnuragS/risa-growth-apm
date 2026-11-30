"""Data layer: builds a database from the source workbook and gives read/write access.

* Local default: SQLite file at data/campusfest.db (created on first run).
* Optional: set DATABASE_URL (e.g. a Supabase Postgres URL) for durable hosted storage.

Source tables are de-duplicated on their stable IDs on import, as the dataset's
"Read me" instructs (exact import-retry copies count once).
"""
from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

ROOT = Path(__file__).resolve().parent.parent
SOURCE_XLSX = ROOT / "data" / "source" / "attendee_dataset.xlsx"
SQLITE_PATH = ROOT / "data" / "campusfest.db"

# sheet name -> (table name, stable id column used for de-duplication)
SOURCE_SHEETS = {
    "Event": ("event", None),
    "Targets": ("targets", "target_version"),
    "Campaigns": ("campaigns", "campaign_id"),
    "Daily Marketing": ("daily_marketing", "activity_id"),
    "People": ("people", "person_id"),
    "Interest and Engagement": ("interactions", "interaction_id"),
    "Registrations": ("registrations", "registration_id"),
    "Registration History": ("registration_history", "history_id"),
    "Check-ins": ("checkins", "event_id"),
}

DATE_COLS = {
    "event": ["history_start", "history_end", "event_starts_at", "event_ends_at"],
    "targets": ["effective_at"],
    "campaigns": ["created_at", "planned_start_at", "planned_end_at"],
    "daily_marketing": ["activity_date"],
    "people": ["first_seen_at"],
    "interactions": ["occurred_at"],
    "registrations": ["registered_at"],
    "registration_history": ["effective_at"],
    "checkins": ["occurred_at"],
    "tasks": ["due_date", "created_at", "updated_at"],
    "decision_log": ["created_at"],
}

# The CampusFest 2027 (Bengaluru) plan. One row per channel/bet; budgets are editable in the app.
# alpha = spend elasticity of verified visitors (1.0 = linear, lower = stronger diminishing returns).
DEFAULT_PLAN = [
    # campaign_id, bet, base_budget, stretch_budget, alpha_base, alpha_stretch, note
    ("C04", "Bet 1 - College club alliances", 60000, 75000, 0.70, 0.85, "Group registrations through college clubs and fest committees"),
    ("C05", "Bet 2 - Squad referral loop", 35000, 45000, 0.70, 0.85, "Bring-your-squad rewards for registered students"),
    ("C01", "Bet 3 - Ambassadors paid per verified visitor", 60000, 70000, 0.70, 0.85, "Payout tied to verified check-ins, not sign-ups"),
    ("C06", "Organic / SEO / Bengaluru listings", 20000, 20000, 0.70, 0.85, "Event listings, SEO, college notice boards"),
    ("C07", "Community groups", 25000, 25000, 0.70, 0.85, "Bengaluru tech, music and gaming communities"),
    ("C02", "Bet 5 - Paid social: retargeting only", 55000, 40000, 0.70, 0.85, "Cut cold prospecting; retarget engaged visitors"),
    ("C03", "Bet 5 - Creators on pay-per-visitor codes", 25000, 25000, 0.70, 0.85, "Tracked promo codes, payout per verified visitor"),
    ("SHOWUP", "Bet 4 - Show-up and Day-2 programme", 20000, 30000, 0.0, 0.0, "Reminders, waitlist auto-release, Day-2 headliner"),
]

DEFAULT_SETTINGS = {
    "show_rate_prior": "0.70",          # expected registrant -> verified visitor rate used before the event
    "scale_cpv_ratio": "0.80",          # scale if cost/visitor <= 0.8 x blended
    "stop_cpv_ratio": "2.00",           # stop/cut if cost/visitor >= 2 x blended
    "min_show_rate": "0.60",            # change if show rate below this
    "scale_show_rate": "0.75",          # scale requires at least this show rate
    "max_optout_rate": "0.15",          # change if opt-outs / nurture emails sent above this
    "showup_target_rate": "0.75",       # Bet 4 base-case registrant->visitor rate
    "showup_stretch_rate": "0.80",      # Bet 4 stretch-case registrant->visitor rate
    "walkins_base": "150",
    "walkins_stretch": "200",
    "venue_capacity_per_day": "3000",
}


def get_engine() -> Engine:
    url = os.environ.get("DATABASE_URL")
    if not url:
        try:
            import streamlit as st  # secrets on Streamlit Cloud
            url = st.secrets.get("DATABASE_URL")  # type: ignore[attr-defined]
        except Exception:
            url = None
    if url:
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        return create_engine(url, pool_pre_ping=True)
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(f"sqlite:///{SQLITE_PATH}")


ENGINE = get_engine()


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_BUILD_LOCK = threading.RLock()   # Streamlit serves every session from one process; one build at a time
IS_SQLITE = ENGINE.url.get_backend_name() == "sqlite"


def is_initialised() -> bool:
    """True only when a *complete* build is present (tables exist and hold data)."""
    try:
        insp = inspect(ENGINE)
        if not all(insp.has_table(t) for t in ("event", "checkins", "tasks", "meta", "plan_2027", "settings", "decision_log")):
            return False
        with ENGINE.connect() as con:
            n_event = con.execute(text("SELECT COUNT(*) FROM event")).scalar()
            n_checkins = con.execute(text("SELECT COUNT(*) FROM checkins")).scalar()
            n_version = con.execute(text("SELECT COUNT(*) FROM meta WHERE key = 'version'")).scalar()
        return n_event == 1 and (n_checkins or 0) > 0 and n_version == 1
    except Exception:
        return False


def load_source(path: Path = SOURCE_XLSX) -> tuple[dict[str, pd.DataFrame], dict[str, dict]]:
    """Read the workbook and de-duplicate. Returns tables and a data-quality report."""
    book = pd.read_excel(path, sheet_name=None)
    tables, report = {}, {}
    for sheet, (name, key) in SOURCE_SHEETS.items():
        df = book[sheet].copy()
        raw = len(df)
        df = df.drop_duplicates()
        exact = raw - len(df)
        if key:
            df = df.drop_duplicates(subset=[key], keep="last")
        report[name] = {"rows_in_source": raw, "exact_duplicates_removed": exact, "rows_loaded": len(df)}
        tables[name] = df
    return tables, report


def reset_database() -> dict:
    """(Re)build every table from the source workbook plus seeded app tables.

    SQLite: build into a temporary file and swap it in atomically, so no session ever
    reads a half-built database. Postgres: build in place under the same lock.
    """
    with _BUILD_LOCK:
        if IS_SQLITE:
            tmp = SQLITE_PATH.with_name(SQLITE_PATH.stem + ".building.db")
            if tmp.exists():
                tmp.unlink()
            eng = create_engine(f"sqlite:///{tmp}")
            report = _write_all(eng)
            eng.dispose()
            ENGINE.dispose()
            try:
                os.replace(tmp, SQLITE_PATH)
                ENGINE.dispose()
                return report
            except PermissionError:  # Windows: file still open elsewhere; fall back to in-place build
                tmp.unlink(missing_ok=True)
        return _write_all(ENGINE)


def _write_all(engine) -> dict:
    tables, report = load_source()
    camp = tables["campaigns"]
    camp["status"] = "active"
    camp["notes"] = ""
    with engine.begin() as con:
        for name, df in tables.items():
            df.to_sql(name, con, if_exists="replace", index=False)

    plan = pd.DataFrame(DEFAULT_PLAN, columns=["campaign_id", "bet", "base_budget_inr", "stretch_budget_inr",
                                               "alpha_base", "alpha_stretch", "note"])
    settings = pd.DataFrame(list(DEFAULT_SETTINGS.items()), columns=["key", "value"])
    tasks = pd.DataFrame(_seed_tasks())
    tasks["task_id"] = range(1, len(tasks) + 1)
    log = pd.DataFrame([{
        "log_id": 1, "created_at": _now(), "campaign_id": "ALL", "decision": "plan",
        "rationale": "Seeded the 2027 plan: move budget from paid social and creators to college, referral and ambassador channels.",
        "actor": "system"}])
    meta = pd.DataFrame([{"key": "data_quality", "value": pd.Series(report).to_json()},
                         {"key": "built_at", "value": _now()},
                         {"key": "version", "value": datetime.now().isoformat()}])
    with engine.begin() as con:
        plan.to_sql("plan_2027", con, if_exists="replace", index=False)
        settings.to_sql("settings", con, if_exists="replace", index=False)
        tasks.to_sql("tasks", con, if_exists="replace", index=False)
        log.to_sql("decision_log", con, if_exists="replace", index=False)
        meta.to_sql("meta", con, if_exists="replace", index=False)
    return report


def _seed_tasks() -> list[dict]:
    base = dict(status="todo", created_by="system", created_at=_now(), updated_at=_now(), notes="")
    rows = [
        ("Sign 25 Bengaluru college clubs to group-registration MoUs", "C04", "Meera Iyer", "2027-01-31", "high", "Bet 1"),
        ("Launch squad referral rewards (3 friends = fast-lane entry)", "C05", "Dev Malhotra", "2027-02-07", "high", "Bet 2"),
        ("Move ambassador payout to per-verified-visitor", "C01", "Meera Iyer", "2027-02-01", "high", "Bet 3"),
        ("Set up reminder flow: T-7, T-1, morning-of WhatsApp + calendar invite", "SHOWUP", "Arjun Verma", "2027-03-15", "medium", "Bet 4"),
        ("Auto-release waitlist seats 48h before event", "SHOWUP", "Arjun Verma", "2027-03-31", "medium", "Bet 4"),
        ("Pause cold paid-social prospecting; keep retargeting ad sets", "C02", "Arjun Verma", "2027-02-15", "high", "Bet 5"),
        ("Issue unique promo codes to creators; pay per verified visitor", "C03", "Nisha Rao", "2027-02-20", "medium", "Bet 5"),
    ]
    return [dict(base, title=t, campaign_id=c, owner=o, due_date=d, priority=p, linked_bet=b) for t, c, o, d, p, b in rows]


def ensure_db() -> None:
    if is_initialised():
        return
    with _BUILD_LOCK:
        if not is_initialised():   # another session may have finished the build while we waited
            reset_database()


# ---------------------------------------------------------------- reads

def read_table(name: str) -> pd.DataFrame:
    df = pd.read_sql_table(name, ENGINE)
    for c in DATE_COLS.get(name, []):
        if c in df.columns:
            df[c] = pd.to_datetime(df[c], errors="coerce")
    return df


def read_all() -> dict[str, pd.DataFrame]:
    names = [t for t, _ in SOURCE_SHEETS.values()] + ["plan_2027", "settings", "tasks", "decision_log"]
    return {n: read_table(n) for n in names}


def get_settings() -> dict[str, float]:
    s = read_table("settings")
    return {k: float(v) for k, v in zip(s["key"], s["value"])}


def get_version() -> str:
    """Changes on every write; used as the cache key for the metrics engine."""
    try:
        with ENGINE.connect() as con:
            row = con.execute(text("SELECT value FROM meta WHERE key = 'version'")).fetchone()
        return row[0] if row else "0"
    except Exception:
        return "0"


def _bump(con) -> None:
    con.execute(text("UPDATE meta SET value = :v WHERE key = 'version'"), {"v": datetime.now().isoformat()})


def get_meta(key: str) -> str | None:
    m = read_table("meta")
    hit = m[m["key"] == key]
    return None if hit.empty else str(hit["value"].iloc[0])


# ---------------------------------------------------------------- writes

def replace_table(name: str, df: pd.DataFrame) -> None:
    """Replace an editable table wholesale (used by the in-app data editors)."""
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]):
            out[c] = out[c].dt.strftime("%Y-%m-%d %H:%M:%S")
    with ENGINE.begin() as con:
        out.to_sql(name, con, if_exists="replace", index=False)
        _bump(con)


def set_setting(key: str, value: float | str) -> None:
    with ENGINE.begin() as con:
        con.execute(text("UPDATE settings SET value = :v WHERE key = :k"), {"v": str(value), "k": key})
        _bump(con)


def create_task(title: str, campaign_id: str, owner: str, due_date: str, priority: str = "medium",
                linked_bet: str = "", notes: str = "", created_by: str = "user") -> int:
    tasks = read_table("tasks")
    new_id = int(tasks["task_id"].max() + 1) if not tasks.empty else 1
    row = dict(task_id=new_id, title=title, campaign_id=campaign_id, owner=owner, due_date=due_date,
               priority=priority, linked_bet=linked_bet, status="todo", notes=notes,
               created_by=created_by, created_at=_now(), updated_at=_now())
    with ENGINE.begin() as con:
        pd.DataFrame([row]).to_sql("tasks", con, if_exists="append", index=False)
        _bump(con)
    return new_id


def update_task(task_id: int, **fields) -> bool:
    allowed = {"status", "owner", "due_date", "priority", "notes", "title", "campaign_id"}
    fields = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not fields:
        return False
    fields["updated_at"] = _now()
    sets = ", ".join(f"{k} = :{k}" for k in fields)
    with ENGINE.begin() as con:
        res = con.execute(text(f"UPDATE tasks SET {sets} WHERE task_id = :task_id"), {**fields, "task_id": int(task_id)})
        _bump(con)
    return res.rowcount > 0


def update_campaign(campaign_id: str, **fields) -> bool:
    allowed = {"status", "owner_name", "notes", "campaign_name", "channel"}
    fields = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not fields:
        return False
    sets = ", ".join(f"{k} = :{k}" for k in fields)
    with ENGINE.begin() as con:
        res = con.execute(text(f"UPDATE campaigns SET {sets} WHERE campaign_id = :cid"), {**fields, "cid": campaign_id})
        _bump(con)
    return res.rowcount > 0


def log_decision(campaign_id: str, decision: str, rationale: str, actor: str = "user") -> None:
    log = read_table("decision_log")
    new_id = int(log["log_id"].max() + 1) if not log.empty else 1
    with ENGINE.begin() as con:
        pd.DataFrame([dict(log_id=new_id, created_at=_now(), campaign_id=campaign_id, decision=decision,
                           rationale=rationale, actor=actor)]).to_sql("decision_log", con, if_exists="append", index=False)
        _bump(con)


def add_daily_activity(row: dict) -> None:
    with ENGINE.begin() as con:
        pd.DataFrame([row]).to_sql("daily_marketing", con, if_exists="append", index=False)
        _bump(con)
