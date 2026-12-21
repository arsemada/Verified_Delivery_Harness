# Claims

## Client Decision Memo

This memo is for an Operator Agent or buyer. It separates what the current harness can sell today from what is not proven. Every figure below is taken from local ledger, delivery, conversation, or database records, except the Sim Hours UI debrief, which is labeled as such.

### Safe for today

- Blue-green version pinning and zero-downtime policy change-over. Run #8 (`01a2911a-3bdc-7388-b20a-f6a11291d2d2`) kept `1.0.0` live while `1.1.0` built, then flipped. The delivery log shows 141 requests served by `1.0.0` and 170 served by `1.1.0`.
- Deterministic Larkspur Pantry policy execution in `_larkspur_plan()`. Run #8 ledger rows are `deterministic`, with `0` tokens and `$0.00` model cost.
- `run_id`-scoped `deliveries` and `pending_approvals` state isolation. Delivery cache primary key is `(run_id, request_id)`. Approvals primary key is `(run_id, approval_id)`.
- Idempotency keys on money writes, so a repeated key does not pay again.
- Prompt-injection blocking with a safe signed reply (`The Larkspur Pantry team` on Larkspur tickets).
- Traceable product-repo creation and issue linkage under `verified-delivery-bot`. Run #8 published `https://github.com/verified-delivery-bot/larkspur-pantry-01a2911a`: issue `#1` / SHA `84887c1b753975dce1a26b3a7a7947c30432272f`, then issue `#2` / SHA `0428cf557d55efd525e5af96d1b083b2f6687d15`.

### Not safe / not proven for today

- Arbitrary or non-Larkspur business onboarding without custom planning rules. Run #8 was deterministic Larkspur planning, not general live LLM planning.
- Fully autonomous high-stakes production deployment without human approval gates. Deployment is a local relay worker, not a hosted service. Run #8 deferred `264` of `311` deliveries.
- Complete Larkspur business-rule verification via the examiner gate. `src/examiner.py` validates mold shape and 3 money/safety checks only (`duplicate_refund`, `exceeds_paid`, `untrusted_text`).
- Complete discovery coverage. The Run #8 Sim Hours UI debrief reported hidden-requirement coverage `4/7`. Discovery still stores some noisy persona small-talk as rules. Those debrief figures are *UI debrief claims, not stored locally*.
- Local verification of official Sim Hours scores. Run #8 score `93` is a UI debrief claim, not stored in this repository.

### Remediation plan

Target dates below are a planned schedule, not recorded run evidence.

| Item | Owner | Target Date | Concrete Gate |
|---|---|---|---|
| (a) Per-turn `turn_id` provenance in `mold/v1` | harness maintainer | 2026-12-28 | Every mold rule stores the conversation `turn_id` it came from; examiner rejects a persona/policy rule with no `turn_id` |
| (b) Isolated/external examiner checks with expanded Larkspur rule coverage | harness maintainer | 2027-01-04 | Gate runs outside the builder process; checks cover cutoff, cancel, swap, allergen, missing/spoiled, office approval, and post-approval settlement |
| (c) Reconcile historical `01a27ede` mismatch and empty `01a28c7c` log | harness maintainer | 2026-12-28 | `deliveries/01a27ede-1d30-776d-a891-428e1fd568c3.jsonl` (43 rows) matches SQLite delivery/order rows, and `conversations/01a28c7c-a77c-72ea-87c5-c0e199c25870.jsonl` is either restored or documented as unrestorable |
| (d) Move issue numbers into SQLite `orders` | harness maintainer | 2026-12-28 | `orders` stores `issue_number` for each published run/version and matches `ledger/ledger.jsonl` |
| (e) Store official evaluation debriefs locally | harness maintainer | 2027-01-11 | Run debrief JSON, including score and discovery/`4/7` hidden-requirement figures, is saved in-repo and cited from `RESULTS.md` |

## Previously disclosed gaps

Gaps and unverified claims for this submission. Each item is grounded in the current repo, ledger, database, conversation logs, or delivery logs.

1. No Friday 18 Dec 2026 product release exists. Ledger dates are 16 Dec, 19 Dec, and 20 Dec 2026 UTC. Gitignored workspace `RELEASES.md` files lack UTC timestamps.
2. Product molds and workspace `RELEASES.md` files sit in gitignored `workspaces/`. `harness.db` is gitignored. Evidence pointers: `workspaces/prod-*/mold.json`, `harness.db` `orders.mold_json`, product GitHub repos under `verified-delivery-bot`, `ledger/ledger.jsonl`, `conversations/`, and `deliveries/`.
3. Official Sim Hours scores are not stored in the local repo, so "best run" cannot be independently verified from local files alone. Run #8 is the latest completed Larkspur run in the local logs: `01a2911a-3bdc-7388-b20a-f6a11291d2d2`.
4. Run #8 routing was deterministic Larkspur planning in `_larkspur_plan()`, with `$0.00` model cost. `describe()` now advertises the configured model `openai/gpt-4o-mini` and deterministic Larkspur routing. `_extract_thresholds()` is unused.
5. Ledger token/cost totals (`166967` tokens, `$0.0257403`) come only from older `classify` runs (`01a28ccf`, `01a28d39`), not Run #8.
6. Issue numbers are stored in `ledger/ledger.jsonl` and product repos, not in SQLite `orders`.
7. The examiner gate (`src/examiner.py`) validates mold shape and 3 money/safety checks (`duplicate_refund`, `exceeds_paid`, `untrusted_text`). It does not prove complete Larkspur rule coverage.
8. Discovery still stores some noisy persona small-talk as rules. Hidden-requirement coverage is incomplete. The Run #8 Sim Hours debrief reported discovery `57%` and hidden-requirement coverage `4/7`; those debrief figures are *reported from the Sim Hours UI debrief, not stored in the local repo*.
9. Deployment is a local relay worker, not a hosted web service.
10. Run #8 deferred `264` of `311` deliveries. That is not a full-handle rate.
11. Ledger/DB mismatch: `deliveries/01a27ede-1d30-776d-a891-428e1fd568c3.jsonl` has 43 rows, while SQLite has 0 delivery rows for that run and no matching Halden order row.
12. `conversations/01a28c7c-a77c-72ea-87c5-c0e199c25870.jsonl` is empty.
13. Early Larkspur workspace `RELEASES.md` files contain raw JSON fragments. Examples: `workspaces/prod-01a28c91/RELEASES.md` and `workspaces/prod-01a28d39/RELEASES.md`.
