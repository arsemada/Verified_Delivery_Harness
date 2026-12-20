# Verified Delivery Harness

This repository is a Factory Contract v1 harness. It discovers a client's rules, stores a `mold/v1` specification, publishes a product repository as `verified-delivery-bot`, gates the mold in-process, and serves live tickets through a local relay worker.

## Run tests

```text
pytest
```

On this Windows checkout the same suite is:

```text
.\.venv\Scripts\python.exe -m pytest
```

Install dependencies from `requirements.txt` first if the virtualenv is missing.

## Start the relay worker

```text
python -m src.main
```

On this Windows checkout:

```text
.\.venv\Scripts\python.exe -m src.main
```

The worker reads `SIMHOURS_RELAY_URL` and `SIMHOURS_RELAY_KEY` from the environment. It polls `endpoint_inbox_next` and handles `submit_order`, `deliver`, and approval webhooks.

## Documentation and evidence

| Path | Contents |
|---|---|
| [DESIGN.md](DESIGN.md) | Architecture, discovery, build traceability, examiner gate, deployment, and change-over |
| [RELEASES.md](RELEASES.md) | Root release index with run, issue, commit, repo, and routing |
| [RESULTS.md](RESULTS.md) | Ledger token/cost totals and Run #8 delivery counts |
| [CLAIMS.md](CLAIMS.md) | Gaps and unverified claims |
| [ledger/](ledger/) | `ledger.jsonl` stage and publish rows; `gate_results.jsonl` examiner records |
| [conversations/](conversations/) | Discovery `ask_person` logs |
| [deliveries/](deliveries/) | Per-run delivery logs |
| [src/](src/) | Harness, discovery, examiner, executor, git publish, and relay worker |
