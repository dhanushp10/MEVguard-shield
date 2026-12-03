# Real MetaMask extension test — Hardhat Local (chain 31337)

**Status: NOT YET PERFORMED.** Every result below is blank until a person runs the case in a browser with the
official MetaMask extension and fills it in. The automated browser check (`frontend/e2e/wallet-flow.e2e.cjs`)
uses an injected test wallet, not MetaMask, so it does not count as this test.

Fill in a row only with what you actually saw. Do not copy results from the automated check.

## Environment

| Item | Value |
|---|---|
| Date | |
| Tester | |
| Operating system | |
| Browser and version | |
| MetaMask version (Settings → About) | |
| Test account (public address only) | |
| Commit / zip used | |
| Local deployment: MEVGuardShield address | |
| Local deployment: TestAMM / TKA / TKB | |

Never write a seed phrase or private key here, and never screenshot one.

## Setup (about 15 minutes)

1. Install MetaMask from its official site into a desktop browser. Use a **new test account**, not one that holds real funds.
2. Terminal 1: `cd contracts && npx hardhat node`. It prints 20 test accounts with private keys. These keys are
   public, known to everyone, and must only ever be used on this local network.
3. In MetaMask: add a network manually: name `Hardhat Local`, RPC URL `http://127.0.0.1:8545`, chain ID `31337`, symbol `ETH`.
   (The dashboard's wallet page can also offer to add it.)
4. In MetaMask: import **Account #1** from the node's list (not #0, which deploys the contracts).
5. Terminal 2: `cd contracts && FUND_ADDRESS=<that account's public address> npx hardhat run scripts/deploy.js --network localhost`
   then `npm run verify:local` (expect "19 of 19 checks passed" or more if more accounts were funded).
6. Terminal 3: `cd backend && uvicorn app.main:app --port 8000`
7. Terminal 4: `cd frontend && npm run dev`, then open `http://localhost:5173`.

If you restart the Hardhat node, all chain state is lost: redeploy (step 5) and, in MetaMask,
Settings → Advanced → **Clear activity tab data** so MetaMask does not reuse old nonces.

## Cases

Screenshots go in `docs/manual-tests/metamask-local/screenshots/` using the file name in the last column.

| ID | Test | Steps | Expected result | Actual result | Pass/Fail | Tx hash (local) | Screenshot |
|---|---|---|---|---|---|---|---|
| MM-01 | Not connected | Open the app with MetaMask installed but not yet connected to the site | Sidebar says "Not connected"; no account shown | | | — | mm01-disconnected.png |
| MM-02 | Connect | Wallet page → Connect MetaMask → approve in MetaMask | Exact public address shown; matches MetaMask | | | — | mm02-connected.png |
| MM-03 | Network check | After connecting on Hardhat Local | Chain ID 31337, network "Hardhat Local", balances shown, no warning | | | — | mm03-network.png |
| MM-04 | Wrong network | Switch MetaMask to Ethereum Mainnet or Sepolia | "Wrong network" warning; swap page blocked; "Switch to Hardhat Local (31337)" button works | | | — | mm04-wrong-network.png |
| MM-05 | Account change | With the page connected, select another account in MetaMask | Address and balances update without reload | | | — | mm05-account-change.png |
| MM-06 | Token approval | Protected swap → TKA, 1000 → Get quote → Analyse → review → Confirm → Approve | MetaMask shows an approval (spending cap) request for TKA to the MEVGuardShield address; after confirming, the Swap button appears | | | | mm06-approval.png |
| MM-07 | Successful protected swap | Continue MM-06 → Submit swap → confirm in MetaMask | Result "success" only after the receipt; status 1; SwapProtected event; TKA/TKB balances change by the shown amounts | | | | mm07-success.png |
| MM-08 | Reject | Start another swap → in MetaMask press **Reject** | UI says nothing was sent; no hash; balances unchanged | | | — | mm08-rejected.png |
| MM-09 | Minimum-output failure | Terminal: `npx hardhat run scripts/demo-frontrun.js --network localhost`, then analyse and submit a TKA→TKB swap with the suggested minimum, confirm in MetaMask | Mined with status 0; UI shows "below your minimum"; no SwapProtected event; your tokens untouched | | | | mm09-revert.png |
| MM-10 | Expired deadline | Review step → set the deadline to **1** second → Confirm → Submit swap → wait about 10 seconds before pressing Confirm in MetaMask | Mined with status 0 and the UI reports the deadline passed (DeadlineExpired); no success shown; tokens untouched | | | | mm10-deadline.png |
| MM-11 | Disconnect | Wallet page → "Disconnect from this page" | Page shows Not connected. Note: this only clears the page; site permission stays in MetaMask (Connected sites) until removed there | | | — | mm11-disconnect.png |
| MM-12 | Refresh and reconnect | Reload the page → Connect | Same account, chain 31337 and contract addresses recovered | | | — | mm12-reconnect.png |

## What differed from the injected-wallet check

(Write down anything MetaMask did differently: extra pop-ups, gas estimation errors, nonce problems, wording.)

## Limitations

- Local chain only; transactions and hashes above exist only on that local node.
- Mock tokens with no value; the contracts are not audited.
