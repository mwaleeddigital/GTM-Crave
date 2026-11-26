from carve import roe

REPS = [
    {"rep_id": "AE1", "role": "AE", "segment": "Commercial", "region": "EMEA", "active": True},
    {"rep_id": "AE2", "role": "AE", "segment": "Commercial", "region": "EMEA", "active": True},
    {"rep_id": "AE3", "role": "AE", "segment": "Enterprise", "region": "EMEA", "active": True},
    {"rep_id": "OLD", "role": "AE", "segment": "Commercial", "region": "EMEA", "active": False},
    {"rep_id": "SDR1", "role": "SDR", "segment": None, "region": "EMEA", "active": True},
    {"rep_id": "SDR2", "role": "SDR", "segment": None, "region": "EMEA", "active": True},
]


def acct(i, owner, touch="2026-09-01T00:00", customer=False, parent=None, seg="Commercial"):
    return {"account_id": i, "name": i, "segment": seg, "region": "EMEA", "is_customer": customer, "parent_id": parent,
            "owner_id": owner, "last_touch": touch, "potential_usd": 10_000}


def engine(accounts, opps=()):
    return roe.Engine(accounts, REPS, list(opps), {a["account_id"]: a["owner_id"] for a in accounts})


def ev(i, ts, typ, acc, by=None):
    return {"event_id": i, "ts": ts, "type": typ, "account_id": acc, "by": by}


def test_customer_claims_are_rejected():
    e = engine([acct("C", "AE1", customer=True)])
    d = e.handle(ev("1", "2026-09-10T09:00", "sdr_claim", "C", "SDR1"))
    assert (d.rule, d.outcome, d.to) == ("customer", "rejected", "AE1")


def test_opportunity_by_someone_else_moves_to_the_owner():
    e = engine([acct("X", "AE1")])
    d = e.handle(ev("1", "2026-09-10T09:00", "opp_created", "X", "AE2"))
    assert (d.rule, d.outcome, d.to) == ("active_owner", "reassigned", "AE1") and "sourcing credit to AE2" in d.why


def test_dormant_owner_loses_the_account_to_a_claim():
    e = engine([acct("X", "AE1", touch="2026-05-01T00:00")])
    d = e.handle(ev("1", "2026-09-10T09:00", "ae_claim", "X", "AE2"))
    assert (d.rule, d.outcome, d.to) == ("lapsed", "claimed", "AE2")


def test_ae_cannot_claim_outside_their_cell():
    e = engine([acct("X", None)])
    d = e.handle(ev("1", "2026-09-10T09:00", "ae_claim", "X", "AE3"))
    assert d.outcome == "rejected" and "covers Enterprise EMEA" in d.why


def test_simultaneous_claims_go_to_a_manager_and_undo_the_first():
    e = engine([acct("X", None)])
    assert e.handle(ev("1", "2026-09-10T09:00", "sdr_claim", "X", "SDR1")).outcome == "claimed"
    d = e.handle(ev("2", "2026-09-10T09:20", "sdr_claim", "X", "SDR2"))
    assert (d.rule, d.outcome) == ("tie", "to_manager") and e.owner["X"] is None


def test_sdr_claim_lapses_without_an_opportunity():
    e = engine([acct("X", None)])
    e.handle(ev("1", "2026-09-01T09:00", "sdr_claim", "X", "SDR1"))
    d = e.handle(ev("2", "2026-09-20T09:00", "inbound_lead", "X"))
    assert d.rule == "lapsed" and "expired" in d.why and d.to in ("AE1", "AE2")


def test_partner_referral_blocks_claims_for_30_days():
    e = engine([acct("X", "AE1", touch="2026-05-01T00:00")])
    e.handle(ev("1", "2026-09-01T09:00", "partner_referral", "X"))
    d = e.handle(ev("2", "2026-09-15T09:00", "sdr_claim", "X", "SDR1"))
    assert (d.rule, d.outcome) == ("partner_protection", "rejected")


def test_subsidiary_follows_the_parents_owner():
    e = engine([acct("P", "AE1"), acct("S", "AE2", parent="P")])
    d = e.handle(ev("1", "2026-09-10T09:00", "inbound_lead", "S"))
    assert (d.rule, d.to) == ("family", "AE1")


def test_departed_owner_customer_goes_to_next_rep():
    e = engine([acct("C", "OLD", customer=True)])
    d = e.handle(ev("1", "2026-09-10T09:00", "clay_signal", "C"))
    assert d.rule == "customer" and d.to in ("AE1", "AE2")


def test_unknown_company_is_created():
    e = engine([])
    d = e.handle({"event_id": "1", "ts": "2026-09-10T09:00", "type": "inbound_lead", "account_id": None, "email_domain": "new.example"})
    assert (d.rule, d.outcome) == ("new_company", "created")
