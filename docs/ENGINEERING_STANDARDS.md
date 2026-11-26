# Engineering standards for the Seller Efficiency team

How a team of three to five GTM engineers keeps revenue systems trustworthy while shipping every week.

## What "done" means
- A named business owner signed off on the outcome, not just the build.
- Tests cover the rule or calculation that changed. A routing or ownership change has a test with a hand-built
  scenario (see `tests/test_roe.py`), because those bugs cost reps money and trust.
- The change is visible somewhere a seller or manager looks: the console, a Slack message, a Salesforce field.
- Adoption is measured two weeks after launch. Tools nobody uses are retired, not maintained.

## Code review
- Every pull request uses the template in `.github/pull_request_template.md`.
- Changes to `config/roe.yaml` need the approval of the sales leader who owns the rule. Engineers implement rules
  of engagement; they do not decide them.
- Anything that writes to Salesforce or Clay ships behind a dry run first and is checked against its output file.
- Reviewers check the failure path as hard as the happy path: missing owner, departed rep, unknown domain, retries.

## Observability
- Each pipeline run records step timings, counts and outcomes (the `runs` table in `data/carve.duckdb`).
- Every routing decision stores the rule and the reason, so "why did I lose this account?" is answered by a lookup,
  not an investigation.
- Webhooks verify signatures and log what they received and decided.

## Governance
- Ownership changes carry their reason into Salesforce (`Carve_Reason__c`).
- AI-written text is checked before delivery: numbers must come from the facts, or the template is sent instead.
- Thresholds live in config files, not code, so a change is a reviewed diff with an owner.

## Growth paths
- From tasks to outcomes: an engineer first ships a scoped request, then owns a workflow end to end (intake to
  adoption), then owns a seller outcome (for example, speed to lead) across several systems.
- Each engineer owns one area of this repo and its on-call: books, rules of engagement, pipeline, or moments.
