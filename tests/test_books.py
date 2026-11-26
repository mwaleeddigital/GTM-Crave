from collections import defaultdict
from datetime import date

import pytest

from carve import books, sim


@pytest.fixture(scope="module")
def org():
    sim.build()
    d = sim.load()
    today = date.fromisoformat(d["meta"]["today"])
    return d, today, books.carve(d["accounts"], d["reps"], d["opps"], today)


def head(by_id, a):
    while a["parent_id"]:
        a = by_id[a["parent_id"]]
    return a


def test_every_account_has_an_active_owner(org):
    d, _, res = org
    active = {r["rep_id"] for r in d["reps"] if r["active"] and r["role"] == "AE"}
    assert all(res["owner"][a["account_id"]] in active for a in d["accounts"])


def test_families_are_never_split(org):
    d, _, res = org
    by_id = {a["account_id"]: a for a in d["accounts"]}
    owners = defaultdict(set)
    for a in d["accounts"]:  # a family with an open deal waits; its future owner is still one rep
        owners[head(by_id, a)["account_id"]].add(res["pending_owner"].get(a["account_id"]) or res["owner"][a["account_id"]])
    assert all(len(v) == 1 for v in owners.values())


def test_owner_matches_family_segment_and_region_unless_a_deal_is_in_flight(org):
    d, _, res = org
    by_id, rep = {a["account_id"]: a for a in d["accounts"]}, {r["rep_id"]: r for r in d["reps"]}
    for a in d["accounts"]:
        if a["account_id"] in res["pending_owner"]:
            nxt = rep[res["pending_owner"][a["account_id"]]]
            assert (nxt["segment"], nxt["region"]) == (head(by_id, a)["segment"], head(by_id, a)["region"])
            continue
        o = rep[res["owner"][a["account_id"]]]
        assert (o["segment"], o["region"]) == (head(by_id, a)["segment"], head(by_id, a)["region"])


def test_customers_with_an_eligible_owner_stay_put(org):
    d, _, res = org
    by_id, rep = {a["account_id"]: a for a in d["accounts"]}, {r["rep_id"]: r for r in d["reps"]}
    for a in d["accounts"]:
        o = a["owner_id"]
        if a["is_customer"] and o and rep[o]["active"] and (rep[o]["segment"], rep[o]["region"]) == (head(by_id, a)["segment"], head(by_id, a)["region"]):
            assert res["owner"][a["account_id"]] == o


def test_balance_improves(org):
    d, today, res = org
    before = books.book_health(d["accounts"], d["reps"], d["opps"], {a["account_id"]: a["owner_id"] for a in d["accounts"]}, today)
    after = books.book_health(d["accounts"], d["reps"], d["opps"], res["owner"], today, pending=res["pending_owner"])
    assert after["potential_cv"] < before["potential_cv"] / 2
    assert after["families_split"] == 0 and after["unowned_or_orphaned"] == 0


def test_departure_moves_only_the_leaving_reps_book(org):
    d, _, res = org
    leaving = next(r["rep_id"] for r in d["reps"] if r["active"] and r["segment"] == "Mid-market")
    new, pend = books.reassign_departure(d["accounts"], d["reps"], res["owner"], leaving, res["pending_owner"])
    changed = {k for k in new if new[k] != res["owner"][k]}
    assert changed == {k for k, v in res["owner"].items() if v == leaving}
    assert leaving not in new.values() and leaving not in pend.values()
    by_id = {a["account_id"]: a for a in d["accounts"]}
    owners = defaultdict(set)
    for a in d["accounts"]:
        owners[head(by_id, a)["account_id"]].add(pend.get(a["account_id"]) or new[a["account_id"]])
    assert all(len(v) == 1 for v in owners.values())  # the hand-off splits no family
