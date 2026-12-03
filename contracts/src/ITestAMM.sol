// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

interface ITestAMM {
    function swapExactIn(address tokenIn, uint256 amountIn, uint256 minAmountOut, address to)
        external
        returns (uint256 amountOut);
}
