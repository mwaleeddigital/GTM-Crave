"""Pipeline intelligence in SQL: which deals are stuck and why, and which reps need pipeline before the quarter does.

Flags are deliberately plain so a sales manager can argue with them: stalled (longer in its stage than three in four
deals there), slipped (close date pushed twice or more), past due, no next step, single-threaded late in the cycle,
quiet for three weeks, or owned by someone who has left.
"""

from __future__ import annotations

import duckdb

STAGE_PROB = {"Discovery": 0.1, "Evaluation": 0.25, "Proposal": 0.5, "Negotiation": 0.7, "Commit": 0.9}
FLAG_WEIGHT = {"stalled": 20, "slipped": 20, "past_due": 25, "no_next_step": 15, "single_threaded": 15, "quiet": 15,
               "owner_left": 30}

SQL = """
with o as (
  select o.*, p.prob,
         quantile_cont(days_in_stage, 0.75) over (partition by stage) as stage_p75
  from opps o join stage_prob p using (stage)
),
f as (
  select o.*,
    days_in_stage > stage_p75                                         as stalled,
    close_date_pushes >= 2                                            as slipped,
    cast(close_date as date) < cast($today as date)                               as past_due,
    next_step is null                                                 as no_next_step,
    contacts_engaged = 1 and stage in ('Proposal', 'Negotiation', 'Commit') as single_threaded,
    date_diff('day', cast(last_activity as date), cast($today as date)) > 21        as quiet,
    not coalesce(r.active, false)                                     as owner_left
  from o left join reps r on r.rep_id = o.owner_id
)
select *,
  greatest(0, 100 - (case when stalled then {stalled} else 0 end) - (case when slipped then {slipped} else 0 end)
              - (case when past_due then {past_due} else 0 end) - (case when no_next_step then {no_next_step} else 0 end)
              - (case when single_threaded then {single_threaded} else 0 end) - (case when quiet then {quiet} else 0 end)
              - (case when owner_left then {owner_left} else 0 end)) as health
from f
""".format(**FLAG_WEIGHT)


def analyse(con: duckdb.DuckDBPyConnection, opps: list[dict], reps: list[dict], today: str) -> dict:
    con.execute("create or replace table stage_prob (stage varchar, prob double)")
    con.executemany("insert into stage_prob values (?, ?)", list(STAGE_PROB.items()))
    con.execute("create or replace table opps as select * from read_json_auto(?)", [_tmp(opps)])
    con.execute("create or replace table reps as select * from read_json_auto(?)", [_tmp(reps)])
    con.execute(f"create or replace table deal_health as {SQL}", {"today": today})
    deals = _rows(con, """select opp_id, account_id, owner_id, type, stage, amount_usd, close_date, health,
                                 stalled, slipped, past_due, no_next_step, single_threaded, quiet, owner_left
                          from deal_health order by health, amount_usd desc""")
    coverage = _rows(con, """
        select r.rep_id, r.name, r.segment, r.region, r.quota_usd / 4 as quarter_quota,
               coalesce(sum(d.amount_usd) filter (where cast(d.close_date as date) <= cast($today as date) + interval 90 day), 0) as pipeline_90d,
               coalesce(sum(d.amount_usd * d.prob) filter (where cast(d.close_date as date) <= cast($today as date) + interval 90 day), 0) as weighted_90d,
               count(d.opp_id) filter (where d.health < 60) as at_risk_deals
        from reps r left join deal_health d on d.owner_id = r.rep_id
        where r.role = 'AE' and r.active
        group by r.rep_id, r.name, r.segment, r.region, r.quota_usd order by weighted_90d / quarter_quota""", {"today": today})
    for c in coverage:
        c["coverage"] = round(c["pipeline_90d"] / c["quarter_quota"], 2)
    flags = {k: sum(1 for d in deals if d[k]) for k in FLAG_WEIGHT}
    at_risk = [d for d in deals if d["health"] < 60]
    return {"deals": deals, "coverage": coverage, "flags": flags, "open_deals": len(deals),
            "at_risk": len(at_risk), "at_risk_usd": sum(d["amount_usd"] for d in at_risk),
            "open_usd": sum(d["amount_usd"] for d in deals),
            "reps_under_3x": sum(1 for c in coverage if c["coverage"] < 3)}


def _rows(con, sql, params=None):
    cur = con.execute(sql, params or {})
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _tmp(rows: list[dict]) -> str:
    import json, tempfile
    fd, path = tempfile.mkstemp(suffix=".json")
    with open(fd, "w") as fh:
        json.dump(rows, fh, default=str)
    return path
