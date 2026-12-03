// Run: cd frontend && npm test      (Node's built-in test runner, no extra dependency)
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  LOCAL_CHAIN_ID, SEPOLIA_CHAIN_ID, availableNetworks, describeSelection, explorerUrl, selectNetwork, validateDeployment,
} from "../src/config/networks.js";

const entry = (chainId, seed) => {
  const a = (n) => "0x" + String(seed * 10 + n).padStart(40, "0");
  return {
    network: chainId === LOCAL_CHAIN_ID ? "localhost" : "sepolia", chainId, poolId: "demo-pool", feeBps: 30,
    contracts: { MEVGuardShield: a(1), TestAMM: a(2), TKA: a(3), TKB: a(4) },
    tokens: { TKA: { address: a(3), decimals: 18 }, TKB: { address: a(4), decimals: 18 } },
  };
};
const LOCAL = entry(LOCAL_CHAIN_ID, 1);
const SEPOLIA = entry(SEPOLIA_CHAIN_ID, 2);
const BOTH = { [LOCAL_CHAIN_ID]: LOCAL, [SEPOLIA_CHAIN_ID]: SEPOLIA };
const ONLY_LOCAL = { [LOCAL_CHAIN_ID]: LOCAL };

test("chain 31337 selects only the local deployment", () => {
  const s = selectNetwork(31337, BOTH);
  assert.equal(s.status, "ready");
  assert.equal(s.deployment, LOCAL);
  assert.notEqual(s.deployment.contracts.MEVGuardShield, SEPOLIA.contracts.MEVGuardShield);
});

test("chain 11155111 selects only the Sepolia deployment", () => {
  const s = selectNetwork(11155111, BOTH);
  assert.equal(s.status, "ready");
  assert.equal(s.deployment, SEPOLIA);
  assert.equal(s.network.name, "Sepolia");
});

test("chain ID given as a hex-derived number or string is handled the same", () => {
  assert.equal(selectNetwork(Number(BigInt("0x7a69")), BOTH).deployment, LOCAL);
  assert.equal(selectNetwork("11155111", BOTH).deployment, SEPOLIA);
});

test("Ethereum mainnet and other chains are unsupported and get no deployment", () => {
  for (const id of [1, 5, 10, 137, 8453, 17000]) {
    const s = selectNetwork(id, BOTH);
    assert.equal(s.status, "unsupported", `chain ${id}`);
    assert.equal(s.deployment, null);
  }
});

test("a mainnet entry slipped into the map is still refused", () => {
  const s = selectNetwork(1, { ...BOTH, 1: entry(1, 3) });
  assert.equal(s.status, "unsupported");
  assert.equal(s.deployment, null);
});

test("missing or zero chain ID is never ready", () => {
  for (const id of [undefined, null, 0, NaN, -1]) assert.notEqual(selectNetwork(id, BOTH).status, "ready");
});

test("Sepolia without a deployment is 'missing' and never falls back to local addresses", () => {
  const s = selectNetwork(SEPOLIA_CHAIN_ID, ONLY_LOCAL);
  assert.equal(s.status, "missing");
  assert.equal(s.deployment, null);
});

test("local without a deployment is 'missing'", () => {
  assert.equal(selectNetwork(LOCAL_CHAIN_ID, { [SEPOLIA_CHAIN_ID]: SEPOLIA }).status, "missing");
});

test("an entry filed under the wrong chain key is invalid", () => {
  const s = selectNetwork(SEPOLIA_CHAIN_ID, { [SEPOLIA_CHAIN_ID]: LOCAL });
  assert.equal(s.status, "invalid");
  assert.equal(s.deployment, null);
  assert.match(s.problems[0], /recorded for chain 31337/);
});

