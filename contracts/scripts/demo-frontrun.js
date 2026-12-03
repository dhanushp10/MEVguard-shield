/**
 * Local demonstration helper: queue an attacker-style buy in the local node's pending pool.
 *
 *   npx hardhat run scripts/demo-frontrun.js --network localhost
 *
 * 1. switches the local node to manual mining;
 * 2. queues a large TKA -> TKB buy from test account #2 (it stays pending);
 * 3. waits until another transaction (your protected swap from the dashboard) is pending, or WAIT_SECONDS;
 * 4. mines one block (pending order = arrival order) and restores automine.
 *
 * The dashboard reads the pending pool, shows the trade ahead of yours and suggests a minimum output.
 * Local test network only.
 */
const { ethers, network } = require("hardhat");
const deployment = require("../deployments/localhost.json");

const FRONT_TOKENS = BigInt(process.env.FRONT_TOKENS || "40000");
const WAIT_SECONDS = Number(process.env.WAIT_SECONDS || "300");

async function pendingCount() {
  const block = await network.provider.send("eth_getBlockByNumber", ["pending", false]);
  return block.transactions.length;
}

async function main() {
  if (network.name !== "localhost") throw new Error("run with --network localhost");
  const attacker = (await ethers.getSigners())[2];
  const amm = await ethers.getContractAt("TestAMM", deployment.contracts.TestAMM, attacker);
  const tka = await ethers.getContractAt("MockERC20", deployment.contracts.TKA, attacker);
  const amount = FRONT_TOKENS * 10n ** 18n;
  await (await tka.mint(attacker.address, amount)).wait();
  await (await tka.approve(amm.target, amount)).wait();

  await network.provider.send("evm_setAutomine", [false]);
  try {
    const tx = await amm.swapExactIn(tka.target, amount, 0, attacker.address, { gasLimit: 300_000 });
    console.log(`pending front-run-like buy of ${FRONT_TOKENS} TKA: ${tx.hash}`);
    console.log(`now analyse and submit a TKA -> TKB swap in the dashboard (waiting up to ${WAIT_SECONDS}s)...`);
    const deadline = Date.now() + WAIT_SECONDS * 1000;
    while (Date.now() < deadline && (await pendingCount()) < 2) await new Promise((r) => setTimeout(r, 1000));
    console.log(`pending transactions: ${await pendingCount()}; mining one block`);
  } finally {
    await network.provider.send("evm_mine");
    await network.provider.send("evm_setAutomine", [true]);
  }
}

main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
