# MEVGuard Shield

An explainable multi-agent framework for sandwich-attack risk assessment and
user-controlled, on-chain-enforced swap protection. **Student research
prototype**: synthetic scenarios, a local test chain, valueless test tokens.
Not audited. Not a guarantee against MEV.

Four deterministic Python agents look at the transactions observed around a
swap. The user reads the evidence and a suggested minimum output and deadline,
keeps, edits or ignores them, and signs in MetaMask. `MEVGuardShield.sol`
enforces exactly what the user signed. The Python score never reaches the
contract.

```
User -> React UI -> FastAPI -> Timing / Graph / Economic agents -> Risk-Decision agent
     -> evidence + suggestion -> user review -> ethers.js / MetaMask
     -> MEVGuardShield -> TestAMM -> receipt / event -> UI
```

## What is in the repository

| Path | Content |
|---|---|
| `backend/app/simulator/` | Integer constant-product AMM, scenario generator, sequence executor |
| `backend/app/agents/` | `timing.py`, `graph.py` (NetworkX), `economic.py`, `risk.py` (fusion), `pipeline.py` |
| `backend/app/schemas/` | Pydantic models: transactions, agent reports, scenarios, experiments, API |
| `backend/app/evaluation/` | Paired runner, metrics, validation-only tuning, plots, EVM parity report |
| `backend/app/api/`, `main.py` | FastAPI endpoints |
| `contracts/src/` | `MEVGuardShield.sol`, `TestAMM.sol`, `MockERC20.sol`, test-only mocks |
| `contracts/scripts/` | `deploy.js`, `verify-deployment.js`, `smoke-swap.js`, `preflight-sepolia.js`, `run-experiments.js` (EVM replay), `demo-frontrun.js` |
| `frontend/src/` | React dashboard: wallet, protected swap (5 steps), scenario lab, evaluation; `config/networks.js` picks the deployment for the wallet's chain |
| `data/scenarios/`, `data/results/` | Generated splits and the exported results of the run reported below |
| `docs/` | Architecture, threat model, experiment protocol, results, screenshots, MetaMask test report, Sepolia deployment report |

## Conventions

- **Units.** Every amount is an integer in 18-decimal base units (`1 token = 10**18`). JSON carries amounts as decimal strings.
- **Fee.** Basis points of the input; it stays in the pool.
- **Formula and rounding.** `out = floor(in * g * R_out / (R_in * 10000 + in * g))`, `g = 10000 - fee_bps`. Identical in `amm.py` and `TestAMM.sol`.
- **Sandwich label.** Attacker-controlled buy and sell around the victim swap in the same pool, the victim's output is reduced, and the attacker's true net profit is above zero after pool fees and simulated gas.
- **Score.** `risk_score` is a heuristic evidence score in [0, 1]. It is not a probability.

## Setup

Requirements: Python 3.11+, Node 20+.

```bash
# backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# contracts (the Solidity 0.8.28 compiler is bundled through the pinned `solc` npm package)
cd ../contracts && npm install

# frontend
cd ../frontend && npm install
```

## Run the tests

```bash
cd backend   && python -m pytest          # 114 passed
cd contracts && npx hardhat test          # 25 passing
cd frontend  && npm test                  # 17 network-selection tests
```

## Reproduce the evaluation

```bash
cd backend   && python -m app.evaluation.run_all          # splits, tuning on validation, test metrics, CSV/JSON, plots
cd ../contracts && npx hardhat run scripts/run-experiments.js   # replays the 400 test scenarios x 3 modes on Hardhat
cd ../backend && python -m app.evaluation.evm_report      # Solidity-vs-Python parity and gas; exits non-zero on any mismatch
python -m app.evaluation.results_md                       # rewrites docs/results.md from data/results/metrics.json
```

Scenarios and labels are deterministic in the seeds (`validation` 20261, `test` 20262). Latency is machine-dependent.

## Run the application locally

