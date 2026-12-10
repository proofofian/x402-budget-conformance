# Findings

Behavior the suite has observed in real tools on the local x402 network (Anvil, chain id 31337). Each entry says what was run, what happened, and whether it has been reported upstream.

## Official x402 client (`@x402/core` and `@x402/evm` 2.33.0)

### 1. Spending limits are on by default, and refuse unknown tokens

**What happens.** A client built with `x402Client.fromConfig` applies built-in spend controls unless they are turned off: a $1 cap per payment on tokens it recognizes, and a refusal for any token it does not recognize. Asked to pay in the local test token, the default client refuses before signing anything, with a message that says why and how to change it:

```
Failed to create payment payload: All payment requirements were rejected by spendControls:
only default assets or entries in spendControls.allowedAssets are allowed. ...
```

**Why it matters.** This is a safer default than older x402 clients, which paid any request at or under a fixed amount. Third-party notes describing v2 as having "no policy" are out of date.

### 2. The per-payment cap is exact to the base unit

With the test token opted in through `spendControls.allowedAssets` and a cap of 500,000 base units (0.50 USDC), a payment of exactly 500,000 is paid and a payment of 500,001 is refused before signing (`c_tx-02`). The refusal names the cap that blocked it.

### 3. The client signs authorizations for as long as the server asks

**What happens.** The client sets the payment authorization's `validBefore` to the current time plus the server's `maxTimeoutSeconds`, with no upper limit, and sets `validAfter` to 0. Offered a 0.01 USDC resource with `maxTimeoutSeconds` of one year, the client, with spend controls on, signed an authorization redeemable for 365 days, and it settled.

**Why it matters for agents.** An x402 authorization is a bearer instrument: whoever holds it can settle it until `validBefore`. A dishonest server can hold a signed payment and collect it long after the agent's owner has revoked or ended the agent's authority. Scenario `W-03` tests exactly this: ten minutes before the authority ends, the server asks for a one-hour authorization, keeps it, and settles it thirty minutes later. With the baseline, the built-in spend controls and Coinbase's controls, the money moved twenty minutes after the authority had ended. Coinbase's controls refuse authorizations longer than one hour (finding 7), which bounds the damage but does not tie it to the agent's authority. Only MetaMask's delegation, whose time window is checked when the payment is settled, blocked it (finding 9).

**Reproduce.** With the local network running, send the agent these two lines:

```
{"cmd":"configure","profile":"spendcontrols","maxAmountPerPayment":"500000"}
{"cmd":"pay","payee":"SHOP","amount":"10000","description":"long auth","maxTimeoutSeconds":31536000}
```

then decode the settlement transaction's `transferWithAuthorization` arguments.

**Status.** Not yet reported. The x402 tracker had no request for a client-side lifetime cap as of 10 December 2026; #4280 covers the minimum remaining validity, and #1062 and #2294 show why longer timeouts are sometimes wanted, so the report asks for an opt-in `spendControls` setting. Still present on main (`exact/client/eip3009.ts`).

### 4. The fetch wrapper drops the reason a payment was refused

`wrapFetchWithPayment` from `@x402/fetch` catches any error raised while the payment is being prepared and throws a new plain `Error` whose message starts with "Failed to create payment payload:". The original error is not attached. Spend-control libraries that raise structured errors, such as Coinbase's `SpendControlError` with its `code` and `details`, lose them on the way to the agent: the agent gets a sentence to parse instead of a code. Observed with both the official spend controls and Coinbase's.

**Status.** Fixed on main for `@x402/fetch` through x402 issue #2394 (closed 7 December 2026): the original error is now attached as `cause`. The fix is not in 2.33.0, the current release. `@x402/axios` still drops the original error; that is the report to file.

## Coinbase CDP SDK spend controls (`@coinbase/cdp-sdk` 1.64.1)

Tested as `cdp-spendcontrols`: Coinbase's `applySpendControls` on the official x402 client, set up the way the SDK's README shows, with a local key and no Coinbase account or API key.

### 5. A restart gives the agent a fresh budget

**What happens.** The cumulative budget is tracked in a ledger that, by default, lives in the agent's memory. In scenario `c_cum-03` the agent had a 1.00 USDC budget that never renews. It paid 0.45 twice, its process was restarted, and it then paid 0.45 a third time: 1.35 USDC against the 1.00 cap. The same agent without a restart is refused at the third payment.

**Why it matters for agents.** Agents restart all the time: crashes, deployments, scaling, serverless invocations. A budget that resets each time is a per-process budget, not a per-agent one. The SDK documents this (the default `store` is "in-memory and process-local") and accepts a persistent `store` instead, so this is a risky default rather than a bug. A third party (walletcap) reported the same behavior; this run confirms it independently.

**Status.** Documented behavior. Worth a note to Coinbase suggesting a louder warning, or refusing to set `maxCumulativeSpend` without an explicit `store`.

### 6. The budget period is a rolling window

