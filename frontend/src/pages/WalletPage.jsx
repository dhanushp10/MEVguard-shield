import { useState } from "react";
import { DEPLOYMENTS } from "../config";
import { describeSelection, explorerUrl } from "../config/networks";
import { browserProvider, contracts, describeError, hasWallet } from "../services/chain";
import { fmt } from "../services/format";

export default function WalletPage({ wallet }) {
  const [mint, setMint] = useState({ status: "idle", message: "" });

  async function mintTestTokens() {
    setMint({ status: "pending", message: "Confirm the two mint transactions in your wallet…" });
    try {
      const signer = await browserProvider().getSigner();
      const c = contracts(signer);
      for (const token of [c.TKA, c.TKB]) {
        const tx = await token.mint(wallet.address, 10_000n * 10n ** 18n);
        const receipt = await tx.wait();
        if (receipt.status !== 1) throw new Error("Mint transaction failed.");
      }
      await wallet.refresh();
      setMint({ status: "done", message: "Minted 10,000 TKA and 10,000 TKB test tokens." });
    } catch (err) {
      setMint({ status: "error", message: describeError(err).message });
    }
  }

  return (
    <div className="page">
      <h2>Wallet</h2>
      <p className="lead">
        Connect MetaMask to the local Hardhat network or, if contracts have been deployed there, to the Sepolia test
        network. This app reads your public address and chain ID, and asks you to sign each transaction. It never asks
        for a seed phrase or private key.
      </p>

      {wallet.status !== "connected" ? (
        <div className="panel">
          {!hasWallet() && <div className="callout callout-warn">No wallet detected in this browser. Install MetaMask to send transactions. The scenario lab and evaluation pages work without one.</div>}
          <button className="btn primary" onClick={wallet.connect} disabled={wallet.status === "connecting"} data-testid="connect">
            {wallet.status === "connecting" ? "Waiting for wallet…" : "Connect MetaMask"}
          </button>
          {wallet.error && <p className="error" data-testid="wallet-error">{wallet.error}</p>}
        </div>
      ) : (
        <div className="panel">
          <dl className="kv wide">
            <dt>Address</dt><dd className="mono" data-testid="address">{wallet.address}</dd>
            <dt>Chain ID</dt><dd className="mono" data-testid="chain-id">{wallet.chainId}</dd>
            <dt>Network</dt><dd data-testid="network-name">{wallet.network ? wallet.network.name : "Not supported"}</dd>
          </dl>
          {wallet.wrongNetwork && (
            <div className="callout callout-bad" data-testid="wrong-network">
              <strong>{describeSelection(wallet.selection, DEPLOYMENTS)}</strong> Swaps are disabled until you switch.
              <div className="row">
                {wallet.available.map((n) => (
                  <button key={n.chainId} className="btn" onClick={() => wallet.switchChain(n.chainId)} data-testid={`switch-${n.chainId}`}>
                    Switch to {n.name} ({n.chainId})
                  </button>
                ))}
              </div>
            </div>
          )}
          {!wallet.wrongNetwork && wallet.deployed === false && (
            <div className="callout callout-bad" data-testid="not-deployed">
              <strong>Contracts not found.</strong> No contract code at the configured addresses on this chain. Run the deploy script, then reload.
            </div>
          )}
          {wallet.account && (
            <>
              <h3>Test balances</h3>
              <dl className="kv wide">
                <dt>ETH (gas)</dt><dd className="mono">{fmt(wallet.account.eth)}</dd>
                <dt>TKA</dt><dd className="mono" data-testid="bal-TKA">{fmt(wallet.account.balances.TKA)}</dd>
                <dt>TKB</dt><dd className="mono" data-testid="bal-TKB">{fmt(wallet.account.balances.TKB)}</dd>
              </dl>
              <button className="btn" onClick={mintTestTokens} disabled={mint.status === "pending"}>Mint test tokens</button>
              {mint.message && <p className={mint.status === "error" ? "error" : "muted"}>{mint.message}</p>}
            </>
          )}
          {wallet.error && <p className="error">{wallet.error}</p>}
          <button className="btn quiet" onClick={wallet.disconnect}>Disconnect from this page</button>
        </div>
      )}

      <h3>{wallet.ready ? `Contracts in use on ${wallet.network.name}` : "Deployments this dashboard knows"}</h3>
      {(wallet.ready ? [wallet.deployment] : Object.values(DEPLOYMENTS)).map((d) => (
        <div key={d.chainId} data-testid={`deployment-${d.chainId}`}>
          {!wallet.ready && <p className="muted">{d.network} (chain {d.chainId})</p>}
          <dl className="kv wide">
            {Object.entries(d.contracts).map(([name, address]) => {
              const url = explorerUrl(d.chainId, "address", address);
              return (
                <div key={name} className="kv-row"><dt>{name}</dt>
                  <dd className="mono">{url ? <a href={url} target="_blank" rel="noreferrer">{address}</a> : address}</dd></div>
              );
            })}
          </dl>
        </div>
      ))}
      <p className="muted">Addresses come from <span className="mono">frontend/src/config/deployments.json</span>, written by the deploy script, one entry per chain. Only the entry for the wallet's current chain is ever used. TKA and TKB are valueless test tokens.</p>
    </div>
  );
}
