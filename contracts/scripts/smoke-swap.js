/**
 * One protected swap from the command line, checked against the chain.
 *
 *   npx hardhat run scripts/smoke-swap.js --network localhost
 *   CONFIRM_SEPOLIA_SMOKE=yes npx hardhat run scripts/smoke-swap.js --network sepolia
 *
 * 1. a protected TKA -> TKB swap with a 0.5 % minimum: receipt status 1, SwapProtected event,
 *    event output equals the balance change, input spent exactly;
 * 2. a minimum above the possible output: dry run reverts with InsufficientOutput;
 * 3. a deadline in the past: dry run reverts with DeadlineExpired;
 * 4. local only (or SMOKE_SEND_REVERT=yes on Sepolia): the too-high minimum is actually sent,
 *    mined with status 0, and the user's balances do not change (atomic revert).
 *
 * Valueless mock tokens only. On Sepolia this sends real (test-ETH) transactions.
 */
const { ethers, network } = require("hardhat");
const { LOCAL_CHAIN_ID, SEPOLIA_CHAIN_ID, assertAllowedChain, readRecord, explorerLinks } = require("./lib/deployments");

const ONE = 10n ** 18n;
const AMOUNT = 10n * ONE;
const results = [];
const hashes = {};
const check = (name, ok, detail = "") => {
  results.push(Boolean(ok));
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  -- " + detail : ""}`);
};

function revertName(err, iface) {
  if (err?.revert?.name) return err.revert.name;
  for (const d of [err?.data, err?.info?.error?.data, err?.error?.data]) {
    const data = typeof d === "string" ? d : d?.data;
    if (typeof data === "string" && data.length >= 10) {
      try { return iface.parseError(data)?.name ?? null; } catch { /* unknown */ }
    }
  }
  return null;
}

function findTxHash(err) {
  for (const c of [err?.data, err?.error?.data, err?.info?.error?.data, err?.error?.error?.data]) {
    if (c && typeof c === "object" && /^0x[0-9a-fA-F]{64}$/.test(c.txHash ?? "")) return c.txHash;
  }
  const m = String(err?.message ?? "").match(/0x[0-9a-fA-F]{64}/);
  return m ? m[0] : null;
}

