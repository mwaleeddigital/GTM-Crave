"""Runs Carve end to end and records the run.

  simulate -> carve books -> plan the Salesforce owner changes -> replay 90 days of events through the rules of
  engagement -> pipeline intelligence -> moment briefs -> intake triage -> run record -> console snapshot
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from . import books, briefs, intake, pipeline_intel, roe, sim

ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "data", ROOT / "data" / "out"


def run(fresh: bool = False) -> dict:
    steps, t0 = [], time.perf_counter()

    def step(name, fn):
        t = time.perf_counter()
        out = fn()
        steps.append({"step": name, "seconds": round(time.perf_counter() - t, 3)})
        print(f"  {name:<26} {steps[-1]['seconds']:>6.2f}s", flush=True)
        return out

    if fresh or not (DATA / "sim" / "accounts.json").exists():
        step("simulate the org", sim.build)
    d = sim.load()
    today = date.fromisoformat(d["meta"]["today"])
    A, R, O = d["accounts"], d["reps"], d["opps"]
    rep = {r["rep_id"]: r for r in R}
    before_owner = {a["account_id"]: a["owner_id"] for a in A}

    # 1. book carving
    res = step("carve books", lambda: books.carve(A, R, O, today))
    before = books.book_health(A, R, O, before_owner, today)
    after = books.book_health(A, R, O, res["owner"], today, pending=res["pending_owner"])
    leaving = max((r for r in R if r["role"] == "AE" and r["active"] and r["segment"] == "Mid-market"),
                  key=lambda r: after["potential_per_rep"][r["rep_id"]])["rep_id"]
    dep, dep_pending = step("departure scenario", lambda: books.reassign_departure(A, R, res["owner"], leaving, res["pending_owner"]))
    dep_moved = sum(1 for k in dep if dep[k] != res["owner"][k]) + sum(1 for k in dep_pending if dep_pending[k] != res["pending_owner"][k])
    (DATA / "books_after.json").write_text(json.dumps(res["owner"]))

    # 2. Salesforce owner changes: accounts that move, and open deals whose rep has left
    OUT.mkdir(parents=True, exist_ok=True)
    moved = [a for a in A if a["owner_id"] != res["owner"][a["account_id"]]]
    with (OUT / "salesforce_account_owner_update.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Id", "OwnerId", "Carve_Reason__c"])
        for a in moved:
            w.writerow([a["account_id"], res["owner"][a["account_id"]], res["reason"][a["account_id"]]])
    orphan_deals = [o for o in O if not rep.get(o["owner_id"], {"active": False})["active"]]
    with (OUT / "salesforce_opportunity_owner_update.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Id", "OwnerId"])
        for o in orphan_deals:
            w.writerow([o["opp_id"], res["owner"][o["account_id"]]])

    # 3. rules of engagement, replayed over the 90 days the old books were live
    eng = roe.Engine(A, R, O, before_owner)
    roe_stats = step("replay rules of engagement", lambda: eng.replay(d["events"]))
    rules = roe.load_rules()

    # 4. pipeline intelligence (SQL)
    con = duckdb.connect(str(DATA / "carve.duckdb"))
    pi = step("pipeline intelligence", lambda: pipeline_intel.analyse(con, O, R, str(today)))
    deals_by_acc: dict[str, list] = {}
    for x in pi["deals"]:
        deals_by_acc.setdefault(x["account_id"], []).append(x)

    # 5. moment briefs
    recent = {}
    for e in d["events"]:
        if e["type"] == "clay_signal" and e["account_id"] and (today - datetime.fromisoformat(e["ts"]).date()).days <= 30:
            recent.setdefault(e["account_id"], []).append(e["signal"])

    def make_briefs():
        out = []
        for kind, a, days in briefs.moments(A, today):
            o = res["owner"][a["account_id"]]
            f = briefs.facts(kind, a, days, rep[o]["name"], deals_by_acc.get(a["account_id"], []), recent.get(a["account_id"], []))
            b = briefs.write(f)
            out.append({"account_id": a["account_id"], "owner_id": o, "kind": kind, "days_until": days, "facts": f, **b,
                        "check": briefs.check(b, f)})
        with (OUT / "slack_briefs.jsonl").open("w") as fh:
            for b in out:
                fh.write(json.dumps(briefs.slack_blocks(b, b["owner_id"]), default=str) + "\n")
        return out
    bs = step("moment briefs", make_briefs)

    # 6. intake
    tri = step("intake triage", lambda: intake.triage(d["requests"]))

    report = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "today": str(today), "steps": steps,
        "seconds_total": round(time.perf_counter() - t0, 2),
        "org": {"accounts": len(A), "aes": sum(1 for r in R if r["role"] == "AE" and r["active"]), "sdrs": sum(1 for r in R if r["role"] == "SDR"),
                "departed": [r["rep_id"] for r in R if not r["active"]], "families": sum(1 for a in A if not a["parent_id"] and any(x["parent_id"] == a["account_id"] for x in A)),
                "events": len(d["events"]), "open_deals": len(O)},
        "books": {"before": {k: v for k, v in before.items() if not isinstance(v, dict)},
                  "after": {k: v for k, v in after.items() if not isinstance(v, dict)},
                  "moved": len(moved), "held_until_close": len(res["pending_owner"]), "by_code": dict(Counter(res["code"].values())),
                  "customers_with_eligible_owner_kept": _kept_customers(A, R, res, rep),
                  "departure": {"rep": leaving, "accounts_moved": dep_moved, "full_recarve_would_move": len(moved)},
                  "orphan_deals_reassigned": len(orphan_deals)},
        "roe": roe_stats, "pipeline": {k: v for k, v in pi.items() if k not in ("deals", "coverage")},
        "briefs": {"total": len(bs), "by_kind": dict(Counter(b["kind"] for b in bs)), "by_writer": dict(Counter(b["writer"].split(" (")[0] for b in bs)),
                   "failed_check": sum(1 for b in bs if b["check"])},
        "intake": {k: v for k, v in tri.items() if k != "requests"},
    }
    con.execute("create table if not exists runs (run_at varchar, seconds double, report json)")
    con.execute("insert into runs values (?, ?, ?)", [report["run_at"], report["seconds_total"], json.dumps(report)])
    runs = [{"run_at": r[0], "seconds": r[1]} for r in con.execute("select run_at, seconds from runs order by run_at").fetchall()]
    con.close()

    snapshot = {"report": report, "runs": runs, "rules": rules,
                "reps": [{**r, "before_potential": before["potential_per_rep"].get(r["rep_id"]), "after_potential": after["potential_per_rep"].get(r["rep_id"]),
                          "before_accounts": before["accounts_per_rep"].get(r["rep_id"]), "after_accounts": after["accounts_per_rep"].get(r["rep_id"]),
                          "before_any": sum(1 for v in before_owner.values() if v == r["rep_id"])} for r in R],
                "accounts": [{"id": a["account_id"], "n": a["name"], "seg": a["segment"], "reg": a["region"], "emp": a["employees"],
                              "pot": a["potential_usd"], "arr": a["arr_usd"], "cust": a["is_customer"], "par": a["parent_id"],
                              "from": a["owner_id"], "to": res["owner"][a["account_id"]], "next": res["pending_owner"].get(a["account_id"]),
                              "code": res["code"][a["account_id"]], "why": res["reason"][a["account_id"]]} for a in A],
                "decisions": eng.rows(), "coverage": pi["coverage"],
                "deals": [{k: v for k, v in x.items()} for x in pi["deals"]],
                "briefs": [{k: b[k] for k in ("account_id", "owner_id", "kind", "days_until", "headline", "bullets", "next_step", "writer")} | {"name": b["facts"]["account"]} for b in bs],
                "intake": tri["requests"]}
    (ROOT / "console").mkdir(exist_ok=True)
    (ROOT / "console" / "snapshot.js").write_text("window.__SNAPSHOT__ = " + json.dumps(snapshot, default=str, separators=(",", ":")) + ";\n")
    return report


def _kept_customers(A, R, res, rep) -> dict:
    by_id = {a["account_id"]: a for a in A}

    def head(a):
        while a["parent_id"]:
            a = by_id[a["parent_id"]]
        return a

    elig = [a for a in A if a["is_customer"] and a["owner_id"] and rep[a["owner_id"]]["active"]
            and rep[a["owner_id"]]["segment"] == head(a)["segment"] and rep[a["owner_id"]]["region"] == head(a)["region"]]
    kept = sum(1 for a in elig if res["owner"][a["account_id"]] == a["owner_id"])
    return {"kept": kept, "of": len(elig)}


def main() -> None:
    ap = argparse.ArgumentParser(prog="carve")
    ap.add_argument("command", choices=["demo", "run"], help="demo: regenerate the org and run everything; run: reuse it")
    a = ap.parse_args()
    print("carve")
    r = run(fresh=a.command == "demo")
    b = r["books"]
    print(json.dumps({"books": {"potential_spread_cv": [b["before"]["potential_cv"], b["after"]["potential_cv"]],
                                "families_split": [b["before"]["families_split"], b["after"]["families_split"]],
                                "orphaned": [b["before"]["unowned_or_orphaned"], b["after"]["unowned_or_orphaned"]],
                                "moved": b["moved"], "customers_kept": b["customers_with_eligible_owner_kept"]},
                      "roe": {k: r["roe"][k] for k in ("events", "claims_rejected", "opps_reassigned", "lapsed_reclaimed", "to_manager")},
                      "pipeline": r["pipeline"], "briefs": r["briefs"], "intake": r["intake"], "seconds": r["seconds_total"]}, indent=1))


if __name__ == "__main__":
    main()
