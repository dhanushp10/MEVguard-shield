// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Ownable} from "@openzeppelin/contracts/access/Ownable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

/// @title TestAMM - minimal constant-product pool/router for local experiments.
/// @notice Research test fixture, not a production DEX. No LP shares; only the owner seeds liquidity.
/// @dev Conventions are identical to backend/app/simulator/amm.py:
///      amountOut = floor(amountIn * g * reserveOut / (reserveIn * 10_000 + amountIn * g)), g = 10_000 - feeBps.
///      The fee is charged on the input and stays in the pool. All amounts are integer base units.
contract TestAMM is Ownable, ReentrancyGuard {
    using SafeERC20 for IERC20;

    uint256 public constant BPS_DENOMINATOR = 10_000;
    uint256 public constant MAX_FEE_BPS = 1_000;

    IERC20 public immutable token0;
    IERC20 public immutable token1;
    uint256 public immutable feeBps;

    uint256 public reserve0;
    uint256 public reserve1;

    error InvalidAddress();
    error IdenticalTokens();
    error FeeTooHigh(uint256 feeBps);
    error InvalidAmount();
    error UnsupportedToken(address token);
    error InsufficientLiquidity();
    error InsufficientOutput(uint256 actualAmountOut, uint256 minAmountOut);
    error TransferAmountMismatch(uint256 expected, uint256 received);

    event LiquidityAdded(address indexed provider, uint256 amount0, uint256 amount1, uint256 reserve0, uint256 reserve1);
    event Swap(
        address indexed sender,
        address indexed tokenIn,
        address indexed to,
        uint256 amountIn,
        uint256 amountOut,
        uint256 reserve0,
        uint256 reserve1
    );

    constructor(address token0_, address token1_, uint256 feeBps_, address owner_) Ownable(owner_) {
        if (token0_ == address(0) || token1_ == address(0)) revert InvalidAddress();
        if (token0_ == token1_) revert IdenticalTokens();
        if (feeBps_ > MAX_FEE_BPS) revert FeeTooHigh(feeBps_);
        token0 = IERC20(token0_);
        token1 = IERC20(token1_);
        feeBps = feeBps_;
    }

    function getReserves() external view returns (uint256, uint256) {
        return (reserve0, reserve1);
    }

    /// @notice Quote for an exact input at the current reserves (floor-rounded).
    function getAmountOut(address tokenIn, uint256 amountIn) public view returns (uint256) {
        (uint256 reserveIn, uint256 reserveOut) = _reservesFor(tokenIn);
        return _amountOut(amountIn, reserveIn, reserveOut);
    }

    function addLiquidity(uint256 amount0, uint256 amount1) external onlyOwner nonReentrant {
        if (amount0 == 0 || amount1 == 0) revert InvalidAmount();
        reserve0 += amount0;
        reserve1 += amount1;
        _pullExact(token0, amount0);
        _pullExact(token1, amount1);
        emit LiquidityAdded(msg.sender, amount0, amount1, reserve0, reserve1);
    }

    /// @notice Swap an exact input for at least `minAmountOut`, sending the output to `to`.
    function swapExactIn(address tokenIn, uint256 amountIn, uint256 minAmountOut, address to)
        external
        nonReentrant
        returns (uint256 amountOut)
    {
        if (to == address(0)) revert InvalidAddress();
        if (amountIn == 0) revert InvalidAmount();
        (uint256 reserveIn, uint256 reserveOut) = _reservesFor(tokenIn);
        amountOut = _amountOut(amountIn, reserveIn, reserveOut);
        if (amountOut == 0) revert InsufficientLiquidity();
        if (amountOut < minAmountOut) revert InsufficientOutput(amountOut, minAmountOut);

        bool zeroForOne = tokenIn == address(token0);
        // effects
        if (zeroForOne) {
            reserve0 = reserveIn + amountIn;
            reserve1 = reserveOut - amountOut;
        } else {
            reserve1 = reserveIn + amountIn;
            reserve0 = reserveOut - amountOut;
        }
        // interactions
        _pullExact(IERC20(tokenIn), amountIn);
        (zeroForOne ? token1 : token0).safeTransfer(to, amountOut);
        emit Swap(msg.sender, tokenIn, to, amountIn, amountOut, reserve0, reserve1);
    }

    function _reservesFor(address tokenIn) private view returns (uint256 reserveIn, uint256 reserveOut) {
        if (tokenIn == address(token0)) return (reserve0, reserve1);
        if (tokenIn == address(token1)) return (reserve1, reserve0);
        revert UnsupportedToken(tokenIn);
    }

    function _amountOut(uint256 amountIn, uint256 reserveIn, uint256 reserveOut) private view returns (uint256) {
        if (amountIn == 0) revert InvalidAmount();
        if (reserveIn == 0 || reserveOut == 0) revert InsufficientLiquidity();
        uint256 amountInAfterFee = amountIn * (BPS_DENOMINATOR - feeBps);
        return (amountInAfterFee * reserveOut) / (reserveIn * BPS_DENOMINATOR + amountInAfterFee);
    }

    /// @dev Reserves are tracked internally, so the pool must receive exactly `amount`.
    function _pullExact(IERC20 token, uint256 amount) private {
        uint256 beforeBal = token.balanceOf(address(this));
        token.safeTransferFrom(msg.sender, address(this), amount);
        uint256 received = token.balanceOf(address(this)) - beforeBal;
        if (received != amount) revert TransferAmountMismatch(amount, received);
    }
}
