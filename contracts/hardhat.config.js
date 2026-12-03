// Optional local secrets for Sepolia live in contracts/.env (git-ignored). Nothing is printed.
require("dotenv").config({ path: require("path").join(__dirname, ".env"), quiet: true });
require("@nomicfoundation/hardhat-ethers");
require("@nomicfoundation/hardhat-chai-matchers");
const { subtask } = require("hardhat/config");
const { TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD } = require("hardhat/builtin-tasks/task-names");

const SOLC_VERSION = "0.8.28";

// Reproducibility: compile with the exact solc-js build pinned in package.json
// instead of downloading a native compiler at build time.
subtask(TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD, async (args, hre, runSuper) => {
  if (args.solcVersion === SOLC_VERSION && process.env.MEVGUARD_NATIVE_SOLC !== "1") {
    const solc = require("solc");
    return {
      compilerPath: require.resolve("solc/soljson.js"),
      isSolcJs: true,
      version: SOLC_VERSION,
      longVersion: solc.version().replace(".Emscripten.clang", ""),
    };
  }
  return runSuper();
});

/** @type import('hardhat/config').HardhatUserConfig */
module.exports = {
  solidity: {
    version: SOLC_VERSION,
    settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: "cancun" },
  },
  paths: { sources: "./src", tests: "./test", cache: "./cache", artifacts: "./artifacts" },
  networks: {
    // fifo: transactions queued in one block are mined in arrival order, which lets the
    // experiment script place front-leg / victim / back-leg in a single block deterministically.
    hardhat: { chainId: 31337, mining: { auto: true, mempool: { order: "fifo" } } },
    localhost: { url: "http://127.0.0.1:8545", chainId: 31337 },
    ...(process.env.SEPOLIA_RPC_URL
      ? {
          sepolia: {
            url: process.env.SEPOLIA_RPC_URL,
            chainId: 11155111,
            accounts: process.env.SEPOLIA_DEPLOYER_KEY ? [process.env.SEPOLIA_DEPLOYER_KEY] : [],
          },
        }
      : {}),
  },
  mocha: { timeout: 120000 },
};
