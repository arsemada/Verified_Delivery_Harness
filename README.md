# Verified Delivery Harness

A Factory Contract v1 harness that discovers a client's operating rules, captures them as a `mold/v1` specification, gates the mold, publishes a product repository, and serves live tickets.

![Verified Delivery Harness concept: discover, capture, examine, publish, and serve](docs/harness-concept.jpg)

## Overview

The harness sits between a Sim Hours relay and a client world. On `submit_order` it reads policy pages and asks personas, writes the conversation to `conversations/`, and stores the resulting mold. The in-process examiner then checks the mold. If the gate passes, the harness publishes a product repository as `verified-delivery-bot` and records the run, issue, and commit in `ledger/`. On `deliver` it pins the live mold and handles the ticket, logging the outcome under `deliveries/`.

The current builder is `hybrid-deterministic-builder`. Date math, money amounts, idempotency, and approval settlement stay in the harness. A model is used only when a delivery path asks it to match a request to a mold rule.

## How it works

1. **Discover.** Read the client knowledge base and log each persona answer.
2. **Capture.** Build a `mold/v1` specification from those answers and the policy pages.
3. **Examine.** Run the in-process gate before any release goes live.
4. **Publish.** Create or update the product repository, open the issue, and record the commit.
5. **Serve.** Poll the relay and settle each ticket against the live mold.

## Run tests

```text
pytest
```

On this Windows checkout:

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
| [docs/harness-concept.jpg](docs/harness-concept.jpg) | Concept diagram for the harness pipeline |
| [ledger/](ledger/) | `ledger.jsonl` stage and publish rows; `gate_results.jsonl` examiner records |
| [conversations/](conversations/) | Discovery `ask_person` logs |
| [deliveries/](deliveries/) | Per-run delivery logs |
| [src/](src/) | Harness, discovery, examiner, executor, git publish, and relay worker |
