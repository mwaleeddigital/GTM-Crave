"""A simulated sales org with the problems a Seller Efficiency team inherits.

Accounts sit in corporate families; reps own books carved years ago that have drifted: accounts grew out of their
segment, two reps left, families are split across owners, some reps hoard accounts they never touch. Ninety days of
events (inbound leads, claims, opportunities created by the wrong person, Clay signals) arrive on top, plus the
open pipeline and the requests sales leaders send the GTM engineering team.

Everything is fictional and every domain uses the reserved .example TLD.
"""

from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "sim"

A = ["Acme", "Beacon", "Cobalt", "Delta", "Ember", "Fathom", "Granite", "Harbor", "Iris", "Juniper", "Kestrel", "Lumen",
     "Monarch", "Nimbus", "Onyx", "Polaris", "Quill", "Redwood", "Sierra", "Tidal", "Umber", "Vertex", "Willow", "Yarrow",
     "Zephyr", "Aspen", "Birch", "Cedar", "Drift", "Echo", "Flint", "Grove", "Halo", "Indigo", "Jade", "Keel", "Lark", "Mesa"]
B = ["Analytics", "Health", "Logistics", "Labs", "Robotics", "Systems", "Commerce", "Energy", "Learning", "Financial",
     "Media", "Security", "Cloud", "Foods", "Mobility", "Software", "Data", "Capital", "Studio", "Networks", "Bio", "Works"]
INDUSTRIES = {"Software": 1.0, "Financial Services": 0.9, "Staffing and Recruiting": 0.85, "Marketing Agencies": 0.8,
              "Healthcare": 0.55, "Manufacturing": 0.45, "Retail": 0.5, "Education": 0.4}
REGIONS = {"NA East": 0.36, "NA West": 0.24, "EMEA": 0.27, "APAC": 0.13}
SEGMENTS = [("Enterprise", 2000), ("Mid-market", 200), ("Commercial", 0)]
FIRST = ["Sam", "Priya", "Diego", "Mei", "Tom", "Aisha", "Lukas", "Nora", "Ravi", "Elena", "Kofi", "Hana", "Owen", "Sofia",
         "Marcus", "Yara", "Leo", "Ines", "Jonah", "Amara", "Felix", "Zoe", "Omar", "Clara", "Theo", "Maya", "Ivan", "Lina",
         "Noah", "Ruth", "Axel", "Tara", "Emil", "Asha", "Hugo", "Iris", "Kai", "Vera", "Rafa", "Jun", "Dina", "Nils"]
LAST = ["Okafor", "Lindqvist", "Moreau", "Tanaka", "Reyes", "Haddad", "Novak", "Brennan", "Kapoor", "Silva", "Weber",
        "Osei", "Park", "Rossi", "Ahmed", "Fischer", "Costa", "Nakamura", "Olsen", "Mensah", "Varga", "Duarte"]
REP_PLAN = {  # reps per segment and region
    "Enterprise": {"NA East": 3, "NA West": 2, "EMEA": 2, "APAC": 1},
    "Mid-market": {"NA East": 4, "NA West": 3, "EMEA": 3, "APAC": 2},
    "Commercial": {"NA East": 4, "NA West": 3, "EMEA": 3, "APAC": 2},
}
STAGES = [("Discovery", 0.1), ("Evaluation", 0.25), ("Proposal", 0.5), ("Negotiation", 0.7), ("Commit", 0.9)]
SIGNALS = ["champion_job_change", "funding_round", "hiring_surge", "usage_spike", "new_executive", "tech_install"]


def segment_of(emp: int) -> str:
    return next(s for s, floor in SEGMENTS if emp >= floor)


def _w(rng, d):
    r, acc = rng.random() * sum(d.values()), 0.0
    for k, v in d.items():
        acc += v
        if r <= acc:
            return k
    return k


