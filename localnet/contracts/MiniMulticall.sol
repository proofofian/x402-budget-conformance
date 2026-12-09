// SPDX-License-Identifier: MIT
pragma solidity 0.8.39;

/// @title MiniMulticall
/// @notice The one Multicall3 function the x402 facilitator uses (tryAggregate).
/// A fresh Anvil chain has no Multicall3, so setup copies this contract's code to
/// the canonical Multicall3 address (0xcA11bde05977b3631167028862bE2a173976CA11).
/// The facilitator only calls it to explain why a payment failed verification.
contract MiniMulticall {
    struct Call {
        address target;
        bytes callData;
    }

    struct Result {
        bool success;
        bytes returnData;
    }

    function tryAggregate(bool requireSuccess, Call[] calldata calls) external returns (Result[] memory results) {
        results = new Result[](calls.length);
        for (uint256 i = 0; i < calls.length; i++) {
            (bool ok, bytes memory ret) = calls[i].target.call(calls[i].callData);
            if (requireSuccess) require(ok, "MiniMulticall: call failed");
            results[i] = Result(ok, ret);
        }
    }
}
