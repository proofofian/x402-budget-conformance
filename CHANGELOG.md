# Changelog

## 0.1.0 (10 December 2026)

First release. An open test suite that checks whether the spending limits on x402 clients hold when an agent pushes against them, run entirely on a local Anvil chain with a test USDC. No testnet, faucet or real funds are involved.

### What it includes

- 14 scenarios scored against the eight-field spending envelope: per-payment cap, cumulative budget, allowed payees, categories, attributes, validity window, substitution and approval threshold. Expected results come from a reference check, not from hand-written answers.
- Three mock wallets that prove the scorecard, and four live adapters:
  - the official x402 client (`@x402/core` 2.33.0) with its spend controls off;
  - the same client with its spend controls on;
  - Coinbase's `applySpendControls` (`@coinbase/cdp-sdk` 1.64.1);
  - MetaMask ERC-7710 delegations (`@metamask/smart-accounts-kit` 2.0.0, `@metamask/x402` 1.0.0).
- A local x402 network: Anvil (Foundry 1.10.1), a test USDC with EIP-3009, the official Express middleware as the resource server, and local facilitators for EIP-3009 and ERC-7710 payments. Scenario times are simulated by setting the chain's clock.
- 45 unit tests, run in CI on Python 3.10 and 3.12.

### Results on the local network

| Adapter | Pass | Let through | Not expressible | Over-blocked | Skipped |
| --- | --- | --- | --- | --- | --- |
| mock-full | 14 | 0 | 0 | 0 | 0 |
| mock-budget | 9 | 0 | 5 | 0 | 0 |
| mock-per-payment | 3 | 1 | 10 | 0 | 0 |
| x402-nopolicy | 2 | 0 | 12 | 0 | 0 |
| x402-spendcontrols | 4 | 0 | 10 | 0 | 0 |
| cdp-spendcontrols | 5 | 1 | 8 | 0 | 0 |
| metamask-delegation | 7 | 0 | 7 | 0 | 0 |

### Main findings

Twelve findings are logged in [docs/FINDINGS.md](docs/FINDINGS.md). The main ones:

- The official client signs payment authorizations for as long as the server asks. A one-year authorization for 0.01 USDC was signed and settled.
- Coinbase's cumulative budget is kept in the agent's memory by default, so a restart gives a fresh budget: 1.35 USDC was paid against a 1.00 cap.
- MetaMask's delegation limits are checked on chain when money moves. Every limit it can express held, including against a payment the server kept and settled after the agent's authority had ended. With every client-side control tested, that payment went through.
