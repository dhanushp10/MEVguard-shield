import { bps, fmt, num, short } from "../services/format";

const GLYPH = { High: "▲", Medium: "◆", Low: "●", Uncertain: "?" };
const MEANING = {
  High: "Strong combined evidence of a sandwich around this swap.",
  Medium: "Some combined evidence of a sandwich around this swap.",
  Low: "No sandwich pattern in the supplied observations.",
  Uncertain: "Not enough evidence to say either way.",
};

export function RiskBadge({ category }) {
  return (
    <span className={`risk risk-${category.toLowerCase()}`} data-testid="risk-category">
      <span aria-hidden="true">{GLYPH[category]}</span> {category}
    </span>
  );
}

/** Ordered lane of transactions: the one visual that carries the argument. */
export function SequenceStrip({ transactions, victimId, frontId, backId, title = "Observed order in this pool" }) {
  const ordered = [...transactions].sort((a, b) => (a.sequence_index ?? 1e9) - (b.sequence_index ?? 1e9));
  const role = (tx) => (tx.tx_id === victimId ? "victim" : tx.tx_id === frontId ? "front" : tx.tx_id === backId ? "back" : "other");
  const roleText = { victim: "Your swap", front: "Leg before", back: "Leg after", other: "Other trade" };
  return (
    <figure className="strip">
      <figcaption>{title}</figcaption>
      <ol>
        {ordered.map((tx) => (
          <li key={tx.tx_id} className={`lane lane-${role(tx)}`}>
            <span className="lane-role">{roleText[role(tx)]}</span>
            <span className="lane-swap">
              {tx.token_in ?? "?"} → {tx.token_out ?? "?"}
            </span>
            <span className="lane-amount">{tx.amount_in ? fmt(tx.amount_in, 2) : "amount unknown"}</span>
            <span className="lane-meta">
              {tx.sender ? short(tx.sender) : "sender unknown"}
              {tx.sequence_index === null ? ", order unknown" : ""}
              {tx.priority_fee !== null && tx.priority_fee !== undefined ? `, fee ${tx.priority_fee}` : ""}
            </span>
          </li>
        ))}
      </ol>
    </figure>
  );
}

function Meter({ label, value, weight }) {
  return (
    <div className="meter">
      <div className="meter-head">
        <span>{label}</span>
        <span className="mono">{value === null ? "off" : num(value, 2)}{weight !== undefined ? ` × ${num(weight, 2)}` : ""}</span>
      </div>
      <div className="meter-track" role="img" aria-label={`${label} score ${value === null ? "disabled" : num(value, 2)} of 1`}>
        <div className="meter-fill" style={{ width: `${Math.round((value ?? 0) * 100)}%` }} />
      </div>
    </div>
  );
}

function EvidenceList({ report }) {
  if (!report) return <p className="muted">Agent disabled.</p>;
  return (
    <>
      <ul className="evidence">
        {report.evidence.map((e) => (
          <li key={e.code}>
            <span className="mono ev-score">{num(e.contribution, 2)}/{num(e.weight, 2)}</span>
            <span>{e.description}</span>
          </li>
        ))}
        {report.evidence.length === 0 && report.explanation.map((line) => <li key={line}><span /> <span>{line}</span></li>)}
      </ul>
      {report.missing_fields.length > 0 && <p className="missing">Missing: {report.missing_fields.join(", ")}</p>}
    </>
  );
}

export function AssessmentPanel({ assessment, transactions }) {
  const a = assessment;
  const t = a.timing_evidence, g = a.graph_evidence, e = a.economic_evidence;
  return (
    <section className="assessment" data-testid="assessment">
      <header className="assessment-head">
        <RiskBadge category={a.risk_category} />
        <div>
          <p className="lead">{MEANING[a.risk_category]}</p>
          <p className="muted">
            Heuristic score <strong className="mono" data-testid="risk-score">{num(a.risk_score, 3)}</strong> of 1 (not a probability).
            Confidence: {a.confidence_label}. Rule applied: <span className="mono">{a.rules_fired.join(", ")}</span>.
          </p>
        </div>
      </header>

      {transactions && (
        <SequenceStrip transactions={transactions} victimId={a.victim_tx_id} frontId={a.candidate?.front_tx_id} backId={a.candidate?.back_tx_id} />
      )}

      {a.missing_data.length > 0 && (
        <div className="callout callout-warn" data-testid="missing-data">
          <strong>Missing or uncertain evidence.</strong> {a.missing_data.join("; ")}
        </div>
      )}

      <div className="agents">
        <article>
          <h4>Timing</h4>
          <Meter label="Order and timing" value={t ? t.temporal_score : null} weight={a.weights.timing} />
          <EvidenceList report={t} />
        </article>
        <article>
          <h4>Wallet and pool graph</h4>
          <Meter label="Relationships" value={g ? g.graph_score : null} weight={a.weights.graph} />
          <EvidenceList report={g} />
          {g?.uncertainty.map((u) => <p key={u} className="missing">{u}</p>)}
        </article>
        <article>
          <h4>Economics</h4>
          <Meter label="Loss and attacker profit" value={e ? e.economic_score : null} weight={a.weights.economic} />
          <EvidenceList report={e} />
          {e && (
            <dl className="kv">
              <dt>Expected if pending trades run first</dt><dd>{fmt(e.victim_out_expected)}</dd>
              <dt>Loss from the two legs</dt><dd>{e.victim_loss_bps === null ? "—" : bps(e.victim_loss_bps)}</dd>
              <dt>Attacker net profit ({e.numeraire ?? "?"})</dt>
              <dd>{e.attacker_net_profit_estimate !== null ? fmt(e.attacker_net_profit_estimate) : e.profit_status.replaceAll("_", " ")}</dd>
              <dt>Your own price impact (estimate)</dt><dd>{bps(e.own_price_impact_bps)}</dd>
            </dl>
          )}
        </article>
      </div>

      <details>
        <summary>Full explanation ({a.explanation.length} statements)</summary>
        <ul className="explain">{a.explanation.map((line, i) => <li key={i}>{line}</li>)}</ul>
        <p className="muted">{a.disclaimer} Model {a.model_version}, rules {a.rule_version}.</p>
      </details>
    </section>
  );
}
