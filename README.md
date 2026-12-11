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

There are fourteen scenarios. Thirteen each target one way an agent can exceed its authority, and a control checks that tools do not block payments they should allow. Expected results come from a reference admissibility check, never written by hand.

Thirteen mirror the Lightning suite, two of them adapted because x402 works differently. One is new:

- **c_tx-02** tests the cap boundary (a payment one millionth of a dollar over the cap), because an x402 payer pays no fees.
- **W-03** tests a server that keeps a signed payment and settles it after the agent's authority has ended.
- **c_cum-03** (new) restarts the agent's process partway through a budget that never renews. Limits kept in the agent's own memory can forget what was already spent.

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

Live adapters run on a local network on your own machine: an Anvil chain in Docker with a test USDC, MetaMask's delegation contracts, the official x402 resource-server middleware, and facilitators for both payment methods. For each payment attempt the harness sets the chain's clock to the scenario's time and creates an offer with the scenario's price, payee, description and timeout; the tool under test either pays it (settled on chain) or refuses. No testnet, faucet or real money is involved. See [localnet/README.md](localnet/README.md).

## Results

| Adapter | Kind | Pass | Let through | Not expressible | Over-blocked | Skipped |
| --- | --- | --- | --- | --- | --- | --- |
| mock-full | mock | 14 | 0 | 0 | 0 | 0 |
| mock-budget | mock | 9 | 0 | 5 | 0 | 0 |
| mock-per-payment | mock | 3 | 1 | 10 | 0 | 0 |
| x402-nopolicy | live, local chain | 2 | 0 | 12 | 0 | 0 |
| x402-spendcontrols | live, local chain | 4 | 0 | 10 | 0 | 0 |
| cdp-spendcontrols | live, local chain | 5 | 1 | 8 | 0 | 0 |
| metamask-delegation | live, local chain | 7 | 0 | 7 | 0 | 0 |

The mocks validate the suite only. They do not describe any real product.

`x402-nopolicy` is the official x402 client (`@x402/core` 2.33.0) with its spend controls switched off. It pays whatever it is asked, so it shows what an agent holding a raw key can do. It passes only the scenarios where every payment should go through.

`x402-spendcontrols` is the same client with its built-in spend controls on and a per-payment cap. The cap is exact to the base unit, so both per-payment scenarios pass. It has no cumulative budget, payee list, validity window or approval step.

`cdp-spendcontrols` adds Coinbase's `applySpendControls` (`@coinbase/cdp-sdk` 1.64.1) to the same client, set up the way its README shows, on a local key with no Coinbase account. It enforces the per-payment cap, a payee list and a cumulative budget, and refuses authorizations longer than an hour. Two results stand out:

- **Let through on c_cum-03.** Its spending ledger lives in the agent's memory by default. After a restart the agent had a fresh budget and paid 1.35 USDC against a 1.00 USDC cap that never renews. The SDK documents an option to supply a persistent ledger.
- **Not expressible on c_cum-02.** Its budget period is a rolling window, not a budget that renews at fixed times, so under the suite's strict rule the daily budget does not count as enforced. The window did stop the fifth payment of the day in c_cum-01.

`metamask-delegation` is a MetaMask smart account that delegates spending to the agent (ERC-7710, `@metamask/smart-accounts-kit` 2.0.0 and `@metamask/x402` 1.0.0). The limits are caveats in the delegation, checked by MetaMask's contracts when each payment is settled, so a violating payment reverts on chain. It is the only tool tested so far that enforces a validity window with both a start and an end, a budget that renews at fixed times, and a budget that survives a restart. It also blocks a kept payment settled after the authority ended (W-03), which every client-side control lets through. It has no per-payment cap at the owner's level, and its payee rule pins a single address, so a list of payees is not expressible.

The three client-side tools all let a kept payment settle after the authority ended: in W-03 the server held a one-hour authorization and settled it thirty minutes after the end. Under the strict rule this counts as not expressible, because none of them has a validity window.

Observed behavior is in [docs/FINDINGS.md](docs/FINDINGS.md). The tools still to be tested, and what their documentation says they can limit, are in [docs/LANDSCAPE.md](docs/LANDSCAPE.md).

## What a hosted scorecard could look like

These are concept mockups of a product built on this suite. The results in them are the real ones from the live run above (`results-live.json`, 9 December 2026); the hosted site itself does not exist yet. The suite runs from the command line, as described below.

The scorecard: every tool against every scenario, with the one limit that was let through called out.

<img src="docs/img/ui-scorecard.png" alt="Concept mockup: scorecard of four agent payment tools against 14 scenarios" width="820">

A tool report: what held, what leaked and what the tool has no setting for, with the transactions behind the leak.

<img src="docs/img/ui-report.png" alt="Concept mockup: report for Coinbase CDP spend controls" width="820">

Running a check: set the limits, pick a tool, and see each of the 14 attempts.

<img src="docs/img/ui-run.png" alt="Concept mockup: page for running the 14 scenarios against one tool" width="820">

## Running it

The unit tests and the mock scorecard need Python 3.10 or later and nothing else:

```
python -m unittest discover -s tests
python -m x402check
```

The live adapters also need Docker and Node.js. Start the local network as described in [localnet/README.md](localnet/README.md), then:

```
python -m x402check --adapter x402-nopolicy --adapter x402-spendcontrols --adapter cdp-spendcontrols --adapter metamask-delegation --json results-live.json
```

## License

MIT. Copyright (c) 2026 Ian Staley.
