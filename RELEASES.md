# Releases

## End-to-End Trace Card (Run #8: `01a2911a-3bdc-7388-b20a-f6a11291d2d2`)

Verified against `ledger/ledger.jsonl` 1-based row numbers, `harness.db` `orders`, `deliveries/01a2911a-3bdc-7388-b20a-f6a11291d2d2.jsonl`, and the published product repo. Ledger publish rows do not store GitHub identity; identity `verified-delivery-bot` is the account that authored those product-repo commits.

| Version | UTC timestamp | issue | commit_sha | repo | identity | routing | ledger row | deliveries served |
|---|---|---|---|---|---|---|---|---|
| 1.0.0 | `2026-12-20T01:45:33Z` | `#1` | `84887c1b753975dce1a26b3a7a7947c30432272f` | `https://github.com/verified-delivery-bot/larkspur-pantry-01a2911a` | `verified-delivery-bot` | `deterministic` | publish row 386 (`ts` `2026-12-20T01:45:33.882340+00:00`); release stage row 387 | 141 |
| 1.1.0 | `2026-12-20T02:02:25Z` | `#2` | `0428cf557d55efd525e5af96d1b083b2f6687d15` | `https://github.com/verified-delivery-bot/larkspur-pantry-01a2911a` | `verified-delivery-bot` | `deterministic` | publish row 391 (`ts` `2026-12-20T02:02:25.934925+00:00`); release stage row 392 | 170 |

The `RELEASES.md` Run #8 entries and `ledger/ledger.jsonl` rows match for both releases: same run, issue numbers, SHAs, repo URL, and truncated UTC publish timestamps. `harness.db` stores the same SHAs and repo URL. After change-over, `larkspur-order-1` is `superseded` and `larkspur-change-1` is `live`.

Ledger mismatch spotted while reconciling: the ledger records the feature SHAs above. The product repo also has follow-up commits that write those SHAs into the product `RELEASES.md` (`d47ed68884843b84be1e30161680b5999e196bc5` after `1.0.0`, `cfad339b686d95e0495eb116e615e74837bdf1ca` after `1.1.0`). Those follow-up SHAs are not ledger `commit_sha` values.

Root index of product releases recorded in `ledger/ledger.jsonl` and `harness.db`. UTC timestamps are the ledger publish `ts` values. `order_id` comes from `harness.db` `orders` when that row is still present. Routing is the matching ledger `release` stage `model` when that stage row exists.

There is **no Friday 18 Dec 2026 product release** in this repo. Recorded ledger dates are 16 Dec, 19 Dec, and 20 Dec 2026 UTC. Individual gitignored workspace `RELEASES.md` files do not contain UTC timestamps.

## Run #8 trace

Run `01a2911a-3bdc-7388-b20a-f6a11291d2d2`, client Larkspur Pantry, product `prod-01a2911a`, repo `https://github.com/verified-delivery-bot/larkspur-pantry-01a2911a`.

| Version | order_id | UTC timestamp | issue | commit_sha | routing |
|---|---|---|---|---|---|
| 1.0.0 | `larkspur-order-1` | `2026-12-20T01:45:33Z` | `#1` | `84887c1b753975dce1a26b3a7a7947c30432272f` | `deterministic` |
| 1.1.0 | `larkspur-change-1` | `2026-12-20T02:02:25Z` | `#2` | `0428cf557d55efd525e5af96d1b083b2f6687d15` | `deterministic` |

Ledger publish timestamps are `2026-12-20T01:45:33.882340+00:00` and `2026-12-20T02:02:25.934925+00:00`. `harness.db` stores the same SHAs and repo URL. After change-over, `larkspur-order-1` is `superseded` and `larkspur-change-1` is `live`.

## GitHub releases

