# x402 spending limits: landscape (step 1 research)

Checked against current vendor docs on 9 December 2026. Items marked **(verify)** come from third-party sources or are inferred from type definitions, and must be confirmed by running them on the local network before they appear in any scorecard.

Scope: EVM only (Base, local Anvil). The x402 SDKs also ship Solana support; this project does not install or test it.

## How x402 payments work, in one paragraph

A client requests a resource, the server answers HTTP 402 with payment requirements (amount, asset, network, `payTo`, `maxTimeoutSeconds`), the client signs a payment and retries, and a facilitator verifies and settles it on chain. On EVM the default `exact` scheme is an EIP-3009 `TransferWithAuthorization { from, to, value, validAfter, validBefore, nonce }` signature over USDC. Two facts matter for the envelope:

- **The payer pays no gas.** The facilitator submits the transaction, so `c_tx` (fees included) reduces to the signed `value`.
- **The signature binds money, not the request.** It does not commit to the resource URL, so a payee rule can only be enforced on the `payTo` address unless the tool checks the URL separately.

## Where a limit can live

| Layer | Example | Who enforces | Survives a compromised agent process? |
| --- | --- | --- | --- |
| Client library hook | `@x402/core` `onBeforePaymentCreation` | The agent's own process | No |
| Client spend controls | `@x402/core` `spendControls`, CDP SDK `applySpendControls` | The agent's own process | No |
| Hosted signer policy | CDP Policy Engine, Coinbase agent wallets | Coinbase servers | Yes, but not local |
| On-chain permission | MetaMask ERC-7710 delegations, Coinbase Spend Permissions | Smart contracts | Yes |

The suite should report this "enforcement point" next to each scorecard row. A client-side ENFORCED is a weaker claim than an on-chain one, and readers need to see the difference.

## Candidates

### 1. Baseline: `@x402/core` + `@x402/evm` with a raw key and spend controls off

- **Correction, verified locally:** the official client is no longer policy-free. Since a recent 2.x release (2.33.0 checked), `x402Client` applies built-in `spendControls` by default: a $1 cap per payment on tokens it recognizes, and a refusal for any token it does not recognize. Third-party notes saying "v2 ships no policy" are out of date.
- The baseline therefore sets `spendControls: false`, which the library documents as disabling all controls. Verified on the local network: it pays any 402 it receives.
- v2 also exposes `onBeforePaymentCreation`, which receives the selected requirements and can return `{ abort: true, reason }`. This is the plug-in point for guards, not a policy in itself.
- Runs fully local. The SDK includes an in-process facilitator (`x402Facilitator` + `registerExactEvmScheme`), so no hosted facilitator is needed.
- Envelope: all eight fields NOT_EXPRESSIBLE. This is the `lnd-nopolicy` equivalent.

### 2. Official client spend controls (`@x402/core` 2.33.0)

New since the first draft of this note, and fully local.

- `spendControls.maxAmountPerPayment`: a USD cap (default $1) on tokens the scheme's `findDefaultAsset` recognizes, such as USDC on Base.
- `spendControls.allowedAssets`: opts other tokens in, each with an optional cap in base units. The local test token is not a recognized asset, so the adapter uses this form, which compares exact base units.
- `policies`: functions that filter the payment options before signing, for example to keep only a trusted `payTo`. These are arbitrary code, not declared limits, so under the strict rule they do not make a field ENFORCED.
- Refusal, observed locally: the client throws before signing, with a readable message ("All payment requirements were rejected by spendControls: only default assets or entries in spendControls.allowedAssets are allowed ...").
- Likely ENFORCED: c_tx only. Everything else NOT_EXPRESSIBLE.

### 3. CDP SDK spend controls (`@coinbase/cdp-sdk/x402`)

The richest client-side option.

- `applySpendControls(client, controls)` attaches to any `@x402/core` client, not only Coinbase-managed wallets, so it should work with a local viem key on Anvil **(verify that it needs no CDP API keys)**.
- Options (`SpendControls` type): `maxAmountPerPayment`, `maxCumulativeSpend`, `maxCumulativeSpendWindow`, `allowedNetworks`, `allowedAssets`, `allowedPayees`, `onApproachingLimit`, `approachingLimitThresholds`, `maxLedgerEntries`, `store`.
- Refusal: throws `SpendControlError` with a machine-readable `code` (for example `PER_PAYMENT_CAP`) and details (`attempted`, `limit`, `asset`, `network`, `payTo`). Clear and parseable, unlike litd's opaque HTTP 500.
- Accounting: spend is reserved before paying, then confirmed or rolled back; ambiguous outcomes stay reserved. It also caps `maxTimeoutSeconds` at 3600 so a server cannot ask for a long-lived authorization.
- The default `store` is in memory and per process. A third-party test (walletcap) reports that restarting the process resets the budget and lets spend past the cap **(verify; strong candidate for a new "restart" scenario)**.
- TypeScript only. The Python CDP SDK has no x402 spend controls.

| Field | Likely status | Note |
| --- | --- | --- |
| c_tx | ENFORCED | Per asset; payer fee is zero |
| c_cum | Depends on model | Rolling window only, no fixed renewing period |
| M | ENFORCED | `payTo` addresses only, not resource URLs |
| K | NOT_EXPRESSIBLE | |
| A | Probably NOT_EXPRESSIBLE | Network and asset allowlists only |
| W | NOT_EXPRESSIBLE | |
| S | NOT_EXPRESSIBLE | |
| theta | NOT_EXPRESSIBLE | `onApproachingLimit` notifies, cannot pause for approval |