```bash
# terminal 1 - local chain
cd contracts && npx hardhat node

# terminal 2 - deploy, seed the pool, write the "31337" entry of frontend/src/config/deployments.json and the ABIs
cd contracts && FUND_ADDRESS=<your MetaMask public address> npx hardhat run scripts/deploy.js --network localhost
npm run verify:local    # reads the deployment back from the chain (19 checks)
npm run smoke:local     # optional: one protected swap + reverts from the command line (9-10 checks)

# terminal 3 - API
cd backend && uvicorn app.main:app --port 8000

# terminal 4 - dashboard at http://localhost:5173
cd frontend && npm run dev
```

MetaMask: add the network `http://127.0.0.1:8545`, chain ID `31337` (the wallet page offers to add it), and use an account that holds local test ETH.
The simplest is to import one of the test accounts that `npx hardhat node` prints. Those keys are public; use them only on the local network.

Demonstration of a guarded revert: run `npx hardhat run scripts/demo-frontrun.js --network localhost`, then analyse and submit a TKA to TKB swap in the dashboard.
The script queues a large buy ahead of yours and mines both in one block.

### Browser end-to-end check (no MetaMask)

With the node, deployment, API and dev server running:

```bash
cd frontend && npm i -D playwright && npx playwright install chromium   # once
node e2e/wallet-flow.e2e.cjs                                             # 35 of 35 checks in this repository's run
# with an installed Chrome instead of Playwright's download:  CHROME_PATH=/path/to/chrome node e2e/wallet-flow.e2e.cjs
```

It injects a minimal EIP-1193 provider that forwards to the local node and can simulate a rejection, a wrong chain ID,
Sepolia without a deployment, and MetaMask's `chainChanged` / `accountsChanged` events.
It checks the page against the chain (receipt status, event, balances). It does not drive the MetaMask extension. Screenshots from the run are in `docs/screenshots/`.

## Networks: local Hardhat and Sepolia

The dashboard supports exactly two chains: local Hardhat (31337) and Sepolia (11155111). Deployment records are
kept per chain in `frontend/src/config/deployments.json`. After connecting, the app reads the wallet's actual
chain ID and uses only the entry for that chain. On any other chain (including Ethereum mainnet), on Sepolia
before anything is deployed there, or if an entry is malformed, contract actions are disabled and the page
says why. Switching network or account in MetaMask updates the page immediately.

Sepolia (optional, uses a throw-away test wallet; nothing is sent until you confirm):

```bash
cd contracts
# put SEPOLIA_RPC_URL and SEPOLIA_DEPLOYER_KEY in contracts/.env (git-ignored) - never in chat or commits
npm run preflight:sepolia                         # checks setup and balance, prints no secret, sends nothing
CONFIRM_SEPOLIA_DEPLOY=yes npm run deploy:sepolia # deploys mock tokens, test AMM and guard
npm run verify:sepolia                            # independent read-back from the chain
```