test("malformed, zero and duplicate addresses make an entry invalid", () => {
  const bad = structuredClone(LOCAL); bad.contracts.TestAMM = "0x1234";
  assert.equal(selectNetwork(LOCAL_CHAIN_ID, { [LOCAL_CHAIN_ID]: bad }).status, "invalid");
  const zero = structuredClone(LOCAL); zero.contracts.MEVGuardShield = "0x" + "0".repeat(40);
  assert.match(validateDeployment(zero, LOCAL_CHAIN_ID).join(), /zero address/);
  const dup = structuredClone(LOCAL); dup.contracts.TestAMM = dup.contracts.MEVGuardShield;
  assert.match(validateDeployment(dup, LOCAL_CHAIN_ID).join(), /share one address/);
});

test("token map must match the contract addresses and use 18 decimals", () => {
  const t = structuredClone(LOCAL); t.tokens.TKA.address = t.contracts.TKB;
  assert.match(validateDeployment(t, LOCAL_CHAIN_ID).join(), /token map for TKA/);
  const d = structuredClone(LOCAL); d.tokens.TKB.decimals = 6;
  assert.match(validateDeployment(d, LOCAL_CHAIN_ID).join(), /decimals/);
});

test("a valid entry has no problems", () => {
  assert.deepEqual(validateDeployment(LOCAL, LOCAL_CHAIN_ID), []);
  assert.deepEqual(validateDeployment(SEPOLIA, SEPOLIA_CHAIN_ID), []);
});

test("available networks lists only supported chains with a valid deployment", () => {
  assert.deepEqual(availableNetworks(BOTH).map((n) => n.chainId), [31337, 11155111]);
  assert.deepEqual(availableNetworks(ONLY_LOCAL).map((n) => n.chainId), [31337]);
  assert.deepEqual(availableNetworks({}).map((n) => n.chainId), []);
});

test("explorer links exist for Sepolia only", () => {
  assert.equal(explorerUrl(SEPOLIA_CHAIN_ID, "tx", "0xabc"), "https://sepolia.etherscan.io/tx/0xabc");
  assert.equal(explorerUrl(SEPOLIA_CHAIN_ID, "address", "0xdef"), "https://sepolia.etherscan.io/address/0xdef");
  assert.equal(explorerUrl(LOCAL_CHAIN_ID, "tx", "0xabc"), null);
  assert.equal(explorerUrl(1, "tx", "0xabc"), null);
});

test("wrong-network messages name the chain and where to go", () => {
  const msg = describeSelection(selectNetwork(1, ONLY_LOCAL), ONLY_LOCAL);
  assert.match(msg, /^Wrong network/);
  assert.match(msg, /chain 1 /);
  assert.match(msg, /31337 \(Hardhat Local\)/);
  assert.match(describeSelection(selectNetwork(SEPOLIA_CHAIN_ID, ONLY_LOCAL), ONLY_LOCAL), /nothing is deployed on Sepolia/);
});

test("switching chains changes the selection each time (no stale deployment)", () => {
  const sequence = [31337, 1, 11155111, 31337].map((id) => selectNetwork(id, BOTH));
  assert.deepEqual(sequence.map((s) => s.status), ["ready", "unsupported", "ready", "ready"]);
  assert.equal(sequence[0].deployment, LOCAL);
  assert.equal(sequence[1].deployment, null);
  assert.equal(sequence[2].deployment, SEPOLIA);
  assert.equal(sequence[3].deployment, LOCAL);
});

test("the committed deployments.json passes validation for every chain it lists", async () => {
  const { readFile } = await import("node:fs/promises");
  const map = JSON.parse(await readFile(new URL("../src/config/deployments.json", import.meta.url), "utf8"));
  assert.ok(Object.keys(map).length > 0);
  for (const [id, e] of Object.entries(map)) {
    assert.ok([LOCAL_CHAIN_ID, SEPOLIA_CHAIN_ID].includes(Number(id)), `unexpected chain ${id}`);
    assert.deepEqual(validateDeployment(e, Number(id)), [], `chain ${id}`);
  }
});
