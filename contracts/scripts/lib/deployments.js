/**
 * Shared helpers for deployment records.
 *
 * Each network keeps its own record:
 *   contracts/deployments/<network>.json          full record (addresses, tx hashes, blocks)
 *   frontend/src/config/deployments.json          public map keyed by chain ID, read by the dashboard
 *
 * Writing one network never touches another network's entry, so a Sepolia deployment
 * cannot overwrite the local one and local addresses are never used on Sepolia.
 */
const fs = require("fs");
const path = require("path");

const LOCAL_CHAIN_ID = 31337;
const SEPOLIA_CHAIN_ID = 11155111;
const ALLOWED_CHAIN_IDS = [LOCAL_CHAIN_ID, SEPOLIA_CHAIN_ID];
const EXPLORERS = { [SEPOLIA_CHAIN_ID]: "https://sepolia.etherscan.io" };

const CONTRACTS_DIR = path.join(__dirname, "..", "..");
const RECORD_DIR = path.join(CONTRACTS_DIR, "deployments");
const FRONTEND_SRC = path.join(CONTRACTS_DIR, "..", "frontend", "src");
const FRONTEND_MAP = path.join(FRONTEND_SRC, "config", "deployments.json");

function assertAllowedChain(chainId) {
  if (!ALLOWED_CHAIN_IDS.includes(Number(chainId))) {
    throw new Error(`refusing to use chain ${chainId}: only local (31337) and Sepolia (11155111) are allowed`);
  }
}

function recordPath(networkName) {
  return path.join(RECORD_DIR, `${networkName}.json`);
}

function readRecord(networkName) {
  const file = recordPath(networkName);
  if (!fs.existsSync(file)) throw new Error(`no deployment record at ${path.relative(CONTRACTS_DIR, file)}; deploy first`);
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

function writeRecord(networkName, record) {
  fs.mkdirSync(RECORD_DIR, { recursive: true });
  fs.writeFileSync(recordPath(networkName), JSON.stringify(record, null, 2) + "\n");
}

/** Public subset the dashboard needs. No hashes of secrets, no RPC URLs, nothing private. */
function publicEntry(record) {
  const { network, chainId, poolId, feeBps, contracts, tokens, explorer } = record;
  return { network, chainId, poolId, feeBps, contracts, tokens, ...(explorer ? { explorer } : {}) };
}

/** Insert or replace this chain's entry in the frontend map, leaving other chains untouched. */
function writeFrontendEntry(record) {
  if (!fs.existsSync(FRONTEND_SRC)) return false;
  fs.mkdirSync(path.dirname(FRONTEND_MAP), { recursive: true });
  const map = fs.existsSync(FRONTEND_MAP) ? JSON.parse(fs.readFileSync(FRONTEND_MAP, "utf8")) : {};
  map[String(record.chainId)] = publicEntry(record);
  const sorted = Object.fromEntries(Object.entries(map).sort(([a], [b]) => Number(a) - Number(b)));
  fs.writeFileSync(FRONTEND_MAP, JSON.stringify(sorted, null, 2) + "\n");
  return true;
}

function writeFrontendAbis(abis) {
  if (!fs.existsSync(FRONTEND_SRC)) return false;
  fs.mkdirSync(path.join(FRONTEND_SRC, "abi"), { recursive: true });
  for (const [name, abi] of Object.entries(abis)) {
    fs.writeFileSync(path.join(FRONTEND_SRC, "abi", `${name}.json`), JSON.stringify(abi, null, 2) + "\n");
  }
  return true;
}

function explorerLinks(chainId, record) {
  const base = EXPLORERS[Number(chainId)];
  if (!base) return null;
  const addresses = Object.fromEntries(Object.entries(record.contracts).map(([k, a]) => [k, `${base}/address/${a}`]));
  const transactions = Object.fromEntries(
    Object.entries(record.transactions || {}).map(([k, t]) => [k, `${base}/tx/${t.hash}`]),
  );
  return { base, addresses, transactions };
}

module.exports = {
  LOCAL_CHAIN_ID,
  SEPOLIA_CHAIN_ID,
  ALLOWED_CHAIN_IDS,
  EXPLORERS,
  FRONTEND_MAP,
  assertAllowedChain,
  readRecord,
  writeRecord,
  writeFrontendEntry,
  writeFrontendAbis,
  explorerLinks,
  publicEntry,
};
