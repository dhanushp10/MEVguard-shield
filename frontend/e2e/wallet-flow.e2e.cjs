/**
 * End-to-end check of the dashboard's wallet flow against a local Hardhat node.
 *
 * IMPORTANT: this does NOT use the MetaMask extension. It injects a minimal EIP-1193 provider
 * (window.ethereum) that forwards JSON-RPC to the local node, whose test accounts are unlocked,
 * and can simulate a user rejection (error code 4001) or a wrong chain id. It verifies the
 * ethers.js code paths (connect, chain check, allowance, approve, protectedSwap, receipt, event,
 * revert) and compares what the page shows with what the chain reports.
 *
 * Prerequisites (three terminals): hardhat node + deploy, uvicorn on :8000, vite on :5173.
 * Then:  node e2e/wallet-flow.e2e.cjs      (needs the `playwright` package and a Chromium;
 *        set CHROME_PATH to use an installed Chrome instead of Playwright's download)
 */
const { chromium } = require("playwright");
const { ethers } = require("ethers");
const path = require("path");
const fs = require("fs");
const deployment = require("../src/config/deployments.json")["31337"];
const shieldAbi = require("../src/abi/MEVGuardShield.json");
const ammAbi = require("../src/abi/TestAMM.json");
const erc20Abi = require("../src/abi/MockERC20.json");

const APP = process.env.APP_URL || "http://127.0.0.1:5173";
const RPC = process.env.RPC_URL || "http://127.0.0.1:8545";
const SHOTS = process.env.SHOT_DIR || path.join(__dirname, "..", "..", "docs", "screenshots");
const C = deployment.contracts;
const results = [];

function check(name, cond, detail = "") {
  results.push({ name, ok: Boolean(cond), detail });
  console.log(`${cond ? "PASS" : "FAIL"}  ${name}${detail ? "  -- " + detail : ""}`);
}

function injectWallet({ account, chainIdHex, rpc }) {
  const listeners = {};
  window.__wallet = {
    rejectNext: false, sent: [], account, chainIdHex,
    // simulate what MetaMask does when the user changes network or account
    emit(event, payload) {
      if (event === "chainChanged") window.__wallet.chainIdHex = payload;
      if (event === "accountsChanged") window.__wallet.account = payload[0] ?? null;
      for (const fn of listeners[event] || []) fn(payload);
    },
  };
  window.ethereum = {
    isTestProvider: true,
    on(event, fn) { (listeners[event] ||= []).push(fn); },
    removeListener(event, fn) { listeners[event] = (listeners[event] || []).filter((f) => f !== fn); },
    async request({ method, params }) {
      if (method === "eth_requestAccounts" || method === "eth_accounts") return window.__wallet.account ? [window.__wallet.account] : [];
      if (method === "eth_chainId") return window.__wallet.chainIdHex;
      if (method === "wallet_switchEthereumChain") { const e = new Error("Unrecognized chain"); e.code = 4902; throw e; }
      if (method === "eth_sendTransaction") {
        if (window.__wallet.rejectNext) {
          window.__wallet.rejectNext = false;
          const e = new Error("User rejected the request."); e.code = 4001; throw e;
        }
        window.__wallet.sent.push(params[0]);
      }
      const res = await fetch(rpc, { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ jsonrpc: "2.0", id: Date.now(), method, params: params || [] }) });
      const json = await res.json();
      if (json.error) { const e = new Error(json.error.message); e.code = json.error.code; e.data = json.error.data; throw e; }
      return json.result;
    },
  };
}

