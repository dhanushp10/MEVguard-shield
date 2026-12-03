const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture } = require("@nomicfoundation/hardhat-network-helpers");
const { ONE, amountOut, deployFixture } = require("./fixture");

describe("TestAMM", function () {
  it("quotes with the documented floor formula in both directions", async function () {
    const { amm, tka, tkb, R0, R1 } = await loadFixture(deployFixture);
    for (const amt of [1n, 999n, ONE, 12_345n * ONE + 7n, 400_000n * ONE]) {
      expect(await amm.getAmountOut(tka.target, amt)).to.equal(amountOut(amt, R0, R1));
      expect(await amm.getAmountOut(tkb.target, amt)).to.equal(amountOut(amt, R1, R0));
    }
  });

  it("matches the Uniswap-V2 style worked example (100 in, 1000/1000, 0.30 %) = 90", async function () {
    const [owner] = await ethers.getSigners();
    const Token = await ethers.getContractFactory("MockERC20");
    const a = await Token.deploy("A", "A");
    const b = await Token.deploy("B", "B");
    const amm = await (await ethers.getContractFactory("TestAMM")).deploy(a.target, b.target, 30, owner.address);
    await a.mint(owner.address, 1000);
    await b.mint(owner.address, 1000);
    await a.approve(amm.target, 1000);
    await b.approve(amm.target, 1000);
    await amm.addLiquidity(1000, 1000);
    expect(await amm.getAmountOut(a.target, 100)).to.equal(90n);
  });

  it("swaps, keeps the fee in the pool and updates reserves", async function () {
    const { amm, tka, tkb, user, R0, R1 } = await loadFixture(deployFixture);
    const amt = 5_000n * ONE;
    const out = amountOut(amt, R0, R1);
    await tka.connect(user).approve(amm.target, amt);
    await expect(amm.connect(user).swapExactIn(tka.target, amt, out, user.address))
      .to.emit(amm, "Swap")
      .withArgs(user.address, tka.target, user.address, amt, out, R0 + amt, R1 - out);
    expect(await amm.getReserves()).to.deep.equal([R0 + amt, R1 - out]);
    expect(await tka.balanceOf(amm.target)).to.equal(R0 + amt);
    expect(await tkb.balanceOf(amm.target)).to.equal(R1 - out);
    expect((R0 + amt) * (R1 - out)).to.be.greaterThan(R0 * R1);
  });

  it("reverts atomically when output is below minAmountOut", async function () {
    const { amm, tka, user, R0, R1 } = await loadFixture(deployFixture);
    const amt = 5_000n * ONE;
    const out = amountOut(amt, R0, R1);
    await tka.connect(user).approve(amm.target, amt);
    await expect(amm.connect(user).swapExactIn(tka.target, amt, out + 1n, user.address))
      .to.be.revertedWithCustomError(amm, "InsufficientOutput")
      .withArgs(out, out + 1n);
    expect(await amm.getReserves()).to.deep.equal([R0, R1]);
  });

  it("validates inputs", async function () {
    const { amm, tka, user, stranger } = await loadFixture(deployFixture);
    await expect(amm.connect(user).swapExactIn(tka.target, 0, 0, user.address)).to.be.revertedWithCustomError(amm, "InvalidAmount");
    await expect(amm.connect(user).swapExactIn(tka.target, 1, 0, ethers.ZeroAddress)).to.be.revertedWithCustomError(amm, "InvalidAddress");
    await expect(amm.connect(user).swapExactIn(stranger.address, 1, 0, user.address))
      .to.be.revertedWithCustomError(amm, "UnsupportedToken").withArgs(stranger.address);
    await expect(amm.getAmountOut(stranger.address, 1)).to.be.revertedWithCustomError(amm, "UnsupportedToken");
  });

  it("requires allowance and balance (safe ERC-20 handling)", async function () {
    const { amm, tka, user, stranger } = await loadFixture(deployFixture);
    await expect(amm.connect(user).swapExactIn(tka.target, ONE, 0, user.address))
      .to.be.revertedWithCustomError(tka, "ERC20InsufficientAllowance");
    await tka.connect(stranger).approve(amm.target, ONE);
    await expect(amm.connect(stranger).swapExactIn(tka.target, ONE, 0, stranger.address))
      .to.be.revertedWithCustomError(tka, "ERC20InsufficientBalance");
  });

  it("restricts liquidity seeding to the owner and rejects bad constructor arguments", async function () {
    const { amm, tka, tkb, user, owner } = await loadFixture(deployFixture);
    await expect(amm.connect(user).addLiquidity(1, 1)).to.be.revertedWithCustomError(amm, "OwnableUnauthorizedAccount");
    await expect(amm.addLiquidity(0, 1)).to.be.revertedWithCustomError(amm, "InvalidAmount");
    const F = await ethers.getContractFactory("TestAMM");
    await expect(F.deploy(tka.target, tka.target, 30, owner.address)).to.be.revertedWithCustomError(amm, "IdenticalTokens");
    await expect(F.deploy(ethers.ZeroAddress, tkb.target, 30, owner.address)).to.be.revertedWithCustomError(amm, "InvalidAddress");
    await expect(F.deploy(tka.target, tkb.target, 1001, owner.address)).to.be.revertedWithCustomError(amm, "FeeTooHigh");
  });

  it("round trip without a victim loses money to fees", async function () {
    const { amm, tka, tkb, attacker } = await loadFixture(deployFixture);
    const amt = 10_000n * ONE;
    const before = await tka.balanceOf(attacker.address);
    await tka.connect(attacker).approve(amm.target, amt);
    await amm.connect(attacker).swapExactIn(tka.target, amt, 0, attacker.address);
    const bought = (await tkb.balanceOf(attacker.address)) - 100_000n * ONE;
    await tkb.connect(attacker).approve(amm.target, bought);
    await amm.connect(attacker).swapExactIn(tkb.target, bought, 0, attacker.address);
    expect(await tka.balanceOf(attacker.address)).to.be.lessThan(before);
  });
});
