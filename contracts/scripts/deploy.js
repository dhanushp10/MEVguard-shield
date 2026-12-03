/**
 * Deploy the test tokens, TestAMM and MEVGuardShield, seed liquidity, and write
 * the addresses + ABIs for the frontend.
 *
 * Local (default development network):
 *   npx hardhat node                                   (terminal 1)
 *   npx hardhat run scripts/deploy.js --network localhost
 *
 * Sepolia (public test network, valueless mock tokens only):
 *   npm run preflight:sepolia                          (checks setup, sends nothing)
 *   CONFIRM_SEPOLIA_DEPLOY=yes npx hardhat run scripts/deploy.js --network sepolia
 *
 * Optional: FUND_ADDRESS=0x... mints test tokens to your MetaMask account (public address only).
 * Only chain IDs 31337 and 11155111 are accepted. Nothing here may be used with real funds.
 */
const { ethers, network, artifacts } = require("hardhat");
const {
  LOCAL_CHAIN_ID,
  SEPOLIA_CHAIN_ID,
  EXPLORERS,
  assertAllowedChain,
  writeRecord,
  writeFrontendEntry,
  writeFrontendAbis,
  explorerLinks,
} = require("./lib/deployments");

const ONE = 10n ** 18n;
const FEE_BPS = 30;
const RESERVE = 1_000_000n * ONE;
const USER_FUNDS = 100_000n * ONE;

async function main() {
  const signers = await ethers.getSigners();
  if (!signers.length) throw new Error("no deployer account configured for this network (SEPOLIA_DEPLOYER_KEY is empty)");
  const deployer = signers[0];
  const chainId = Number((await ethers.provider.getNetwork()).chainId);
  assertAllowedChain(chainId);

  const balance = await ethers.provider.getBalance(deployer.address);
  console.log(`network ${network.name}, chain ${chainId}`);
  console.log(`deployer ${deployer.address}, balance ${ethers.formatEther(balance)} ETH`);

  if (chainId === SEPOLIA_CHAIN_ID) {
    if (process.env.CONFIRM_SEPOLIA_DEPLOY !== "yes") {
      console.log("\nStopped before sending anything. Check the deployer address and balance above,");
      console.log("then re-run with CONFIRM_SEPOLIA_DEPLOY=yes to deploy to Sepolia.");
      process.exitCode = 2;
      return;
    }
    if (balance === 0n) throw new Error("deployer has no Sepolia ETH; get test ETH from a faucet first");
  }

  const transactions = {};
  const track = async (label, tx) => {
    const receipt = await tx.wait();
    if (receipt.status !== 1) throw new Error(`${label} failed (status ${receipt.status})`);
    transactions[label] = { hash: receipt.hash, blockNumber: receipt.blockNumber, gasUsed: receipt.gasUsed.toString() };
    console.log(`  ${label.padEnd(26)} block ${receipt.blockNumber}  ${receipt.hash}`);
    return receipt;
  };
  const deploy = async (label, name, args) => {
    const contract = await (await ethers.getContractFactory(name)).deploy(...args);
    await track(label, contract.deploymentTransaction());
    return contract;
  };

  console.log("\ndeploying");
  const tka = await deploy("deploy TKA", "MockERC20", ["Test Token A", "TKA"]);
  const tkb = await deploy("deploy TKB", "MockERC20", ["Test Token B", "TKB"]);
  const amm = await deploy("deploy TestAMM", "TestAMM", [tka.target, tkb.target, FEE_BPS, deployer.address]);
  const shield = await deploy("deploy MEVGuardShield", "MEVGuardShield", [deployer.address]);

  console.log("configuring");
  await track("mint TKA reserve", await tka.mint(deployer.address, RESERVE));
  await track("mint TKB reserve", await tkb.mint(deployer.address, RESERVE));
  await track("approve TKA to AMM", await tka.approve(amm.target, RESERVE));
  await track("approve TKB to AMM", await tkb.approve(amm.target, RESERVE));
  await track("add liquidity", await amm.addLiquidity(RESERVE, RESERVE));
  await track("guard: set router", await shield.setRouter(amm.target));
  await track("guard: support TKA", await shield.setTokenSupported(tka.target, true));
  await track("guard: support TKB", await shield.setTokenSupported(tkb.target, true));

  // Local test accounts are funded automatically; on Sepolia only an explicitly given address is.
  const fund = new Set(chainId === LOCAL_CHAIN_ID ? signers.slice(1, 4).map((s) => s.address) : []);
  if (process.env.FUND_ADDRESS) fund.add(ethers.getAddress(process.env.FUND_ADDRESS));
  for (const address of fund) {
    await track(`fund TKA ${address.slice(0, 8)}`, await tka.mint(address, USER_FUNDS));
    await track(`fund TKB ${address.slice(0, 8)}`, await tkb.mint(address, USER_FUNDS));
  }

  const record = {
    generatedBy: "contracts/scripts/deploy.js",
    deployedAt: new Date().toISOString(),
    network: network.name,
    chainId,
    deployer: deployer.address,
    poolId: "demo-pool",
    feeBps: FEE_BPS,
    contracts: { MEVGuardShield: shield.target, TestAMM: amm.target, TKA: tka.target, TKB: tkb.target },
    tokens: { TKA: { address: tka.target, decimals: 18 }, TKB: { address: tkb.target, decimals: 18 } },
    fundedAccounts: [...fund],
    transactions,
    ...(EXPLORERS[chainId] ? { explorer: EXPLORERS[chainId] } : {}),
    note: "Valueless mock tokens and a test AMM. Research prototype, not audited.",
  };
  const links = explorerLinks(chainId, record);
  if (links) record.explorerLinks = links;

  writeRecord(network.name, record);
  const abis = {};
  for (const name of ["MEVGuardShield", "TestAMM", "MockERC20"]) abis[name] = (await artifacts.readArtifact(name)).abi;
  writeFrontendAbis(abis);
  writeFrontendEntry(record);

  console.log(`\nwrote contracts/deployments/${network.name}.json and frontend/src/config/deployments.json [${chainId}]`);
  console.log(JSON.stringify(record.contracts, null, 2));
  if (links) {
    console.log("\nexplorer links:");
    for (const [k, url] of Object.entries(links.addresses)) console.log(`  ${k.padEnd(15)} ${url}`);
  }
  console.log(`\nnext: npx hardhat run scripts/verify-deployment.js --network ${network.name}`);
}

main().catch((e) => {
  console.error(e.message || e);
  process.exitCode = 1;
});
