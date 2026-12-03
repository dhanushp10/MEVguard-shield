/**
 * Read a deployment back from the chain and check it independently of the deploy output.
 * Sends no transaction.
 *
 *   npx hardhat run scripts/verify-deployment.js --network localhost
 *   npx hardhat run scripts/verify-deployment.js --network sepolia
 *
 * Exits non-zero if any check fails.
 */
const { ethers, network } = require("hardhat");
const { assertAllowedChain, readRecord, publicEntry, FRONTEND_MAP } = require("./lib/deployments");
const fs = require("fs");

const results = [];
const check = (name, ok, detail = "") => {
  results.push(Boolean(ok));
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  -- " + detail : ""}`);
};
const same = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();

async function main() {
  const record = readRecord(network.name);
  const chainId = Number((await ethers.provider.getNetwork()).chainId);
  assertAllowedChain(chainId);
  console.log(`verifying contracts/deployments/${network.name}.json against chain ${chainId}\n`);

  check("record chain ID matches the connected chain", record.chainId === chainId, `record ${record.chainId}, chain ${chainId}`);
  const C = record.contracts;
  for (const [name, address] of Object.entries(C)) {
    const code = await ethers.provider.getCode(address);
    check(`${name} has bytecode at ${address}`, code && code !== "0x", `${(code.length - 2) / 2} bytes`);
  }

  const shield = await ethers.getContractAt("MEVGuardShield", C.MEVGuardShield);
  const amm = await ethers.getContractAt("TestAMM", C.TestAMM);
  const tka = await ethers.getContractAt("MockERC20", C.TKA);
  const tkb = await ethers.getContractAt("MockERC20", C.TKB);

  check("guard router is the TestAMM", same(await shield.router(), C.TestAMM));
  check("guard supports TKA", await shield.isTokenSupported(C.TKA));
  check("guard supports TKB", await shield.isTokenSupported(C.TKB));
  check("guard owner is the deployer", same(await shield.owner(), record.deployer));
  check("AMM token0 is TKA and token1 is TKB", same(await amm.token0(), C.TKA) && same(await amm.token1(), C.TKB));
  check("AMM fee matches the record", Number(await amm.feeBps()) === record.feeBps, `${await amm.feeBps()} bps`);
  const [r0, r1] = await amm.getReserves();
  check("AMM has seeded liquidity", r0 > 0n && r1 > 0n, `${ethers.formatUnits(r0, 18)} TKA / ${ethers.formatUnits(r1, 18)} TKB`);
  for (const [sym, token] of [["TKA", tka], ["TKB", tkb]]) {
    check(`${sym} symbol and 18 decimals`, (await token.symbol()) === sym && Number(await token.decimals()) === 18);
  }
  for (const address of record.fundedAccounts || []) {
    const [a, b] = await Promise.all([tka.balanceOf(address), tkb.balanceOf(address)]);
    check(`funded account ${address} holds test tokens`, a > 0n && b > 0n, `${ethers.formatUnits(a, 18)} TKA, ${ethers.formatUnits(b, 18)} TKB`);
  }
  const txs = Object.entries(record.transactions || {});
  const badTx = [];
  for (const [label, t] of txs) {
    const receipt = await ethers.provider.getTransactionReceipt(t.hash);
    if (!receipt || receipt.status !== 1 || receipt.blockNumber !== t.blockNumber) badTx.push(label);
  }
  check(`all ${txs.length} recorded transactions are mined with status 1 at the recorded blocks`,
    txs.length > 0 && badTx.length === 0, badTx.length ? `problem: ${badTx.join(", ")}` : "");

  if (fs.existsSync(FRONTEND_MAP)) {
    const entry = JSON.parse(fs.readFileSync(FRONTEND_MAP, "utf8"))[String(chainId)];
    check("frontend deployments.json entry for this chain matches the record",
      entry && JSON.stringify(entry) === JSON.stringify(publicEntry(record)));
  }

  const failed = results.filter((ok) => !ok).length;
  console.log(failed ? `\n${failed} of ${results.length} checks failed.` : `\n${results.length} of ${results.length} checks passed.`);
  process.exitCode = failed ? 1 : 0;
}

main().catch((e) => {
  console.error(e.message || e);
  process.exitCode = 1;
});
