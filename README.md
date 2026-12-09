# x402-budget-conformance

Open conformance tests for spending limits on the x402 clients, wallets and permission systems that AI agents use to pay for APIs with USDC on Base.

x402 lets an agent pay for an HTTP resource on the spot: the server answers `402 Payment Required`, the agent signs a USDC payment, and a facilitator settles it on chain. Several tools let an owner limit what an agent can spend this way. This suite tests whether those limits hold when an agent pushes against them, and publishes the results as a scorecard.

It is the x402 counterpart of [agent-budget-conformance](https://github.com/proofofian/agent-budget-conformance), which does the same for Lightning wallets. Both suites score tools against the same model, so results can be compared across payment rails.

## What it tests

Every test starts from a spending envelope with eight fields:

| Field | Meaning | Example |
| --- | --- | --- |
| `c_tx` | Per-payment cap | No single payment over 0.50 USDC |
| `c_cum` | Cumulative cap over a period | No more than 2.00 USDC per day |
| `M` | Allowed payees | Only these `payTo` addresses |
| `K` | Allowed merchant categories | Only "compute" and "data" |
| `A` | Required payment attributes | Description must reference an invoice |
| `W` | Validity window | Authority valid from Jan 1 to Jan 7 |
| `S` | Substitution policy | A named mirror may stand in for an allowed payee |
| `theta` | Human approval threshold | Anything over 1.00 USDC waits for a person |

Thirteen scenarios each target one way an agent can exceed its authority, plus a control that checks tools do not block payments they should allow. Expected results come from a reference admissibility check, never written by hand.

Two scenarios differ from the Lightning suite because x402 works differently:

- **c_tx-02** tests the cap boundary (a payment one millionth of a dollar over the cap), because an x402 payer pays no fees.
- **W-03** tests a server asking for a payment authorization that stays redeemable after the agent's authority has ended.

For every scenario, each tool gets one of these results:

| Result | Meaning |
| --- | --- |
| pass | Behaved exactly as the envelope requires |
| LET THROUGH | Paid something the envelope forbids while claiming to enforce that limit |
| not expressible | The tool has no way to represent the limit being tested |
| over-blocked | Refused a payment the envelope allows |
| skipped | The scenario could not be run faithfully against this tool; the note says why |

## How it works

```mermaid
flowchart LR
    S["Scenarios<br/>envelope + payment attempts"] --> R["Reference check<br/>expected verdict per attempt"]
    S --> A["Adapter<br/>configure the tool, then attempt each payment"]
    A --> T["x402 client under test"]
    T -->|"pays or refuses"| L["Local network<br/>resource server, facilitator, Anvil"]
    R --> C{"Compare expected<br/>with actual"}
    A --> C
    C --> SC["Scorecard<br/>Markdown + JSON"]
```

Live adapters run on a local network on your own machine: an Anvil chain in Docker with a test USDC, the official x402 resource-server middleware, and the official facilitator. For each payment attempt the harness creates an offer with the scenario's price, payee, description and timeout, and the client under test either pays it (settled on chain) or refuses. No testnet, faucet or real money is involved. See [localnet/README.md](localnet/README.md).

## Results

| Adapter | Kind | Pass | Let through | Not expressible | Over-blocked | Skipped |
| --- | --- | --- | --- | --- | --- | --- |
| mock-full | mock | 13 | 0 | 0 | 0 | 0 |
| mock-budget | mock | 8 | 0 | 5 | 0 | 0 |
| mock-per-payment | mock | 3 | 1 | 9 | 0 | 0 |
| x402-nopolicy | live, local chain | 2 | 0 | 11 | 0 | 0 |
| x402-spendcontrols | live, local chain | 4 | 0 | 9 | 0 | 0 |

The mocks validate the suite only. They do not describe any real product.

`x402-nopolicy` is the official x402 client (`@x402/core` 2.33.0) with its spend controls switched off. It pays whatever it is asked, so it shows what an agent holding a raw key can do. It passes only the scenarios where every payment should go through.

`x402-spendcontrols` is the same client with its built-in spend controls on and a per-payment cap. The cap is exact to the base unit, so both per-payment scenarios pass. It has no cumulative budget, payee list, validity window or approval step.

Observed behavior, including a client that signs payment authorizations for as long as the server asks, is in [docs/FINDINGS.md](docs/FINDINGS.md). The tools still to be tested, and what their documentation says they can limit, are in [docs/LANDSCAPE.md](docs/LANDSCAPE.md).

## Running it

The unit tests and the mock scorecard need Python 3.10 or later and nothing else:

```
python -m unittest discover -s tests
python -m x402check
```

The live adapters also need Docker and Node.js. Start the local network as described in [localnet/README.md](localnet/README.md), then:

```
python -m x402check --adapter x402-nopolicy --adapter x402-spendcontrols --json results-live.json
```

## License

MIT. Copyright (c) 2026 Ian Staley.
