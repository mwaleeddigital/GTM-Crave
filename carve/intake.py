"""Intake and prioritisation for the GTM engineering team: every request scored the same way, the quarter filled by
score until the team's capacity runs out, and every "no" written down with its reason.

Score = hours given back to sellers per quarter x revenue weight x confidence / engineering weeks.
A request is declined before scoring if it duplicates another (it is merged into that one), has no business owner,
helps one person, or saves no seller time and touches no revenue.
"""

from __future__ import annotations

REVENUE_WEIGHT = {"direct": 1.5, "indirect": 1.0, "none": 0.5}
WEEKS_PER_QUARTER = 13


def capacity(engineers: int = 4, weeks: int = 12, focus: float = 0.5) -> float:
    """Engineering weeks for roadmap work; the other half goes to support, fixes, reviews and maintenance."""
    return round(engineers * weeks * focus, 1)


def score(r: dict) -> dict:
    hours = r["reps_affected"] * r["hours_saved_per_rep_week"] * WEEKS_PER_QUARTER
    s = hours * REVENUE_WEIGHT[r["revenue_link"]] * r["confidence"] / max(r["effort_weeks"], 0.5)
    return {**r, "seller_hours_per_quarter": round(hours), "score": round(s, 1)}


def triage(requests: list[dict], weeks_available: float | None = None) -> dict:
    weeks_available = capacity() if weeks_available is None else weeks_available
    out, live = [], []
    for r in map(score, requests):
        if r["duplicate_of"]:
            out.append({**r, "decision": "Merged", "why": f"same outcome as {r['duplicate_of']}; folded into it"})
        elif not r["has_owner"]:
            out.append({**r, "decision": "Declined", "why": "no business owner to define done and drive adoption"})
        elif r["reps_affected"] <= 1:
            out.append({**r, "decision": "Declined", "why": "helps one person; a saved view or report they can own"})
        elif r["revenue_link"] == "none" and r["hours_saved_per_rep_week"] <= 0.1:
            out.append({**r, "decision": "Declined", "why": "saves no seller time and touches no revenue"})
        else:
            live.append(r)
    used = 0.0
    for r in sorted(live, key=lambda r: -r["score"]):
        if used + r["effort_weeks"] <= weeks_available:
            used += r["effort_weeks"]
            out.append({**r, "decision": "This quarter", "why": f"{r['seller_hours_per_quarter']:,} seller hours a quarter for {r['effort_weeks']:g} weeks of work"})
        else:
            out.append({**r, "decision": "Next quarter", "why": "worth doing; this quarter's weeks went to higher scores"})
    order = {"This quarter": 0, "Next quarter": 1, "Merged": 2, "Declined": 3}
    out.sort(key=lambda r: (order[r["decision"]], -r["score"]))
    return {"requests": out, "weeks_available": weeks_available, "weeks_planned": round(used, 1),
            "seller_hours_back": sum(r["seller_hours_per_quarter"] for r in out if r["decision"] == "This quarter"),
            "counts": {k: sum(1 for r in out if r["decision"] == k) for k in order}}