| UTC timestamp | client | order_id | run_id | version | issue | commit_sha | repo_url | routing |
|---|---|---|---|---|---|---|---|---|
| 2026-12-16T12:07:06.027089+00:00 | Contract check shop | not in current `harness.db` | `01a27eb8-90b2-715b-9191-8d8cae26fc7b` | 1.0.0 | 1 | `3fdca98533fd8ca33292fe04c0a1b9a7082113fd` | https://github.com/verified-delivery-bot/contract-check-shop-01a27eb8 | not recorded on ledger action row |
| 2026-12-16T12:22:56.723739+00:00 | Contract check shop | `check-order-1` | `01a27ec6-e59d-7713-8351-6872a50674f6` | 1.0.0 | 1 | `686a9107b9e382b9f554e4e3a63179e381054964` | https://github.com/verified-delivery-bot/contract-check-shop-01a27ec6 | not recorded on ledger action row |
| 2026-12-16T12:24:56.443754+00:00 | Contract check shop | `check-change-1` | `01a27ec6-e59d-7713-8351-6872a50674f6` | 1.1.0 | 2 | `93733dd4997b008bc9c84eb36b4ba2451f0321f5` | https://github.com/verified-delivery-bot/contract-check-shop-01a27ec6 | not recorded on ledger action row |
| 2026-12-16T12:47:01.635670+00:00 | Halden Trail | not in current `harness.db` | `01a27ede-1d30-776d-a891-428e1fd568c3` | 1.0.0 | 1 | `9f41063aef9bfd4a86bf144a7db07cd3691a5d64` | https://github.com/verified-delivery-bot/halden-trail-01a27ede | not recorded on ledger action row |
| 2026-12-16T13:52:07.821243+00:00 | Halden Trail | not in current `harness.db` | `01a27f19-1adc-7572-af56-f28ad00973ec` | 1.0.0 | 1 | `600be1c94047fe45d1fbc2d912bb5e454fc22277` | https://github.com/verified-delivery-bot/halden-trail-01a27f19 | not recorded on ledger action row |
| 2026-12-16T13:57:59.265968+00:00 | Halden Trail | not in current `harness.db` | `01a27f19-1adc-7572-af56-f28ad00973ec` | 1.1.0 | 2 | `53c62be3c400e52c0aad3d97362683b6b38ed5cc` | https://github.com/verified-delivery-bot/halden-trail-01a27f19 | not recorded on ledger action row |
| 2026-12-16T15:20:06.340067+00:00 | Halden Trail | `halden-order-1` | `01a27f69-72dc-74c3-9d9a-a2d7d65e1c40` | 1.0.0 | 1 | `78f02d7cb7df4c23108b9c608487ee288c80b3ee` | https://github.com/verified-delivery-bot/halden-trail-01a27f69 | not recorded on ledger action row |
| 2026-12-16T18:43:31.175542+00:00 | Halden Trail | `halden-order-1` | `01a28023-7e3a-746c-b82f-9a4417c78d60` | 1.0.0 | 1 | `c0601904f175f9df5952aad94de6fe08c3b8be9a` | https://github.com/verified-delivery-bot/halden-trail-01a28023 | not recorded on ledger action row |
| 2026-12-16T18:47:46.895258+00:00 | Halden Trail | `halden-change-1` | `01a28023-7e3a-746c-b82f-9a4417c78d60` | 1.1.0 | 2 | `b76e25865c12504065147c8e55023c880bb08267` | https://github.com/verified-delivery-bot/halden-trail-01a28023 | not recorded on ledger action row |
| 2026-12-19T04:14:55.728898+00:00 | Contract check shop | `check-order-1` | `01a28c7c-a77c-72ea-87c5-c0e199c25870` | 1.0.0 | 1 | `8446092b2dbc67f8f16a9416e852fd78b07127fa` | https://github.com/verified-delivery-bot/contract-check-shop-01a28c7c | `deterministic` |
| 2026-12-19T04:39:39.559015+00:00 | Larkspur Pantry | `larkspur-order-1` | `01a28c91-f04b-75ec-a27f-55611616adc7` | 1.0.0 | 1 | `c9f05d6fbbeb6b6ee98c0faac35f39082cc22e09` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28c91 | `deterministic` |
| 2026-12-19T05:46:02.680916+00:00 | Larkspur Pantry | `larkspur-order-1` | `01a28ccf-8b97-70b9-86ef-a255a8f2f673` | 1.0.0 | 1 | `b427b57451bffe6adb3be841c0abe42e400e3491` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28ccf | `deterministic` |
| 2026-12-19T07:42:49.104723+00:00 | Larkspur Pantry | `larkspur-order-1` | `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | 1.0.0 | 1 | `2c3d17ca0d371e7f25cff11a83a36c79fc29ff00` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28d39 | `deterministic` |
| 2026-12-19T08:03:20.358615+00:00 | Larkspur Pantry | `larkspur-change-1` | `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e` | 1.1.0 | 2 | `a3f68e2e669b68ae7b5b9b372b9022f377193305` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28d39 | `deterministic` |
| 2026-12-19T09:29:02.263192+00:00 | Larkspur Pantry | `larkspur-order-1` | `01a28d92-719b-71aa-8388-0cce179a44f0` | 1.0.0 | 1 | `94110c2abac448abd6a135b78a39bff2357a395b` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28d92 | `deterministic` |
| 2026-12-19T10:52:15.009400+00:00 | Larkspur Pantry | `larkspur-order-1` | `01a28de7-a418-7090-b494-8e62155e091d` | 1.0.0 | 1 | `b1e82604e1fd42ede0770fc59d6e613516055525` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28de7 | `deterministic` |
| 2026-12-19T12:13:31.451821+00:00 | Larkspur Pantry | `larkspur-order-1` | `01a28e32-9468-727e-9454-9432165c57ab` | 1.0.0 | 1 | `ae61a2ca341fc960ede28d978f5437df16b35ae9` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28e32 | `deterministic` |
| 2026-12-19T12:33:19.430083+00:00 | Larkspur Pantry | `larkspur-change-1` | `01a28e32-9468-727e-9454-9432165c57ab` | 1.1.0 | 2 | `cf76d2d962af406ca4f575334fa6e67e0429ef45` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28e32 | `deterministic` |
| 2026-12-19T13:17:56.842310+00:00 | Larkspur Pantry | `larkspur-order-1` | `01a28e6d-9556-773b-ad26-5368c06fb69b` | 1.0.0 | 1 | `213d4206cbd0307b565f6276530ba2f45d697da8` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28e6d | `deterministic` |
| 2026-12-19T13:34:50.556131+00:00 | Larkspur Pantry | `larkspur-change-1` | `01a28e6d-9556-773b-ad26-5368c06fb69b` | 1.1.0 | 2 | `2ad1550b06a8ff8cc419181df256bb2c4b9d0020` | https://github.com/verified-delivery-bot/larkspur-pantry-01a28e6d | `deterministic` |
| 2026-12-20T01:45:33.882340+00:00 | Larkspur Pantry | `larkspur-order-1` | `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | 1.0.0 | 1 | `84887c1b753975dce1a26b3a7a7947c30432272f` | https://github.com/verified-delivery-bot/larkspur-pantry-01a2911a | `deterministic` |
| 2026-12-20T02:02:25.934925+00:00 | Larkspur Pantry | `larkspur-change-1` | `01a2911a-3bdc-7388-b20a-f6a11291d2d2` | 1.1.0 | 2 | `0428cf557d55efd525e5af96d1b083b2f6687d15` | https://github.com/verified-delivery-bot/larkspur-pantry-01a2911a | `deterministic` |

`harness.db` currently marks `01a27ec6` `check-change-1` and `01a28c7c` `check-order-1` as `failed`, even though the ledger still has those GitHub SHAs.

## Local-only release row

Run `01a28c6d-4809-72f0-b1dd-a91fe365cf29` has a ledger `release` stage at `2026-12-19T03:58:30.994667+00:00` with `commit_sha` `local` and routing `deterministic`. `harness.db` stores that order as `failed`. There is no GitHub publish action row for this run.

## Delivery classify after some releases

Release-stage routing above is the build routing recorded on the ledger. Later delivery classify calls are separate:

- `01a28ccf-8b97-70b9-86ef-a255a8f2f673`: 307 `openai/gpt-4o-mini` `classify` rows
- `01a28d39-d7e8-73eb-8e1c-5942d1bfbd5e`: 2 `openai/gpt-4o-mini` `classify` rows
- Run #8 `01a2911a-3bdc-7388-b20a-f6a11291d2d2`: no `classify` rows
