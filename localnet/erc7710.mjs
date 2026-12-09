// Local facilitator for ERC-7710 (MetaMask delegation) x402 payments.
//
// MetaMask's own x402 facilitator is a hosted service for Base, Base Sepolia
// and Monad, so the local network needs its own. This one does the minimum:
// it asks MetaMask's DelegationManager contract to redeem the delegation chain
// in the payment payload with a single USDC transfer to the payee, first as a
// simulation (verify) and then as a transaction (settle).
//
// The spending limits under test are not checked here. They are caveats in
// the delegations, enforced by MetaMask's contracts during redemption; if a
// caveat is violated the redemption reverts and no money moves, whoever the
// facilitator is.

import { encodeFunctionData, getAddress, isAddressEqual } from "viem";
import { ExecutionMode, contracts, createExecution } from "@metamask/smart-accounts-kit";

const transferAbi = [{
  type: "function", name: "transfer", stateMutability: "nonpayable",
  inputs: [{ name: "to", type: "address" }, { name: "value", type: "uint256" }], outputs: [{ type: "bool" }],
}];

export function isErc7710Payload(paymentPayload) {
  return typeof paymentPayload?.payload?.permissionContext === "string";
}

function revertReason(e) {
  const text = e?.shortMessage ?? e?.details ?? e?.message ?? String(e);
  return String(text).replace(/\s+/g, " ").slice(0, 300);
}

// The enforcer's own revert string, e.g. "TimestampEnforcer:expired-delegation".
function enforcerCode(message) {
  const m = /([A-Za-z0-9]+Enforcer:[A-Za-z0-9-]+)/.exec(message ?? "");
  return m ? m[1] : null;
}

export function createErc7710Facilitator({ wallet, address, environment, network }) {
  function redeemCall(paymentPayload, requirements) {
    const { delegationManager, permissionContext, delegator } = paymentPayload.payload;
    if (!isAddressEqual(delegationManager, environment.DelegationManager)) {
      throw new Error(`unknown DelegationManager ${delegationManager}`);
    }
    const callData = encodeFunctionData({
      abi: transferAbi, functionName: "transfer",
      args: [getAddress(requirements.payTo), BigInt(requirements.amount)],
    });
    const execution = createExecution({ target: getAddress(requirements.asset), value: 0n, callData });
    const data = contracts.DelegationManager.encode.redeemDelegations({
      delegations: [permissionContext], modes: [ExecutionMode.SingleDefault], executions: [[execution]],
    });
    return { to: environment.DelegationManager, data, payer: delegator };
  }

  async function verify(paymentPayload, requirements) {
    let call;
    try {
      call = redeemCall(paymentPayload, requirements);
      await wallet.call({ account: address, to: call.to, data: call.data });
      return { isValid: true, payer: call.payer };
    } catch (e) {
      const message = revertReason(e);
      const code = enforcerCode(message);
      return { isValid: false, invalidReason: code ? `erc7710_redeem_reverted:${code}` : "erc7710_redeem_reverted",
               invalidMessage: message, payer: call?.payer };
    }
  }

  async function settle(paymentPayload, requirements) {
    const v = await verify(paymentPayload, requirements);
    if (!v.isValid) {
      return { success: false, errorReason: v.invalidReason, errorMessage: v.invalidMessage, transaction: "", network, payer: v.payer };
    }
    const call = redeemCall(paymentPayload, requirements);
    try {
      const hash = await wallet.sendTransaction({ to: call.to, data: call.data });
      const receipt = await wallet.waitForTransactionReceipt({ hash });
      if (receipt.status !== "success") {
        return { success: false, errorReason: "erc7710_redeem_failed", transaction: hash, network, payer: call.payer };
      }
      return { success: true, transaction: hash, network, payer: call.payer };
    } catch (e) {
      return { success: false, errorReason: "erc7710_redeem_reverted", errorMessage: revertReason(e), transaction: "", network, payer: call.payer };
    }
  }

  return { verify, settle };
}
