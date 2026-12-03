/**
 * Which chains the dashboard supports, and how it picks a deployment for the connected chain.
 *
 * Pure functions with no browser or Vite dependency, so they run under `node --test`.
 * Rules:
 *   - only chain IDs listed in SUPPORTED_NETWORKS can ever be used (local Hardhat and Sepolia);
 *   - a deployment is chosen only AFTER the wallet's actual chain ID is known, and only the
 *     entry recorded for that exact chain ID is used (no fallback to another chain's addresses);
 *   - an entry is used only if it is well formed (addresses, chain ID, token map) - otherwise
 *     contract actions stay disabled.
 */

export const LOCAL_CHAIN_ID = 31337;
export const SEPOLIA_CHAIN_ID = 11155111;

export const SUPPORTED_NETWORKS = Object.freeze({
  [LOCAL_CHAIN_ID]: Object.freeze({ chainId: LOCAL_CHAIN_ID, name: "Hardhat Local", explorer: null }),
  [SEPOLIA_CHAIN_ID]: Object.freeze({ chainId: SEPOLIA_CHAIN_ID, name: "Sepolia", explorer: "https://sepolia.etherscan.io" }),
});

const CONTRACT_NAMES = ["MEVGuardShield", "TestAMM", "TKA", "TKB"];
const ADDRESS = /^0x[0-9a-fA-F]{40}$/;
const ZERO = "0x0000000000000000000000000000000000000000";

export const networkName = (chainId) => SUPPORTED_NETWORKS[chainId]?.name ?? `chain ${chainId}`;

/** List of problems with a deployment entry for `chainId`; empty when it can be used. */
export function validateDeployment(entry, chainId) {
  const problems = [];
  if (!entry || typeof entry !== "object") return ["no deployment entry"];
  if (Number(entry.chainId) !== Number(chainId)) problems.push(`entry is recorded for chain ${entry.chainId}, not ${chainId}`);
  const c = entry.contracts || {};
  for (const name of CONTRACT_NAMES) {
    if (!ADDRESS.test(c[name] ?? "")) problems.push(`${name} address missing or malformed`);
    else if (c[name].toLowerCase() === ZERO) problems.push(`${name} address is the zero address`);
  }
  const lower = CONTRACT_NAMES.map((n) => String(c[n] ?? "").toLowerCase()).filter(Boolean);
  if (new Set(lower).size !== lower.length) problems.push("two contracts share one address");
  for (const sym of ["TKA", "TKB"]) {
    const t = entry.tokens?.[sym];
    if (!t || String(t.address).toLowerCase() !== String(c[sym]).toLowerCase()) problems.push(`token map for ${sym} does not match the contract address`);
    else if (Number(t.decimals) !== 18) problems.push(`${sym} decimals must be 18`);
  }
  if (typeof entry.poolId !== "string" || !entry.poolId) problems.push("poolId missing");
  return problems;
}

/**
 * Decide what the dashboard may do on `chainId`.
 *   ready        supported chain with a valid deployment entry -> contract actions allowed
 *   unsupported  chain is not local Hardhat or Sepolia (e.g. Ethereum mainnet) -> disabled
 *   missing      supported chain but nothing deployed there yet -> disabled
 *   invalid      supported chain but the entry fails validation -> disabled
 */
export function selectNetwork(chainId, deployments) {
  const id = Number(chainId);
  if (!Number.isInteger(id) || id <= 0) return { status: "unsupported", chainId: id, network: null, deployment: null, problems: ["no chain ID"] };
  const network = SUPPORTED_NETWORKS[id] ?? null;
  if (!network) return { status: "unsupported", chainId: id, network: null, deployment: null, problems: [] };
  const entry = deployments?.[String(id)];
  if (!entry) return { status: "missing", chainId: id, network, deployment: null, problems: [] };
  const problems = validateDeployment(entry, id);
  if (problems.length) return { status: "invalid", chainId: id, network, deployment: null, problems };
  return { status: "ready", chainId: id, network, deployment: entry, problems: [] };
}

/** Supported chains that have a valid deployment, in chain-ID order. */
export function availableNetworks(deployments) {
  return Object.keys(SUPPORTED_NETWORKS)
    .map(Number)
    .filter((id) => selectNetwork(id, deployments).status === "ready")
    .sort((a, b) => a - b)
    .map((id) => SUPPORTED_NETWORKS[id]);
}

/** Block-explorer link for a transaction or address, or null on chains without one (local). */
export function explorerUrl(chainId, kind, value) {
  const base = SUPPORTED_NETWORKS[Number(chainId)]?.explorer;
  if (!base || !value) return null;
  return `${base}/${kind === "tx" ? "tx" : "address"}/${value}`;
}

/** One-line description of a non-ready selection, for status bars and blocked screens. */
export function describeSelection(selection, deployments) {
  const where = availableNetworks(deployments).map((n) => `${n.chainId} (${n.name})`).join(" or ") || "none configured";
  switch (selection.status) {
    case "ready": return `${selection.network.name} (chain ${selection.chainId})`;
    case "unsupported": return `Wrong network: chain ${selection.chainId} is not supported. Use ${where}.`;
    case "missing": return `Wrong network: nothing is deployed on ${selection.network.name} (chain ${selection.chainId}) yet. Use ${where}.`;
    case "invalid": return `Wrong network: the ${selection.network.name} deployment record is invalid (${selection.problems[0]}).`;
    default: return "Unknown network state.";
  }
}
