import { BrowserProvider, Contract, Interface } from "ethers";
import shieldAbi from "../abi/MEVGuardShield.json";
import ammAbi from "../abi/TestAMM.json";
import erc20Abi from "../abi/MockERC20.json";
import { LOCAL_RPC_URL } from "../config";
import { LOCAL_CHAIN_ID, SEPOLIA_CHAIN_ID, networkName } from "../config/networks";

const ifaces = [new Interface(shieldAbi), new Interface(ammAbi), new Interface(erc20Abi)];

/*
 * The deployment for the chain the wallet is on right now. It is set by useWallet only after the
 * wallet's real chain ID has been read and matched to a valid record, and cleared on any other chain,
 * so a contract call can never go to another network's addresses.
 */
let ACTIVE = null;
export function setActiveDeployment(deployment) { ACTIVE = deployment ?? null; }
export function activeDeployment() {
  if (!ACTIVE) throw new Error("No contracts are available for the connected network.");
  return ACTIVE;
}
const C = () => activeDeployment().contracts;
const symbolOf = (address) =>
  Object.entries(activeDeployment().tokens).find(([, t]) => t.address.toLowerCase() === String(address).toLowerCase())?.[0] ?? null;

export const hasWallet = () => typeof window !== "undefined" && Boolean(window.ethereum);
export const browserProvider = () => new BrowserProvider(window.ethereum, "any");

export function contracts(runner, deployment = activeDeployment()) {
  const c = deployment.contracts;
  return {
    shield: new Contract(c.MEVGuardShield, shieldAbi, runner),
    amm: new Contract(c.TestAMM, ammAbi, runner),
    TKA: new Contract(c.TKA, erc20Abi, runner),
    TKB: new Contract(c.TKB, erc20Abi, runner),
  };
}

/**
 * Ask the wallet to switch to a supported chain. The local Hardhat network is added if the wallet
 * does not know it. Sepolia is built into MetaMask (shown under test networks), so it is never added
 * with a third-party RPC URL from here.
 */
export async function switchToChain(chainId) {
  if (![LOCAL_CHAIN_ID, SEPOLIA_CHAIN_ID].includes(Number(chainId))) throw new Error(`Chain ${chainId} is not supported.`);
  const hex = "0x" + Number(chainId).toString(16);
  try {
    await window.ethereum.request({ method: "wallet_switchEthereumChain", params: [{ chainId: hex }] });
  } catch (err) {
    if (err?.code !== 4902) throw err;
    if (Number(chainId) !== LOCAL_CHAIN_ID) {
      throw new Error(`The wallet does not know ${networkName(chainId)}. In MetaMask, turn on "Show test networks" and select it there.`);
    }
    await window.ethereum.request({
      method: "wallet_addEthereumChain",
      params: [{ chainId: hex, chainName: "Hardhat Local", rpcUrls: [LOCAL_RPC_URL], nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 } }],
    });
  }
}

/** True only if every configured contract address has code on the connected chain. */
export async function contractsDeployed(provider, deployment = activeDeployment()) {
  const codes = await Promise.all(Object.values(deployment.contracts).map((a) => provider.getCode(a)));
  return codes.every((code) => code && code !== "0x");
}

export async function readPool(provider) {
  const { amm } = contracts(provider);
  const [[reserve0, reserve1], feeBps] = await Promise.all([amm.getReserves(), amm.feeBps()]);
  return { reserve0, reserve1, feeBps: Number(feeBps) };
}

export async function readAccount(provider, address, deployment = activeDeployment()) {
  const c = contracts(provider, deployment);
  const guard = deployment.contracts.MEVGuardShield;
  const [eth, tka, tkb, allowA, allowB] = await Promise.all([
    provider.getBalance(address), c.TKA.balanceOf(address), c.TKB.balanceOf(address),
    c.TKA.allowance(address, guard), c.TKB.allowance(address, guard),
  ]);
  return { eth, balances: { TKA: tka, TKB: tkb }, allowances: { TKA: allowA, TKB: allowB } };
}

/**
 * Swaps waiting in the node's pending block, decoded into the API's transaction schema.
 * Works on a local development node. It is NOT a production mempool monitor: transactions
 * submitted after this call, or through private order flow, cannot be seen.
 */
