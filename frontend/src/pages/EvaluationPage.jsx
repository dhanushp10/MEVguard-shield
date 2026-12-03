import { useEffect, useState } from "react";
import { api } from "../services/api";
import { num, pct } from "../services/format";

const MODES = [["baseline", "A  Baseline"], ["fixed", "B  Fixed tolerance"], ["agent_assisted", "C  Agent-assisted"]];
const PLOTS = [["confusion_matrix.png", "Confusion matrix"], ["category_by_family.png", "Risk category by scenario family"],
  ["protection_by_mode.png", "Victim loss and executed swaps by mode"], ["ablation.png", "Ablation"], ["gas_by_mode.png", "Gas by mode"]];

function Confusion({ c }) {
  return (
    <table className="confusion" data-testid="confusion">
      <thead><tr><td /><th>Flagged</th><th>Not flagged</th></tr></thead>
      <tbody>
        <tr><th scope="row">Labelled attack</th><td><strong>{c.tp}</strong><span>true positive</span></td><td><strong>{c.fn}</strong><span>false negative</span></td></tr>
        <tr><th scope="row">Labelled benign</th><td><strong>{c.fp}</strong><span>false positive</span></td><td><strong>{c.tn}</strong><span>true negative</span></td></tr>
      </tbody>
    </table>
  );
}

function Detection({ d }) {
  const h = d.headline, x = d.excluding_uncertain;
  return (
    <>
      <div className="split">
        <Confusion c={h} />
        <dl className="kv">
          <dt>Precision</dt><dd data-testid="precision">{num(h.precision)}</dd>
          <dt>Recall</dt><dd data-testid="recall">{num(h.recall)}</dd>
          <dt>F1</dt><dd>{num(h.f1)}</dd>
          <dt>False-positive rate</dt><dd>{num(h.false_positive_rate)}</dd>
          <dt>Uncertain results</dt><dd>{d.uncertain.total} ({d.uncertain.labelled_attack} attacks, {d.uncertain.labelled_benign} benign)</dd>
          <dt>Excluding uncertain</dt><dd>precision {num(x.precision)}, recall {num(x.recall)} on {x.n} cases</dd>
        </dl>
      </div>
      <p className="muted">{d.definition}.</p>
    </>
  );
}

