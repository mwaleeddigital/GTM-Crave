"""Context at the moment it is needed: a short brief before a QBR, ahead of a renewal, and when a customer is about to
outgrow its plan.

Facts come from the account, its open deals and its recent Clay signals. Claude writes the brief through a forced tool
call when a key is set; a template writes it otherwise. Either way a check runs before delivery: every number in the
brief must appear in the facts, or the brief falls back to the template.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta

LEAD = {"renewal": 90, "qbr": 30}  # days ahead the brief goes out
SIGNAL_TEXT = {"champion_job_change": "their champion changed jobs", "funding_round": "they raised a funding round",
               "hiring_surge": "they are hiring fast", "usage_spike": "usage spiked", "new_executive": "a new executive joined",
               "tech_install": "they installed a complementary tool"}


def moments(accounts: list[dict], today: date) -> list[tuple[str, dict, int]]:
    out = []
    for a in accounts:
        if not a["is_customer"]:
            continue
        if a["renewal_date"]:
            d = (date.fromisoformat(a["renewal_date"]) - today).days
            if 0 <= d <= LEAD["renewal"]:
                out.append(("renewal", a, d))
        if a["qbr_date"]:
            d = (date.fromisoformat(a["qbr_date"]) - today).days
            if 0 <= d <= LEAD["qbr"]:
                out.append(("qbr", a, d))
        if (a["credits_used_pct"] or 0) >= 1.0 or ((a["usage_trend_90d"] or 0) >= 0.3 and (a["credits_used_pct"] or 0) >= 0.8):
            out.append(("expansion", a, 0))
    return out


def facts(kind: str, a: dict, days: int, owner_name: str, deals: list[dict], signals: list[str]) -> dict:
    f = {"account": a["name"], "moment": kind, "days_until": days, "owner": owner_name, "arr_usd": a["arr_usd"],
         "seats": a["seats"], "credits_used_pct": round(a["credits_used_pct"] * 100), "usage_trend_pct": round(a["usage_trend_90d"] * 100),
         "open_tickets": a["open_tickets"], "open_deals": len(deals), "open_deal_usd": sum(d["amount_usd"] for d in deals),
         "at_risk_deals": sum(1 for d in deals if d["health"] < 60), "signals": [SIGNAL_TEXT[s] for s in signals][:3],
         "renewal_date": a["renewal_date"], "potential_usd": a["potential_usd"], "usage_window_days": 90}
    return f


def template(f: dict) -> dict:
    soon = lambda d: "today" if d == 0 else "tomorrow" if d == 1 else f"in {d} days"
    when = {"renewal": f"Renews {soon(f['days_until'])} ({f['renewal_date']})", "qbr": f"QBR {soon(f['days_until'])}",
            "expansion": "Close to its plan limit"}[f["moment"]]
    trend = "up" if f["usage_trend_pct"] > 0 else "down"
    seats = f"{f['seats']} seat" + ("s" if f["seats"] != 1 else "")
    bullets = [f"${f['arr_usd']:,} ARR on {seats}; {f['credits_used_pct']}% of credits used, usage {trend} {abs(f['usage_trend_pct'])}% "
               f"over {f['usage_window_days']} days."]
    if f["open_tickets"]:
        bullets.append(f"{f['open_tickets']} open support ticket{'s' if f['open_tickets'] != 1 else ''}: check they are closed before the call.")
    if f["open_deals"]:
        bullets.append(f"{f['open_deals']} open deal{'s' if f['open_deals'] != 1 else ''} worth ${f['open_deal_usd']:,}" + (f", {f['at_risk_deals']} at risk." if f["at_risk_deals"] else "."))
    if f["signals"]:
        bullets.append("Recently: " + "; ".join(f["signals"]) + ".")
    step = {"renewal": "Confirm the renewal owner on their side and agree the plan size.",
            "qbr": "Bring the usage trend and one expansion idea tied to it.",
            "expansion": "Propose the next plan before they hit the limit."}[f["moment"]]
    return {"headline": f"{f['account']}: {when}", "bullets": bullets, "next_step": step, "writer": "template"}


NUM = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?")


def allowed_numbers(f: dict) -> dict[str, set[str]]:
    """Numbers the brief may use, by unit: a percentage must be a *_pct fact and a dollar amount a *_usd fact."""
    out = {"pct": set(), "usd": set(), "any": set()}
    for k, v in f.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            n = str(abs(v))
            out["any"].add(n)
            if k.endswith("_pct"):
                out["pct"].add(n)
            if k.endswith("_usd"):
                out["usd"].add(n)
        elif isinstance(v, str):
            out["any"] |= {x.replace(",", "") for x in re.findall(r"\d[\d,]*", v)}
    return out


def check(brief: dict, f: dict) -> list[str]:
    text = " ".join([brief["headline"], *brief["bullets"], brief["next_step"]])
    ok = allowed_numbers(f)
    bad = []
    for tok in NUM.findall(text):
        n = tok.replace("$", "").replace(",", "").rstrip("%")
        unit = "pct" if tok.endswith("%") else "usd" if tok.startswith("$") else "any"
        if n not in ok[unit]:
            bad.append(tok)
    return bad


def claude(f: dict) -> dict | None:
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None
    import anthropic
    r = anthropic.Anthropic(api_key=key).messages.create(
        model=os.getenv("CARVE_MODEL", "claude-haiku-5-5"), max_tokens=600,
        tools=[{"name": "write_brief", "description": "A brief a rep reads in thirty seconds before the moment.",
                "input_schema": {"type": "object", "required": ["headline", "bullets", "next_step"], "properties": {
                    "headline": {"type": "string"}, "bullets": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "next_step": {"type": "string"}}}}],
        tool_choice={"type": "tool", "name": "write_brief"},
        messages=[{"role": "user", "content": "Write the brief from these facts only. Use no number that is not in the facts.\n"
                   + json.dumps(f)}])
    b = next(x for x in r.content if x.type == "tool_use").input
    return {**b, "writer": "claude"}


def write(f: dict) -> dict:
    b = claude(f)
    if b:
        bad = check(b, f)
        if not bad:
            return b
        out = template(f)
        out["writer"] = f"template (Claude's draft used numbers not in the facts: {', '.join(bad[:3])})"
        return out
    return template(f)


def slack_blocks(b: dict, owner: str) -> dict:
    return {"channel": owner, "text": b["headline"], "blocks": [
        {"type": "header", "text": {"type": "plain_text", "text": b["headline"][:150]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(f"• {x}" for x in b["bullets"])}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"*Next step:* {b['next_step']}"}]}]}
