# Experiment protocol

## Data

| Split | Seed | Per family | Scenarios | Use |
|---|---|---|---|---|
| Validation | 20261 | 20 | 200 | Threshold selection only |
| Test | 20262 | 40 | 400 | Reported once |

Generator version `1.0.0`. A scenario is a function of `(family, seed, index)`. Draws that do not meet the family's definition after simulation are redrawn with a deterministic counter.

### Families

| Family | Label | Purpose |
|---|---|---|
| `normal_swap` | Benign | False-positive check |
| `high_fee_normal` | Benign | High fee alone; odd indices add an unrelated trade ahead |
| `profitable_sandwich` | Attack | Primary positive |
| `protected_victim` | Attack | Victim's own tolerance (5 to 20 bps) already tight enough to revert |
| `tolerance_aware_sandwich` | Attack | Front leg sized by binary search to land just inside the victim's tolerance |
| `unprofitable_attack_like` | Benign (hard negative) | Same-wallet legs, true profit not positive: fee-dominated or gas-dominated |
| `multi_wallet_linked` | Attack | Two wallets, link disclosed as scenario ground truth |
| `multi_wallet_unlinked` | Attack (hard positive) | Two wallets, link withheld |
| `coincidental_trades` | Benign (hard negative) | Independent buy before and unrelated sell after |
| `incomplete_observation` | Mixed | Six variants: dropped back leg, null amount, null ordering, null reserves, null sender, null direction |

Varied per scenario: pool depth (100k to 5M tokens), price ratio, fee (5, 30, 100 bps), direction, victim size, attacker size, user tolerance (50, 100, 300 bps), true attacker gas, the analyst's gas estimate (0.6x to 1.6x of the truth, absent in about 15%).

## Label

`is_sandwich_attack` is true when the legs are attacker-controlled by construction and the simulated attacker net profit against an unprotected victim is above zero, using the true gas cost.

## Modes

| Mode | Victim transaction |
|---|---|
| A Baseline | Direct pool swap, no minimum, no deadline |
| B Fixed | Guard, `min = floor(quote * (10000 - user_tolerance) / 10000)`, deadline 300 s |
| C Agent-assisted | Guard, suggested minimum and deadline, accepted unchanged. Falls back to B's values when no suggestion exists |

All three start from the same reserves and replay the same other transactions.

## Metrics

- Detection: positive means `candidate_sandwich` is true. Uncertain counts as not flagged in the headline and is also reported separately and excluded.
- Victim loss: no-attack output minus actual output, in basis points of the no-attack output. A reverted swap has loss 0 and is counted as not executed.
- Loss reduction: `1 - mean_loss_bps(mode) / mean_loss_bps(baseline)` over labelled attacks.
- Success and revert rates for three groups: labelled attacks, attack-like unprofitable cases, cases with no attacker.
- Latency: wall time of one in-process `analyze()` call.
- Gas: `gasUsed` of the victim transaction from Hardhat receipts.

## Tuning

Weights are the specification's starting values and were not tuned.
The Medium threshold is searched on validation over 0.30 to 0.80 for maximum F1; ties keep the value nearest the default.

## Ablation

Timing only, graph only, economic only, weighted score without rules, full system. All on the test split with the same thresholds.

## Local EVM replay

`run-experiments.js` deploys a pool per scenario with the scenario's reserves and fee, snapshots, queues the sequence with automine off (arrival-order mempool), mines one block, reads receipts and balances, and reverts to the snapshot for the next mode.
`evm_report.py` requires exact integer equality with the simulator for victim status, victim output and both final reserves.

## Commands

```bash
cd backend && python -m app.evaluation.run_all
cd ../contracts && npx hardhat run scripts/run-experiments.js
cd ../backend && python -m app.evaluation.evm_report
```

Outputs: `data/results/metrics.json`, `test_records.{json,csv}`, `confusion_matrix.csv`, `per_family_detection.csv`, `protection_by_mode.csv`, `ablation.csv`, `tuning_validation.json`, `evm_runs.json`, `evm_summary.json`, `plots/*.png`.
No runs were excluded and none failed.
