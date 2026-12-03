// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Ownable2Step, Ownable} from "@openzeppelin/contracts/access/Ownable2Step.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {ITestAMM} from "./ITestAMM.sol";

/// @title MEVGuardShield - execution guard for user-approved swap constraints.
/// @notice Student research prototype. NOT professionally audited. Test tokens only; never use with real funds.
/// @dev The contract is an execution guard, not a detector. It knows nothing about any off-chain risk score:
///      it enforces exactly the `minAmountOut` and `deadline` the user signed, against the output it actually
///      receives. It deliberately has no on-chain "max price impact" check, because the only price available
///      here is the spot price of the same pool, which is manipulable within a transaction/block and is not an
///      independent reference.
///
///      A failed condition reverts the whole transaction with a structured custom error. Because a revert rolls
///      back all state including logs, the structured event is emitted on success only.
contract MEVGuardShield is Ownable2Step, ReentrancyGuard {
    using SafeERC20 for IERC20;

    /// @notice The only external swap target. Set by the owner; users cannot supply a call target.
    ITestAMM public router;
    mapping(address token => bool supported) public isTokenSupported;

    error InvalidAddress();
    error InvalidAmount();
    error IdenticalTokens();
    error RouterNotSet();
    error UnsupportedToken(address token);
    error DeadlineExpired(uint256 deadline, uint256 blockTimestamp);
    error InsufficientOutput(uint256 actualAmountOut, uint256 minAmountOut);

    event RouterUpdated(address indexed previousRouter, address indexed newRouter);
    event TokenSupportUpdated(address indexed token, bool supported);
    event SwapProtected(
        address indexed user,
        address indexed tokenIn,
        address indexed tokenOut,
        uint256 amountIn,
        uint256 actualAmountOut,
        uint256 minAmountOut,
        uint256 timestamp
    );

    constructor(address owner_) Ownable(owner_) {}

    function setRouter(address newRouter) external onlyOwner {
        if (newRouter == address(0) || newRouter.code.length == 0) revert InvalidAddress();
        emit RouterUpdated(address(router), newRouter);
        router = ITestAMM(newRouter);
    }

    function setTokenSupported(address token, bool supported) external onlyOwner {
        if (token == address(0)) revert InvalidAddress();
        isTokenSupported[token] = supported;
        emit TokenSupportUpdated(token, supported);
    }

    /// @notice Swap `amountIn` of `tokenIn` for `tokenOut` through the configured router, or revert.
    /// @param minAmountOut Minimum output the caller accepts (base units). Must be > 0.
    /// @param deadline Last block timestamp (seconds) at which the swap may execute.
    /// @return actualAmountOut Output actually received by this contract and forwarded to the caller.
    function protectedSwap(address tokenIn, address tokenOut, uint256 amountIn, uint256 minAmountOut, uint256 deadline)
        external
        nonReentrant
        returns (uint256 actualAmountOut)
    {
        // checks
        if (block.timestamp > deadline) revert DeadlineExpired(deadline, block.timestamp);
        if (amountIn == 0 || minAmountOut == 0) revert InvalidAmount();
        if (tokenIn == address(0) || tokenOut == address(0)) revert InvalidAddress();
        if (tokenIn == tokenOut) revert IdenticalTokens();
        if (!isTokenSupported[tokenIn]) revert UnsupportedToken(tokenIn);
        if (!isTokenSupported[tokenOut]) revert UnsupportedToken(tokenOut);
        ITestAMM router_ = router;
        if (address(router_) == address(0)) revert RouterNotSet();

        // interactions (this contract keeps no per-user state; nonReentrant guards the call sequence)
        IERC20 input = IERC20(tokenIn);
        IERC20 output = IERC20(tokenOut);
        uint256 inputBefore = input.balanceOf(address(this));
        input.safeTransferFrom(msg.sender, address(this), amountIn);
        if (input.balanceOf(address(this)) - inputBefore != amountIn) revert InvalidAmount();

        uint256 outputBefore = output.balanceOf(address(this));
        input.forceApprove(address(router_), amountIn);
        router_.swapExactIn(tokenIn, amountIn, 0, address(this));
        input.forceApprove(address(router_), 0);

        // The router's return value is not trusted: measure what actually arrived.
        actualAmountOut = output.balanceOf(address(this)) - outputBefore;
        if (actualAmountOut < minAmountOut) revert InsufficientOutput(actualAmountOut, minAmountOut);

        output.safeTransfer(msg.sender, actualAmountOut);
        emit SwapProtected(msg.sender, tokenIn, tokenOut, amountIn, actualAmountOut, minAmountOut, block.timestamp);
    }
}
