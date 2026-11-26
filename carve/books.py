"""Book carving: give every account one owner in its own segment and region, balance the potential each rep carries,
keep corporate families together, and move as few working relationships as possible.

The unit of assignment is a family (an ultimate parent and its subsidiaries), so a family can never be split.
A family stays with its current owner when that owner can still hold it (active, right segment and region) and the
relationship is live: a customer, an open opportunity, or a touch in the last `touch_days`. Everything else is
dealt out, largest potential first, to the eligible rep carrying the least potential against the cell's average.
A rep whose protected book alone is far above average gives back the least-engaged families first.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date


@dataclass
class Unit:
    key: str                      # the family's ultimate parent
    accounts: list[dict]
    segment: str
    region: str
    potential: int
    customer: bool
    open_opps: int
    last_touch_days: int
    owners: Counter = field(default_factory=Counter)

    @property
    def size(self) -> int:
        return len(self.accounts)


def units_of(accounts: list[dict], opps: list[dict], today: date) -> list[Unit]:
    by_id = {a["account_id"]: a for a in accounts}

    def top(a):
        while a["parent_id"]:
            a = by_id[a["parent_id"]]
        return a

    fam: dict[str, list[dict]] = defaultdict(list)
    for a in accounts:
        fam[top(a)["account_id"]].append(a)
    open_by = Counter(o["account_id"] for o in opps)
    out = []
    for k, members in fam.items():
        head = by_id[k]
        out.append(Unit(k, members, head["segment"], head["region"], sum(m["potential_usd"] for m in members),
                        any(m["is_customer"] for m in members), sum(open_by[m["account_id"]] for m in members),
                        min((today - date.fromisoformat(m["last_touch"])).days for m in members),
                        Counter(m["owner_id"] for m in members if m["owner_id"])))
    return out


def book_health(accounts: list[dict], reps: list[dict], opps: list[dict], owner: dict[str, str | None], today: date,
                touch_days: int = 90, pending: dict[str, str] | None = None) -> dict:
    """The numbers a sales leader would check on any carve, current or proposed."""
    rep = {r["rep_id"]: r for r in reps}
    aes = [r for r in reps if r["role"] == "AE" and r["active"]]
    by_id = {a["account_id"]: a for a in accounts}
    pot = Counter()
    count = Counter()
    for a in accounts:
        o = owner.get(a["account_id"])
        if o:
            pot[o] += a["potential_usd"]
            count[o] += 1
    cells = defaultdict(list)
    for r in aes:
        cells[(r["segment"], r["region"])].append(pot[r["rep_id"]])
    cv = [statistics.pstdev(v) / statistics.mean(v) for v in cells.values() if len(v) > 1 and statistics.mean(v)]
    open_acc = {o["account_id"] for o in opps}

    def top(a):
        while a["parent_id"]:
            a = by_id[a["parent_id"]]
        return a["account_id"]

    fam_owners = defaultdict(set)
    for a in accounts:
        # a family waiting on an open deal counts by its planned owner
        fam_owners[top(a)].add((pending or {}).get(a["account_id"]) or owner.get(a["account_id"]))
    multi = [k for k, v in fam_owners.items() if len(v) > 1]
    mis = orphan = dormant = 0
    for a in accounts:
        o = owner.get(a["account_id"])
        if not o or not rep[o]["active"]:
            orphan += 1
            continue
        head = by_id[top(a)]  # a subsidiary is judged by its family's segment and region
        if rep[o]["segment"] != head["segment"] or rep[o]["region"] != head["region"]:
            mis += 1
        if (not a["is_customer"] and a["account_id"] not in open_acc
                and (today - date.fromisoformat(a["last_touch"])).days > touch_days):
            dormant += 1
    spread = [max(v) / max(min(v), 1) for v in cells.values() if len(v) > 1]
    return {"potential_cv": round(statistics.mean(cv), 3) if cv else 0.0,
            "worst_cell_max_to_min": round(max(spread), 1),
            "unowned_or_orphaned": orphan, "wrong_segment_or_region": mis, "families_split": len(multi),
            "dormant_owned": dormant, "accounts_per_rep": {r["rep_id"]: count[r["rep_id"]] for r in aes},
            "potential_per_rep": {r["rep_id"]: pot[r["rep_id"]] for r in aes}}


def carve(accounts: list[dict], reps: list[dict], opps: list[dict], today: date, touch_days: int = 60,
          protect_cap: float = 1.35) -> dict:
    rep = {r["rep_id"]: r for r in reps}
    aes = [r for r in reps if r["role"] == "AE" and r["active"]]
    cell_reps: dict[tuple, list[str]] = defaultdict(list)
    for r in aes:
        cell_reps[(r["segment"], r["region"])].append(r["rep_id"])
    units = units_of(accounts, opps, today)
    cell_units: dict[tuple, list[Unit]] = defaultdict(list)
    for u in units:
        cell_units[(u.segment, u.region)].append(u)

    assign: dict[str, str] = {}      # unit key -> rep
    why: dict[str, str] = {}
    held: dict[str, str] = {}        # unit key -> current rep, until its open deals close
    for cell, us in cell_units.items():
        ids = cell_reps[cell]
        total = sum(u.potential for u in us)
        target = total / len(ids)
        cap_n = math.ceil(sum(u.size for u in us) / len(ids) * 1.2)
        load, n = Counter(), Counter()

        # 1. keep live relationships with an owner who can still hold them
        kept: dict[str, list[Unit]] = defaultdict(list)
        for u in us:
            cur = u.owners.most_common(1)[0][0] if u.owners else None
            if u.open_opps and cur and rep[cur]["active"] and cur not in ids:
                held[u.key] = cur  # a deal in flight stays with its rep; the family moves when it closes
                continue
            cand = [o for o, _ in u.owners.most_common() if o in ids]
            live = u.customer or u.open_opps or u.last_touch_days <= touch_days
            if cand and live:
                kept[cand[0]].append(u)
        for r, lst in kept.items():
            # a protected book far above average gives back its least-engaged families
            lst.sort(key=lambda u: (u.customer, u.open_opps > 0, -u.last_touch_days, u.potential), reverse=True)
            for u in lst:
                if load[r] + u.potential > protect_cap * target and not (u.customer or u.open_opps) and load[r] > 0:
                    continue
                assign[u.key], load[r], n[r] = r, load[r] + u.potential, n[r] + u.size
                why[u.key] = ("kept: customer relationship" if u.customer else "kept: open opportunity" if u.open_opps
                              else f"kept: touched in the last {touch_days} days")

        # 2. deal out the rest, largest first, to whoever is furthest below the cell average
        rest = sorted((u for u in us if u.key not in assign and u.key not in held), key=lambda u: -u.potential)
        for u in rest:
            ok = [r for r in ids if n[r] + u.size <= cap_n] or ids
            r = min(ok, key=lambda r: (load[r] / target if target else n[r], n[r]))
            assign[u.key], load[r], n[r] = r, load[r] + u.potential, n[r] + u.size
            prev = [o for o in u.owners if o]
            if not prev:
                why[u.key] = "assigned: had no owner"
            elif all(not rep[o]["active"] for o in prev):
                why[u.key] = "moved: owner left the company"
            elif not any(o in ids for o in prev):
                o = prev[0]
                why[u.key] = f"moved: owner covers {rep[o]['segment']} {rep[o]['region']}, account is {u.segment} {u.region}"
            elif len(u.owners) > 1:
                why[u.key] = "moved: family brought under one owner"
            elif u.owners.most_common(1)[0][0] == r:
                why[u.key] = "kept: rebalanced back to the same owner"
            else:
                why[u.key] = f"moved: no touch in {u.last_touch_days} days, rebalanced"

        # 3. held families get their future owner now, so the hand-off is planned, not improvised
        for u in sorted((u for u in us if u.key in held), key=lambda u: -u.potential):
            r = min(ids, key=lambda r: (load[r] / target if target else n[r], n[r]))
            assign[u.key], load[r], n[r] = r, load[r] + u.potential, n[r] + u.size
            why[u.key] = "held: open deal stays with its rep, moves when it closes"

    owner, reason, code, pending = {}, {}, {}, {}
    for u in units:
        for a in u.accounts:
            r = why[u.key]
            if u.key in held:  # nothing moves while the deal is open; each account keeps its own active owner
                cur = a["owner_id"] if a["owner_id"] and rep[a["owner_id"]]["active"] else held[u.key]
                owner[a["account_id"]], pending[a["account_id"]] = cur, assign[u.key]
            else:
                owner[a["account_id"]] = assign[u.key]
                if r.startswith("kept") and a["owner_id"] != assign[u.key]:
                    r = "moved: family follows its parent's owner"
            reason[a["account_id"]] = r
            code[a["account_id"]] = _code(r)
    return {"owner": owner, "pending_owner": pending, "reason": reason, "code": code, "units": len(units)}


def _code(r: str) -> str:
    for prefix, c in (("kept: customer", "kept_customer"), ("kept: open", "kept_open_deal"), ("kept: touched", "kept_recent"),
                      ("kept: rebalanced", "kept_rebalanced"), ("held:", "held_open_deal"), ("assigned:", "assigned_unowned"),
                      ("moved: owner left", "moved_owner_left"), ("moved: owner covers", "moved_wrong_cell"),
                      ("moved: family", "moved_family"), ("moved: no touch", "moved_dormant")):
        if r.startswith(prefix):
            return c
    return "other"


def reassign_departure(accounts: list[dict], reps: list[dict], owner: dict[str, str], leaving: str,
                       pending: dict[str, str] | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Mid-year: one rep leaves. Only their families move, each to the eligible peer with the least potential, including
    families that were waiting to come to them once a deal closes. Everyone else's book is untouched."""
    pending = dict(pending or {})
    rep = {r["rep_id"]: r for r in reps}
    peers = [r["rep_id"] for r in reps if r["role"] == "AE" and r["active"] and r["rep_id"] != leaving
             and r["segment"] == rep[leaving]["segment"] and r["region"] == rep[leaving]["region"]]
    if not peers:  # last rep in the cell: widen to the segment
        peers = [r["rep_id"] for r in reps if r["role"] == "AE" and r["active"] and r["rep_id"] != leaving
                 and r["segment"] == rep[leaving]["segment"]]
    load = Counter()
    for a in accounts:
        if owner[a["account_id"]] in peers:
            load[owner[a["account_id"]]] += a["potential_usd"]
    by_id = {a["account_id"]: a for a in accounts}

    def top(a):
        while a["parent_id"]:
            a = by_id[a["parent_id"]]
        return a["account_id"]

    fam, waiting = defaultdict(list), defaultdict(list)
    for a in accounts:
        if owner[a["account_id"]] == leaving:
            fam[top(a)].append(a)
        if pending.get(a["account_id"]) == leaving:
            waiting[top(a)].append(a)
    new = dict(owner)
    for k, members in sorted(fam.items(), key=lambda kv: -sum(m["potential_usd"] for m in kv[1])):
        r = min(peers, key=lambda p: load[p])
        for m in members:
            new[m["account_id"]] = r
            load[r] += m["potential_usd"]
    for k, members in waiting.items():
        r = min(peers, key=lambda p: load[p])
        for m in members:
            pending[m["account_id"]] = r
            load[r] += m["potential_usd"]
    return new, pending