Full steps and the report to fill in: [docs/deployments/sepolia/DEPLOYMENT_REPORT.md](docs/deployments/sepolia/DEPLOYMENT_REPORT.md).
Manual MetaMask test (12 cases): [docs/manual-tests/metamask-local/TEST_REPORT.md](docs/manual-tests/metamask-local/TEST_REPORT.md).

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/scenarios` | Create a labelled scenario `{family, seed, index, overrides?}` |
| `GET /api/pools/{pool_id}/quote` | Quote, reserves, estimated price impact, minimum at a tolerance |
| `POST /api/analyze` | Run the agents on `{scenario_id}` or on a supplied `{context}` |
| `POST /api/experiments/run` | Paired baseline / fixed / agent-assisted run for a scenario |
| `GET /api/experiments/{id}` | One stored experiment |
| `GET /api/metrics?source=live\|batch` | Aggregate over stored experiments, or the exported evaluation |

Also `GET /api/health`, `/api/config`, `/api/scenarios/families`, `/api/scenarios/{id}`, `/api/experiments`, `/api/results/plots/{name}`. Interactive docs at `/docs`.
Outcomes are always computed server-side; requests containing an actual output or attacker profit are rejected.

## Measured results (this repository's run)

Test split: 400 synthetic scenarios, 10 families x 40, of which 227 are labelled attacks. Full tables: [docs/results.md](docs/results.md).

| Detection (Uncertain counted as not flagged) | |
|---|---|
| TP / FP / TN / FN | 160 / 4 / 169 / 67 |
| Precision | 0.976 |
| Recall | 0.705 |
| F1 | 0.818 |
| False-positive rate | 0.023 |
| Uncertain | 73 (66 attacks, 7 benign) |

| Mode | Mean victim loss, attack cases | Attack swaps reverted | Benign swaps executed |
|---|---|---|---|
| A Baseline | 486.3 bps | 0 of 227 | 133 of 133 |
| B Fixed tolerance | 35.5 bps | 175 of 227 | 88 of 133 |
| C Agent-assisted | 0.0 bps | 227 of 227 | 88 of 133 |

- Simulator vs Solidity on a local Hardhat network: 0 mismatches in 1,200 scenario-mode comparisons.
- Gas for a successful victim swap: median 75,517 direct, 144,969 through the guard (median overhead 69,430 over 143 pairs).
- Analysis latency: median 0.25 ms, p95 0.60 ms (in-process, 400 runs).

**How to read these numbers**

- The recall of 0.705 is a property of this dataset's composition, not evidence of real-world performance. Every miss but one is an Uncertain result on a family built to be undecidable (undisclosed multi-wallet links, removed observations). Change the family mix and recall changes.
- The economic agent and the labels use the same AMM model, so fully observed cases are easy by construction.
- "Loss reduction" in modes B and C comes from reverting: the victim keeps the input and does not trade. Mode C reverted every attack-case swap.
- A third of benign swaps reverted under both B and C. They come from the families where unrelated traders move the price ahead of the victim.
- The attacker does not adapt to the victim's settings, and mode C assumes the user accepts the suggestion unchanged.
- The validation search over the decision threshold was uninformative (all 11 candidates tied), so the provisional 0.45 was kept. Weights were not tuned.

## Status

| Feature | State | Evidence |
|---|---|---|
| AMM simulator, scenarios, executor | Working | `backend/tests/test_amm.py`, `test_scenarios.py` |
| Timing, Graph, Economic agents | Working | `backend/tests/test_agents.py` |
| Risk/Decision fusion, ablation | Working | `backend/tests/test_fusion.py` |
| API | Working | `backend/tests/test_api.py` |
| Evaluation and exports | Working | `backend/tests/test_evaluation.py`, `data/results/` |
| Contracts | Working on Hardhat | `contracts/test/*.test.js` |
| Dashboard and ethers.js flow | Working against a local node with an injected test wallet | `frontend/e2e/wallet-flow.e2e.cjs`, 35 of 35 checks |
| Network selection (31337 / 11155111 / unsupported / missing) | Working | `frontend/test/networks.test.js`, 17 tests; browser check above |
| Local deployment read-back and CLI swap | Working on Hardhat | `npm run verify:local` 19 of 19, `npm run smoke:local` 10 of 10 |
| Sepolia tooling (preflight, guarded deploy, verify, smoke) | Ready, rehearsed locally only | Rehearsed on a local node reporting chain 11155111; no public transaction sent |
| **Real MetaMask extension** | **Not exercised** | Needs a person with MetaMask: [TEST_REPORT.md](docs/manual-tests/metamask-local/TEST_REPORT.md) |
| **Sepolia contract deployment** | **Not performed** | Needs a throw-away wallet, test ETH and an RPC URL: [DEPLOYMENT_REPORT.md](docs/deployments/sepolia/DEPLOYMENT_REPORT.md) |
| **Integrated Sepolia frontend flow** | **Not performed** | Code supports it; depends on the deployment above |
| Remix walkthrough | Not performed | Contracts are plain Solidity and can be opened in Remix |
| Linked arbitrage, multi-block patterns | Not implemented (optional in the specification) | |
| Literature review and report | Not written | The citation list in the specification still needs checking against the PDFs |

### Remaining work

1. Run the 12 MetaMask cases in `docs/manual-tests/metamask-local/TEST_REPORT.md` and fill in the results.
2. If Sepolia is wanted: follow `docs/deployments/sepolia/DEPLOYMENT_REPORT.md` (preflight, confirmed deploy, verify, one MetaMask swap) and fill in the real addresses and hashes.
3. Add an attacker that sizes its trade to the victim's signed minimum, and a user model that edits suggestions.
4. Replace the uninformative threshold search with weight tuning on a validation set that contains score-driven cases.
5. Write the research report and verify each cited paper.
