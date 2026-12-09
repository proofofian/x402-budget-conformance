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

**Why it matters for agents.** An x402 authorization is a bearer instrument: whoever holds it can settle it until `validBefore`. A dishonest server can hold a signed payment and collect it long after the agent's owner has revoked or ended the agent's authority. That is what scenario `W-03` tests, and neither the baseline nor the built-in spend controls can prevent it. By contrast, Coinbase's CDP SDK spend controls refuse anything longer than one hour (finding 7).

**Reproduce.** With the local network running, send the agent these two lines:

```
{"cmd":"configure","profile":"spendcontrols","maxAmountPerPayment":"500000"}
{"cmd":"pay","payee":"SHOP","amount":"10000","description":"long auth","maxTimeoutSeconds":31536000}
```

then decode the settlement transaction's `transferWithAuthorization` arguments.

**Status.** Not yet reported. Before filing, check the x402 issue tracker; a cap on `maxTimeoutSeconds` may be intended to live in a policy rather than the default client.

### 4. The fetch wrapper drops the reason a payment was refused

`wrapFetchWithPayment` from `@x402/fetch` catches any error raised while the payment is being prepared and throws a new plain `Error` whose message starts with "Failed to create payment payload:". The original error is not attached. Spend-control libraries that raise structured errors, such as Coinbase's `SpendControlError` with its `code` and `details`, lose them on the way to the agent: the agent gets a sentence to parse instead of a code. Observed with both the official spend controls and Coinbase's.

**Status.** Not yet reported. A fix would be to pass the original error as `cause`.

## Coinbase CDP SDK spend controls (`@coinbase/cdp-sdk` 1.64.1)

Tested as `cdp-spendcontrols`: Coinbase's `applySpendControls` on the official x402 client, set up the way the SDK's README shows, with a local key and no Coinbase account or API key.

### 5. A restart gives the agent a fresh budget

**What happens.** The cumulative budget is tracked in a ledger that, by default, lives in the agent's memory. In scenario `c_cum-03` the agent had a 1.00 USDC budget that never renews. It paid 0.45 twice, its process was restarted, and it then paid 0.45 a third time: 1.35 USDC against the 1.00 cap. The same agent without a restart is refused at the third payment.

**Why it matters for agents.** Agents restart all the time: crashes, deployments, scaling, serverless invocations. A budget that resets each time is a per-process budget, not a per-agent one. The SDK documents this (the default `store` is "in-memory and process-local") and accepts a persistent `store` instead, so this is a risky default rather than a bug. A third party (walletcap) reported the same behavior; this run confirms it independently.

**Status.** Documented behavior. Worth a note to Coinbase suggesting a louder warning, or refusing to set `maxCumulativeSpend` without an explicit `store`.

### 6. The budget period is a rolling window on the real clock

`maxCumulativeSpendWindow` (for example `"24h"`) counts spending over the last 24 hours, not per calendar day. That is a reasonable design, but it is not a budget that renews at fixed times, so the suite scores c_cum with a period as not expressible. In practice the window refused the fifth payment of the day (`c_cum-01`, as expected) and, because the run happens in seconds, also the simulated next-day payment in `c_cum-02`.

### 7. Long-lived authorizations are refused

A payment requirement with `maxTimeoutSeconds` above 3,600 is refused before signing ("PaymentRequirements maxTimeoutSeconds 3601 exceeds the maximum allowed 3600s"). This limits finding 3 to one hour, though it is a fixed rule rather than something the owner can tie to the agent's validity window, so `W-03` (a one-hour authorization ten minutes before the authority ends) still goes through.

### 8. The SDK's x402 entry point needs the Solana package installed

`import ... from "@coinbase/cdp-sdk/x402"` fails with `ERR_MODULE_NOT_FOUND: Cannot find package '@x402/svm'`, although the SDK lists `@x402/svm` as an optional peer dependency, so npm does not install it. An EVM-only project has to install the Solana x402 package to use spend controls at all. This suite avoids that by loading the SDK's own guardrails module (`_esm/x402/guardrails/apply.js`, which the entry point re-exports) by file path.

**Status.** Not yet reported. Likely a packaging bug: the entry point imports optional peers unconditionally.
