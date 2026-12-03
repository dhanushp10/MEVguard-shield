import { useState } from "react";
import { DEPLOYMENTS, SWAP_GAS_LIMIT } from "../config";
import { describeSelection, explorerUrl } from "../config/networks";
import { api } from "../services/api";
import { browserProvider, contracts, describeError, findSwapProtected, findTxHash, preflight, readPendingSwaps, readPool, replayRevert } from "../services/chain";
import { bps, fmt, parseTokens, short } from "../services/format";
import { AssessmentPanel } from "../components/Risk";

const STEPS = ["Set up swap", "Risk and evidence", "Review settings", "Confirm", "Result"];

function Stepper({ step }) {
  return (
    <ol className="stepper">
      {STEPS.map((label, i) => (
        <li key={label} className={i === step ? "current" : i < step ? "done" : ""} aria-current={i === step ? "step" : undefined}>
          <span className="step-n">{i + 1}</span> {label}
        </li>
      ))}
    </ol>
  );
}

export default function SwapPage({ wallet, goToWallet }) {
  const [step, setStep] = useState(0);
  const [tokenIn, setTokenIn] = useState("TKA");
  const [amountText, setAmountText] = useState("1000");
  const [tolerance, setTolerance] = useState(50);
  const [deadlineSec, setDeadlineSec] = useState(300);
  const [quote, setQuote] = useState(null);
  const [observed, setObserved] = useState(null);
  const [assessment, setAssessment] = useState(null);
  const [settings, setSettings] = useState(null); // { minOutText, deadlineSec, origin }
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [pre, setPre] = useState(null);
  const [result, setResult] = useState(null);

  const tokenOut = tokenIn === "TKA" ? "TKB" : "TKA";
  const amountIn = parseTokens(amountText);
  const balance = wallet.account?.balances[tokenIn] ?? 0n;

  if (!wallet.ready) {
    return (
      <div className="page">
        <h2>Protected swap</h2>
        <div className="callout callout-warn" data-testid="swap-blocked">
          {wallet.status !== "connected" && "Connect a wallet first."}
          {wallet.wrongNetwork && describeSelection(wallet.selection, DEPLOYMENTS)}
          {wallet.status === "connected" && !wallet.wrongNetwork && wallet.deployed === false && "The contracts are not deployed on this chain."}
          <div><button className="btn" onClick={goToWallet}>Open wallet page</button></div>
        </div>
      </div>
    );
  }

  // Only reached when wallet.ready: the deployment belongs to the wallet's current chain.
  const DEPLOYMENT = wallet.deployment;
  const C = DEPLOYMENT.contracts;
  const txLink = (hash) => explorerUrl(wallet.chainId, "tx", hash);

  const run = async (label, fn) => {
    setBusy(label);
    setError("");
    try {
      await fn();
    } catch (err) {
      setError(describeError(err).message);
    } finally {
      setBusy("");
    }
  };

  const reset = () => {
    setStep(0); setQuote(null); setObserved(null); setAssessment(null); setSettings(null); setPre(null); setResult(null); setError("");
  };

  const getQuote = () => run("quote", async () => {
    if (!amountIn) throw new Error("Enter an amount greater than zero.");
    if (amountIn > balance) throw new Error(`Amount exceeds your ${tokenIn} balance of ${fmt(balance)}.`);
    const provider = browserProvider();
    const pool = await readPool(provider);
    const q = await api.quote(DEPLOYMENT.poolId, {
      token_in: tokenIn, amount_in: amountIn.toString(), tolerance_bps: tolerance,
      reserve0: pool.reserve0.toString(), reserve1: pool.reserve1.toString(), fee_bps: pool.feeBps,
    });
    const onChain = await contracts(provider).amm.getAmountOut(C[tokenIn], amountIn);
    setQuote({ ...q, pool, onChainQuote: onChain.toString(), agrees: onChain.toString() === q.expected_amount_out });
  });

  const analyse = () => run("analyse", async () => {
    const provider = browserProvider();
    let pending = [], visibility = "partial";
    try {
      pending = await readPendingSwaps(provider, DEPLOYMENT.poolId);
    } catch {
      visibility = "unknown";
    }
    const mine = {
      tx_id: "my-swap", source: "local-evm", status: "pending", sequence_index: pending.length, observed_at: Date.now(),
      sender: wallet.address, recipient: wallet.address, router_or_pool: DEPLOYMENT.poolId, token_in: tokenIn, token_out: tokenOut,
      direction: tokenIn === "TKA" ? "token0_to_token1" : "token1_to_token0", amount_in: amountIn.toString(),
    };
    const transactions = [...pending, mine];
    const a = await api.analyze({
      context: {
        pool: { pool_id: DEPLOYMENT.poolId, token0: "TKA", token1: "TKB", reserve0: quote.pool.reserve0.toString(),
                reserve1: quote.pool.reserve1.toString(), fee_bps: quote.pool.feeBps },
        victim_tx_id: "my-swap", transactions, visibility, user_tolerance_bps: tolerance, user_deadline_seconds: deadlineSec,
      },
    });
    setObserved({ transactions, visibility });
    setAssessment(a);
    setStep(1);
  });

  const ownMinOut = quote ? BigInt(quote.min_amount_out_at_tolerance) : 0n;
  const rec = assessment?.recommendation;
  const useSuggestion = () => setSettings({ minOutBase: BigInt(rec.min_amount_out), minOutText: null, deadlineSec: rec.deadline_seconds, origin: "suggestion accepted" });
  const useOwn = () => setSettings({ minOutBase: ownMinOut, minOutText: null, deadlineSec, origin: "your own settings (suggestion ignored)" });
  const chosenMinOut = settings ? (settings.minOutText !== null ? parseTokens(settings.minOutText) : settings.minOutBase) : null;

  const toConfirm = () => run("preflight", async () => {
    if (!chosenMinOut) throw new Error("Minimum output must be greater than zero.");
    await wallet.refresh();
    setPre(null);
    setStep(3);
  });

  async function buildParams(signer) {
    const latest = await signer.provider.getBlock("latest");
    const now = Math.max(Number(latest.timestamp), Math.floor(Date.now() / 1000));
    return { tokenIn: C[tokenIn], tokenOut: C[tokenOut], amountIn, minAmountOut: chosenMinOut, deadline: now + Number(settings.deadlineSec) };
  }

  const approve = () => run("approve", async () => {
    const signer = await browserProvider().getSigner();
    const tx = await contracts(signer)[tokenIn].approve(C.MEVGuardShield, amountIn);
    const receipt = await tx.wait();
    if (receipt.status !== 1) throw new Error("Approval transaction failed.");
    await wallet.refresh();
  });

  const submit = (force) => run("swap", async () => {
    const provider = browserProvider();
    const signer = await provider.getSigner();
    const p = await buildParams(signer);
    if (!force) {
      const check = await preflight(signer, p);
      setPre(check);
      if (!check.ok) return; // nothing sent; the user decides
    }
    setResult({ status: "awaiting_signature", params: p });
    setStep(4);
    const nonceBefore = await provider.getTransactionCount(wallet.address, "latest");
    let tx;
    try {
      tx = await contracts(signer).shield.protectedSwap(p.tokenIn, p.tokenOut, p.amountIn, p.minAmountOut, p.deadline, { gasLimit: SWAP_GAS_LIMIT });
    } catch (err) {
      const d = describeError(err);
      if (d.kind === "rejected") {
        setResult({ status: "rejected", params: p, reason: d.message });
        return;
      }
      // Some nodes (Hardhat with automine) mine a reverting transaction and ALSO return an RPC error.
      // Never say "not sent" unless the chain agrees: look for a hash, then for a consumed nonce.
      const minedHash = findTxHash(err);
      const receipt = minedHash ? await provider.getTransactionReceipt(minedHash) : null;
      const nonceAfter = await provider.getTransactionCount(wallet.address, "latest");
      if (receipt || nonceAfter > nonceBefore) {
        setResult({ status: "reverted", params: p, hash: minedHash, block: receipt?.blockNumber ?? null,
                    gasUsed: receipt ? receipt.gasUsed.toString() : null, reason: d.message, errorName: d.decoded?.name ?? null });
        await wallet.refresh();
        return;
      }
      setResult({ status: "failed_before_send", params: p, reason: d.message });
      return;
    }
    setResult({ status: "pending", params: p, hash: tx.hash });
    let receipt;
    try {
      receipt = await tx.wait();
    } catch (err) {
      receipt = err?.receipt ?? null;
      if (!receipt) {
        setResult({ status: "unknown", params: p, hash: tx.hash, reason: describeError(err).message });
        return;
      }
    }
    if (receipt.status === 1) {
      const ev = findSwapProtected(receipt);
      setResult({ status: "success", params: p, hash: tx.hash, block: receipt.blockNumber, gasUsed: receipt.gasUsed.toString(),
                  actualOut: ev ? ev.actualAmountOut.toString() : null, eventTimestamp: ev ? ev.timestamp.toString() : null, eventFound: Boolean(ev) });
    } else {
      const why = await replayRevert(provider, { to: C.MEVGuardShield, from: wallet.address, data: tx.data }, receipt);
      setResult({ status: "reverted", params: p, hash: tx.hash, block: receipt.blockNumber, gasUsed: receipt.gasUsed.toString(),
                  reason: why?.message ?? "The transaction reverted; the reason could not be recovered.", errorName: why?.decoded?.name ?? null });
    }
    await wallet.refresh();
  });

  const needsApproval = amountIn && (wallet.account?.allowances[tokenIn] ?? 0n) < amountIn;

  return (
    <div className="page">
      <h2>Protected swap</h2>
      <Stepper step={step} />
      {error && <p className="error" data-testid="swap-error">{error}</p>}

      {step === 0 && (
        <div className="panel">
          <div className="form-grid">
            <label>You pay
              <select value={tokenIn} onChange={(e) => { setTokenIn(e.target.value); setQuote(null); }} data-testid="token-in">
                <option>TKA</option><option>TKB</option>
              </select>
            </label>
            <label>Amount ({tokenIn})
              <input inputMode="decimal" value={amountText} onChange={(e) => { setAmountText(e.target.value); setQuote(null); }} data-testid="amount" />
              <small>Balance {fmt(balance)}</small>
            </label>
            <label>Your slippage tolerance (bps)
              <input type="number" min="0" max="5000" value={tolerance} onChange={(e) => { setTolerance(Number(e.target.value)); setQuote(null); }} data-testid="tolerance" />
              <small>{(tolerance / 100).toFixed(2)}% below the quote</small>
            </label>
            <label>Deadline (seconds)
              <input type="number" min="1" max="86400" value={deadlineSec} onChange={(e) => setDeadlineSec(Number(e.target.value))} />
            </label>
          </div>
          <button className="btn" onClick={getQuote} disabled={Boolean(busy)} data-testid="get-quote">{busy === "quote" ? "Reading pool…" : "Get quote"}</button>
          {quote && (
            <>
              <dl className="kv wide" data-testid="quote">
                <dt>Pool reserves</dt><dd className="mono">{fmt(quote.pool.reserve0, 2)} TKA / {fmt(quote.pool.reserve1, 2)} TKB, fee {quote.fee_bps} bps</dd>
                <dt>Quoted output</dt><dd className="mono" data-testid="quoted-out">{fmt(quote.expected_amount_out)} {tokenOut}</dd>
                <dt>Minimum at your tolerance</dt><dd className="mono">{fmt(quote.min_amount_out_at_tolerance)} {tokenOut}</dd>
                <dt>Estimated price impact</dt><dd>{bps(quote.price_impact_bps_estimate)} <small>off-chain estimate, shown for information; only the minimum output is enforced on-chain</small></dd>
              </dl>
              {!quote.agrees && <div className="callout callout-bad">The API quote differs from the contract's own quote ({fmt(quote.onChainQuote)}). Do not continue.</div>}
              <button className="btn primary" onClick={analyse} disabled={Boolean(busy) || !quote.agrees} data-testid="analyse">{busy === "analyse" ? "Analysing…" : "Analyse risk"}</button>
            </>
          )}
        </div>
      )}

      {step === 1 && assessment && (
        <div className="panel">
          <p className="muted">
            Based on {observed.transactions.length - 1} other pending pool transaction(s) read from the connected node. Visibility: {observed.visibility}.
            Transactions sent later or privately cannot be seen.
          </p>
          <AssessmentPanel assessment={assessment} transactions={observed.transactions} />
          <div className="actions">
            <button className="btn primary" onClick={() => { rec ? useSuggestion() : useOwn(); setStep(2); }} data-testid="to-review">Review settings</button>
            <button className="btn quiet" onClick={reset}>Cancel swap</button>
          </div>
        </div>
      )}

      {step === 2 && settings && (
        <div className="panel">
          <p className="lead">The suggestion is advice. You choose what is sent; the contract enforces only the values you sign.</p>
          <div className="choice-grid">
            <article className={settings.origin.startsWith("suggestion") ? "choice selected" : "choice"}>
              <h4>Suggested for a {assessment.risk_category} assessment</h4>
              {rec ? (
                <>
                  <dl className="kv"><dt>Minimum output</dt><dd className="mono" data-testid="rec-min-out">{fmt(rec.min_amount_out)} {tokenOut}</dd>
                    <dt>Tolerance used</dt><dd>{bps(rec.applied_tolerance_bps)}</dd><dt>Deadline</dt><dd>{rec.deadline_seconds} s</dd></dl>
                  <ul className="explain">{rec.rationale.map((r, i) => <li key={i}>{r}</li>)}</ul>
                  <button className="btn" onClick={useSuggestion} data-testid="accept-suggestion">Use suggestion</button>
                </>
              ) : <p className="missing">No suggestion could be computed from the available data.</p>}
            </article>
            <article className={settings.origin.startsWith("your own") ? "choice selected" : "choice"}>
              <h4>Your own settings</h4>
              <dl className="kv"><dt>Minimum output</dt><dd className="mono">{fmt(ownMinOut)} {tokenOut}</dd>
                <dt>Tolerance</dt><dd>{bps(tolerance)}</dd><dt>Deadline</dt><dd>{deadlineSec} s</dd></dl>
              <button className="btn" onClick={useOwn} data-testid="ignore-suggestion">Keep my settings</button>
            </article>
          </div>
          <h4>Values that will be sent</h4>
          <div className="form-grid">
            <label>Minimum output ({tokenOut})
              <input inputMode="decimal" data-testid="min-out-input"
                value={settings.minOutText ?? fmt(settings.minOutBase, 6).replaceAll(",", "")}
                onChange={(e) => setSettings({ ...settings, minOutText: e.target.value, origin: "edited by you" })} />
              <small>Quoted {fmt(quote.expected_amount_out)}. Source: {settings.origin}.</small>
            </label>
            <label>Deadline (seconds from submission)
              <input type="number" min="1" max="86400" value={settings.deadlineSec}
                onChange={(e) => setSettings({ ...settings, deadlineSec: Number(e.target.value), origin: "edited by you" })} />
            </label>
          </div>
          {chosenMinOut && chosenMinOut > BigInt(quote.expected_amount_out) && (
            <div className="callout callout-warn">This minimum is above the quoted output, so the swap will revert unless the price improves.</div>
          )}
          <div className="actions">
            <button className="btn primary" onClick={toConfirm} disabled={!chosenMinOut} data-testid="to-confirm">Continue to confirmation</button>
            <button className="btn quiet" onClick={() => setStep(1)}>Back to evidence</button>
            <button className="btn quiet" onClick={reset}>Cancel swap</button>
          </div>
        </div>
      )}

      {step === 3 && settings && (
        <div className="panel">
          <dl className="kv wide" data-testid="confirm-summary">
            <dt>Pair</dt><dd>{tokenIn} → {tokenOut}</dd>
            <dt>You pay</dt><dd className="mono">{fmt(amountIn)} {tokenIn}</dd>
            <dt>Quoted output</dt><dd className="mono">{fmt(quote.expected_amount_out)} {tokenOut}</dd>
            <dt>Minimum output you accept</dt><dd className="mono" data-testid="confirm-min-out">{fmt(chosenMinOut)} {tokenOut} <small>({settings.origin})</small></dd>
            <dt>Deadline</dt><dd>{settings.deadlineSec} s after submission</dd>
            <dt>Guard contract</dt><dd className="mono">{C.MEVGuardShield}</dd>
            <dt>Risk shown to you</dt><dd>{assessment.risk_category}, heuristic score {assessment.risk_score.toFixed(3)}</dd>
          </dl>
          <p className="muted">If the output would be below your minimum, or the deadline passes, the contract reverts and your {tokenIn} stays in your wallet. Gas is still spent. This does not guarantee protection against all MEV.</p>
          {needsApproval ? (
            <>
              <div className="callout callout-warn" data-testid="needs-approval">The guard contract needs your approval to spend {fmt(amountIn)} {tokenIn}.</div>
              <button className="btn primary" onClick={approve} disabled={Boolean(busy)} data-testid="approve">{busy === "approve" ? "Waiting for approval…" : `Approve ${fmt(amountIn, 2)} ${tokenIn}`}</button>
            </>
          ) : (
            <button className="btn primary" onClick={() => submit(false)} disabled={Boolean(busy)} data-testid="submit-swap">{busy === "swap" ? "Check your wallet…" : "Confirm swap in MetaMask"}</button>
          )}
          {pre && !pre.ok && (
            <div className="callout callout-bad" data-testid="preflight-fail">
              <strong>Nothing was sent.</strong> A dry run shows this swap would revert now: {pre.error.message}
              <div className="actions">
                <button className="btn" onClick={() => submit(true)} disabled={Boolean(busy)} data-testid="send-anyway">Send anyway and let the contract revert</button>
                <button className="btn quiet" onClick={() => setStep(2)}>Change settings</button>
              </div>
            </div>
          )}
          <div className="actions"><button className="btn quiet" onClick={() => setStep(2)}>Back</button><button className="btn quiet" onClick={reset}>Cancel swap</button></div>
        </div>
      )}

      {step === 4 && result && (
        <div className="panel" data-testid="result" data-status={result.status}>
          {result.status === "awaiting_signature" && <p className="lead">Waiting for you to confirm in the wallet. Nothing has been sent yet.</p>}
          {result.status === "rejected" && <div className="callout callout-warn"><strong>Not sent.</strong> {result.reason}</div>}
          {result.status === "failed_before_send" && <div className="callout callout-bad"><strong>Not sent.</strong> {result.reason}</div>}
          {result.status === "pending" && <p className="lead">Submitted. Waiting for the receipt…</p>}
          {result.status === "unknown" && <div className="callout callout-warn"><strong>Outcome unknown.</strong> {result.reason}</div>}
          {result.status === "success" && (
            <div className="callout callout-good">
              <strong>Swap executed.</strong> Receipt status 1 in block {result.block}.
              {!result.eventFound && " The SwapProtected event was not found in the receipt."}
            </div>
          )}
          {result.status === "reverted" && (
            <div className="callout callout-bad">
              <strong>Swap reverted.</strong> {result.block ? `Receipt status 0 in block ${result.block}.` : "The transaction was mined and failed."} {result.reason}
            </div>
          )}
          <dl className="kv wide">
            {result.hash && (<><dt>Transaction hash</dt><dd className="mono" data-testid="tx-hash">{txLink(result.hash) ? <a href={txLink(result.hash)} target="_blank" rel="noreferrer">{result.hash}</a> : result.hash}</dd></>)}
            <dt>Quoted output</dt><dd className="mono">{fmt(quote.expected_amount_out)} {tokenOut}</dd>
            <dt>Minimum you accepted</dt><dd className="mono">{fmt(result.params.minAmountOut)} {tokenOut}</dd>
            <dt>Actually received</dt>
            <dd className="mono" data-testid="actual-out">
              {result.status === "success" ? `${fmt(result.actualOut)} ${tokenOut}` : ["pending", "awaiting_signature"].includes(result.status) ? "…" : `0 ${tokenOut}`}
            </dd>
            {result.gasUsed && (<><dt>Gas used</dt><dd className="mono">{Number(result.gasUsed).toLocaleString()}</dd></>)}
            {result.eventTimestamp && (<><dt>SwapProtected event</dt><dd>decoded from the receipt; user {short(wallet.address)}, timestamp {result.eventTimestamp}</dd></>)}
          </dl>
          {!["pending", "awaiting_signature"].includes(result.status) && <button className="btn" onClick={reset} data-testid="new-swap">Start another swap</button>}
        </div>
      )}
    </div>
  );
}