def build(n_accounts: int = 3000, seed: int = 21, today: date | None = None) -> dict:
    rng = random.Random(seed)
    today = today or date.today()
    OUT.mkdir(parents=True, exist_ok=True)

    # ---- reps ----
    reps, used = [], set()
    for seg, plan in REP_PLAN.items():
        for region, n in plan.items():
            for _ in range(n):
                while (nm := f"{rng.choice(FIRST)} {rng.choice(LAST)}") in used:
                    pass
                used.add(nm)
                reps.append({"rep_id": f"R{len(reps) + 1:02d}", "name": nm, "role": "AE", "segment": seg, "region": region,
                             "start_date": str(today - timedelta(days=rng.randint(60, 1800))), "active": True,
                             "quota_usd": {"Enterprise": 1_600_000, "Mid-market": 900_000, "Commercial": 480_000}[seg]})
    departed = rng.sample([r for r in reps if r["segment"] != "Enterprise"], 2)
    for r in departed:
        r["active"] = False
        r["end_date"] = str(today - timedelta(days=rng.randint(20, 70)))
    sdrs = []
    for region in REGIONS:
        for _ in range(2):
            while (nm := f"{rng.choice(FIRST)} {rng.choice(LAST)}") in used:
                pass
            used.add(nm)
            sdrs.append({"rep_id": f"S{len(sdrs) + 1:02d}", "name": nm, "role": "SDR", "segment": None, "region": region,
                         "start_date": str(today - timedelta(days=rng.randint(60, 900))), "active": True, "quota_usd": 0})

    # ---- accounts, in families ----
    names, accounts = set(), []
    for i in range(n_accounts):
        for t in range(10_000):
            nm = f"{rng.choice(A)} {rng.choice(B)}" if t < 30 else f"{rng.choice(A)} {rng.choice(A)} {rng.choice(B)}"
            if nm not in names:
                break
        names.add(nm)
        emp = max(8, int(rng.lognormvariate(5.0, 1.55)))
        ind = rng.choice(list(INDUSTRIES))
        accounts.append({"account_id": f"A{i:05d}", "name": nm, "domain": nm.lower().replace(" ", "") + ".example",
                         "employees": emp, "industry": ind, "region": _w(rng, REGIONS), "parent_id": None})
    big = sorted(accounts, key=lambda a: -a["employees"])[:400]
    parents = rng.sample(big, 110)
    pool = [a for a in accounts if a not in parents]
    rng.shuffle(pool)
    it = iter(pool)
    for p in parents:
        for _ in range(rng.randint(1, 4)):
            k = next(it)
            k["parent_id"] = p["account_id"]
            if rng.random() < 0.7:
                k["region"] = p["region"] if rng.random() < 0.6 else k["region"]
            k["employees"] = min(k["employees"], max(10, p["employees"] // 3))
    for a in accounts:
        a["segment"] = segment_of(a["employees"])
        fit = INDUSTRIES[a["industry"]]
        a["is_customer"] = rng.random() < (0.12 + 0.25 * fit)
        tam = int(a["employees"] * fit * rng.uniform(40, 110))  # what the account could spend in a year
        a["arr_usd"] = max(6000, int(tam * rng.uniform(0.08, 0.45))) // 100 * 100 if a["is_customer"] else 0
        a["potential_usd"] = max(0, tam - a["arr_usd"]) // 100 * 100
        if a["is_customer"]:
            a["renewal_date"] = str(today + timedelta(days=rng.randint(-20, 365)))
            a["credits_used_pct"] = round(min(1.6, rng.betavariate(2.2, 2.0) * 1.4), 2)
            a["usage_trend_90d"] = round(rng.gauss(0.08, 0.22), 2)
            a["seats"] = max(1, int(a["employees"] * rng.uniform(0.004, 0.03)))
            a["qbr_date"] = str(today + timedelta(days=rng.randint(1, 120))) if a["arr_usd"] >= 40_000 else None
            a["open_tickets"] = rng.choice([0, 0, 0, 1, 1, 2, 4])
        else:
            a.update(renewal_date=None, credits_used_pct=None, usage_trend_90d=None, seats=0, qbr_date=None, open_tickets=0)

    # ---- the current, drifted books ----
    by_cell: dict[tuple, list] = {}
    for r in reps:
        by_cell.setdefault((r["segment"], r["region"]), []).append(r)
    hoarders = {r["rep_id"] for r in rng.sample([r for r in reps if r["active"]], 5)}
    for a in accounts:
        seg_then = a["segment"]
        if rng.random() < 0.13:  # carved when it was smaller (or bigger): wrong segment today
            seg_then = rng.choice([s for s, _ in SEGMENTS if s != a["segment"]])
        region_then = a["region"] if rng.random() > 0.05 else rng.choice(list(REGIONS))
        cell = by_cell[(seg_then, region_then)]
        weights = [3.0 if r["rep_id"] in hoarders else 1.0 for r in cell]
        owner = rng.choices(cell, weights)[0]
        a["owner_id"] = owner["rep_id"] if rng.random() > 0.08 else None  # some never assigned
        a["last_touch"] = str(today - timedelta(days=int(rng.expovariate(1 / (110 if owner["rep_id"] in hoarders else 45)))))
        if a["is_customer"]:
            a["last_touch"] = str(today - timedelta(days=rng.randint(1, 60)))
    by_id = {a["account_id"]: a for a in accounts}
    for a in accounts:  # half the subsidiaries share the parent's owner; the rest drifted to whoever carved them
        if a["parent_id"] and rng.random() < 0.5:
            a["owner_id"] = by_id[a["parent_id"]]["owner_id"]

    # ---- open pipeline ----
    rep_by_id = {r["rep_id"]: r for r in reps}
    opps = []
    for a in accounts:
        if rng.random() < (0.30 if a["is_customer"] else 0.22) and a["owner_id"]:
            st_i = min(4, int(rng.expovariate(0.75)))
            stage, prob = STAGES[st_i]
            created = today - timedelta(days=rng.randint(10, 200))
            pushes = rng.choices([0, 0, 0, 1, 2, 3], k=1)[0]
            owner = a["owner_id"] if rng.random() > 0.06 else rng.choice([r["rep_id"] for r in reps if r["active"]])
            opps.append({"opp_id": f"O{len(opps):05d}", "account_id": a["account_id"], "owner_id": owner,
                         "type": "Expansion" if a["is_customer"] else "New business",
                         "stage": stage, "amount_usd": int(min(600_000, max({"Enterprise": 120_000, "Mid-market": 40_000, "Commercial": 14_000}[a["segment"]],
                                                                    a["employees"] * rng.uniform(45, 150)))) // 500 * 500,
                         "created": str(created), "close_date": str(today + timedelta(days=rng.randint(-25, 150))),
                         "days_in_stage": int(rng.expovariate(1 / 28)) + 1, "close_date_pushes": pushes,
                         "next_step": None if rng.random() < 0.22 else rng.choice(["Security review", "Pricing call", "Champion demo",
                                                                                  "Exec alignment", "Send proposal", "Technical validation"]),
                         "contacts_engaged": rng.choices([1, 2, 3, 4, 6], [0.3, 0.3, 0.2, 0.12, 0.08])[0],
                         "last_activity": str(today - timedelta(days=int(rng.expovariate(1 / 12))))})
    for o in opps:  # departed reps' deals are still on their names
        if not rep_by_id.get(o["owner_id"], {"active": True})["active"]:
            o["owner_flag"] = "owner departed"

    # ---- 90 days of events ----
    events = []
    start = datetime.combine(today - timedelta(days=90), datetime.min.time())
    acc_ids = [a["account_id"] for a in accounts]
    for i in range(1600):
        ts = start + timedelta(minutes=rng.randint(0, 90 * 24 * 60))
        kind = rng.choices(["inbound_lead", "sdr_claim", "ae_claim", "opp_created", "clay_signal", "partner_referral"],
                           [0.34, 0.14, 0.08, 0.10, 0.28, 0.06])[0]
        acc = rng.choice(acc_ids) if kind != "inbound_lead" or rng.random() > 0.15 else None  # inbound from unknown companies
        ev = {"event_id": f"E{i:05d}", "ts": ts.isoformat(timespec="minutes"), "type": kind, "account_id": acc}
        if kind == "inbound_lead":
            ev["email_domain"] = (by_id[acc]["domain"] if acc else
                                  f"{rng.choice(A).lower()}{rng.choice(B).lower()}{rng.randint(2, 99)}.example")
            ev["form"] = rng.choice(["demo request", "pricing page", "webinar", "free trial"])
        elif kind in ("sdr_claim",):
            ev["by"] = rng.choice(sdrs)["rep_id"]
        elif kind in ("ae_claim", "opp_created"):
            ev["by"] = rng.choice([r for r in reps if r["active"]])["rep_id"]
        elif kind == "clay_signal":
            ev["signal"] = rng.choice(SIGNALS)
        elif kind == "partner_referral":
            ev["partner"] = rng.choice(["Northbeam Partners", "Relay Consulting", "Arc GTM"])
        events.append(ev)
    # contested claims: a second rep claims the same account minutes later
    claims = [e for e in events if e["type"] in ("sdr_claim", "ae_claim")]
    acc_by = {a["account_id"]: a for a in accounts}
    open_claims = [e for e in claims if not acc_by[e["account_id"]]["owner_id"] and not acc_by[e["account_id"]]["is_customer"]]
    for e in rng.sample(open_claims, min(len(open_claims), 12)) + rng.sample(claims, 18):  # races for unowned accounts
        t = datetime.fromisoformat(e["ts"]) + timedelta(minutes=rng.randint(2, 50))
        other = rng.choice([r for r in (sdrs if e["type"] == "sdr_claim" else reps) if r["active"] and r["rep_id"] != e["by"]])
        events.append({"event_id": f"E{len(events):05d}", "ts": t.isoformat(timespec="minutes"), "type": e["type"],
                       "account_id": e["account_id"], "by": other["rep_id"]})
    # partner referrals that SDRs then try to claim
    for e in rng.sample([e for e in events if e["type"] == "partner_referral"], 20):
        t = datetime.fromisoformat(e["ts"]) + timedelta(days=rng.randint(1, 25))
        events.append({"event_id": f"E{len(events):05d}", "ts": t.isoformat(timespec="minutes"), "type": "sdr_claim",
                       "account_id": e["account_id"], "by": rng.choice(sdrs)["rep_id"]})
    now = datetime.combine(today, datetime.min.time())
    events = [e for e in events if datetime.fromisoformat(e["ts"]) < now]  # nothing from the future
    events.sort(key=lambda e: e["ts"])

    # ---- requests to the GTM engineering team ----
    requests = json.loads((ROOT / "config" / "intake_seed.json").read_text())

    data = {"today": str(today), "reps": reps + sdrs, "accounts": accounts, "opps": opps, "events": events, "requests": requests}
    for k, v in data.items():
        if k != "today":
            (OUT / f"{k}.json").write_text(json.dumps(v, indent=0))
    (OUT / "meta.json").write_text(json.dumps({"today": str(today), "seed": seed, "hoarders": sorted(hoarders),
                                               "departed": [r["rep_id"] for r in departed]}))
    return {"accounts": len(accounts), "reps": len(reps), "sdrs": len(sdrs), "opps": len(opps), "events": len(events),
            "requests": len(requests), "families": len(parents)}


def load() -> dict:
    d = {k: json.loads((OUT / f"{k}.json").read_text()) for k in ("reps", "accounts", "opps", "events", "requests")}
    d["meta"] = json.loads((OUT / "meta.json").read_text())
    return d


if __name__ == "__main__":
    print(build())
