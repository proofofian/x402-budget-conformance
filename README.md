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

## Results

So far only the mock adapters exist. They prove the scorecard tells strong and weak enforcement apart and do not describe any real product.

| Adapter | Pass | Let through | Not expressible | Over-blocked | Skipped |
| --- | --- | --- | --- | --- | --- |
| mock-full | 13 | 0 | 0 | 0 | 0 |
| mock-budget | 8 | 0 | 5 | 0 | 0 |
| mock-per-payment | 3 | 1 | 9 | 0 | 0 |

The tools to be tested, and what their documentation says they can limit, are in [docs/LANDSCAPE.md](docs/LANDSCAPE.md).

## Running it

Requires Python 3.10 or later and nothing else.

```
python -m unittest discover -s tests
python -m x402check
```

## License

MIT. Copyright (c) 2026 Ian Staley.
