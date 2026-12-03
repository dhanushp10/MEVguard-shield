import { useState } from "react";
import { DEPLOYMENTS } from "./config";
import { describeSelection } from "./config/networks";
import { useWallet } from "./hooks/useWallet";
import { short } from "./services/format";
import WalletPage from "./pages/WalletPage";
import SwapPage from "./pages/SwapPage";
import ScenarioLab from "./pages/ScenarioLab";
import EvaluationPage from "./pages/EvaluationPage";

const TABS = [["wallet", "Wallet"], ["swap", "Protected swap"], ["lab", "Scenario lab"], ["evaluation", "Evaluation"]];

export default function App() {
  const wallet = useWallet();
  const [tab, setTab] = useState("wallet");
  const status = wallet.status !== "connected" ? "Not connected"
    : wallet.wrongNetwork ? describeSelection(wallet.selection, DEPLOYMENTS)
    : `${short(wallet.address)} on ${wallet.network.name} (chain ${wallet.chainId})`;

  return (
    <div className="shell">
      <aside className="side">
        <h1>MEVGuard Shield</h1>
        <p className="side-note">Research prototype. Test tokens only.</p>
        <nav aria-label="Sections">
          {TABS.map(([id, label]) => (
            <button key={id} className={tab === id ? "nav current" : "nav"} onClick={() => setTab(id)} aria-current={tab === id ? "page" : undefined} data-testid={`nav-${id}`}>
              {label}
            </button>
          ))}
        </nav>
        <p className={wallet.wrongNetwork ? "wallet-status bad" : "wallet-status"} data-testid="wallet-status">{status}</p>
      </aside>
      <main>
        {tab === "wallet" && <WalletPage wallet={wallet} />}
        {tab === "swap" && <SwapPage wallet={wallet} goToWallet={() => setTab("wallet")} />}
        {tab === "lab" && <ScenarioLab />}
        {tab === "evaluation" && <EvaluationPage />}
        <footer>Heuristic risk scores are not probabilities. A minimum output and a deadline limit the worst accepted execution; they do not prevent all MEV. Not audited.</footer>
      </main>
    </div>
  );
}
