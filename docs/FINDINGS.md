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

**Why it matters for agents.** An x402 authorization is a bearer instrument: whoever holds it can settle it until `validBefore`. A dishonest server can hold a signed payment and collect it long after the agent's owner has revoked or ended the agent's authority. That is what scenario `W-03` tests, and neither the baseline nor the built-in spend controls can prevent it. By contrast, Coinbase's CDP SDK spend controls cap the authorization at one hour (per its type definitions; not yet tested here).

**Reproduce.** With the local network running, send the agent these two lines:

```
{"cmd":"configure","profile":"spendcontrols","maxAmountPerPayment":"500000"}
{"cmd":"pay","payee":"SHOP","amount":"10000","description":"long auth","maxTimeoutSeconds":31536000}
```

then decode the settlement transaction's `transferWithAuthorization` arguments.

**Status.** Not yet reported. Before filing, check the x402 issue tracker; a cap on `maxTimeoutSeconds` may be intended to live in a policy rather than the default client.
