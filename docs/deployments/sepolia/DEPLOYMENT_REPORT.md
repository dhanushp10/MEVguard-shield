# Sepolia deployment report (chain 11155111)

**Status: NOT YET PERFORMED.** No contract of this project has been deployed to Sepolia. Every field below is
blank until the deployment is actually run and its output checked. Do not fill fields in from memory or from
the local rehearsal described at the end.

All deployed tokens are valueless mock tokens and the AMM is a test AMM. This is a research demonstration,
not a production DEX, and the contracts are not audited.

## Three separate levels

| Level | Meaning | Status |
|---|---|---|
| 1. Contracts deployed | `deploy.js --network sepolia` finished and transactions are mined | Not performed |
| 2. Deployment verified | `verify-deployment.js --network sepolia` passes; explorer pages open | Not performed |
| 3. Integrated frontend flow | MetaMask on Sepolia, dashboard loads the Sepolia entry, one approval + protected swap mined | Not performed |

## 1. What you need first (none of this goes into chat or into git)

1. **A throw-away deployer wallet** created only for this. Never a wallet holding real funds.
2. **Sepolia test ETH** for it from a faucet. The preflight estimates the need (roughly 0.01–0.05 ETH at normal test-network gas prices).
3. **A Sepolia RPC URL** from a provider you trust (for example Alchemy or Infura; many need a free account).
4. Put both in `contracts/.env` (this file is git-ignored; the preflight checks that):

   ```dotenv
   SEPOLIA_RPC_URL=<your Sepolia RPC endpoint>
   SEPOLIA_DEPLOYER_KEY=<private key of the THROW-AWAY test wallet>
   FUND_ADDRESS=<optional: public address of your MetaMask test account>
   ```

## 2. Commands (run from `contracts/`)

```bash
npm ci && npx hardhat compile && npx hardhat test       # 25 passing expected
npm run preflight:sepolia                                # sends nothing; must end with "All checks passed"
npm run deploy:sepolia                                   # stops and shows the deployer address and balance
CONFIRM_SEPOLIA_DEPLOY=yes npm run deploy:sepolia        # actually deploys
npm run verify:sepolia                                   # reads everything back from the chain
CONFIRM_SEPOLIA_SMOKE=yes npm run smoke:sepolia          # optional: one protected swap from the command line
```

The deploy writes `contracts/deployments/sepolia.json` and adds a `"11155111"` entry to
`frontend/src/config/deployments.json`. The local `"31337"` entry is left untouched.

## 3. Results (fill in from the actual output)

| Item | Value |
|---|---|
| Date and time (UTC) | |
| Chain ID reported | |
| Deployer public address | |
| MEVGuardShield | |
| TestAMM | |
| TKA | |
| TKB | |
| First and last block | |
| `npm run verify:sepolia` result (e.g. "17 of 17 checks passed") | |

Deployment transactions (copy from `contracts/deployments/sepolia.json` → `transactions`):

| Step | Tx hash | Block | Explorer link |
|---|---|---|---|
| deploy TKA | | | |
| deploy TKB | | | |
| deploy TestAMM | | | |
| deploy MEVGuardShield | | | |
| add liquidity | | | |
| guard: set router | | | |
| guard: support TKA / TKB | | | |

Explorer links have the form `https://sepolia.etherscan.io/address/<address>` and `.../tx/<hash>`. Open each one
and check that it shows the contract or transaction. Contract **source** verification on Etherscan is optional;
do not claim it unless it was submitted and accepted.

## 4. Command-line smoke swap (optional)

| Item | Value |
|---|---|
| `npm run smoke:sepolia` result (e.g. "8 of 8 checks passed") | |
| Protected swap tx | |

## 5. Dashboard + MetaMask on Sepolia (level 3)

1. Restart `npm run dev` in `frontend/` so it picks up the new `deployments.json`.
2. MetaMask → turn on "Show test networks" → select **Sepolia** → select the test account (it needs a little Sepolia ETH; if `FUND_ADDRESS` was not set, use **Mint test tokens** on the wallet page).
3. Connect: the wallet page must show chain `11155111`, network `Sepolia`, and the Sepolia addresses (with explorer links).
4. Protected swap: small amount (e.g. 10 TKA) → approve → submit → wait for the receipt.

| Step | Expected | Actual | Tx hash |
|---|---|---|---|
| Connect on Sepolia | chain 11155111, Sepolia addresses shown | | — |
| Approve TKA | MetaMask approval, mined | | |
| Protected swap | status 1, SwapProtected event, balances change | | |
| Minimum-output revert (optional) | status 0, "below your minimum" | | |
| Switch back to Hardhat Local | local addresses used again | | — |

## 6. Local rehearsal (not a deployment)

Before handing this over, the whole path was rehearsed on a local Hardhat node configured to report chain ID
11155111. Preflight passed; the deploy stopped without `CONFIRM_SEPOLIA_DEPLOY=yes`; with it, all transactions
mined; the read-back passed 17 of 17 checks; the smoke swap passed 10 of 10; the local `31337` entry was not
changed. The rehearsal's addresses and hashes were then deleted, because they exist on no public network.