async function main() {
  const chainId = Number((await ethers.provider.getNetwork()).chainId);
  assertAllowedChain(chainId);
  if (chainId === SEPOLIA_CHAIN_ID && process.env.CONFIRM_SEPOLIA_SMOKE !== "yes") {
    console.log("This sends test transactions on Sepolia. Re-run with CONFIRM_SEPOLIA_SMOKE=yes to continue.");
    process.exitCode = 2;
    return;
  }
  const record = readRecord(network.name);
  if (record.chainId !== chainId) throw new Error(`record is for chain ${record.chainId}, connected to ${chainId}`);
  const C = record.contracts;
  const signers = await ethers.getSigners();
  const user = chainId === LOCAL_CHAIN_ID ? signers[1] : signers[0];
  console.log(`network ${network.name}, chain ${chainId}, user ${user.address}\n`);

  const shield = (await ethers.getContractAt("MEVGuardShield", C.MEVGuardShield)).connect(user);
  const amm = await ethers.getContractAt("TestAMM", C.TestAMM);
  const tka = (await ethers.getContractAt("MockERC20", C.TKA)).connect(user);
  const tkb = await ethers.getContractAt("MockERC20", C.TKB);

  if ((await tka.balanceOf(user.address)) < AMOUNT) {
    const r = await (await tka.mint(user.address, 10n * AMOUNT)).wait();
    hashes["mint test TKA"] = r.hash;
  }
  // enough allowance for the swap and the dry runs, so a revert can only come from the guard's own checks
  if ((await tka.allowance(user.address, C.MEVGuardShield)) < 3n * AMOUNT) {
    const r = await (await tka.approve(C.MEVGuardShield, 3n * AMOUNT)).wait();
    hashes["approve TKA to guard"] = r.hash;
    check("approval mined with status 1", r.status === 1, r.hash);
  }

  // 1. successful protected swap
  const quote = await amm.getAmountOut(C.TKA, AMOUNT);
  const minOut = (quote * 9950n) / 10000n;
  const now = (await ethers.provider.getBlock("latest")).timestamp;
  const deadline = BigInt(now + 600);
  const [aBefore, bBefore] = await Promise.all([tka.balanceOf(user.address), tkb.balanceOf(user.address)]);
  const receipt = await (await shield.protectedSwap(C.TKA, C.TKB, AMOUNT, minOut, deadline)).wait();
  hashes["protected swap"] = receipt.hash;
  const [aAfter, bAfter] = await Promise.all([tka.balanceOf(user.address), tkb.balanceOf(user.address)]);
  const event = receipt.logs
    .filter((l) => l.address.toLowerCase() === C.MEVGuardShield.toLowerCase())
    .map((l) => { try { return shield.interface.parseLog(l); } catch { return null; } })
    .find((p) => p?.name === "SwapProtected");
  check("protected swap mined with status 1", receipt.status === 1, `block ${receipt.blockNumber}, ${receipt.hash}`);
  check("SwapProtected event emitted", Boolean(event));
  const out = event?.args.actualAmountOut ?? 0n;
  check("event output equals the user's TKB balance change", out === bAfter - bBefore, `${ethers.formatUnits(out, 18)} TKB`);
  check("event output is at least the signed minimum", out >= minOut, `minimum ${ethers.formatUnits(minOut, 18)}`);
  check("exactly the input amount of TKA was spent", aBefore - aAfter === AMOUNT);

  // 2 and 3. dry runs that must revert
  const quote2 = await amm.getAmountOut(C.TKA, AMOUNT);
  const tooHigh = quote2 * 2n;
  try {
    await shield.protectedSwap.staticCall(C.TKA, C.TKB, AMOUNT, tooHigh, deadline);
    check("minimum above possible output reverts (dry run)", false, "did not revert");
  } catch (e) {
    const name = revertName(e, shield.interface);
    check("minimum above possible output reverts with InsufficientOutput (dry run)", name === "InsufficientOutput", name ?? "undecoded");
  }
  try {
    await shield.protectedSwap.staticCall(C.TKA, C.TKB, AMOUNT, minOut, BigInt(now - 1));
    check("expired deadline reverts (dry run)", false, "did not revert");
  } catch (e) {
    const name = revertName(e, shield.interface);
    check("expired deadline reverts with DeadlineExpired (dry run)", name === "DeadlineExpired", name ?? "undecoded");
  }

  // 4. a real mined revert
  if (chainId === LOCAL_CHAIN_ID || process.env.SMOKE_SEND_REVERT === "yes") {
    if ((await tka.allowance(user.address, C.MEVGuardShield)) < AMOUNT) {
      const r = await (await tka.approve(C.MEVGuardShield, AMOUNT)).wait();
      hashes["approve TKA to guard (2)"] = r.hash;
    }
    const [a0, b0] = await Promise.all([tka.balanceOf(user.address), tkb.balanceOf(user.address)]);
    let mined;
    try {
      const tx = await shield.protectedSwap(C.TKA, C.TKB, AMOUNT, tooHigh, deadline, { gasLimit: 400000 });
      mined = await tx.wait();
    } catch (e) {
      // a Hardhat node answers a reverting send with an error but still mines it; find its hash
      const hash = e.receipt?.hash ?? findTxHash(e);
      mined = hash ? await ethers.provider.getTransactionReceipt(hash) : null;
    }
    if (mined) hashes["reverted swap"] = mined.hash;
    const [a1, b1] = await Promise.all([tka.balanceOf(user.address), tkb.balanceOf(user.address)]);
    check("too-high minimum: transaction mined with status 0", mined?.status === 0, mined?.hash ?? "no receipt");
    check("too-high minimum: user's balances unchanged (atomic revert)", a1 === a0 && b1 === b0);
  } else {
    console.log("skip  mined revert on Sepolia (set SMOKE_SEND_REVERT=yes to send it)");
  }

  console.log("\ntransactions:");
  const links = explorerLinks(chainId, { contracts: {}, transactions: Object.fromEntries(Object.entries(hashes).map(([k, h]) => [k, { hash: h }])) });
  for (const [label, hash] of Object.entries(hashes)) console.log(`  ${label.padEnd(26)} ${links ? links.transactions[label] : hash}`);
  const failed = results.filter((ok) => !ok).length;
  console.log(failed ? `\n${failed} of ${results.length} checks failed.` : `\n${results.length} of ${results.length} checks passed.`);
  process.exitCode = failed ? 1 : 0;
}

main().catch((e) => {
  console.error(e.message || e);
  process.exitCode = 1;
});
