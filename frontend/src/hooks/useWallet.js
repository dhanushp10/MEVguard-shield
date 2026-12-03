import { useCallback, useEffect, useRef, useState } from "react";
import { DEFAULT_CHAIN_ID, DEPLOYMENTS } from "../config";
import { availableNetworks, selectNetwork } from "../config/networks";
import { browserProvider, contractsDeployed, describeError, hasWallet, readAccount, setActiveDeployment, switchToChain } from "../services/chain";

const EMPTY = { status: "disconnected", address: null, chainId: null, selection: null, account: null, deployed: null, error: null };

/**
 * MetaMask connection state. Only the public address and chain ID are read.
 * The deployment is chosen from the wallet's actual chain ID; on an unsupported chain, or a
 * supported chain without a valid deployment, no contract is touched and actions stay disabled.
 */
export function useWallet() {
  const [state, setState] = useState(EMPTY);
  const addressRef = useRef(null);
  addressRef.current = state.address;
  const requestRef = useRef(0); // ignore answers that arrive after a newer chain/account change

  const refresh = useCallback(async (address) => {
    const request = ++requestRef.current;
    setActiveDeployment(null);
    const provider = browserProvider();
    const chainId = Number((await provider.getNetwork()).chainId);
    const selection = selectNetwork(chainId, DEPLOYMENTS);
    let deployed = null, account = null;
    if (selection.status === "ready") {
      deployed = await contractsDeployed(provider, selection.deployment);
      if (deployed) account = await readAccount(provider, address, selection.deployment);
    }
    if (request !== requestRef.current) return; // a newer refresh has started
    setActiveDeployment(selection.status === "ready" && deployed ? selection.deployment : null);
    setState({ status: "connected", address, chainId, selection, account, deployed, error: null });
  }, []);

  const connect = useCallback(async () => {
    if (!hasWallet()) {
      setState((s) => ({ ...s, error: "No wallet found. Install MetaMask, then reload this page." }));
      return;
    }
    setState((s) => ({ ...s, status: "connecting", error: null }));
    try {
      const accounts = await window.ethereum.request({ method: "eth_requestAccounts" });
      if (!accounts?.length) throw new Error("The wallet returned no account.");
      await refresh(accounts[0]);
    } catch (err) {
      setState((s) => ({ ...s, status: "disconnected", error: describeError(err).message }));
    }
  }, [refresh]);

  // "Disconnect" only forgets the account in this page; site permissions are managed inside MetaMask.
  const disconnect = useCallback(() => {
    requestRef.current++;
    setActiveDeployment(null);
    setState(EMPTY);
  }, []);

  const switchChain = useCallback(async (chainId = DEFAULT_CHAIN_ID) => {
    try {
      await switchToChain(chainId);
    } catch (err) {
      setState((s) => ({ ...s, error: describeError(err).message }));
    }
  }, []);

  useEffect(() => {
    if (!hasWallet() || !window.ethereum.on) return undefined;
    // Follow account switches only while connected: after "Disconnect", the page stays disconnected
    // until the user clicks Connect again, even if the wallet announces an account.
    const onAccounts = (accounts) => {
      if (!accounts?.length) return disconnect();
      if (addressRef.current) refresh(accounts[0]).catch(() => {});
      return undefined;
    };
    const onChain = () => { if (addressRef.current) refresh(addressRef.current).catch(() => {}); };
    window.ethereum.on("accountsChanged", onAccounts);
    window.ethereum.on("chainChanged", onChain);
    return () => {
      window.ethereum.removeListener?.("accountsChanged", onAccounts);
      window.ethereum.removeListener?.("chainChanged", onChain);
    };
  }, [refresh, disconnect]);

  const connected = state.status === "connected";
  const wrongNetwork = connected && state.selection?.status !== "ready";
  const ready = connected && !wrongNetwork && state.deployed === true;
  return {
    ...state,
    network: state.selection?.network ?? null,
    deployment: ready ? state.selection.deployment : null,
    available: availableNetworks(DEPLOYMENTS),
    wrongNetwork,
    ready,
    connect,
    disconnect,
    switchChain,
    refresh: () => (state.address ? refresh(state.address) : Promise.resolve()),
  };
}
