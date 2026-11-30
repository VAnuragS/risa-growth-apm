"""Metrics engine: point-in-time funnel snapshots, campaign diagnosis and the 2027 projection.

Every metric is computed "as of" the end of a selected day (Asia/Kolkata), so no later
outcome leaks into an earlier snapshot. Definitions follow the dataset field guide:

* identified  = distinct external people whose first_seen_at <= as-of
* registered  = distinct external people with a registration created <= as-of
* status      = latest registration-history version effective <= as-of, per registration
* visitors    = distinct external people with an admitted AND verified check-in <= as-of
* spend       = net posted marketing ledger (debits minus vendor credits) by activity date <= as-of
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

WALKIN = "WALKIN"
WALKIN_NAME = "Walk-in / unattributed"


def end_of_day(d) -> pd.Timestamp:
    return pd.Timestamp(d).normalize() + pd.Timedelta(hours=23, minutes=59, seconds=59)


def _safe_div(a, b):
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(b > 0, a / np.where(b == 0, 1, b), np.nan)
    return out if out.shape else float(out)


@dataclass
class Snapshot:
    as_of: pd.Timestamp
    phase: str                       # "pre-event" | "event" | "post-event"
    targets: dict
    kpis: dict
    by_campaign: pd.DataFrame
    status_counts: dict


class Engine:
    """Wraps the loaded tables. Build once per data version, reuse across pages."""

    def __init__(self, t: dict[str, pd.DataFrame], settings: dict[str, float]):
        self.t = t
        self.s = settings
        ev = t["event"].iloc[0]
        self.event_start = pd.Timestamp(ev["event_starts_at"])
        self.event_end = pd.Timestamp(ev["event_ends_at"])
        self.history_start = pd.Timestamp(ev["history_start"])
        self.history_end = pd.Timestamp(ev["history_end"])
        people = t["people"]
        self.ext_ids = set(people.loc[people["person_type"] == "external", "person_id"])
        camps = t["campaigns"]
        self.campaign_names = dict(zip(camps["campaign_id"], camps["campaign_name"]))
        self.campaign_names[WALKIN] = WALKIN_NAME

    # ------------------------------------------------------------ helpers
    def campaign_name(self, cid) -> str:
        return self.campaign_names.get(cid, str(cid))

    def resolve_campaign(self, text: str | None) -> str | None:
        """Accept an ID ('C04') or a (partial) name ('college')."""
        if not text:
            return None
        q = str(text).strip().lower()
        for cid, name in self.campaign_names.items():
            if q == cid.lower() or q == name.lower():
                return cid
        for cid, name in self.campaign_names.items():
            if q in name.lower():
                return cid
        return None

    def phase(self, as_of: pd.Timestamp) -> str:
        if as_of < self.event_start:
            return "pre-event"
        if as_of <= end_of_day(self.event_end):
            return "event"
        return "post-event"

    def targets_at(self, as_of: pd.Timestamp) -> dict:
        tg = self.t["targets"].sort_values("effective_at")
        eligible = tg[tg["effective_at"] <= as_of]
        row = (eligible.iloc[-1] if not eligible.empty else tg.iloc[0]).to_dict()
        row["effective_at"] = str(row["effective_at"])[:16]
        return row

    def registration_status(self, as_of: pd.Timestamp) -> pd.DataFrame:
        rh = self.t["registration_history"]
        rh = rh[rh["effective_at"] <= as_of].sort_values(["effective_at", "history_id"])
        return rh.groupby("registration_id", as_index=False).tail(1)[["registration_id", "status", "effective_at"]]

    # ------------------------------------------------------------ core snapshot
    def snapshot(self, as_of) -> Snapshot:
        as_of = end_of_day(as_of)
        t, ext = self.t, self.ext_ids

        people = t["people"]
        ident = people[(people["person_type"] == "external") & (people["first_seen_at"] <= as_of)].copy()
        ident["cid"] = ident["first_campaign_id"].fillna(WALKIN)

        reg = t["registrations"]
        reg = reg[(reg["registered_at"] <= as_of) & reg["person_id"].isin(ext)]
        reg = reg.merge(self.registration_status(as_of), on="registration_id", how="left")
        reg["status"] = reg["status"].fillna("interested")

        ci = t["checkins"]
        adm = ci[(ci["occurred_at"] <= as_of) & (ci["result"] == "admitted") &
                 (ci["verification"] == "verified") & ci["person_id"].isin(ext)].sort_values("occurred_at")
        vis = adm.drop_duplicates("person_id").copy()
        vis["cid"] = vis["campaign_id"].fillna(WALKIN)

        dm = t["daily_marketing"]
        dm = dm[dm["activity_date"] <= as_of]

        ia = t["interactions"]
        ia = ia[(ia["occurred_at"] <= as_of) & ia["person_id"].isin(ext)]
        ev_counts = ia.groupby(["campaign_id", "event_type"]).size().unstack(fill_value=0)

        cids = list(t["campaigns"]["campaign_id"]) + [WALKIN]
        g = pd.DataFrame(index=pd.Index(cids, name="campaign_id"))
        g["campaign"] = [self.campaign_name(c) for c in g.index]
        camp = t["campaigns"].set_index("campaign_id")
        g["owner"] = camp["owner_name"].reindex(g.index).fillna("-")
        g["status"] = camp["status"].reindex(g.index).fillna("-") if "status" in camp else "active"
        g["spend_inr"] = dm.groupby("campaign_id")["marketing_spend_inr"].sum().reindex(g.index).fillna(0)
        for col in ["impressions", "clicks", "landing_page_sessions", "registration_starts"]:
            g[col] = dm.groupby("campaign_id")[col].sum().reindex(g.index).fillna(0)
        g["identified"] = ident.groupby("cid")["person_id"].nunique().reindex(g.index).fillna(0)
        g["registered"] = reg.groupby("campaign_id")["person_id"].nunique().reindex(g.index).fillna(0)
        for st in ["confirmed", "cancelled", "waitlisted", "interested"]:
            g[st] = reg[reg["status"] == st].groupby("campaign_id")["person_id"].nunique().reindex(g.index).fillna(0)
        g["visitors"] = vis.groupby("cid")["person_id"].nunique().reindex(g.index).fillna(0)
        for et in ["nurture_email_sent", "opted_out", "brochure_download", "event_question_submitted"]:
            g[et] = ev_counts[et].reindex(g.index).fillna(0) if et in ev_counts else 0
        g = g.fillna(0)

        phase = self.phase(as_of)
        prior = self.s.get("show_rate_prior", 0.70)
        g["reg_rate"] = _safe_div(g["registered"], g["identified"])
        g["confirm_rate"] = _safe_div(g["confirmed"], g["registered"])
        g["cancel_rate"] = _safe_div(g["cancelled"], g["registered"])
        g["optout_rate"] = _safe_div(g["opted_out"], g["nurture_email_sent"])
        g["session_to_start"] = _safe_div(g["registration_starts"], g["landing_page_sessions"])
        if phase == "post-event":
            g["show_rate"] = _safe_div(g["visitors"], g["registered"])
            g["visitors_proj"] = g["visitors"]
        elif phase == "event":
            g["show_rate"] = _safe_div(g["visitors"], g["registered"])
            g["visitors_proj"] = np.maximum(g["visitors"], np.round(g["registered"] * prior))
        else:
            g["show_rate"] = np.nan
            g["visitors_proj"] = np.round(g["registered"] * prior)
        # walk-ins have no registration: only actual admissions count for them
        g.loc[WALKIN, "visitors_proj"] = g.loc[WALKIN, "visitors"]
        g["cost_per_reg"] = _safe_div(g["spend_inr"], g["registered"])
        g["cost_per_visitor"] = _safe_div(g["spend_inr"], g["visitors_proj"])
        g["cpv_is_projected"] = phase != "post-event"

        tg = self.targets_at(as_of)
        k = {
            "identified": int(g["identified"].sum()),
            "registered": int(g["registered"].sum()),
            "confirmed": int(g["confirmed"].sum()),
            "cancelled": int(g["cancelled"].sum()),
            "waitlisted": int(g["waitlisted"].sum()),
            "visitors": int(g["visitors"].sum()),
            "visitors_projected": int(g["visitors_proj"].sum()),
            "spend_inr": float(g["spend_inr"].sum()),
            "impressions": int(g["impressions"].sum()),
            "clicks": int(g["clicks"].sum()),
            "landing_page_sessions": int(g["landing_page_sessions"].sum()),
        }
        k["budget_inr"] = float(tg["marketing_budget_inr"])
        k["budget_used_pct"] = k["spend_inr"] / k["budget_inr"] if k["budget_inr"] else np.nan
        k["identified_vs_goal"] = k["identified"] / tg["identified_external_people_goal"]
        k["registered_vs_goal"] = k["registered"] / tg["registration_goal"]
        k["visitors_vs_goal"] = (k["visitors"] if phase == "post-event" else k["visitors_projected"]) / tg["unique_external_visitors_goal"]
        k["reg_rate"] = k["registered"] / k["identified"] if k["identified"] else np.nan
        # registrant show rate: registered people who became verified visitors (walk-ins excluded)
        reg_visitors = int(g.drop(index=WALKIN)["visitors"].sum())
        k["registered_visitors"] = reg_visitors
        k["walkin_visitors"] = k["visitors"] - reg_visitors
        k["show_rate"] = reg_visitors / k["registered"] if (phase != "pre-event" and k["registered"]) else np.nan
        k["cost_per_visitor"] = k["spend_inr"] / (k["visitors"] if phase == "post-event" else max(k["visitors_projected"], 1))
        k.update(self.forecast(as_of, g))
        # day split and repeat visits
        if not adm.empty:
            days = adm.assign(day=adm["occurred_at"].dt.date)
            k["visitors_by_day"] = {str(d): int(n) for d, n in days.groupby("day")["person_id"].nunique().items()}
            k["visitors_both_days"] = int((days.groupby("person_id")["day"].nunique() > 1).sum())
        return Snapshot(as_of, phase, tg, k, g.reset_index(), reg["status"].value_counts().to_dict())

    # ------------------------------------------------------------ forecast
    def forecast(self, as_of: pd.Timestamp, g: pd.DataFrame) -> dict:
        """Run-rate forecast of final registrations, visitors and spend. Pre-event only."""
        if as_of >= self.event_start:
            return {"forecast_registered": int(g["registered"].sum()),
                    "forecast_visitors": int(g["visitors"].sum() if as_of > end_of_day(self.event_end) else g["visitors_proj"].sum()),
                    "forecast_spend_inr": float(g["spend_inr"].sum()), "forecast_basis": "actuals"}
        reg = self.t["registrations"]
        reg = reg[reg["person_id"].isin(self.ext_ids)]
        window_start = as_of - pd.Timedelta(days=14)
        recent = reg[(reg["registered_at"] > window_start) & (reg["registered_at"] <= as_of)]
        per_day = len(recent) / 14
        days_left = max((self.event_start.normalize() - as_of.normalize()).days, 0)
        f_reg = g["registered"].sum() + per_day * days_left
        dm = self.t["daily_marketing"]
        dm_recent = dm[(dm["activity_date"] > window_start) & (dm["activity_date"] <= as_of)]
        spend_per_day = dm_recent["marketing_spend_inr"].sum() / 14
        prior = self.s.get("show_rate_prior", 0.70)
        walkins = self.s.get("walkins_base", 150)
        return {"forecast_registered": int(round(f_reg)),
                "forecast_visitors": int(round(f_reg * prior + walkins)),
                "forecast_spend_inr": float(g["spend_inr"].sum() + spend_per_day * days_left),
                "forecast_basis": f"last-14-day run rate ({per_day:.1f} registrations/day, {days_left} days left), "
                                  f"show-rate prior {prior:.0%}, {int(walkins)} walk-ins"}

    # ------------------------------------------------------------ trend
    def daily_series(self, as_of, campaign_id: str | None = None) -> pd.DataFrame:
        """Cumulative daily funnel up to as-of (optionally one campaign)."""
        as_of = end_of_day(as_of)
        t, ext = self.t, self.ext_ids
        days = pd.date_range(self.history_start.normalize(), as_of.normalize(), freq="D")
        people = t["people"]
        ident = people[(people["person_type"] == "external")]
        reg = t["registrations"][t["registrations"]["person_id"].isin(ext)]
        ci = t["checkins"]
        adm = ci[(ci["result"] == "admitted") & (ci["verification"] == "verified") & ci["person_id"].isin(ext)]
        adm = adm.sort_values("occurred_at").drop_duplicates("person_id")
        dm = t["daily_marketing"]
        if campaign_id:
            if campaign_id == WALKIN:
                ident = ident[ident["first_campaign_id"].isna()]
                reg = reg.iloc[0:0]
                adm = adm[adm["campaign_id"].isna()]
                dm = dm.iloc[0:0]
            else:
                ident = ident[ident["first_campaign_id"] == campaign_id]
                reg = reg[reg["campaign_id"] == campaign_id]
                adm = adm[adm["campaign_id"] == campaign_id]
                dm = dm[dm["campaign_id"] == campaign_id]

        def cum(series_dates):
            c = pd.Series(1, index=pd.to_datetime(series_dates).dt.normalize()).groupby(level=0).sum()
            return c.reindex(days, fill_value=0).cumsum()

        out = pd.DataFrame(index=days)
        out["identified"] = cum(ident["first_seen_at"])
        out["registered"] = cum(reg["registered_at"])
        out["visitors"] = cum(adm["occurred_at"])
        sp = dm.groupby(dm["activity_date"].dt.normalize())["marketing_spend_inr"].sum()
        out["spend_inr"] = sp.reindex(days, fill_value=0).cumsum()
        out["new_registrations"] = out["registered"].diff().fillna(out["registered"])
        out.index.name = "date"
        return out.reset_index()

    # ------------------------------------------------------------ diagnosis
    def diagnose(self, snap: Snapshot) -> pd.DataFrame:
        """Scale / change / stop verdict per paid campaign with the evidence behind it."""
        g = snap.by_campaign
        g = g[g["campaign_id"] != WALKIN].copy()
        s = self.s
        vis_col = "visitors" if snap.phase == "post-event" else "visitors_proj"
        blended = g["spend_inr"].sum() / max(g[vis_col].sum(), 1)
        med = {c: float(np.nanmedian(g[c])) for c in ["reg_rate", "confirm_rate", "session_to_start"]}
        show_med = float(np.nanmedian(g["show_rate"])) if g["show_rate"].notna().any() else np.nan
        rows = []
        for _, r in g.iterrows():
            cpv = r["cost_per_visitor"]
            ratio = cpv / blended if blended and not np.isnan(cpv) else np.nan
            show = r["show_rate"]
            reasons, bottleneck = [], None
            # find the weakest funnel stage relative to the portfolio median
            # people stages are ranked by people lost vs the median rate; the anonymous
            # session->form-start stage is only reported when no people stage lags.
            people_lost, gaps = 0.0, {}
            stages = [("reg_rate", "identified -> registered", r["identified"], med["reg_rate"]),
                      ("confirm_rate", "registered -> confirmed", r["registered"], med["confirm_rate"])]
            if not np.isnan(show) and show_med:
                stages.append(("show_rate", "registered -> verified visitor", r["registered"], show_med))
            for col, label, base_n, m in stages:
                rate = show if col == "show_rate" else r[col]
                if m and not np.isnan(rate) and rate < m * 0.95:
                    gaps[label] = (rate / m - 1, base_n * (m - rate))
            if gaps:
                stage, (gap, lost) = max(gaps.items(), key=lambda kv: kv[1][1])
                people_lost = lost
                bottleneck = f"{stage} ({gap:+.0%} vs portfolio median, ~{lost:,.0f} people lost)"
            elif med["session_to_start"] and not np.isnan(r["session_to_start"]) and r["session_to_start"] < med["session_to_start"] * 0.9:
                bottleneck = f"landing session -> form start ({r['session_to_start'] / med['session_to_start'] - 1:+.0%} vs median; anonymous events)"
            if r["registered"] == 0 and r["spend_inr"] > 0:
                verdict = "change"
                reasons.append("spend recorded but no registrations yet")
            elif np.isnan(ratio):
                verdict = "hold"
                reasons.append("not enough data yet")
            elif ratio >= s["stop_cpv_ratio"] or (not np.isnan(show) and show < s["min_show_rate"] - 0.05 and ratio > 1.2):
                verdict = "stop / cut"
                reasons.append(f"cost per visitor INR {cpv:,.0f} is {ratio:.1f}x the blended INR {blended:,.0f}")
            elif ratio <= s["scale_cpv_ratio"] and (np.isnan(show) or show >= s["scale_show_rate"]):
                verdict = "scale"
                reasons.append(f"cost per visitor INR {cpv:,.0f} is {ratio:.1f}x blended")
            else:
                verdict = "change"
                reasons.append(f"cost per visitor INR {cpv:,.0f} ({ratio:.1f}x blended)")
            if not np.isnan(show) and show < s["min_show_rate"]:
                reasons.append(f"show rate {show:.0%} below {s['min_show_rate']:.0%} floor")
                if verdict == "scale":
                    verdict = "change"
            if not np.isnan(r["optout_rate"]) and r["optout_rate"] > s["max_optout_rate"]:
                reasons.append(f"opt-out rate {r['optout_rate']:.0%} of nurture emails")
            if r.get("status") in ("paused", "stopped"):
                reasons.append(f"campaign currently {r['status']}")
            rows.append({"campaign_id": r["campaign_id"], "campaign": r["campaign"], "owner": r["owner"],
                         "verdict": verdict, "cost_per_visitor": cpv, "cpv_vs_blended": ratio,
                         "show_rate": show, "reg_rate": r["reg_rate"], "spend_inr": r["spend_inr"],
                         "visitors": r[vis_col], "bottleneck": bottleneck or "-", "people_lost": people_lost,
                         "evidence": "; ".join(reasons)})
        order = {"scale": 0, "change": 1, "hold": 2, "stop / cut": 3}
        out = pd.DataFrame(rows)
        out["blended_cpv"] = blended
        return out.sort_values(by="verdict", key=lambda c: c.map(order)).reset_index(drop=True)

    # ------------------------------------------------------------ 2027 plan model
    def baseline_2025(self) -> pd.DataFrame:
        """Final 2025 per-campaign unit economics (post-event snapshot)."""
        snap = self.snapshot(self.history_end)
        return snap.by_campaign.set_index("campaign_id")

    def project_plan(self, plan: pd.DataFrame | None = None) -> dict:
        """Base and stretch projection of CampusFest 2027 verified unique external visitors.

        visitors_c = registrants_2025_c * (budget_2027_c / spend_2025_c) ** alpha * show_rate_2027_c
        The show-up bet (SHOWUP) adds no reach. It closes a fixed share r of every channel's
        no-show gap to a 92% ceiling: show_2027_c = show_2025_c + r * (0.92 - show_2025_c), where r
        is set so the portfolio rate moves from the 2025 actual to the case target (75% / 80%).
        """
        CEILING = 0.92
        plan = self.t["plan_2027"] if plan is None else plan
        base = self.baseline_2025()
        s = self.s
        overall_show_2025 = base.loc[base.index != WALKIN, "visitors"].sum() / max(base.loc[base.index != WALKIN, "registered"].sum(), 1)
        has_showup = {"base": float(plan.loc[plan["campaign_id"] == "SHOWUP", "base_budget_inr"].sum()) > 0,
                      "stretch": float(plan.loc[plan["campaign_id"] == "SHOWUP", "stretch_budget_inr"].sum()) > 0}
        out = {}
        for case, bcol, acol, show_target, walk in [
            ("base", "base_budget_inr", "alpha_base", s["showup_target_rate"], s["walkins_base"]),
            ("stretch", "stretch_budget_inr", "alpha_stretch", s["showup_stretch_rate"], s["walkins_stretch"])]:
            rows = []
            for _, p in plan.iterrows():
                cid = p["campaign_id"]
                if cid == "SHOWUP" or cid not in base.index:
                    rows.append({"campaign_id": cid, "bet": p["bet"], "budget_inr": p[bcol], "registrants": 0,
                                 "show_rate": np.nan, "visitors": 0, "cost_per_visitor": np.nan})
                    continue
                b = base.loc[cid]
                spend25 = max(float(b["spend_inr"]), 1.0)
                scale = (float(p[bcol]) / spend25) ** float(p[acol]) if p[bcol] > 0 else 0.0
                regs = float(b["registered"]) * scale
                show25 = float(b["show_rate"]) if not np.isnan(b["show_rate"]) else overall_show_2025
                # show-up programme closes share r of the no-show gap in every channel
                r_close = max(show_target - overall_show_2025, 0) / max(CEILING - overall_show_2025, 1e-9)
                show = show25 + r_close * max(CEILING - show25, 0) if has_showup[case] else show25
                vis = regs * show
                rows.append({"campaign_id": cid, "bet": p["bet"], "budget_inr": float(p[bcol]), "registrants": regs,
                             "show_rate": show, "visitors": vis, "cost_per_visitor": float(p[bcol]) / vis if vis else np.nan})
            df = pd.DataFrame(rows)
            total_vis = df["visitors"].sum() + walk
            out[case] = {"table": df, "budget_inr": float(df["budget_inr"].sum()), "registrants": float(df["registrants"].sum()),
                         "walkins": walk, "visitors": float(total_vis),
                         "cost_per_visitor": float(df["budget_inr"].sum() / total_vis)}
        out["baseline_2025"] = {"visitors": float(base["visitors"].sum()), "spend_inr": float(base["spend_inr"].sum()),
                                "registered": float(base["registered"].sum()), "show_rate": float(overall_show_2025)}
        return out