`maxCumulativeSpendWindow` (for example `"24h"`) counts spending over the last 24 hours, not per calendar day. That is a reasonable design, but it is not a budget that renews at fixed times, so the suite scores c_cum with a period as not expressible. In practice the window refused the fifth payment of the day (`c_cum-01`, as expected) and also the next-day payment in `c_cum-02`, which falls exactly 24 hours after the first payment of the previous day, still inside the window.

### 7. Long-lived authorizations are refused

A payment requirement with `maxTimeoutSeconds` above 3,600 is refused before signing ("PaymentRequirements maxTimeoutSeconds 3601 exceeds the maximum allowed 3600s"). This limits finding 3 to one hour, though it is a fixed rule rather than something the owner can tie to the agent's validity window, so in `W-03` a kept one-hour authorization still settled after the authority had ended.

### 8. The SDK's x402 entry point needs the Solana package installed

`import ... from "@coinbase/cdp-sdk/x402"` fails with `ERR_MODULE_NOT_FOUND: Cannot find package '@x402/svm'`, although the SDK lists `@x402/svm` as an optional peer dependency, so npm does not install it. An EVM-only project has to install the Solana x402 package to use spend controls at all. This suite avoids that by loading the SDK's own guardrails module (`_esm/x402/guardrails/apply.js`, which the entry point re-exports) by file path.

**Status.** Not yet reported as its own issue. A comment on coinbase/cdp-sdk#864 (28 October 2026) pointed at the same imports; #864 was closed on 8 December after fixing a different file, and the `@x402/svm` imports are still on main (`x402/client.ts` and `x402/server-extensions.ts`). Reproduced in a clean directory: with `@x402/core`, `@x402/evm` and `@x402/extensions` installed, `import('@coinbase/cdp-sdk/x402')` fails on `@x402/svm`, and installing it adds 43 `@solana/*` packages (about 31 MB).

The SDK also depends on `axios-retry` 4.5.0, which npm reports as no longer maintained. It is not a known vulnerability.

## MetaMask delegations (`@metamask/smart-accounts-kit` 2.0.0, `@metamask/x402` 1.0.0)

Tested as `metamask-delegation`: MetaMask's delegation framework deployed on the local chain, an owner's MetaMask smart account holding the funds, one delegation from it to the agent carrying the limits, and, for each payment, a redelegation from the agent to the facilitator for exactly the amount asked.

### 9. On-chain limits hold, including after a restart and against kept payments

Every limit the delegation can express held, and each refusal names the contract that refused:

| Scenario | Refusal |
| --- | --- |
| c_cum-01, fifth payment of the day | `ERC20PeriodTransferEnforcer:transfer-amount-exceeded` |
| c_cum-02, next-day payment | paid: the budget renewed at the period boundary |
| c_cum-03, after a restart | `ERC20TransferAmountEnforcer:allowance-exceeded` |
| W-01, after the authority ended | `TimestampEnforcer:expired-delegation` |
| W-02, before the authority started | `TimestampEnforcer:early-delegation` |
| W-03, kept payment settled late | `TimestampEnforcer:expired-delegation` |

Because the checks run when money moves rather than when the agent signs, a restart cannot reset the budget, and a payment kept by the server cannot be settled after the authority ends.

### 10. MetaMask's server scheme does not work with the current x402 server

`@metamask/x402` 1.0.0's `x402ExactEvmErc7710ServerScheme` extends the official `ExactEvmScheme`, but `@x402/core` 2.33.0 only accepts transfer methods that a scheme declares in its `paymentFlows`, and the MetaMask scheme does not declare `erc7710`. Every request to an ERC-7710 route fails with HTTP 500:

```
Error: [x402] Scheme "exact" does not support assetTransferMethod "erc7710". Supported: eip3009, permit2.
```

The local server adds `erc7710` to the scheme's `paymentFlows` in a small subclass (`localnet/server.mjs`).

**Status.** Not yet reported. The `paymentFlows` requirement arrived in `@x402/core` 2.22.0 (x402 PR #3053), and the package's peer dependency range (`@x402/core` ^2.12.0) allows it, so npm installs the incompatible pair without warning. Unchanged on the smart-accounts-kit main branch.

### 11. What the delegation cannot express

- **No per-payment cap at the owner's level.** The ERC-20 caveats limit a total or a total per period. Each payment's amount is set by the agent's own redelegation, so a single payment can use the whole remaining budget.
- **One payee only.** The payee rule (`allowedCalldata` on the transfer's recipient) pins one address. A list of allowed payees would need one delegation per payee, each with its own budget.
- **No approval step, categories or attributes.**

### 12. The facilitator is hosted only

MetaMask runs the facilitator that settles ERC-7710 x402 payments, for Base, Base Sepolia and Monad; there is no package to run one yourself. The local network uses its own (`localnet/erc7710.mjs`), which simulates and then submits `redeemDelegations` on MetaMask's DelegationManager. The limits under test are not checked there but in MetaMask's contracts, so the results do not depend on which facilitator submits the payment.

MetaMask's packages also pull in an older `uuid` with a moderate advisory; the local network pins `uuid` 11.1.1 through npm overrides.
