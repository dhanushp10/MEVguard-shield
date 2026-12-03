# Threat model and limitations

## Actors and assumptions

| Actor | Capability assumed |
|---|---|
| Victim | Submits one swap on a constant-product pool; chooses a minimum output and deadline |
| Attacker | Can place one transaction before and one after the victim in the same block; pays pool fees and gas; one or two wallets; does **not** adapt to the victim's settings |
| Observer (the agents) | Sees only the transactions and fields supplied; in the simulator the ordering is complete by construction |
| Contract owner | Sets the router and the enabled tokens |

## In scope

Single-pool sandwich around one swap, in a simulator and on a local EVM.

## Out of scope

Liquidations, displacement, cross-DEX, cross-chain and multi-block strategies, private order flow, builder or validator collusion, real mempool monitoring, real funds.

## What the protection does and does not do

| Threat | Mitigation in this prototype | Residual risk |
|---|---|---|
| Victim executes far below the quote | Guard reverts when output is below the signed minimum | Loss up to the chosen tolerance is still possible; a reverted swap costs gas and does not trade |
| Stale execution | Guard reverts after the deadline | A deadline says nothing about ordering |
| Attacker sizes the trade just inside the victim's tolerance | Suggestion tightens the tolerance when evidence is strong | Needs the pattern to be observed before signing, which real sandwiches rarely allow |
| Two unlinked attacker wallets | None: reported as Uncertain | Indistinguishable from coincidence without external linkage |
| Legs not visible before signing | None: partial visibility is stated | The back leg normally appears only after the victim's transaction |
| High fee mistaken for an attack | Fee has weight 0 | |
| Score mistaken for a probability | Named and labelled as heuristic everywhere | Uncalibrated |
| Client forges outcomes | API derives every outcome from the simulator and rejects extra fields | |
| Malicious or non-standard token | `SafeERC20`, exact-amount check, re-entrancy guard, token allow-list | Fee-on-transfer tokens are rejected rather than supported |
| Router misreports output | Guard measures its own balance change | |
| Arbitrary external call | Router is owner-set, must be a contract, users cannot pass a target | Owner key compromise redirects swaps; ownership transfer is two-step |
| Manipulated price reference | No on-chain price-impact check | Off-chain estimate is display only |
| Secrets in the repository | None required for the local flow; `.env` ignored; the Sepolia preflight checks this and never prints the RPC URL or key | Sepolia use needs a throw-away key |

## Evaluation validity

- Scenarios are synthetic. Labels and the economic agent share one AMM model.
- Headline metrics depend on how many scenarios each family contributes.
- The local EVM has one sequencer, no competing searchers and controlled ordering.
- Gas is expressed in the input token through a simulated conversion.
- Results do not transfer to Ethereum mainnet.

## Security statement

The contracts have unit tests only. They have not been audited and must not hold anything of value.

## Cross-network mistakes

| Risk | Mitigation |
|---|---|
| Using local addresses on Sepolia, or Sepolia addresses locally | Deployment records are keyed by chain ID; the dashboard selects one only after reading the wallet's real chain ID, never falls back to another chain, and validates the entry (addresses, chain ID, token map) before enabling actions |
| Deploying to Ethereum mainnet by accident | `deploy.js` and every helper script refuse any chain other than 31337 and 11155111; no mainnet network is configured |
| Sending Sepolia transactions unintentionally | Sepolia deploy and smoke scripts stop unless `CONFIRM_SEPOLIA_DEPLOY=yes` / `CONFIRM_SEPOLIA_SMOKE=yes` is set; the preflight sends nothing |
| Stale state after a chain or account change | The wallet hook clears the active deployment on every change and ignores answers from an older request |
