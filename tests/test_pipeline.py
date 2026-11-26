import csv

from carve import pipeline


def test_full_run():
    r = pipeline.run(fresh=True)
    b = r["books"]
    assert b["after"]["families_split"] == 0 and b["after"]["unowned_or_orphaned"] == 0
    assert b["customers_with_eligible_owner_kept"]["kept"] == b["customers_with_eligible_owner_kept"]["of"]
    assert b["departure"]["accounts_moved"] < b["moved"]
    assert r["roe"]["events"] == r["org"]["events"] and r["roe"]["decided_by_rule_pct"] > 0.98
    assert r["briefs"]["failed_check"] == 0
    rows = list(csv.DictReader(open(pipeline.OUT / "salesforce_account_owner_update.csv")))
    assert len(rows) == b["moved"] and set(rows[0]) == {"Id", "OwnerId", "Carve_Reason__c"}
