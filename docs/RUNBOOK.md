# Runbook

## A rep says they lost an account they were working
1. Look the account up on the console's Rules of engagement page, or `GET /accounts/{id}/owner`.
2. The last decision names the rule and the reason. If the rule did what the file says, the answer is the rule;
   take any disagreement to the rule's owner as a change to `config/roe.yaml`.
3. If the rule misfired (for example, a touch that was never logged), fix the data, then re-run the event.

## Two reps claimed the same account
Claims within the tie window go to a manager and the first claim is undone. The manager sets the owner in Salesforce;
the next event for that account sees the new owner and the active-owner rule protects it.

## A rep leaves
Run the departure hand-off (`books.reassign_departure`). Only their families move, each to the peer in the same
segment and region carrying the least potential. Their open deals move with the accounts.

## Annual re-carve
`make demo` on real exports produces `data/out/salesforce_account_owner_update.csv`. Review it with sales
leadership on the Books page before loading it. Deals in flight are held with their current rep and move on close.

## Clay webhook is failing
- 401: the signature does not match `CLAY_WEBHOOK_SECRET`. Check the secret in the Clay HTTP action.
- 200 but nothing in the Clay table: `CLAY_TABLE_WEBHOOK_URL` is unset, so rows go to `data/out/clay_table_rows.jsonl`.
