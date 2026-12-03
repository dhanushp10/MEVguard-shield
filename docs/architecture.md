# Architecture

## Layers

| Layer | Components | Responsibility |
|---|---|---|
| Simulation / data | `simulator/amm.py`, `scenarios.py`, `executor.py`, Hardhat network | Labelled, repeatable sequences and their true outcomes |
| Off-chain analysis | `agents/candidates.py`, `timing.py`, `graph.py`, `economic.py`, `risk.py` | Evidence, scores, explanation, suggestion |
| Application | FastAPI (`api/routes.py`), React dashboard | Quote, evidence, review, outcome |
| Wallet | MetaMask through ethers.js `BrowserProvider` | Address, chain ID, explicit signatures |
| On-chain | `MEVGuardShield`, `TestAMM`, `MockERC20` | Enforce the signed minimum output and deadline |
| Evaluation | `evaluation/*`, `contracts/scripts/run-experiments.js` | Paired modes, metrics, parity, plots |

## Separation between score and enforcement

`MEVGuardShield.protectedSwap(tokenIn, tokenOut, amountIn, minAmountOut, deadline)` has no parameter for a risk score and no caller other than the user's wallet.
The backend holds no key and sends no transaction. A contract test asserts that the ABI exposes no score or arbitrary-call input.
The only path from analysis to chain is: suggestion shown, user chooses values, user signs.

## Data model

`TransactionRecord` carries the specification's fields: ids, block number, `observed_at`, `included_at`, `sequence_index`, sender, recipient, pool, tokens, direction, amounts, gas limit, priority fee, nonce, status, reserves before and after, source.
Unknown fields are `null`. `extra="forbid"` rejects unknown keys. Amounts reject floats.

A `Scenario` holds two views: `sequence` (true execution order, used only by the executor) and `observation` (an `AnalysisContext`, the only thing agents receive).
`ground_truth` is never passed to an agent.

## Agent pipeline

1. **Candidate search** (shared pre-processing). Orders the pool's transactions by `sequence_index`; if that is missing on any transaction, by priority fee as a flagged assumption; otherwise ordering is unavailable. Lists every (trade before, victim, opposite trade after) triple by other wallets within three positions.
2. **Timing agent.** Direction sequence 0.40, adjacency 0.25, time proximity 0.15, co-pending 0.20. Priority fee is reported with weight 0.
3. **Graph agent.** Typed NetworkX multigraph (wallet, transaction, pool, token). Same pool 0.15, same pair 0.15, leg linkage 0.45 for one sender or 0.40 for a link supplied by the data source, repeated pattern 0.25. Two senders without a supplied link score 0 for linkage.
4. **Economic agent.** Replays the ordered observations on the AMM. Attacker profit 0.50, victim degradation 0.30 (full at 100 bps), round-trip match 0.20. Returns a calculation trace. Without a gas estimate, net profit is reported as partial.
5. **Risk/Decision agent.** `score = 0.30*timing + 0.25*graph + 0.45*economic`, then the rule table:

| Rule | Condition | Result |
|---|---|---|
| R1 | Pool state, victim amount, ordering or a leg's direction/amount/sender missing | Uncertain |
| R2 | Source declares partial visibility and only one side of a pattern is seen | Uncertain |
| R3 | No surrounding pair | Low |
| R4 | Pair from two wallets with no supplied link | Uncertain if the economics match a profitable round trip, else Low |
| R5 | Round trip not profitable after modelled costs | Low |
| R6 | Otherwise | High at 0.70, Medium at 0.45, else Low |

Each candidate is assessed and the most severe assessment is returned.

## Suggestion

`min_amount_out = floor(quote * (10000 - t) / 10000)` with `t = min(user_tolerance, max(5, user_tolerance // d))`, `d` = 10 for High, 4 for Medium, 2 for Uncertain, 1 for Low.
Deadline is capped at 60 s for High and Medium, 120 s for Uncertain. With no quote there is no suggestion.

## Contract behaviour

Checks in order: deadline, non-zero amounts, non-zero and distinct tokens, both tokens enabled, router set.
Then pull the input with `SafeERC20`, approve the router for exactly that amount, swap, reset the approval, measure the output balance change, compare with `minAmountOut`, forward the output, emit `SwapProtected`.
Failures revert with `DeadlineExpired(deadline, blockTimestamp)`, `InsufficientOutput(actual, min)`, `InvalidAmount`, `InvalidAddress`, `IdenticalTokens`, `UnsupportedToken(token)`, `RouterNotSet`, or OpenZeppelin's `SafeERC20FailedOperation`.
A revert discards logs, so the structured event exists only for successful swaps; the failure detail is in the custom error.
There is no on-chain price-impact limit: the only available price is the same pool's spot price, which is manipulable.

## Dashboard

| Screen | File | Notes |
|---|---|---|
| Wallet | `pages/WalletPage.jsx` | Address, chain ID, wrong-network warning, test balances |
| Swap setup, risk, review, confirmation, result | `pages/SwapPage.jsx` | Five-step flow; quoted, minimum and received output shown separately |
| Scenario lab | `pages/ScenarioLab.jsx` | Generate, analyse, reveal label, paired outcomes |
| Evaluation | `pages/EvaluationPage.jsx` | Exported batch metrics and live lab aggregate |

In the live flow the dashboard reads the connected node's pending block and decodes swaps aimed at the pool or the guard. That works on a development node and is declared to the agents as partial visibility. It is not a mempool monitor.