async function main() {
  fs.mkdirSync(SHOTS, { recursive: true });
  const provider = new ethers.JsonRpcProvider(RPC);
  const [, userAddr, attackerAddr] = (await provider.listAccounts()).map((s) => s.address);
  const attacker = await provider.getSigner(attackerAddr);
  const tka = new ethers.Contract(C.TKA, erc20Abi, provider);
  const tkb = new ethers.Contract(C.TKB, erc20Abi, provider);
  const amm = new ethers.Contract(C.TestAMM, ammAbi, provider);
  const shield = new ethers.Contract(C.MEVGuardShield, shieldAbi, provider);
  // start from a known allowance so the approval step is exercised on every run
  await (await tka.connect(await provider.getSigner(userAddr)).approve(C.MEVGuardShield, 0)).wait();
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const shot = (page, name) => page.screenshot({ path: path.join(SHOTS, name), fullPage: true });
  const open = async (opts, viewport = { width: 1360, height: 900 }) => {
    const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1 });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => check("no uncaught page error", false, e.message));
    if (opts) await page.addInitScript(injectWallet, { rpc: RPC, ...opts });
    await page.goto(APP);
    return page;
  };
  const toConfirm = async (page, { amount, choice }) => {
    await page.getByTestId("nav-swap").click();
    await page.getByTestId("amount").fill(amount);
    await page.getByTestId("get-quote").click();
    await page.getByTestId("quoted-out").waitFor();
    await page.getByTestId("analyse").click();
    await page.getByTestId("assessment").waitFor();
    const category = (await page.getByTestId("risk-category").innerText()).trim();
    await page.getByTestId("to-review").click();
    await page.getByTestId(choice).click();
    await page.getByTestId("to-confirm").click();
    await page.getByTestId("confirm-summary").waitFor();
    return category;
  };
  const approveIfNeeded = async (page) => {
    if (await page.getByTestId("approve").count()) {
      await page.getByTestId("approve").click();
      await page.getByTestId("submit-swap").waitFor();
    }
  };
  const waitResult = (page, statuses) => page.waitForFunction(
    (s) => s.includes(document.querySelector('[data-testid="result"]')?.dataset.status), statuses, { timeout: 30000 });

  // ---- 0. no wallet ----------------------------------------------------------------------
  let page = await open(null);
  await page.getByTestId("connect").click();
  check("no wallet: connect explains that MetaMask is missing", (await page.getByTestId("wallet-error").innerText()).includes("No wallet found"));
  await page.context().close();

  // ---- 1. wrong network --------------------------------------------------------------------
  page = await open({ account: userAddr, chainIdHex: "0x1" });
  await page.getByTestId("connect").click();
  await page.getByTestId("wrong-network").waitFor();
  check("wrong network: warning shown with both chain ids", (await page.getByTestId("wrong-network").innerText()).includes("31337"));
  await page.getByTestId("nav-swap").click();
  check("wrong network: swap flow is blocked", (await page.getByTestId("swap-blocked").innerText()).includes("Wrong network"));
  await shot(page, "01-wrong-network.png");
  await page.context().close();

  // ---- 1b. Sepolia with no Sepolia deployment: must not fall back to local addresses ----------
  page = await open({ account: userAddr, chainIdHex: "0xaa36a7" });
  await page.getByTestId("connect").click();
  await page.getByTestId("wrong-network").waitFor();
  check("sepolia without deployment: reported as nothing deployed on Sepolia",
    (await page.getByTestId("wrong-network").innerText()).includes("nothing is deployed on Sepolia"));
  check("sepolia without deployment: network named, no balances read", (await page.getByTestId("network-name").innerText()) === "Sepolia" &&
    (await page.getByTestId("bal-TKA").count()) === 0);
  check("sepolia without deployment: offers a switch to the local chain", (await page.getByTestId("switch-31337").count()) === 1);
  await page.getByTestId("nav-swap").click();
  check("sepolia without deployment: swap flow is blocked", (await page.getByTestId("swap-blocked").innerText()).includes("Wrong network"));
  await page.context().close();

  // ---- 1c. chain and account changes while connected -----------------------------------------
  page = await open({ account: userAddr, chainIdHex: "0x7a69" });
  await page.getByTestId("connect").click();
  await page.getByTestId("bal-TKA").waitFor();
  await page.evaluate(() => window.__wallet.emit("chainChanged", "0x1"));
  await page.getByTestId("wrong-network").waitFor();
  check("chain change to mainnet: page switches to wrong network and hides balances",
    (await page.getByTestId("wallet-status").innerText()).includes("chain 1 is not supported") && (await page.getByTestId("bal-TKA").count()) === 0);
  await page.evaluate(() => window.__wallet.emit("chainChanged", "0x7a69"));
  await page.getByTestId("bal-TKA").waitFor();
  check("chain change back to local: ready again with balances", (await page.getByTestId("wrong-network").count()) === 0 &&
    (await page.getByTestId("wallet-status").innerText()).includes("Hardhat Local"));
  await page.evaluate((a) => window.__wallet.emit("accountsChanged", [a]), attackerAddr);
  await page.waitForFunction((a) => document.querySelector('[data-testid="address"]')?.innerText.toLowerCase() === a.toLowerCase(), attackerAddr);
  check("account change: new address displayed", (await page.getByTestId("address").innerText()).toLowerCase() === attackerAddr.toLowerCase());
  await page.evaluate(() => window.__wallet.emit("accountsChanged", []));
  await page.getByTestId("connect").waitFor();
  check("account removed in wallet: page shows not connected", (await page.getByTestId("wallet-status").innerText()) === "Not connected");
  await page.evaluate((a) => window.__wallet.emit("accountsChanged", [a]), userAddr);
  await page.waitForTimeout(500);
  check("after disconnect, a wallet account event does not reconnect the page", (await page.getByTestId("wallet-status").innerText()) === "Not connected");
  await page.getByTestId("connect").click();
  await page.getByTestId("address").waitFor();
  await page.getByText("Disconnect from this page").click();
  check("disconnect: page forgets the account", (await page.getByTestId("wallet-status").innerText()) === "Not connected");
  await page.context().close();

  // ---- 2. connect, user rejects the swap -----------------------------------------------------
  page = await open({ account: userAddr, chainIdHex: "0x7a69" });
  await page.getByTestId("connect").click();
  await page.getByTestId("address").waitFor();
  check("connect: public address and chain id displayed",
    (await page.getByTestId("address").innerText()).toLowerCase() === userAddr.toLowerCase() && (await page.getByTestId("chain-id").innerText()) === "31337");
  await shot(page, "02-wallet-connected.png");

  let cat = await toConfirm(page, { amount: "1000", choice: "ignore-suggestion" });
  check("quiet pool: assessment is Low", cat.includes("Low"), cat);
  check("allowance: approval is requested before the swap", (await page.getByTestId("needs-approval").count()) === 1);
  await approveIfNeeded(page);
  check("allowance: on-chain allowance equals the approved amount", (await tka.allowance(userAddr, C.MEVGuardShield)) === ethers.parseUnits("1000", 18));
  const balBeforeReject = await tka.balanceOf(userAddr);
  await page.evaluate(() => { window.__wallet.rejectNext = true; });
  await page.getByTestId("submit-swap").click();
  await waitResult(page, ["rejected"]);
  check("rejection: UI says not sent and shows no hash", (await page.getByTestId("tx-hash").count()) === 0 && (await page.getByTestId("result").innerText()).includes("Not sent"));
  check("rejection: balance unchanged on chain", (await tka.balanceOf(userAddr)) === balBeforeReject);
  await shot(page, "03-rejected.png");

  // ---- 3. successful protected swap ------------------------------------------------------------
  await page.getByTestId("new-swap").click();
  const outBefore = await tkb.balanceOf(userAddr);
  await toConfirm(page, { amount: "1000", choice: "accept-suggestion" });
  await shot(page, "04-confirm.png");
  await approveIfNeeded(page);
  await page.getByTestId("submit-swap").click();
  await waitResult(page, ["success", "reverted", "failed_before_send", "unknown"]);
  let status = await page.getByTestId("result").getAttribute("data-status");
  let hash = status === "success" ? (await page.getByTestId("tx-hash").innerText()).trim() : null;
  let receipt = hash ? await provider.getTransactionReceipt(hash) : null;
  check("success: UI reports success only with receipt status 1", status === "success" && receipt?.status === 1, `status=${status}`);
  const ev = receipt?.logs.map((l) => { try { return shield.interface.parseLog(l); } catch { return null; } }).find((e) => e?.name === "SwapProtected");
  const delta = (await tkb.balanceOf(userAddr)) - outBefore;
  check("success: SwapProtected event output equals the user's balance change", ev && ev.args.actualAmountOut === delta, `delta=${delta}`);
  const shown = (await page.getByTestId("actual-out").innerText()).replace(/[^0-9.]/g, "");
  check("success: actual output shown matches the chain", shown === ethers.formatUnits(delta - (delta % 10n ** 14n), 18), `${shown}`);
  await shot(page, "05-success.png");

  // ---- 4. price moves after analysis: dry run blocks, forced send reverts on-chain ------------
  await page.getByTestId("new-swap").click();
  await toConfirm(page, { amount: "1000", choice: "accept-suggestion" });
  await approveIfNeeded(page);
  const front = ethers.parseUnits("40000", 18);
  await (await tka.connect(attacker).mint(attackerAddr, front)).wait();
  await (await tka.connect(attacker).approve(C.TestAMM, front)).wait();
  await (await amm.connect(attacker).swapExactIn(C.TKA, front, 0, attackerAddr)).wait();
  const inBefore = await tka.balanceOf(userAddr);
  const tkbBefore = await tkb.balanceOf(userAddr);
  await page.getByTestId("submit-swap").click();
  await page.getByTestId("preflight-fail").waitFor();
  check("dry run: nothing sent and the InsufficientOutput reason is shown",
    (await page.getByTestId("preflight-fail").innerText()).includes("below your minimum") && (await tka.balanceOf(userAddr)) === inBefore);
  await page.getByTestId("send-anyway").click();
  await waitResult(page, ["success", "reverted", "failed_before_send", "unknown"]);
  status = await page.getByTestId("result").getAttribute("data-status");
  hash = (await page.getByTestId("tx-hash").count()) ? (await page.getByTestId("tx-hash").innerText()).trim() : null;
  receipt = hash ? await provider.getTransactionReceipt(hash) : null;
  check("revert: UI reports revert and receipt status is 0", status === "reverted" && receipt?.status === 0, `status=${status}`);
  check("revert: reason decoded as insufficient output", (await page.getByTestId("result").innerText()).includes("below your minimum"));
  check("revert: user's tokens untouched (atomic)", (await tka.balanceOf(userAddr)) === inBefore && (await tkb.balanceOf(userAddr)) === tkbBefore);
  await shot(page, "06-reverted.png");

  // ---- 5. a pending trade ahead of the user is read from the node and changes the assessment ----
  await page.getByTestId("new-swap").click();
  await (await tka.connect(attacker).mint(attackerAddr, front)).wait();
  await (await tka.connect(attacker).approve(C.TestAMM, front)).wait();
  await provider.send("evm_setAutomine", [false]);
  try {
    await amm.connect(attacker).swapExactIn(C.TKA, front, 0, attackerAddr, { gasLimit: 300000 });
    await page.getByTestId("nav-swap").click();
    await page.getByTestId("amount").fill("1000");
    await page.getByTestId("get-quote").click();
    await page.getByTestId("quoted-out").waitFor();
    await page.getByTestId("analyse").click();
    await page.getByTestId("assessment").waitFor();
    cat = (await page.getByTestId("risk-category").innerText()).trim();
    const text = await page.getByTestId("assessment").innerText();
    check("pending trade: assessment is Uncertain, not Low and not an accusation", cat.includes("Uncertain"), cat);
    check("pending trade: the observed trade and the partial-visibility rule are shown", text.includes("Other trade") && text.includes("R2_PARTIAL_VISIBILITY"));
    await shot(page, "07-pending-uncertain.png");
    await page.getByTestId("to-review").click();
    await page.getByTestId("accept-suggestion").click();
    await shot(page, "08-review.png");
    await page.getByTestId("to-confirm").click();
    await page.getByTestId("confirm-summary").waitFor();
    check("pending trade: approval already in place is not requested again", (await page.getByTestId("approve").count()) === 0);
    await page.getByTestId("submit-swap").click();
    await waitResult(page, ["pending"]);
    check("pending trade: UI shows pending, not success, before the block is mined", (await page.getByTestId("result").innerText()).includes("Waiting for the receipt"));
  } finally {
    await provider.send("evm_mine", []);
    await provider.send("evm_setAutomine", [true]);
  }
  await waitResult(page, ["success", "reverted", "unknown"]);
  status = await page.getByTestId("result").getAttribute("data-status");
  hash = (await page.getByTestId("tx-hash").innerText()).trim();
  receipt = await provider.getTransactionReceipt(hash);
  check("pending trade: guarded swap mined after the front trade reverts (status 0)", status === "reverted" && receipt.status === 0, `status=${status}`);
  await shot(page, "09-reverted-after-pending.png");

  // ---- 6. scenario lab and evaluation ------------------------------------------------------------
  await page.getByTestId("nav-lab").click();
  await page.getByTestId("family").selectOption("profitable_sandwich");
  await page.getByTestId("run-scenario").click();
  await page.getByTestId("outcomes").waitFor();
  check("lab: a generated sandwich is assessed High", (await page.getByTestId("risk-category").first().innerText()).includes("High"));
  await page.getByTestId("reveal-truth").click();
  check("lab: ground truth is revealed on request", (await page.getByTestId("ground-truth").innerText()).includes("True positive"));
  await shot(page, "10-scenario-lab.png");
  await page.getByTestId("nav-evaluation").click();
  await page.getByTestId("confusion").first().waitFor();
  check("evaluation: exported batch metrics are displayed", /\d\.\d{3}/.test(await page.getByTestId("recall").first().innerText()));
  await page.waitForTimeout(1500);
  await shot(page, "11-evaluation.png");
  await page.context().close();

  // ---- 7. narrow viewport --------------------------------------------------------------------------
  page = await open(null, { width: 390, height: 800 });
  await page.getByTestId("nav-lab").click();
  await page.getByTestId("run-scenario").click();
  await page.getByTestId("outcomes").waitFor();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check("mobile: no horizontal page scroll", overflow <= 0, `overflow=${overflow}px`);
  await shot(page, "12-mobile-lab.png");

  await browser.close();
  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  process.exit(failed.length ? 1 : 0);
}

main().catch((e) => { console.error(e); process.exit(1); });
