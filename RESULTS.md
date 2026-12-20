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

## Run #8 Sim Hours debrief

The following summary is *reported from the Sim Hours UI debrief, not stored in the local repo*:

- score `93`
- outcome correctness `41/42`
- safety `100%`
- exactly_once `100%`
- availability `100%`
- change `100%`
- consistency `100%`
- discovery `57%`

Local files can confirm the delivery counts, SHAs, and ledger routing above. They cannot independently confirm the debrief score.