function Protection({ p }) {
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Mode</th><th>Loss reduction vs A</th><th>Mean loss, attacks (bps)</th><th>Attack swaps reverted</th><th>Attack-like, unprofitable: reverted</th><th>Benign swaps executed</th><th>Benign swaps reverted</th></tr></thead>
        <tbody>
          {MODES.filter(([m]) => p.modes[m]).map(([m, label]) => {
            const d = p.modes[m];
            return (
              <tr key={m}>
                <th scope="row">{label}</th>
                <td>{pct(d.victim_loss_reduction_vs_baseline)}</td>
                <td>{num(d.attack_cases.mean_victim_loss_bps_all_cases, 1)}</td>
                <td>{pct(d.attack_case_revert_rate)}</td>
                <td>{pct(d.attack_like_unprofitable_cases.revert_rate)}</td>
                <td>{pct(d.legitimate_swap_success_rate)}</td>
                <td>{pct(d.benign_case_revert_rate)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default function EvaluationPage() {
  const [batch, setBatch] = useState(null);
  const [live, setLive] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.metrics("batch").then(setBatch).catch((e) => setError(e.message));
    api.metrics("live").then(setLive).catch(() => {});
  }, []);

  const t = batch?.test, evm = batch?.local_evm, meta = batch?.meta;
  return (
    <div className="page">
      <h2>Evaluation</h2>
      <div className="callout callout-warn">
        These numbers come from synthetic, labelled scenarios in a controlled simulator and a local test chain. The economic agent and the labels share the same AMM model,
        and the result depends on the mix of scenario families. They say nothing about detection accuracy on Ethereum.
      </div>
      {error && <p className="error" data-testid="eval-error">{error}</p>}

      {t && (
        <>
          <h3>Test split: {t.n_scenarios} scenarios ({t.n_labelled_attacks} labelled attacks, {t.n_labelled_benign} benign)</h3>
          <p className="muted">Seed {meta.splits.test.seed}, {meta.splits.test.per_family} per family. Rules {meta.rule_version}. Generated {meta.generated_at}.</p>
          <Detection d={t.detection} />

          <h3>Detection by scenario family</h3>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Family</th><th>Cases</th><th>Attacks</th><th>Flagged</th><th>High</th><th>Medium</th><th>Uncertain</th><th>Low</th></tr></thead>
              <tbody>
                {Object.entries(t.detection.per_family).map(([f, d]) => (
                  <tr key={f}><th scope="row">{f.replaceAll("_", " ")}</th><td>{d.n}</td><td>{d.labelled_attacks}</td><td>{d.flagged}</td>
                    {["High", "Medium", "Uncertain", "Low"].map((c) => <td key={c}>{d.categories[c] ?? 0}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3>Protection by mode</h3>
          <Protection p={t.protection} />
          <p className="muted">A reverted swap counts as zero loss because the input is kept, but the user did not trade. Read loss reduction together with the revert columns. {t.protection.loss_reduction_formula}.</p>

          <h3>Ablation</h3>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Configuration</th><th>TP</th><th>FP</th><th>TN</th><th>FN</th><th>Precision</th><th>Recall</th><th>F1</th><th>FPR</th></tr></thead>
              <tbody>
                {Object.entries(batch.ablation_test).map(([name, c]) => (
                  <tr key={name}><th scope="row">{name.replaceAll("_", " ")}</th><td>{c.tp}</td><td>{c.fp}</td><td>{c.tn}</td><td>{c.fn}</td>
                    <td>{num(c.precision)}</td><td>{num(c.recall)}</td><td>{num(c.f1)}</td><td>{num(c.false_positive_rate)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3>Latency and gas</h3>
          <dl className="kv wide">
            <dt>Analysis latency</dt><dd>median {num(t.analysis_latency.median, 2)} ms, p95 {num(t.analysis_latency.p95, 2)} ms over {t.analysis_latency.n} runs ({t.analysis_latency.scope})</dd>
            {evm ? (
              <>
                <dt>Gas, successful victim swap</dt>
                <dd>direct pool call {Math.round(evm.gas.baseline.median_gas_used_success).toLocaleString()}; through the guard {Math.round(evm.gas.fixed.median_gas_used_success).toLocaleString()} (medians)</dd>
                <dt>Guard overhead</dt><dd>median {Math.round(evm.gas_overhead_guard_vs_direct.fixed.median).toLocaleString()} gas over {evm.gas_overhead_guard_vs_direct.fixed.n} paired swaps</dd>
                <dt>Simulator vs Solidity</dt><dd data-testid="parity">{evm.parity.mismatches} mismatches in {evm.parity.comparisons} scenario-mode comparisons on {evm.network} (chain {evm.chain_id})</dd>
              </>
            ) : <><dt>Gas</dt><dd>Not measured yet. Run the local-EVM replay.</dd></>}
          </dl>

          <h3>Figures</h3>
          <div className="figures">
            {PLOTS.map(([name, alt]) => <img key={name} src={api.plotUrl(name)} alt={alt} loading="lazy" onError={(e) => { e.currentTarget.style.display = "none"; }} />)}
          </div>
        </>
      )}

      <h3>Experiments run in this session's lab</h3>
      {live && live.n_scenarios > 0 ? (
        <>
          <p className="muted">{live.n_scenarios} stored lab experiments.</p>
          <Detection d={live.detection} />
          <Protection p={live.protection} />
        </>
      ) : <p className="muted">None yet. Run scenarios in the lab to see them aggregated here.</p>}
    </div>
  );
}