export async function readPendingSwaps(provider, poolId) {
  const block = await provider.send("eth_getBlockByNumber", ["pending", true]);
  const out = [];
  for (const tx of block?.transactions ?? []) {
    if (typeof tx !== "object" || !tx.to) continue;
    const to = tx.to.toLowerCase();
    let tokenIn = null, amountIn = null, minOut = null;
    try {
      if (to === C().TestAMM.toLowerCase()) {
        const d = ifaces[1].decodeFunctionData("swapExactIn", tx.input);
        [tokenIn, amountIn, minOut] = [d[0], d[1], d[2]];
      } else if (to === C().MEVGuardShield.toLowerCase()) {
        const d = ifaces[0].decodeFunctionData("protectedSwap", tx.input);
        [tokenIn, amountIn, minOut] = [d[0], d[2], d[3]];
      } else continue;
    } catch { continue; }
    const symIn = symbolOf(tokenIn);
    const fee = tx.maxPriorityFeePerGas ?? tx.gasPrice;
    out.push({
      tx_id: tx.hash, source: "local-evm", status: "pending", sequence_index: out.length, observed_at: Date.now(),
      sender: tx.from, recipient: tx.from, router_or_pool: poolId, token_in: symIn,
      token_out: symIn ? (symIn === "TKA" ? "TKB" : "TKA") : null,
      direction: symIn ? (symIn === "TKA" ? "token0_to_token1" : "token1_to_token0") : null,
      amount_in: amountIn.toString(), min_amount_out: minOut > 0n ? minOut.toString() : null,
      gas_limit: Number(BigInt(tx.gas)), priority_fee: fee ? Number(BigInt(fee) / 10n ** 9n) : null, nonce: Number(BigInt(tx.nonce)),
    });
  }
  return out;
}

/** Decode a custom error from any of the project ABIs. */
export function decodeRevertData(data) {
  if (!data || data === "0x") return null;
  for (const iface of ifaces) {
    try {
      const parsed = iface.parseError(data);
      if (parsed) return { name: parsed.name, args: parsed.args.map((a) => a.toString()), signature: parsed.signature };
    } catch { /* try next ABI */ }
  }
  return { name: "UnknownError", args: [], signature: data.slice(0, 10) };
}

/** Hash of a transaction that a node mined even though it answered the send request with an error. */
export function findTxHash(err) {
  for (const c of [err?.data, err?.info?.error?.data, err?.error?.data]) {
    if (c && typeof c === "object" && /^0x[0-9a-fA-F]{64}$/.test(c.txHash ?? "")) return c.txHash;
  }
  return null;
}

function errorData(err) {
  for (const c of [err?.data, err?.info?.error?.data, err?.error?.data]) {
    if (typeof c === "string") return c;
    if (c && typeof c.data === "string") return c.data;
  }
  return null;
}

/** Turn a wallet / provider error into something the UI can state precisely. */
export function describeError(err) {
  if (err?.code === 4001 || err?.code === "ACTION_REJECTED" || err?.info?.error?.code === 4001) {
    return { kind: "rejected", message: "You rejected the request in the wallet. Nothing was sent." };
  }
  if (err?.code === "INSUFFICIENT_FUNDS") {
    return { kind: "insufficient_funds", message: "The account does not have enough ETH to pay for gas." };
  }
  const data = errorData(err);
  const decoded = typeof data === "string" ? decodeRevertData(data) : null;
  if (decoded) return { kind: "revert", decoded, message: explainRevert(decoded) };
  if (err?.code === "CALL_EXCEPTION") return { kind: "revert", decoded: null, message: err.shortMessage || "The transaction reverted." };
  return { kind: "other", message: err?.shortMessage || err?.message || String(err) };
}

export function explainRevert(d) {
  switch (d.name) {
    case "InsufficientOutput": return `Output ${d.args[0]} base units is below your minimum ${d.args[1]}. The swap was reverted and your input tokens were not spent.`;
    case "DeadlineExpired": return `The deadline (${d.args[0]}) passed before execution (block time ${d.args[1]}).`;
    case "ERC20InsufficientAllowance": return "The guard contract is not approved to spend enough of your input token.";
    case "ERC20InsufficientBalance": return "Your balance of the input token is too low.";
    case "UnsupportedToken": return `Token ${d.args[0]} is not enabled in the guard contract.`;
    case "InvalidAmount": return "Amount and minimum output must both be greater than zero.";
    default: return `Reverted with ${d.name}(${d.args.join(", ")}).`;
  }
}

/** Dry-run the protected swap. Returns { ok, out } or { ok: false, error }. No transaction is sent. */
export async function preflight(signer, p) {
  const { shield } = contracts(signer);
  try {
    const out = await shield.protectedSwap.staticCall(p.tokenIn, p.tokenOut, p.amountIn, p.minAmountOut, p.deadline);
    return { ok: true, out };
  } catch (err) {
    return { ok: false, error: describeError(err) };
  }
}

/** After a mined revert, replay the call at that block to recover the custom error (best effort). */
export async function replayRevert(provider, tx, receipt) {
  try {
    await provider.call({ to: tx.to, from: tx.from, data: tx.data, blockTag: receipt.blockNumber });
    return null;
  } catch (err) {
    return describeError(err);
  }
}

export function findSwapProtected(receipt) {
  for (const log of receipt.logs) {
    if (log.address.toLowerCase() !== C().MEVGuardShield.toLowerCase()) continue;
    try {
      const parsed = ifaces[0].parseLog(log);
      if (parsed?.name === "SwapProtected") return parsed.args;
    } catch { /* not ours */ }
  }
  return null;
}
