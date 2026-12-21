# Design

This note describes the harness as implemented in `src/` and as recorded in `ledger/`, `conversations/`, `deliveries/`, `workspaces/`, and `harness.db`.

## Architecture and discovery

The worker in `src/main.py` accepts Factory Contract v1 calls. `submit_order` starts discovery and publish. `deliver` serves one live request.

Discovery asks the world's personas and policy pages, then writes a conversation log under `conversations/<run_id>.jsonl`. Run #8 (`01a2911a-3bdc-7388-b20a-f6a11291d2d2`) logged 20 questions across personas `aoife`, `declan`, `roisin`, and `tomas`.

The captured specification is `mold/v1`. Copies exist in three places:

- `workspaces/prod-*/mold.json` (local product checkout; `workspaces/` is gitignored)
- `harness.db` table `orders`, column `mold_json` (`harness.db` is gitignored)
- the published product GitHub repository under `verified-delivery-bot`

Run #8's live 1.1.0 mold in `harness.db` has `schema_version` `mold/v1`, 14 rules, 3 defaults, and 4 personas. Its conversation log path is `conversations/01a2911a-3bdc-7388-b20a-f6a11291d2d2.jsonl`.

## Build and traceability

Product repositories and issues are created in `src/git_manager.py` as `verified-delivery-bot`:

- `create_product_repo_and_release()` publishes a new product
- `push_change_order()` publishes a change onto the existing repo
- `_create_or_get_repo()` calls GitHub `POST /user/repos`
- `_create_issue()` opens the next issue on that repo

The commit message format is:

```text
feat: ... (closes #N, run: <run_id>)
```

`ledger/ledger.jsonl` stores the publish row with `run_id`, `issue_number`, `commit_sha`, and `repo_url`. `harness.db` `orders` stores `run_id`, `order_id`, `repo_url`, and `commit_sha`. Issue numbers are on the ledger and in the product repo, not in SQLite.

Run #8 trace:

- `1.0.0`: issue `#1`, run `01a2911a-3bdc-7388-b20a-f6a11291d2d2`, SHA `84887c1b753975dce1a26b3a7a7947c30432272f`, repo `https://github.com/verified-delivery-bot/larkspur-pantry-01a2911a`
- `1.1.0`: issue `#2`, same run, SHA `0428cf557d55efd525e5af96d1b083b2f6687d15`, same repo

## Checks and gate

Checks live in-process in `src/examiner.py` `run_gate()`. `src/harness.py` `_require_gate()` runs that gate before `mark_build_complete` and `report_change_live`. Each gate result is appended to `ledger/gate_results.jsonl`.

`ledger/gate_results.jsonl` has 15 rows: 14 passed and 1 failed. The failed row is run `01a28c2c-16bd-7323-bd0d-7b5be75bff40` at `2026-12-19T02:46:31.428277+00:00`, check `conversation_log`, detail `conversations/01a28c2c-16bd-7323-bd0d-7b5be75bff40.jsonl`.

Exact rule coverage:

- `schema_version`
- `schema_keys`
- `rule_sources`
- `rule_fields`
- `marked_defaults`
- `conversation_log`
- `money_checks_twice`
- `duplicate_refund`
- `exceeds_paid`
- `untrusted_text`

The gate does **not** cover Larkspur business-rule completeness. It does not check missing-item refunds, spoiled-item photo rules, office approval, packing cutoffs, or hidden-requirement coverage.

### Gate Isolation & Coverage

**Where checks live.** Checks run in-process in `src/examiner.py` `run_gate()`. `src/harness.py` `_require_gate()` enforces that gate before `mark_build_complete` or `report_change_live`. Each result is appended to `ledger/gate_results.jsonl`. That file has 15 rows: 14 passed and 1 failed. The failed row is run `01a28c2c-16bd-7323-bd0d-7b5be75bff40` at `2026-12-19T02:46:31.428277+00:00`, check `conversation_log`, detail `conversations/01a28c2c-16bd-7323-bd0d-7b5be75bff40.jsonl`.

**Builder access / isolation.** Checks run in-process in the same repository as the builder and executor. A builder with repo access can read or modify the gate code. There is no separate read-only examiner repo and no sandboxed runner yet.

**What IS covered.**

- Mold schema (`schema_version`, `schema_keys`)
- Rule `source` and required rule fields
- Marked defaults
- Conversation log existence
- Duplicate refund
- Exceeds paid
- Untrusted text

**What is NOT covered (explicit blind spots).** The gate does not prove full Larkspur business-rule completeness. It does not check all cutoff, cancel, swap, or allergen policies, and it does not check post-approval settlement end-to-end. It also does not check missing-item refunds, spoiled-item photo rules, office approval, or hidden-requirement coverage.

## Deployment and traffic

Deployment is a local relay worker, not a hosted web service.

- `src/main.py` polls `endpoint_inbox_next`
- `src/harness.py` `deliver()` pins the live mold with `latest_order(..., live_only=True)` before serving
- `src/executor.py` serves the ticket against that pinned mold

Change-over is `db.promote_live()` plus world `report_change_live()` in `_run_change()`. Version N stays live while 1.1.0 builds. After the change is published, `promote_live()` marks the previous live row `superseded` and the change row `live`.

Run #8 delivery log `deliveries/01a2911a-3bdc-7388-b20a-f6a11291d2d2.jsonl` shows the flip: 141 requests served by `1.0.0` and 170 served by `1.1.0`.
