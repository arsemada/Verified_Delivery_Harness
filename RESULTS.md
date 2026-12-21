# Results

Figures below are taken from `ledger/ledger.jsonl` and `deliveries/`. Official Sim Hours scores are not stored in this repository.

## Ledger totals

`ledger/ledger.jsonl` has 393 rows.

- Total tokens: `166967`
- Total cost: `$0.0257403`
- Every non-zero token and cost row is an `openai/gpt-4o-mini` `classify` call

Those classify rows come from two older runs only:

| run_id | classify calls | tokens | cost_usd |
|---|---|---|---|
| `01a28ccf-8b97-70b9-86ef-a255a8f2f673` | 307 | 165473 | 0.0255117 |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | 2 | 1494 | 0.0002286 |

No other run has ledger `classify` rows. There are no ledger `extract` rows.

## Per-Run & Per-Stage Reconciliation Table

Each row below is grouped from `ledger/ledger.jsonl` by `run_id`, stage, and model. Stage rows use the ledger `stage` field. Publish rows have no `stage`; they are shown as `publish:<action>`. Missing `tokens`, `cost_usd`, `duration_ms`, or `model` is marked `not recorded`. Duration values are the sum of recorded `duration_ms` for that group.

Two ledger caveats, both taken from the recorded rows and the current stage writer:

- 22 publish action rows have no `model`, `tokens`, `cost_usd`, or `duration_ms`.
- `policy` `duration_ms` is measured from the same start timestamp as `discovery`, so those policy durations are not independent policy-only latency.

