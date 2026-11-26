import hashlib
import hmac
import json
import types

import duckdb
from fastapi.testclient import TestClient

from carve import api, briefs, intake, pipeline_intel, roe


def facts():
    return {"account": "Acme Labs", "moment": "renewal", "days_until": 40, "owner": "Sam", "arr_usd": 48000, "seats": 12,
            "credits_used_pct": 92, "usage_trend_pct": 18, "open_tickets": 2, "open_deals": 1, "open_deal_usd": 30000,
            "at_risk_deals": 0, "signals": ["they raised a funding round"], "renewal_date": "2027-01-05",
            "potential_usd": 120000, "usage_window_days": 90}


def test_template_brief_passes_its_own_check():
    assert briefs.check(briefs.template(facts()), facts()) == []


def test_invented_number_is_caught_and_falls_back(monkeypatch):
    fake = {"headline": "Acme renews soon", "bullets": ["Usage is up 40% and they will add 25 seats."], "next_step": "Call them."}
    monkeypatch.setattr(briefs, "claude", lambda f: {**fake, "writer": "claude"})
    out = briefs.write(facts())
    assert out["writer"].startswith("template") and "40%" in out["writer"]


def test_claude_brief_uses_a_forced_tool_call(monkeypatch):
    seen = {}

    class M:
        def create(self, **kw):
            seen.update(kw)
            b = {"headline": "Acme Labs renews in 40 days", "bullets": ["$48,000 ARR, 92% of credits used."], "next_step": "Agree plan size."}
            return types.SimpleNamespace(content=[types.SimpleNamespace(type="tool_use", input=b)])

    monkeypatch.setitem(__import__("sys").modules, "anthropic", types.SimpleNamespace(Anthropic=lambda api_key: types.SimpleNamespace(messages=M())))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    out = briefs.write(facts())
    assert out["writer"] == "claude" and seen["tool_choice"] == {"type": "tool", "name": "write_brief"}


def test_intake_merges_declines_and_respects_capacity():
    reqs = [
        {"id": "A", "title": "a", "reps_affected": 30, "hours_saved_per_rep_week": 1, "revenue_link": "direct", "effort_weeks": 4, "confidence": 0.9, "duplicate_of": None, "has_owner": True},
        {"id": "B", "title": "b", "reps_affected": 30, "hours_saved_per_rep_week": 1, "revenue_link": "direct", "effort_weeks": 4, "confidence": 0.5, "duplicate_of": None, "has_owner": True},
        {"id": "C", "title": "c", "reps_affected": 30, "hours_saved_per_rep_week": 1, "revenue_link": "direct", "effort_weeks": 1, "confidence": 0.9, "duplicate_of": "A", "has_owner": True},
        {"id": "D", "title": "d", "reps_affected": 1, "hours_saved_per_rep_week": 5, "revenue_link": "direct", "effort_weeks": 1, "confidence": 0.9, "duplicate_of": None, "has_owner": True},
        {"id": "E", "title": "e", "reps_affected": 9, "hours_saved_per_rep_week": 1, "revenue_link": "direct", "effort_weeks": 1, "confidence": 0.9, "duplicate_of": None, "has_owner": False},
    ]
    t = {r["id"]: r["decision"] for r in intake.triage(reqs, weeks_available=5)["requests"]}
    assert t == {"A": "This quarter", "B": "Next quarter", "C": "Merged", "D": "Declined", "E": "Declined"}


def test_deal_flags():
    opps = [{"opp_id": "O1", "account_id": "A", "owner_id": "R1", "type": "New business", "stage": "Proposal", "amount_usd": 50000,
             "created": "2026-06-01", "close_date": "2026-11-01", "days_in_stage": 90, "close_date_pushes": 3, "next_step": None,
             "contacts_engaged": 1, "last_activity": "2026-10-01"},
            {"opp_id": "O2", "account_id": "B", "owner_id": "R1", "type": "New business", "stage": "Proposal", "amount_usd": 50000,
             "created": "2026-06-01", "close_date": "2027-01-10", "days_in_stage": 5, "close_date_pushes": 0, "next_step": "Demo",
             "contacts_engaged": 3, "last_activity": "2026-11-25"}]
    reps = [{"rep_id": "R1", "name": "Sam", "role": "AE", "segment": "Commercial", "region": "EMEA", "active": True, "quota_usd": 400000}]
    r = pipeline_intel.analyse(duckdb.connect(), opps, reps, "2026-11-26")
    d = {x["opp_id"]: x for x in r["deals"]}
    assert d["O1"]["health"] == 0 and d["O1"]["slipped"] and d["O1"]["single_threaded"] and d["O1"]["past_due"]
    assert d["O2"]["health"] == 100


def _client(monkeypatch):
    accounts = [{"account_id": "A1", "name": "Acme", "domain": "acme.example", "segment": "Commercial", "region": "EMEA",
                 "is_customer": False, "parent_id": None, "owner_id": "AE1", "last_touch": "2026-11-01T00:00", "potential_usd": 1}]
    reps = [{"rep_id": "AE1", "role": "AE", "segment": "Commercial", "region": "EMEA", "active": True}]
    eng = roe.Engine(accounts, reps, [], {"A1": "AE1"})
    eng.acc["A1"]["domain"] = "acme.example"
    monkeypatch.setenv("CLAY_WEBHOOK_SECRET", "s3cret")
    monkeypatch.setattr(api, "OUT", __import__("pathlib").Path(__import__("tempfile").mkdtemp()))
    return TestClient(api.build_app(eng))


def test_signed_clay_webhook_is_routed_to_the_owner(monkeypatch):
    c = _client(monkeypatch)
    body = json.dumps({"row_id": "r1", "domain": "www.acme.example", "signal": "funding_round", "ts": "2026-11-20T10:00"}).encode()
    sig = hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    r = c.post("/webhooks/clay", content=body, headers={"X-Clay-Signature": f"sha256={sig}", "content-type": "application/json"})
    assert r.status_code == 200 and r.json()["owner"] == "AE1" and r.json()["rule"] == "active_owner"
    assert c.get("/accounts/A1/owner").json()["last_decision"]["rule"] == "active_owner"


def test_unsigned_clay_webhook_is_refused(monkeypatch):
    c = _client(monkeypatch)
    r = c.post("/webhooks/clay", content=b'{"domain": "acme.example"}', headers={"X-Clay-Signature": "sha256=nope"})
    assert r.status_code == 401
