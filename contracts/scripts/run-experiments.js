/**
 * Replay the simulator's paired experiments on the in-process Hardhat network.
 *
 *   npx hardhat run scripts/run-experiments.js
 *
 * Input : ../data/scenarios/evm_plan_test.json  (written by `python -m app.evaluation.run_all`)
 * Output: ../data/results/evm_runs.json
 *
 * For every scenario a fresh TestAMM is deployed with the scenario's reserves and fee. Each mode starts
 * from the same EVM snapshot; the scenario's transactions are queued and mined in ONE block in sequence
 * order. Outcomes are read from receipts and balances only. This script decides nothing: min-out and
 * deadline come from the plan (i.e. from the modelled user's choice), never from a risk score.
 */
const fs = require("fs");
const path = require("path");
const { ethers, network } = require("hardhat");

const PLAN = process.env.EVM_PLAN || path.join(__dirname, "..", "..", "data", "scenarios", "evm_plan_test.json");
const OUT = process.env.EVM_OUT || path.join(__dirname, "..", "..", "data", "results", "evm_runs.json");
const LIMIT = process.env.EVM_LIMIT ? Number(process.env.EVM_LIMIT) : Infinity;
const GAS_LIMIT = 600_000n;

async function main() {
  const plan = JSON.parse(fs.readFileSync(PLAN, "utf8"));
  const signers = await ethers.getSigners();
  const owner = signers[0];
  const Token = await ethers.getContractFactory("MockERC20");
  const tokens = { TKA: await Token.deploy("Test Token A", "TKA"), TKB: await Token.deploy("Test Token B", "TKB") };
  const shield = await (await ethers.getContractFactory("MEVGuardShield")).deploy(owner.address);
  await shield.setTokenSupported(tokens.TKA.target, true);
  await shield.setTokenSupported(tokens.TKB.target, true);
  const AMM = await ethers.getContractFactory("TestAMM");
  const max = ethers.MaxUint256;
  for (const s of signers) {
    for (const t of Object.values(tokens)) await t.connect(s).approve(shield.target, max);
  }

  const runs = [];
  const scenarios = plan.scenarios.slice(0, LIMIT);
  for (const sc of scenarios) {
    const amm = await AMM.deploy(tokens.TKA.target, tokens.TKB.target, sc.pool.fee_bps, owner.address);
    await tokens.TKA.mint(owner.address, sc.pool.reserve0);
    await tokens.TKB.mint(owner.address, sc.pool.reserve1);
    await tokens.TKA.approve(amm.target, max);
    await tokens.TKB.approve(amm.target, max);
    await amm.addLiquidity(sc.pool.reserve0, sc.pool.reserve1);
    await shield.setRouter(amm.target);

    // map the scenario's synthetic sender ids onto local test accounts (account 0 is the owner)
    const who = {};
    for (const tx of sc.sequence) if (!(tx.sender in who)) who[tx.sender] = signers[1 + Object.keys(who).length];
    for (const tx of sc.sequence) {
      await tokens[tx.token_in].mint(who[tx.sender].address, tx.amount_in);
      await tokens[tx.token_in].connect(who[tx.sender]).approve(amm.target, max);
    }
    const victimTx = sc.sequence.find((t) => t.tx_id === sc.victim_tx_id);
    const victim = who[victimTx.sender];
    const tokenOut = victimTx.token_in === "TKA" ? tokens.TKB : tokens.TKA;

    const result = { scenario_id: sc.scenario_id, family: sc.family, modes: {} };
    for (const [mode, m] of Object.entries(sc.modes)) {
      const snap = await network.provider.send("evm_snapshot");
      const before = await tokenOut.balanceOf(victim.address);
      const latest = await ethers.provider.getBlock("latest");
      const submittedAt = latest.timestamp;
      await network.provider.send("evm_setAutomine", [false]);
      await network.provider.send("evm_setNextBlockTimestamp", [submittedAt + 12]);
      const sent = [];
      for (const tx of sc.sequence) {
        const signer = who[tx.sender];
        const tokenIn = tokens[tx.token_in];
        let pending;
        if (tx.tx_id === sc.victim_tx_id && m.via_guard) {
          const out = tx.token_in === "TKA" ? tokens.TKB : tokens.TKA;
          pending = await shield.connect(signer).protectedSwap(tokenIn.target, out.target, tx.amount_in, m.min_amount_out,
            submittedAt + m.deadline_offset_seconds, { gasLimit: GAS_LIMIT });
        } else {
          pending = await amm.connect(signer).swapExactIn(tokenIn.target, tx.amount_in, 0, signer.address, { gasLimit: GAS_LIMIT });
        }
        sent.push({ tx_id: tx.tx_id, hash: pending.hash });
      }
      await network.provider.send("evm_mine");
      await network.provider.send("evm_setAutomine", [true]);

      const receipts = {};
      for (const s of sent) receipts[s.tx_id] = await ethers.provider.getTransactionReceipt(s.hash);
      const vr = receipts[sc.victim_tx_id];
      let revertError = null;
      if (vr.status === 0) {
        try {
          const trace = await network.provider.send("debug_traceTransaction", [vr.hash, { disableStorage: true, disableMemory: true, disableStack: true }]);
          const data = trace.returnValue.startsWith("0x") ? trace.returnValue : "0x" + trace.returnValue;
          const parsed = shield.interface.parseError(data) || amm.interface.parseError(data);
          revertError = parsed ? { name: parsed.name, args: parsed.args.map((a) => a.toString()) } : null;
        } catch (e) {
          revertError = null;
        }
      }
      const [r0, r1] = await amm.getReserves();
      const after = await tokenOut.balanceOf(victim.address);
      result.modes[mode] = {
        via_guard: m.via_guard,
        victim_status: vr.status === 1 ? "success" : "reverted",
        victim_actual_out: (after - before).toString(),
        victim_gas_used: vr.gasUsed.toString(),
        revert_error: revertError,
        final_reserve0: r0.toString(),
        final_reserve1: r1.toString(),
        block_number: vr.blockNumber,
        same_block: new Set(Object.values(receipts).map((r) => r.blockNumber)).size === 1,
        tx_order: sent.map((s) => ({ tx_id: s.tx_id, index: receipts[s.tx_id].index, status: receipts[s.tx_id].status })),
        victim_tx_hash: vr.hash,
      };
      await network.provider.send("evm_revert", [snap]);
    }
    runs.push(result);
  }

  const out = {
    schema: "evm-runs-1",
    generated_at: new Date().toISOString(),
    network: network.name,
    chain_id: Number((await ethers.provider.getNetwork()).chainId),
    note: "In-process Hardhat network. Hashes and gas are from this local run only; they are not public-chain transactions.",
    solc: "0.8.28 (solc-js), optimizer 200 runs, evm cancun",
    n_scenarios: runs.length,
    runs,
  };
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, JSON.stringify(out));
  console.log(`replayed ${runs.length} scenarios x ${Object.keys(scenarios[0].modes).length} modes -> ${OUT}`);
}

main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