| run_id | stage | routing_mode / model | calls | tokens | cost_usd | duration_or_latency | reason / impact |
|---|---|---|---|---|---|---|---|
| `01a27eb8-90b2-715b-9191-8d8cae26fc7b` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a27ec6-e59d-7713-8351-6872a50674f6` | `publish:change` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a27ec6-e59d-7713-8351-6872a50674f6` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a27ede-1d30-776d-a891-428e1fd568c3` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a27f19-1adc-7572-af56-f28ad00973ec` | `publish:change` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a27f19-1adc-7572-af56-f28ad00973ec` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a27f69-72dc-74c3-9d9a-a2d7d65e1c40` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28023-7e3a-746c-b82f-9a4417c78d60` | `publish:change` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28023-7e3a-746c-b82f-9a4417c78d60` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28c2c-16bd-7323-bd0d-7b5be75bff40` | `discovery` | `deterministic` | 1 | 0 | 0.00 | 1302.641 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c2c-16bd-7323-bd0d-7b5be75bff40` | `policy` | `deterministic` | 1 | 0 | 0.00 | 1304.822 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c6d-4809-72f0-b1dd-a91fe365cf29` | `discovery` | `deterministic` | 1 | 0 | 0.00 | 27194.732 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c6d-4809-72f0-b1dd-a91fe365cf29` | `gate` | `deterministic` | 1 | 0 | 0.00 | 31.022 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c6d-4809-72f0-b1dd-a91fe365cf29` | `policy` | `deterministic` | 1 | 0 | 0.00 | 27196.024 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c6d-4809-72f0-b1dd-a91fe365cf29` | `release` | `deterministic` | 1 | 0 | 0.00 | 29500.094 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c7c-a77c-72ea-87c5-c0e199c25870` | `discovery` | `deterministic` | 1 | 0 | 0.00 | 18650.563 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c7c-a77c-72ea-87c5-c0e199c25870` | `gate` | `deterministic` | 1 | 0 | 0.00 | 1.043 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c7c-a77c-72ea-87c5-c0e199c25870` | `policy` | `deterministic` | 1 | 0 | 0.00 | 18652.651 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c7c-a77c-72ea-87c5-c0e199c25870` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28c7c-a77c-72ea-87c5-c0e199c25870` | `release` | `deterministic` | 1 | 0 | 0.00 | 10212.966 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c91-f04b-75ec-a27f-55611616adc7` | `discovery` | `deterministic` | 1 | 0 | 0.00 | 84077.402 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c91-f04b-75ec-a27f-55611616adc7` | `gate` | `deterministic` | 1 | 0 | 0.00 | 11.035 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c91-f04b-75ec-a27f-55611616adc7` | `policy` | `deterministic` | 1 | 0 | 0.00 | 84079.36 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28c91-f04b-75ec-a27f-55611616adc7` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28c91-f04b-75ec-a27f-55611616adc7` | `release` | `deterministic` | 1 | 0 | 0.00 | 25130.67 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28ccf-8b97-70b9-86ef-a255a8f2f673` | `classify` | `openai/gpt-4o-mini` | 307 | 165473 | 0.0255117 | 451539.956 ms sum | Older delivery classify via openai/gpt-4o-mini; only non-zero token/cost rows |
| `01a28ccf-8b97-70b9-86ef-a255a8f2f673` | `discovery` | `deterministic` | 1 | 0 | 0.00 | 21462.926 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28ccf-8b97-70b9-86ef-a255a8f2f673` | `gate` | `deterministic` | 1 | 0 | 0.00 | 9.816 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28ccf-8b97-70b9-86ef-a255a8f2f673` | `policy` | `deterministic` | 1 | 0 | 0.00 | 21464.292 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28ccf-8b97-70b9-86ef-a255a8f2f673` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28ccf-8b97-70b9-86ef-a255a8f2f673` | `release` | `deterministic` | 1 | 0 | 0.00 | 24086.235 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | `change_live` | `deterministic` | 1 | 0 | 0.00 | 1726.8 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | `classify` | `openai/gpt-4o-mini` | 2 | 1494 | 0.0002286 | 3886.766 ms sum | Older delivery classify via openai/gpt-4o-mini; only non-zero token/cost rows |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | `discovery` | `deterministic` | 2 | 0 | 0.00 | 79629.046 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | `gate` | `deterministic` | 2 | 0 | 0.00 | 38.295 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | `policy` | `deterministic` | 2 | 0 | 0.00 | 79633.619 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | `publish:change` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | `release` | `deterministic` | 2 | 0 | 0.00 | 33635.309 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d92-719b-71aa-8388-0cce179a44f0` | `discovery` | `deterministic` | 1 | 0 | 0.00 | 590842.38 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d92-719b-71aa-8388-0cce179a44f0` | `gate` | `deterministic` | 1 | 0 | 0.00 | 16.759 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d92-719b-71aa-8388-0cce179a44f0` | `policy` | `deterministic` | 1 | 0 | 0.00 | 590846.422 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28d92-719b-71aa-8388-0cce179a44f0` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28d92-719b-71aa-8388-0cce179a44f0` | `release` | `deterministic` | 1 | 0 | 0.00 | 11309.94 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28de7-a418-7090-b494-8e62155e091d` | `discovery` | `deterministic` | 1 | 0 | 0.00 | 33731.727 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28de7-a418-7090-b494-8e62155e091d` | `gate` | `deterministic` | 1 | 0 | 0.00 | 19.251 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28de7-a418-7090-b494-8e62155e091d` | `policy` | `deterministic` | 1 | 0 | 0.00 | 33734.148 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28de7-a418-7090-b494-8e62155e091d` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28de7-a418-7090-b494-8e62155e091d` | `release` | `deterministic` | 1 | 0 | 0.00 | 11041.934 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e32-9468-727e-9454-9432165c57ab` | `change_live` | `deterministic` | 1 | 0 | 0.00 | 2853.868 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e32-9468-727e-9454-9432165c57ab` | `discovery` | `deterministic` | 2 | 0 | 0.00 | 34044.019 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e32-9468-727e-9454-9432165c57ab` | `gate` | `deterministic` | 2 | 0 | 0.00 | 17.458 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e32-9468-727e-9454-9432165c57ab` | `policy` | `deterministic` | 2 | 0 | 0.00 | 34046.782 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e32-9468-727e-9454-9432165c57ab` | `publish:change` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28e32-9468-727e-9454-9432165c57ab` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28e32-9468-727e-9454-9432165c57ab` | `release` | `deterministic` | 2 | 0 | 0.00 | 16485.476 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e6d-9556-773b-ad26-5368c06fb69b` | `change_live` | `deterministic` | 1 | 0 | 0.00 | 3067.851 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e6d-9556-773b-ad26-5368c06fb69b` | `discovery` | `deterministic` | 2 | 0 | 0.00 | 35912.129 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e6d-9556-773b-ad26-5368c06fb69b` | `gate` | `deterministic` | 2 | 0 | 0.00 | 20.674 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e6d-9556-773b-ad26-5368c06fb69b` | `policy` | `deterministic` | 2 | 0 | 0.00 | 35915.745 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a28e6d-9556-773b-ad26-5368c06fb69b` | `publish:change` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28e6d-9556-773b-ad26-5368c06fb69b` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a28e6d-9556-773b-ad26-5368c06fb69b` | `release` | `deterministic` | 2 | 0 | 0.00 | 16590.705 ms sum | Deterministic harness stage; 0 tokens, $0.00 model cost |
| `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | `change_live` | `deterministic` | 1 | 0 | 0.00 | 11958.907 ms sum | Run #8 deterministic Larkspur build/change-over; 0 tokens, $0.00 model cost |
| `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | `discovery` | `deterministic` | 2 | 0 | 0.00 | 25742.154 ms sum | Run #8 deterministic Larkspur build/change-over; 0 tokens, $0.00 model cost |
| `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | `gate` | `deterministic` | 2 | 0 | 0.00 | 15.61 ms sum | Run #8 deterministic Larkspur build/change-over; 0 tokens, $0.00 model cost |
| `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | `policy` | `deterministic` | 2 | 0 | 0.00 | 25765.018 ms sum | Run #8 deterministic Larkspur build/change-over; 0 tokens, $0.00 model cost |
| `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | `publish:change` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | `publish:new_product` | `not recorded` | 1 | not recorded | not recorded | not recorded | GitHub publish action row; model/tokens/cost/duration not recorded |
| `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | `release` | `deterministic` | 2 | 0 | 0.00 | 15404.802 ms sum | Run #8 deterministic Larkspur build/change-over; 0 tokens, $0.00 model cost |
| **sum** |  |  | **393** | **166967** | **0.0257403** |  | Sum of recorded tokens and cost equals the ledger totals. Publish rows contribute 0 recorded tokens and `$0.00` recorded cost. |

The sum row equals the exact ledger total: `166967` tokens and `$0.0257403`, from `openai/gpt-4o-mini` `classify` on `01a28ccf` (307 calls / `$0.0255117`) and `01a28d39` (2 calls / `$0.0002286`).

## Run #8

Run `01a2911a-3bdc-7388-b20a-f6a11291d2d2`.

Ledger:

- 11 rows for this run
- 9 stage rows with `model` `deterministic`
- 2 publish action rows with no `model` field
- tokens: `0`
- model cost: `$0.00`

Deliveries in `deliveries/01a2911a-3bdc-7388-b20a-f6a11291d2d2.jsonl`:

- 311 unique requests
- 47 `handled`
- 264 `deferred`
- 141 served by `1.0.0`
- 170 served by `1.1.0`

`ledger/ledger.jsonl` has no Run #8 delivery stage rows, so delivery cost and token counts for serving are `not recorded` on the ledger. Delivery `latency_ms` is recorded on the delivery log, not on `ledger.jsonl`.

Routing rationale: Run #8 used deterministic Larkspur planning for cost, latency, and predictability of money math. Before that, older Larkspur runs `01a28ccf` and `01a28d39` recorded `openai/gpt-4o-mini` `classify` calls. After the deterministic planner, Run #8 recorded no `classify` rows, `0` tokens, and `$0.00` model cost.

## Run #8 Sim Hours debrief

The following summary is a *UI debrief claim, not locally stored*:

- score `93`
- outcome correctness `41/42`
- safety `100%`
- exactly_once `100%`
- availability `100%`
- change `100%`
- consistency `100%`
- discovery `57%`

Local files can confirm the delivery counts, SHAs, and ledger routing above. They cannot independently confirm the debrief score.
