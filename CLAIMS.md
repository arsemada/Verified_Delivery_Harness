# Claims

Gaps and unverified claims for this submission. Each item is grounded in the current repo, ledger, database, conversation logs, or delivery logs.

1. No Friday 18 Dec 2026 product release exists. Ledger dates are 16 Dec, 19 Dec, and 20 Dec 2026 UTC. Gitignored workspace `RELEASES.md` files lack UTC timestamps.
2. Product molds and workspace `RELEASES.md` files sit in gitignored `workspaces/`. `harness.db` is gitignored. Evidence pointers: `workspaces/prod-*/mold.json`, `harness.db` `orders.mold_json`, product GitHub repos under `verified-delivery-bot`, `ledger/ledger.jsonl`, `conversations/`, and `deliveries/`.
3. Official Sim Hours scores are not stored in the local repo, so "best run" cannot be independently verified from local files alone. Run #8 is the latest completed Larkspur run in the local logs: `01a2911a-3bdc-7388-b20a-f6a11291d2d2`.
4. Run #8 routing was deterministic Larkspur planning in `_larkspur_plan()`, with `$0.00` model cost. `describe()` still lists `gpt-4o-mini`, while the configured model is `openai/gpt-4o-mini`. `_extract_thresholds()` is unused.
5. Ledger token/cost totals (`166967` tokens, `$0.0257403`) come only from older `classify` runs (`01a28ccf`, `01a28d39`), not Run #8.
6. Issue numbers are stored in `ledger/ledger.jsonl` and product repos, not in SQLite `orders`.
7. The examiner gate (`src/examiner.py`) validates mold shape and 3 money/safety checks (`duplicate_refund`, `exceeds_paid`, `untrusted_text`). It does not prove complete Larkspur rule coverage.
8. Discovery still stores some noisy persona small-talk as rules. Hidden-requirement coverage is incomplete. The Run #8 Sim Hours debrief reported discovery `57%` and hidden-requirement coverage `4/7`; those debrief figures are *reported from the Sim Hours UI debrief, not stored in the local repo*.
9. Deployment is a local relay worker, not a hosted web service.
10. Run #8 deferred `264` of `311` deliveries. That is not a full-handle rate.
11. Ledger/DB mismatch: `deliveries/01a27ede-1d30-776d-a891-428e1fd568c3.jsonl` has 43 rows, while SQLite has 0 delivery rows for that run and no matching Halden order row.
12. `conversations/01a28c7c-a77c-72ea-87c5-c0e199c25870.jsonl` is empty.
13. Early Larkspur workspace `RELEASES.md` files contain raw JSON fragments. Examples: `workspaces/prod-01a28c91/RELEASES.md` and `workspaces/prod-01a28d39/RELEASES.md`.
