// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {ITestAMM} from "../ITestAMM.sol";

/// @dev Test-only: transfers return false instead of reverting.
contract FalseReturnToken {
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    function mint(address to, uint256 amount) external {
        balanceOf[to] += amount;
    }

    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        return true;
    }

    function transfer(address, uint256) external pure returns (bool) {
        return false;
    }

    function transferFrom(address, address, uint256) external pure returns (bool) {
        return false;
    }
}

interface IShield {
    function protectedSwap(address, address, uint256, uint256, uint256) external returns (uint256);
}

/// @dev Test-only: re-enters the shield from inside transferFrom.
contract ReentrantToken is ERC20 {
    address public shield;
    address public otherToken;

    constructor() ERC20("Reentrant", "REE") {}

    function mint(address to, uint256 amount) external {
        _mint(to, amount);
    }

    function arm(address shield_, address otherToken_) external {
        shield = shield_;
        otherToken = otherToken_;
    }

    function transferFrom(address from, address to, uint256 amount) public override returns (bool) {
        if (shield != address(0) && msg.sender == shield) {
            IShield(shield).protectedSwap(address(this), otherToken, 1, 1, type(uint256).max);
        }
        return super.transferFrom(from, to, amount);
    }
}

/// @dev Test-only router that reports the full quote but delivers only half of it.
contract ShortChangingRouter is ITestAMM {
    IERC20 public immutable tokenOut;
    uint256 public immutable claimed;

    constructor(address tokenOut_, uint256 claimed_) {
        tokenOut = IERC20(tokenOut_);
        claimed = claimed_;
    }

    function swapExactIn(address tokenIn, uint256 amountIn, uint256, address to) external returns (uint256) {
        IERC20(tokenIn).transferFrom(msg.sender, address(this), amountIn);
        tokenOut.transfer(to, claimed / 2);
        return claimed;
    }
}
