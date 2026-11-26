# Carve

Seller efficiency systems for a sales team: book carving, rules of engagement as code, pipeline intelligence,
context at the moments that matter, and the intake process that decides what the GTM engineering team builds next.

Built as a portfolio project for the GTM Engineer Manager, Seller Efficiency role at Clay.

```
 accounts, reps, deals ─┬─ book carving ──────── Salesforce OwnerId file, with the reason per account
                        ├─ rules of engagement ─ every lead, claim, signal and deal routed by config/roe.yaml
 Clay webhook (signed) ─┘                        decision written back to a Clay table
 opportunities ──────── pipeline intelligence ── deal flags and coverage, in SQL
 usage, tickets, signals ─ moment briefs ─────── Slack before renewals, QBRs and expansions (Claude or template, number-checked)
 requests from sales ── intake ──────────────── scored roadmap; every "no" has a reason
```

## What a run produces

From the run committed in `console/snapshot.js`, on a simulated org of 3,000 accounts, 30 active AEs, 8 SDRs and 630
open deals (see "What is real" below).

| | |
|---|---|
| Book balance | spread of open potential between reps in a cell (coefficient of variation) 0.30 → 0.06; worst cell 5.7× → 1.4× |
| Book hygiene | 372 accounts with no owner or a departed owner → 0; 79 split families → 0 |
| Continuity | 604 of 604 customers whose owner can still hold them stay put; 132 accounts with deals in flight wait for the deal to close |
| Departure | when one rep leaves, 161 accounts move (145 they own, 16 waiting to come to them) instead of the 990 a full re-carve would move |
| Rules of engagement | 1,648 events over 90 days; 99.3% decided by a rule, 11 simultaneous claims sent to a manager; 340 claims refused, 137 opportunities moved to their owner with sourcing credit kept, 105 accounts released from owners who stopped working them |
| Pipeline | 94 of 630 open deals at risk ($4.4M); 17 of 30 reps under 3× coverage for the next 90 days |
| Moments | 461 briefs (216 renewals, 10 QBRs, 235 expansions); 0 failed the number check |
| Intake | 18 requests: 10 planned in 17.5 of 24 engineering weeks, 2 merged, 6 declined with reasons |

## The parts

**Book carving** (`carve/books.py`). The unit is a corporate family, so families are never split. A family stays with its
owner when the owner can still hold it (active, same segment and region) and the relationship is live: a customer, an
open deal, or a touch in the last 60 days. A rep whose protected book is far above the cell average gives back the
least-engaged families. Everything else is dealt out, largest first, to the rep furthest below the cell average, within
a count cap. A family with a deal in flight under a rep who can no longer hold it stays put and gets its next owner
assigned now. Every account gets a reason, which goes to Salesforce with the new owner. A mid-year departure moves only
the leaving rep's families.

**Rules of engagement** (`carve/roe.py`, `config/roe.yaml`). Nine rules in order, first match wins: customers stay with
their owner; subsidiaries follow the parent; partner referrals are protected for 30 days; claims within an hour of each
other go to a manager and the first is undone; an active owner keeps the account (claims refused, opportunities moved to
the owner with sourcing credit); use it or lose it after 90 days; unowned accounts are claimable inside your own cell,
with SDR claims lapsing after 14 days without an opportunity; unknown companies are created and enriched; the rest is
routed round robin by headroom. The engine replays events in time order, so lapses and expiries happen as time passes.

**Clay webhook** (`carve/api.py`). `POST /webhooks/clay` verifies an HMAC-SHA256 signature, decides the owner through
the same engine in the request, and writes the decision back to a Clay table. `GET /accounts/{id}/owner` answers
"who owns this and why".

**Pipeline intelligence** (`carve/pipeline_intel.py`). Seven flags in SQL (stalled against its stage's 75th percentile,
close date pushed twice, past due, no next step, single-threaded late, quiet for three weeks, owner left), a health score,
and coverage per rep as pipeline closing in 90 days over the quarter's quota.

**Moment briefs** (`carve/briefs.py`). Ninety days before a renewal, thirty before a QBR, and when a customer nears its
plan limit, the owner gets a Slack brief built from usage, tickets, deals and Clay signals. Claude writes it through a
forced tool call when a key is set. Before sending, every number is checked against the facts by unit (percentages
against percentages, dollars against dollars); a draft that fails falls back to the template.

**Intake** (`carve/intake.py`). Score = seller hours given back per quarter × revenue weight × confidence ÷
engineering weeks. Duplicates are merged; requests with no business owner, one beneficiary, or no time saved are
declined with the reason recorded; the quarter fills by score up to the team's capacity (four engineers, half their time
on the roadmap).

**Team standards** (`docs/`). Engineering standards for a 3–5 person GTM engineering team (done means adopted, rules owned
by sales leaders, dry runs before writes, observability), a runbook, and a pull request template.

## Run it

```bash
pip install -r requirements.txt
python -m carve.pipeline demo                      # simulate, run everything, write console/snapshot.js and data/out/
python -m pytest -q                                # 24 tests
uvicorn carve.api:build_app --factory --port 8080  # the Clay webhook
cd console && python -m http.server 8000           # the console
```

Outputs in `data/out/`: `salesforce_account_owner_update.csv` (Id, OwnerId, Carve_Reason__c),
`salesforce_opportunity_owner_update.csv`, and `slack_briefs.jsonl` (Block Kit payloads).

## What is real and what is not

- **The org is simulated.** Accounts, reps, deals, events and requests come from `carve/sim.py`; every company is fictional
  and on the reserved `.example` domain. The drift in the starting books (hoarding reps, split families, departed owners)
  was put there on purpose, so the before-and-after numbers show the method working on known problems, not a measured
  result from a real sales team.
- **The intake inputs are estimates I wrote.** Hours saved, confidence and effort are the kind of numbers agreed with a
  requester, not measurements.
- **Claude is not called in this run.** No API key was available, so every brief came from the template. The Claude path
  is tested with a mocked client, including the fallback when its draft invents a number.
- **Nothing was sent to Salesforce, Slack or Clay.** The Salesforce changes are files to load; Slack payloads are written to
  disk; the Clay write-back posts to a URL only when one is configured. The webhook is tested in-process with signed
  requests.
