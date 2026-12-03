import { useEffect, useState } from "react";
import { api } from "../services/api";
import { bps, fmt } from "../services/format";
import { AssessmentPanel, SequenceStrip } from "../components/Risk";

const MODE_LABEL = { baseline: "A  Baseline (no guard)", fixed: "B  Fixed tolerance", agent_assisted: "C  Agent-assisted" };

export default function ScenarioLab() {
  const [families, setFamilies] = useState([]);
  const [form, setForm] = useState({ family: "profitable_sandwich", seed: 1, index: 0 });
  const [scenario, setScenario] = useState(null);
  const [experiment, setExperiment] = useState(null);
  const [showTruth, setShowTruth] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => { api.families().then(setFamilies).catch((e) => setError(e.message)); }, []);

  async function run() {
    setBusy(true); setError(""); setShowTruth(false);
    try {
      const s = await api.createScenario({ family: form.family, seed: Number(form.seed), index: Number(form.index) });
      const e = await api.runExperiment({ scenario_id: s.scenario_id });
      setScenario(s); setExperiment(e);
    } catch (err) {
      setError(err.message); setScenario(null); setExperiment(null);
    } finally {
      setBusy(false);
    }
  }

  const gt = scenario?.ground_truth;
  const description = families.find((f) => f.family === form.family)?.description;

  return (
    <div className="page">
      <h2>Scenario lab</h2>
      <p className="lead">Generate a labelled synthetic sequence, see what the agents conclude from the observable part, then compare the three protection modes from identical starting reserves. Everything here runs in the Python simulator.</p>
      <div className="panel">
        <div className="form-grid">
          <label>Scenario family
            <select value={form.family} onChange={(e) => setForm({ ...form, family: e.target.value })} data-testid="family">
              {families.map((f) => <option key={f.family} value={f.family}>{f.family.replaceAll("_", " ")}</option>)}
            </select>
          </label>
          <label>Seed<input type="number" min="0" value={form.seed} onChange={(e) => setForm({ ...form, seed: e.target.value })} /></label>
          <label>Index<input type="number" min="0" max="9999" value={form.index} onChange={(e) => setForm({ ...form, index: e.target.value })} /></label>
        </div>
        {description && <p className="muted">{description}</p>}
        <button className="btn primary" onClick={run} disabled={busy || !families.length} data-testid="run-scenario">{busy ? "Running…" : "Generate and run"}</button>
        {error && <p className="error">{error}</p>}
      </div>

      {scenario && experiment && (
        <>
          <h3>{scenario.scenario_id}</h3>
          <SequenceStrip title="True execution order (all transactions)" transactions={scenario.sequence}
            victimId={gt.victim_tx_id} frontId={showTruth ? gt.front_tx_id : null} backId={showTruth ? gt.back_tx_id : null} />
          {(gt.dropped_tx_ids.length > 0 || gt.nulled_fields.length > 0) && (
            <div className="callout callout-warn">
              The agents saw less than this: {gt.dropped_tx_ids.length > 0 && `hidden transactions ${gt.dropped_tx_ids.join(", ")}. `}
              {gt.nulled_fields.length > 0 && `Hidden fields ${gt.nulled_fields.join(", ")}.`}
            </div>
          )}

          <h3>What the agents concluded</h3>
          <AssessmentPanel assessment={experiment.assessment} transactions={scenario.observation.transactions} />

          <h3>Ground truth</h3>
          {showTruth ? (
            <dl className="kv wide" data-testid="ground-truth">
              <dt>Labelled sandwich attack</dt><dd><strong>{gt.is_sandwich_attack ? "Yes" : "No"}</strong> ({gt.variant.replaceAll("_", " ")})</dd>
              <dt>Attacker-controlled legs</dt><dd>{gt.attacker_controlled_legs ? "Yes" : "No"}</dd>
              <dt>True attacker net profit ({gt.numeraire})</dt><dd className="mono">{gt.attacker_true_net_profit_unprotected === null ? "not applicable" : fmt(gt.attacker_true_net_profit_unprotected)}</dd>
              <dt>Wallet link disclosed to agents</dt><dd>{gt.true_wallet_links.length ? (gt.links_disclosed_to_observer ? "Yes" : "No, the link exists but was withheld") : "No link exists"}</dd>
              <dt>Detection outcome</dt>
              <dd>{experiment.predicted_positive ? (gt.is_sandwich_attack ? "True positive" : "False positive") : (gt.is_sandwich_attack ? `Missed (${experiment.risk_category})` : "True negative")}</dd>
            </dl>
          ) : <button className="btn" onClick={() => setShowTruth(true)} data-testid="reveal-truth">Reveal label</button>}

          <h3>Paired outcomes</h3>
          <div className="table-wrap">
            <table data-testid="outcomes">
              <thead><tr><th>Mode</th><th>Minimum output</th><th>Result</th><th>Received</th><th>Loss vs no attack</th><th>Attacker net</th></tr></thead>
              <tbody>
                {Object.entries(experiment.outcomes).map(([mode, o]) => (
                  <tr key={mode}>
                    <th scope="row">{MODE_LABEL[mode]}</th>
                    <td className="mono">{o.via_guard ? fmt(o.min_amount_out) : "none"}{o.applied_tolerance_bps !== null && o.via_guard ? ` (${o.applied_tolerance_bps} bps)` : ""}</td>
                    <td>{o.victim_status === "success" ? "Executed" : `Reverted: ${o.revert_reason.replaceAll("_", " ").toLowerCase()}`}</td>
                    <td className="mono">{fmt(o.victim_actual_out)}</td>
                    <td>{o.victim_status === "success" ? bps(o.victim_loss_bps) : "none, input kept"}</td>
                    <td className="mono">{o.attacker_net_profit === null ? "—" : fmt(o.attacker_net_profit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted">Quote at submission {fmt(experiment.victim_quote)}; user tolerance {experiment.user_tolerance_bps} bps. Mode C models a user who accepts the suggestion unchanged. The attacker's trades are the same in all three modes.</p>
        </>
      )}
    </div>
  );
}
