const { ethers } = require("hardhat");

const ONE = 10n ** 18n;
const FEE_BPS = 30n;

/** Independent BigInt reference of the documented formula. */
function amountOut(amountIn, reserveIn, reserveOut, feeBps = FEE_BPS) {
  const afterFee = amountIn * (10_000n - feeBps);
  return (afterFee * reserveOut) / (reserveIn * 10_000n + afterFee);
}

async function deployFixture() {
  const [owner, user, attacker, stranger] = await ethers.getSigners();
  const Token = await ethers.getContractFactory("MockERC20");
  const tka = await Token.deploy("Test Token A", "TKA");
  const tkb = await Token.deploy("Test Token B", "TKB");
  const amm = await (await ethers.getContractFactory("TestAMM")).deploy(tka.target, tkb.target, FEE_BPS, owner.address);
  const shield = await (await ethers.getContractFactory("MEVGuardShield")).deploy(owner.address);

  const R0 = 1_000_000n * ONE;
  const R1 = 2_000_000n * ONE;
  await tka.mint(owner.address, R0);
  await tkb.mint(owner.address, R1);
  await tka.approve(amm.target, R0);
  await tkb.approve(amm.target, R1);
  await amm.addLiquidity(R0, R1);

  await shield.setRouter(amm.target);
  await shield.setTokenSupported(tka.target, true);
  await shield.setTokenSupported(tkb.target, true);

  for (const who of [user, attacker]) {
    await tka.mint(who.address, 100_000n * ONE);
    await tkb.mint(who.address, 100_000n * ONE);
  }
  return { owner, user, attacker, stranger, tka, tkb, amm, shield, R0, R1 };
}

module.exports = { ONE, FEE_BPS, amountOut, deployFixture };
