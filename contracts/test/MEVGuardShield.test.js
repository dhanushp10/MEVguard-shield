const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture, time } = require("@nomicfoundation/hardhat-network-helpers");
const { anyValue } = require("@nomicfoundation/hardhat-chai-matchers/withArgs");
const { ONE, amountOut, deployFixture } = require("./fixture");

const AMT = 10_000n * ONE;
const farDeadline = async () => (await time.latest()) + 3600;

async function approved() {
  const f = await loadFixture(deployFixture);
  await f.tka.connect(f.user).approve(f.shield.target, AMT);
  return { ...f, quote: amountOut(AMT, f.R0, f.R1) };
}

async function snapshot({ tka, tkb, amm, shield, user }) {
  return {
    userA: await tka.balanceOf(user.address),
    userB: await tkb.balanceOf(user.address),
    reserves: await amm.getReserves(),
    allowance: await tka.allowance(user.address, shield.target),
    shieldA: await tka.balanceOf(shield.target),
    shieldB: await tkb.balanceOf(shield.target),
  };
}

describe("MEVGuardShield", function () {
  describe("successful protected swap", function () {
    it("executes when actual output == minAmountOut and emits SwapProtected", async function () {
      const f = await approved();
      const { shield, tka, tkb, user, quote } = f;
      const before = await snapshot(f);
      const deadline = await farDeadline();
      await expect(shield.connect(user).protectedSwap(tka.target, tkb.target, AMT, quote, deadline))
        .to.emit(shield, "SwapProtected")
        .withArgs(user.address, tka.target, tkb.target, AMT, quote, quote, anyValue);
      const after = await snapshot(f);
      expect(after.userA).to.equal(before.userA - AMT);
      expect(after.userB).to.equal(before.userB + quote);
      expect(after.reserves).to.deep.equal([f.R0 + AMT, f.R1 - quote]);
    });

    it("leaves no tokens and no router allowance in the shield", async function () {
      const f = await approved();
      await f.shield.connect(f.user).protectedSwap(f.tka.target, f.tkb.target, AMT, 1, await farDeadline());
      const after = await snapshot(f);
      expect(after.shieldA).to.equal(0n);
      expect(after.shieldB).to.equal(0n);
      expect(await f.tka.allowance(f.shield.target, f.amm.target)).to.equal(0n);
    });

    it("event timestamp equals the block timestamp and return value equals actual output", async function () {
      const { shield, tka, tkb, user, quote } = await approved();
      const deadline = await farDeadline();
      expect(await shield.connect(user).protectedSwap.staticCall(tka.target, tkb.target, AMT, quote, deadline)).to.equal(quote);
      const tx = await shield.connect(user).protectedSwap(tka.target, tkb.target, AMT, quote, deadline);
      const receipt = await tx.wait();
      const block = await ethers.provider.getBlock(receipt.blockNumber);
      const ev = receipt.logs.map((l) => { try { return shield.interface.parseLog(l); } catch { return null; } }).find((e) => e && e.name === "SwapProtected");
      expect(ev.args.timestamp).to.equal(BigInt(block.timestamp));
      expect(ev.args.actualAmountOut).to.equal(quote);
    });

    it("works in the reverse direction", async function () {
      const { shield, tka, tkb, user, R0, R1 } = await loadFixture(deployFixture);
      await tkb.connect(user).approve(shield.target, AMT);
      const quote = amountOut(AMT, R1, R0);
      await expect(shield.connect(user).protectedSwap(tkb.target, tka.target, AMT, quote, await farDeadline()))
        .to.emit(shield, "SwapProtected");
    });
  });

  describe("minimum output", function () {
    it("reverts with InsufficientOutput one unit above the actual output, changing nothing", async function () {
      const f = await approved();
      const { shield, tka, tkb, user, quote } = f;
      const before = await snapshot(f);
      await expect(shield.connect(user).protectedSwap(tka.target, tkb.target, AMT, quote + 1n, await farDeadline()))
        .to.be.revertedWithCustomError(shield, "InsufficientOutput")
        .withArgs(quote, quote + 1n);
      expect(await snapshot(f)).to.deep.equal(before);
    });

    it("a front-run makes the protected swap revert; the unprotected swap executes at a loss", async function () {
      const f = await approved();
      const { shield, amm, tka, tkb, user, attacker, quote, R0, R1 } = f;
      const minOut = (quote * 9950n) / 10_000n; // user tolerance 0.50 %
      const front = 30_000n * ONE;
      await tka.connect(attacker).approve(amm.target, front);
      await amm.connect(attacker).swapExactIn(tka.target, front, 0, attacker.address);
      const degraded = amountOut(AMT, R0 + front, R1 - amountOut(front, R0, R1));
      expect(degraded).to.be.lessThan(minOut);

      const before = await snapshot(f);
      await expect(shield.connect(user).protectedSwap(tka.target, tkb.target, AMT, minOut, await farDeadline()))
        .to.be.revertedWithCustomError(shield, "InsufficientOutput")
        .withArgs(degraded, minOut);
      expect(await snapshot(f)).to.deep.equal(before); // atomic: user keeps the input

      // the same swap sent straight to the pool without a minimum executes at the degraded price
      await tka.connect(user).approve(amm.target, AMT);
      await amm.connect(user).swapExactIn(tka.target, AMT, 0, user.address);
      expect(await tkb.balanceOf(user.address)).to.equal(before.userB + degraded);
    });

    it("measures the output actually received instead of trusting the router's return value", async function () {
      const { shield, tka, tkb, user, owner } = await loadFixture(deployFixture);
      const claimed = 1_000n * ONE;
      const bad = await (await ethers.getContractFactory("ShortChangingRouter")).deploy(tkb.target, claimed);
      await tkb.mint(bad.target, claimed);
      await shield.connect(owner).setRouter(bad.target);
      await tka.connect(user).approve(shield.target, AMT);
      await expect(shield.connect(user).protectedSwap(tka.target, tkb.target, AMT, claimed, await farDeadline()))
        .to.be.revertedWithCustomError(shield, "InsufficientOutput")
        .withArgs(claimed / 2n, claimed);
    });
  });

  describe("deadline", function () {
    it("passes when block.timestamp == deadline and reverts one second later", async function () {
      const { shield, tka, tkb, user } = await approved();
      const now = await time.latest();
      await time.setNextBlockTimestamp(now + 100);
      await expect(shield.connect(user).protectedSwap(tka.target, tkb.target, AMT / 2n, 1, now + 100)).to.emit(shield, "SwapProtected");
      await time.setNextBlockTimestamp(now + 201);
      await expect(shield.connect(user).protectedSwap(tka.target, tkb.target, AMT / 2n, 1, now + 200))
        .to.be.revertedWithCustomError(shield, "DeadlineExpired")
        .withArgs(now + 200, now + 201);
    });
  });

  describe("input validation and ERC-20 handling", function () {
    it("rejects zero amounts, zero addresses, identical and unsupported tokens", async function () {
      const { shield, tka, tkb, user, stranger } = await approved();
      const d = await farDeadline();
      const s = shield.connect(user);
      await expect(s.protectedSwap(tka.target, tkb.target, 0, 1, d)).to.be.revertedWithCustomError(shield, "InvalidAmount");
      await expect(s.protectedSwap(tka.target, tkb.target, AMT, 0, d)).to.be.revertedWithCustomError(shield, "InvalidAmount");
      await expect(s.protectedSwap(ethers.ZeroAddress, tkb.target, AMT, 1, d)).to.be.revertedWithCustomError(shield, "InvalidAddress");
      await expect(s.protectedSwap(tka.target, ethers.ZeroAddress, AMT, 1, d)).to.be.revertedWithCustomError(shield, "InvalidAddress");
      await expect(s.protectedSwap(tka.target, tka.target, AMT, 1, d)).to.be.revertedWithCustomError(shield, "IdenticalTokens");
      await expect(s.protectedSwap(stranger.address, tkb.target, AMT, 1, d))
        .to.be.revertedWithCustomError(shield, "UnsupportedToken").withArgs(stranger.address);
      await expect(s.protectedSwap(tka.target, stranger.address, AMT, 1, d))
        .to.be.revertedWithCustomError(shield, "UnsupportedToken").withArgs(stranger.address);
    });

    it("reverts without allowance and without balance", async function () {
      const { shield, tka, tkb, user, stranger } = await loadFixture(deployFixture);
      const d = await farDeadline();
      await expect(shield.connect(user).protectedSwap(tka.target, tkb.target, AMT, 1, d))
        .to.be.revertedWithCustomError(tka, "ERC20InsufficientAllowance");
      await tka.connect(stranger).approve(shield.target, AMT);
      await expect(shield.connect(stranger).protectedSwap(tka.target, tkb.target, AMT, 1, d))
        .to.be.revertedWithCustomError(tka, "ERC20InsufficientBalance");
    });

    it("surfaces a transfer failure from a token that returns false", async function () {
      const { shield, tkb, user, owner } = await loadFixture(deployFixture);
      const bad = await (await ethers.getContractFactory("FalseReturnToken")).deploy();
      await bad.mint(user.address, AMT);
      await bad.connect(user).approve(shield.target, AMT);
      await shield.connect(owner).setTokenSupported(bad.target, true);
      await expect(shield.connect(user).protectedSwap(bad.target, tkb.target, AMT, 1, await farDeadline()))
        .to.be.revertedWithCustomError(shield, "SafeERC20FailedOperation").withArgs(bad.target);
    });

    it("blocks re-entrancy through a malicious token", async function () {
      const { shield, tkb, user, owner } = await loadFixture(deployFixture);
      const evil = await (await ethers.getContractFactory("ReentrantToken")).deploy();
      await evil.mint(user.address, AMT);
      await evil.connect(user).approve(shield.target, AMT);
      await shield.connect(owner).setTokenSupported(evil.target, true);
      await evil.arm(shield.target, tkb.target);
      await expect(shield.connect(user).protectedSwap(evil.target, tkb.target, AMT, 1, await farDeadline()))
        .to.be.revertedWithCustomError(shield, "ReentrancyGuardReentrantCall");
    });
  });

  describe("configuration access control", function () {
    it("only the owner can set the router or token support", async function () {
      const { shield, amm, tka, user } = await loadFixture(deployFixture);
      await expect(shield.connect(user).setRouter(amm.target)).to.be.revertedWithCustomError(shield, "OwnableUnauthorizedAccount");
      await expect(shield.connect(user).setTokenSupported(tka.target, false)).to.be.revertedWithCustomError(shield, "OwnableUnauthorizedAccount");
    });

    it("rejects zero-address and non-contract routers, and emits configuration events", async function () {
      const { shield, amm, tka, user } = await loadFixture(deployFixture);
      await expect(shield.setRouter(ethers.ZeroAddress)).to.be.revertedWithCustomError(shield, "InvalidAddress");
      await expect(shield.setRouter(user.address)).to.be.revertedWithCustomError(shield, "InvalidAddress");
      await expect(shield.setTokenSupported(ethers.ZeroAddress, true)).to.be.revertedWithCustomError(shield, "InvalidAddress");
      await expect(shield.setRouter(amm.target)).to.emit(shield, "RouterUpdated").withArgs(amm.target, amm.target);
      await expect(shield.setTokenSupported(tka.target, false)).to.emit(shield, "TokenSupportUpdated").withArgs(tka.target, false);
    });

    it("reverts with RouterNotSet before configuration, and after a token is de-listed", async function () {
      const { tka, tkb, user, owner, shield } = await approved();
      const fresh = await (await ethers.getContractFactory("MEVGuardShield")).deploy(owner.address);
      await fresh.setTokenSupported(tka.target, true);
      await fresh.setTokenSupported(tkb.target, true);
      await expect(fresh.connect(user).protectedSwap(tka.target, tkb.target, AMT, 1, await farDeadline()))
        .to.be.revertedWithCustomError(fresh, "RouterNotSet");
      await shield.setTokenSupported(tkb.target, false);
      await expect(shield.connect(user).protectedSwap(tka.target, tkb.target, AMT, 1, await farDeadline()))
        .to.be.revertedWithCustomError(shield, "UnsupportedToken");
    });

    it("ownership transfer is two-step", async function () {
      const { shield, user, owner } = await loadFixture(deployFixture);
      await shield.transferOwnership(user.address);
      expect(await shield.owner()).to.equal(owner.address);
      await shield.connect(user).acceptOwnership();
      expect(await shield.owner()).to.equal(user.address);
    });
  });

  it("exposes no function that takes a risk score or an arbitrary call target", async function () {
    const { shield } = await loadFixture(deployFixture);
    const fns = shield.interface.fragments.filter((f) => f.type === "function").map((f) => f.format());
    expect(fns.filter((f) => /risk|score|call\(|data/i.test(f))).to.deep.equal([]);
    const swap = shield.interface.getFunction("protectedSwap");
    expect(swap.inputs.map((i) => i.name)).to.deep.equal(["tokenIn", "tokenOut", "amountIn", "minAmountOut", "deadline"]);
  });
});
