/**
 * Sepolia preflight. Sends NO transaction and never prints a secret.
 *
 *   cd contracts && npm run preflight:sepolia
 *
 * Reads SEPOLIA_RPC_URL and SEPOLIA_DEPLOYER_KEY from contracts/.env (git-ignored) or the shell,
 * then checks: both are set, the key is well formed, the endpoint really is Sepolia (11155111),
 * the deployer's public address, its test-ETH balance against an estimated deployment cost,
 * and that .env is ignored by git. Exits non-zero if any check fails.
 */
const path = require("path");
const fs = require("fs");
require("dotenv").config({ path: path.join(__dirname, "..", ".env"), quiet: true });
const { ethers } = require("ethers");
const { SEPOLIA_CHAIN_ID } = require("./lib/deployments");

// Total gas of a full deploy.js run (4 contracts + 8 setup transactions, one FUND_ADDRESS),
// measured on the local Hardhat network and rounded up. Re-measure if the contracts change.
const DEPLOY_GAS_ESTIMATE = 4_000_000n;
const SAFETY_FACTOR = 2n;

const results = [];
const check = (name, ok, detail = "") => {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  -- " + detail : ""}`);
};

async function rpcCall(url, method, params = [], timeoutMs = 15000) {
  let res;
  try {
    res = await fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (e) {
    throw new Error(e.name === "TimeoutError" ? "no answer within 15 s" : "connection failed");
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const body = await res.json().catch(() => null);
  if (!body || body.error || body.result === undefined) throw new Error(body?.error?.message || "invalid JSON-RPC answer");
  return body.result;
}

function gitignoreCoversEnv() {
  const file = path.join(__dirname, "..", "..", ".gitignore");
  if (!fs.existsSync(file)) return false;
  const lines = fs.readFileSync(file, "utf8").split(/\r?\n/).map((l) => l.trim());
  return lines.includes(".env") && lines.includes(".env.*");
}

async function main() {
  const rpc = process.env.SEPOLIA_RPC_URL || "";
  const key = process.env.SEPOLIA_DEPLOYER_KEY || "";

  check("SEPOLIA_RPC_URL configured", Boolean(rpc), rpc ? "yes (value hidden)" : "no");
  check("SEPOLIA_DEPLOYER_KEY configured", Boolean(key), key ? "yes (value hidden)" : "no");
  check(".env is ignored by git", gitignoreCoversEnv());
  if (process.env.FUND_ADDRESS) check("FUND_ADDRESS is a valid public address", ethers.isAddress(process.env.FUND_ADDRESS), process.env.FUND_ADDRESS);
  if (!rpc || !key) return finish();

  let wallet;
  try {
    wallet = new ethers.Wallet(key.startsWith("0x") ? key : `0x${key}`);
    check("deployer key is well formed", true);
    console.log(`      deployer public address: ${wallet.address}`);
  } catch {
    check("deployer key is well formed", false, "expected a 32-byte hex private key of a throw-away test wallet");
    return finish();
  }

  let chainId;
  try {
    chainId = Number(BigInt(await rpcCall(rpc, "eth_chainId")));
  } catch (e) {
    // the message never includes the URL, which may carry an API key
    check("RPC endpoint reachable", false, e.message);
    return finish();
  }
  check("RPC endpoint reachable", true);
  check("endpoint is Sepolia (chain 11155111)", chainId === SEPOLIA_CHAIN_ID, `chain ${chainId}`);
  if (chainId !== SEPOLIA_CHAIN_ID) return finish();

  const provider = new ethers.JsonRpcProvider(rpc, ethers.Network.from(SEPOLIA_CHAIN_ID), { staticNetwork: true });
  const [balance, fee] = await Promise.all([provider.getBalance(wallet.address), provider.getFeeData()]);
  const price = fee.maxFeePerGas ?? fee.gasPrice ?? 0n;
  const needed = DEPLOY_GAS_ESTIMATE * price * SAFETY_FACTOR;
  check(
    "deployer has enough Sepolia ETH",
    balance > 0n && balance >= needed,
    `balance ${ethers.formatEther(balance)} ETH, estimated need ${ethers.formatEther(needed)} ETH ` +
      `(${DEPLOY_GAS_ESTIMATE} gas x ${ethers.formatUnits(price, "gwei")} gwei x ${SAFETY_FACTOR})`,
  );
  return finish();
}

function finish() {
  const failed = results.filter((ok) => !ok).length;
  console.log(failed ? `\n${failed} check(s) failed. Nothing was sent.` : "\nAll checks passed. Nothing was sent.");
  if (!failed) {
    console.log("To deploy:  CONFIRM_SEPOLIA_DEPLOY=yes npx hardhat run scripts/deploy.js --network sepolia");
  }
  process.exitCode = failed ? 1 : 0;
}

main().catch((e) => {
  console.error(e.shortMessage || e.message || e);
  process.exitCode = 1;
});
