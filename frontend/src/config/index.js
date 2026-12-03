import deployments from "./deployments.json";
import { LOCAL_CHAIN_ID, SUPPORTED_NETWORKS } from "./networks";

// Public configuration only. No secret, private key or seed phrase is ever read or stored by this app.
export const API_URL = (import.meta.env.VITE_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

/** Deployment records keyed by chain ID, written by contracts/scripts/deploy.js. */
export const DEPLOYMENTS = deployments;

/** Chain the "switch network" button proposes first. Local Hardhat unless VITE_CHAIN_ID names another supported chain. */
const wanted = Number(import.meta.env.VITE_CHAIN_ID || LOCAL_CHAIN_ID);
export const DEFAULT_CHAIN_ID = SUPPORTED_NETWORKS[wanted] ? wanted : LOCAL_CHAIN_ID;

export const LOCAL_RPC_URL = import.meta.env.VITE_RPC_URL || "http://127.0.0.1:8545";
export const TOKENS = ["TKA", "TKB"];
export const SWAP_GAS_LIMIT = 400000n;
