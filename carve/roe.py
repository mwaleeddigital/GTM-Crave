"""Rules of engagement as code: every inbound lead, claim, signal, referral and opportunity gets one owner by a rule
anyone can read in config/roe.yaml, with the rule and the reason written down.

The engine is a replay: it walks events in time order over a starting book and keeps state (owners, last touch,
claims, partner protection), so "use it or lose it" and claim expiry happen as time passes, not in a batch.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Decision:
    event_id: str
    ts: str
    type: str
    account_id: str | None
    rule: str
    outcome: str            # routed | kept | claimed | rejected | reassigned | lapsed | to_manager | created
    to: str | None
    prior_owner: str | None
    by: str | None
    why: str


def load_rules(path: Path | None = None) -> dict:
    return yaml.safe_load((path or ROOT / "config" / "roe.yaml").read_text())


class Engine:
    def __init__(self, accounts: list[dict], reps: list[dict], opps: list[dict], owner: dict[str, str | None],
                 rules: dict | None = None):
        self.cfg = rules or load_rules()
        s = self.cfg["settings"]
        self.dormant = timedelta(days=s["dormant_days"])
        self.sdr_days = timedelta(days=s["sdr_claim_days"])
        self.partner_days = timedelta(days=s["partner_protect_days"])
        self.tie = timedelta(minutes=s["tie_window_minutes"])
        self.order = [r["id"] for r in self.cfg["rules"]]
        self.applies = {r["id"]: set(r["applies_to"]) for r in self.cfg["rules"]}
        self.acc = {a["account_id"]: dict(a) for a in accounts}
        self.rep = {r["rep_id"]: r for r in reps}
        self.owner = dict(owner)
        self.touch = {a["account_id"]: datetime.fromisoformat(a["last_touch"]) for a in accounts}
        self.open_opp = Counter(o["account_id"] for o in opps)
        self.claim: dict[str, tuple[str, datetime]] = {}        # account -> (sdr, expires)
        self.partner_until: dict[str, datetime] = {}
        self.last_claim: dict[str, tuple[str, datetime]] = {}
        self.load = Counter()
        for a in accounts:
            if owner.get(a["account_id"]):
                self.load[owner[a["account_id"]]] += a["potential_usd"]
        self.rr_cursor = Counter()
        self.decisions: list[Decision] = []

    # ---------- helpers ----------
    def _active(self, rid):
        return bool(rid) and self.rep.get(rid, {}).get("active", False)

    def _top(self, aid):
        a = self.acc[aid]
        while a.get("parent_id"):
            a = self.acc[a["parent_id"]]
        return a["account_id"]

    def _live(self, aid, now):
        return self.open_opp[aid] > 0 or now - self.touch[aid] <= self.dormant

    def _cell_rep(self, aid):
        head = self.acc[self._top(aid)]
        ids = [r for r, v in self.rep.items() if v["role"] == "AE" and v["active"]
               and v["segment"] == head["segment"] and v["region"] == head["region"]]
        return min(ids, key=lambda r: (self.load[r], r)) if ids else None

    def _give(self, aid, rid, now):
        prev = self.owner.get(aid)
        if prev and prev != rid:
            self.load[prev] -= self.acc[aid]["potential_usd"]
        if rid and prev != rid:
            self.load[rid] += self.acc[aid]["potential_usd"]
        self.owner[aid] = rid
        self.touch[aid] = now

    # ---------- the rules; each returns a decision tuple or None ----------
    def r_customer(self, ev, aid, now):
        a = self.acc[aid]
        if not a["is_customer"]:
            return None
        o, by = self.owner.get(aid), ev.get("by")
        if self._active(o):
            self.touch[aid] = now
            if ev["type"] in ("sdr_claim", "ae_claim"):
                return ("kept" if by == o else "rejected", o, f"customer account, owned by {o}")
            if ev["type"] == "opp_created":
                self.open_opp[aid] += 1
                if by and by != o:
                    return ("reassigned", o, f"customer account: opportunity moved to the owner {o}; sourcing credit to {by}")
            return ("routed", o, f"customer account, owned by {o}")
        nxt = self._cell_rep(aid)
        self._give(aid, nxt, now)
        return ("routed", nxt, f"customer with {'no owner' if not o else 'an owner who left (' + o + ')'}; next rep in its cell")

    def r_family(self, ev, aid, now):
        top = self._top(aid)
        if top == aid:
            return None
        po = self.owner.get(top)
        if not self._active(po) or self.owner.get(aid) == po:
            return None
        self._give(aid, po, now)
        return ("routed" if ev["type"] not in ("sdr_claim", "ae_claim") else "rejected", po,
                f"subsidiary of {self.acc[top]['name']}, which {po} owns")

    def r_partner_protection(self, ev, aid, now):
        until = self.partner_until.get(aid)
        if until and now <= until:
            return ("rejected", self.owner.get(aid), f"partner-referred until {until.date()}")
        return None

    def r_active_owner(self, ev, aid, now):
        o = self.owner.get(aid)
        if not (self._active(o) and self._live(aid, now)):
            return None
        held = self.claim.get(aid)
        if held and held[0] == o and now > held[1] and not self.open_opp[aid]:
            return None  # an SDR claim that lapsed is handled by the lapsed rule
        by = ev.get("by")
        if ev["type"] in ("sdr_claim", "ae_claim"):
            if by == o:
                return ("kept", o, "already the owner")
            return ("rejected", o, f"{o} owns it and is working it")
        if ev["type"] == "opp_created" and by and by != o:
            self.open_opp[aid] += 1
            self.touch[aid] = now
            return ("reassigned", o, f"opportunity moved to the owner {o}; sourcing credit to {by}")
        if ev["type"] == "opp_created":
            self.open_opp[aid] += 1
        self.touch[aid] = now
        return ("routed", o, "active owner")

    def r_tie(self, ev, aid, now):
        prev = self.last_claim.get(aid)
        if prev and prev[0] != ev.get("by") and now - prev[1] <= self.tie:
            first, when, prior = prev
            self._give(aid, prior, now)          # undo the first claim; speed does not decide
            self.claim.pop(aid, None)
            self.last_claim.pop(aid, None)
            return ("to_manager", None, f"claimed by {first} and {ev.get('by')} {int((now - when).total_seconds() // 60)} minutes apart")
        return None

    def r_lapsed(self, ev, aid, now):
        o = self.owner.get(aid)
        if not o:
            return None
        if self._active(o) and self._live(aid, now):
            held = self.claim.get(aid)
            if not (held and held[0] == o and now > held[1] and not self.open_opp[aid]):
                return None
        why = (f"{o} left the company" if not self._active(o) else
               f"SDR claim by {o} expired without an opportunity" if self.claim.get(aid, ("",))[0] == o else
               f"{o} had not touched it in {(now - self.touch[aid]).days} days")
        by = ev.get("by")
        if ev["type"] in ("sdr_claim", "ae_claim", "opp_created") and by:
            if ev["type"] == "opp_created":
                self.open_opp[aid] += 1
            took = self._take(ev, aid, now, by, f"lapsed ({why}); taken by {by}")
            if took[0] != "rejected":
                return took
            why = f"{why}; {took[2]}"
        nxt = self._cell_rep(aid)
        self._give(aid, nxt, now)
        return ("lapsed", nxt, f"lapsed ({why}); routed round robin")

    def _take(self, ev, aid, now, by, why):
        r, head = self.rep[by], self.acc[self._top(aid)]
        if r["role"] == "AE" and (r["segment"] != head["segment"] or r["region"] != head["region"]):
            return ("rejected", self.owner.get(aid), f"{by} covers {r['segment']} {r['region']}; the account is {head['segment']} {head['region']}")
        prior = self.owner.get(aid)
        self._give(aid, by, now)
        if r["role"] == "SDR":
            self.claim[aid] = (by, now + self.sdr_days)
        if ev["type"] in ("sdr_claim", "ae_claim"):
            self.last_claim[aid] = (by, now, prior)
        return ("claimed", by, why)

    def r_unowned(self, ev, aid, now):
        if self.owner.get(aid):
            return None
        return self._take(ev, aid, now, ev["by"], "unowned; first valid claim")

    def r_route(self, ev, aid, now):
        nxt = self._cell_rep(aid)
        prior = self.owner.get(aid)
        self._give(aid, nxt, now)
        if ev["type"] == "opp_created":
            self.open_opp[aid] += 1
        return ("routed", nxt, "no owner; routed round robin in its segment and region" if not prior else "routed round robin")

    # ---------- driver ----------
    def handle(self, ev: dict) -> Decision:
        now = datetime.fromisoformat(ev["ts"])
        aid = ev.get("account_id")
        for aid_, (sdr, exp) in list(self.claim.items()):   # SDR claims that ran out
            if now > exp and self.open_opp[aid_]:
                self.claim.pop(aid_)
        if aid is None:
            d = Decision(ev["event_id"], ev["ts"], ev["type"], None, "new_company", "created", None, None, ev.get("by"),
                         f"unknown domain {ev.get('email_domain')}: account created, sent to Clay for enrichment, worked by the region's SDRs")
            self.decisions.append(d)
            return d
        prior = self.owner.get(aid)
        for rid in self.order:
            if ev["type"] not in self.applies[rid] or rid == "new_company":
                continue
            out = getattr(self, f"r_{rid}")(ev, aid, now)
            if out:
                outcome, to, why = out
                if ev["type"] == "partner_referral" and outcome in ("routed", "kept", "lapsed"):
                    self.partner_until[aid] = now + self.partner_days
                d = Decision(ev["event_id"], ev["ts"], ev["type"], aid, rid, outcome, to, prior, ev.get("by"), why)
                self.decisions.append(d)
                return d
        raise RuntimeError(f"no rule decided {ev}")

    def replay(self, events: list[dict]) -> dict:
        for ev in sorted(events, key=lambda e: e["ts"]):
            self.handle(ev)
        ds = self.decisions
        return {"events": len(ds), "by_rule": dict(Counter(d.rule for d in ds)),
                "by_outcome": dict(Counter(d.outcome for d in ds)),
                "claims_rejected": sum(1 for d in ds if d.type.endswith("claim") and d.outcome == "rejected"),
                "opps_reassigned": sum(1 for d in ds if d.outcome == "reassigned"),
                "lapsed_reclaimed": sum(1 for d in ds if d.rule == "lapsed"),
                "to_manager": sum(1 for d in ds if d.outcome == "to_manager"),
                "decided_by_rule_pct": round(1 - sum(1 for d in ds if d.outcome == "to_manager") / max(len(ds), 1), 4)}

    def rows(self) -> list[dict]:
        return [asdict(d) for d in self.decisions]