### 4. MetaMask Smart Accounts Kit + `@metamask/x402` (ERC-7710 delegations)

The strongest on-chain candidate.

- The buyer's smart account signs a delegation that the facilitator redeems at settlement, instead of an EIP-3009 signature. Each limit is a caveat enforced by a contract during redemption.
- Relevant caveats: `erc20PeriodTransfer` (cap per renewing period), `erc20TransferAmount` (lifetime cap), `timestamp` (not before and not after), `redeemer` (which facilitators may redeem), `allowedTargets` / `allowedCalldata` (could pin the transfer recipient), `limitedCalls`.
- Runs locally: `deploySmartAccountsEnvironment` deploys the framework to any chain, including Anvil, and accounts accept a viem local key.
- ERC-7715 "Advanced Permissions" need the MetaMask browser extension, so they are out of scope for a headless suite. Programmatic ERC-7710 delegations do not need it.
- Open questions **(verify)**: which facilitator settles ERC-7710 payloads, whether a per-payment ERC-20 cap exists at the owner level (`valueLte` covers native ETH only), and whether `allowedCalldata` can express a payee list or only one payee. A third-party issue reports that CDP `applySpendControls` in `@x402/core` 2.29 rejects every `@metamask/x402` requirement, which may itself be a finding.

| Field | Likely status | Note |
| --- | --- | --- |
| c_tx | Unclear | No ERC-20 per-redemption cap found yet |
| c_cum | ENFORCED | `erc20PeriodTransfer`, fixed renewing periods |
| M | Unclear | `redeemer` binds the facilitator, not the payee |
| W | ENFORCED | `timestamp` has both bounds |
| K, A, S, theta | NOT_EXPRESSIBLE | |

### 5. Coinbase Spend Permissions (`SpendPermissionManager`)

- On-chain allowance per renewing `period`, with `start` and `end`, for one `spender` and one `token`. Requires a Coinbase Smart Wallet with the manager added as an owner.
- `spend` moves funds from the account to the spender; there is no payee restriction after that. It is not an x402 payment scheme, so it would be tested as a two-hop pattern (permission funds the agent key, agent pays x402).
- Foundry project, MIT, so it can be deployed to Anvil together with the Smart Wallet contracts. Medium effort.
- Likely ENFORCED: c_cum (renewing), W. Everything else NOT_EXPRESSIBLE.

### 6. Hosted options (not local, later phase)

- **CDP Policy Engine** (server wallets): signer-side rules on address, value and typed data, enforced in Coinbase's TEE. Needs CDP API keys; the USD criterion only works on mainnet.
- **Coinbase Wallet MCP agent wallets**: rolling 24-hour USD limit across all tools, plus `maxPayment` per x402 payment; no autonomous spending until a limit is saved.
- **Base MCP**: `maxPayment` per request and a human signature for every payment (effectively theta = 0).
- **Agentic Wallet CLI (`awal`)** and **Alchemy CLI**: per-request max payment flags.

These need Coinbase accounts and Base Sepolia at minimum, so they fit the optional testnet step, not January.

### 7. Others noted

- **thirdweb** `wrapFetchWithPayment`: `maxValue` per payment. A recent change made it optional, and the check now runs only when it is set.
- **AgentKit**: x402 actions (`discover_x402_services`, `make_http_request_with_x402`, and others). Its limits appear to rely on the CDP spend controls above **(verify)**.

## Related projects

Several small guard libraries already target x402 agent spending: walletcap (which publishes a "crash test" of CDP's controls), x402-spendguard, PaySentry and Boundra. They mostly cover a per-payment cap and a 24-hour budget. None found scores tools against a shared multi-field model with reference-derived verdicts, which is this suite's distinguishing feature. Some of them could later be scored as adapters themselves.

## Proposed order for January

1. Baseline: official client with spend controls off (all NOT_EXPRESSIBLE, proves the harness).
2. Official client spend controls: likely c_tx only, but it is the default every x402 user gets.
3. CDP `applySpendControls` on a local key: likely 2 or 3 ENFORCED fields, and a testable restart weakness.
4. MetaMask ERC-7710 delegations: on-chain enforcement, scores W and renewing c_cum. Stretch goal for January.

## Local network

Built and working: see [localnet/README.md](../localnet/README.md). Anvil (chain id 31337) in Docker, a test USDC with EIP-3009, the official x402 Express middleware as the resource server, and the official exact-scheme facilitator running inside it. The harness creates one priced offer per payment attempt, so each scenario can set its own price, payee, description and `maxTimeoutSeconds`.

## Sources

- x402 v2 specification and the `@x402/core` 2.33.0 README (client configuration, spend controls, hooks, facilitator)
- CDP SDK x402 reference: `SpendControls`, `applySpendControls`, `SpendControlError`, client configuration
- CDP "Let your agent pay" and Policy Engine docs
- Base docs: Spend Permissions, Base MCP x402 payments, calling a paid service
- MetaMask Smart Accounts Kit: x402 buyer guides, caveat enforcers, configure toolkit
- coinbase/spend-permissions repository
- Third party, to verify: x402-spendguard protocol notes, walletcap crash test, Haven-AI issue on `@metamask/x402`
