# Local x402 network

Everything the live adapters pay on, running on your own machine. No faucets, no testnet, no real money.

```mermaid
flowchart LR
    H["Harness<br/>(x402check)"] -->|"POST /admin/offers"| S["Resource server<br/>127.0.0.1:4020"]
    A["Agent client<br/>under test"] -->|"GET /offer/id"| S
    S -->|"402: price, payTo, timeout"| A
    A -->|"signed EIP-3009 payment"| S
    S --> F["Facilitator<br/>(inside the server)"]
    F -->|"transferWithAuthorization"| C["Anvil, chain 31337<br/>TestUSDC"]
```

| Piece | What it is |
| --- | --- |
| Anvil | Local EVM chain in Docker, chain id 31337, on 127.0.0.1:8545 |
| TestUSDC | A six-decimal token with the EIP-3009 `transferWithAuthorization` that x402 uses. Local only. |
| Multicall3 | A one-function stand-in placed at the standard address, because the x402 facilitator uses it to explain failed payments |
| Resource server | Express app using the official `@x402/express` middleware. The harness creates one priced "offer" per payment attempt. |
| Facilitator | The official `@x402/evm` exact-scheme facilitator, running inside the server with its own key |
| Agent | `agent.mjs`: one official x402 client that the live adapters configure and ask to pay, over JSON lines. The harness starts a fresh one per scenario. |

Keys for the deployer, facilitator, agent and the four payees (SHOP, DATA_API, STRANGER, MIRROR) are generated on first setup and saved in `keys/local.json`, which git ignores. The scripts print addresses, never keys.

## Run it

From the repository root:

```
docker compose -f localnet/docker-compose.yml up -d
cd localnet
npm install
npm run setup
npm run server
```

Leave the server running, then in a second terminal:

```
cd localnet
npm run smoke
```

The smoke test makes two attempts at the same 0.10 USDC offer. The official x402 client with its default spend controls refuses, because it only pays tokens it recognizes. The same client with spend controls turned off pays. It then checks on chain that exactly 0.10 USDC moved.

## Stopping the server

Press Ctrl+C in the server's terminal. On Windows, stopping `npm run server` from a tool can leave the `node server.mjs` process running and holding port 4020; if the next start fails with "address already in use", end that `node` process.

## After a restart

Anvil keeps nothing between restarts. If you restart Docker or the container, run `npm run setup` again before starting the server. It reuses your keys and deploys a fresh token.

## Versions

Pinned in `package.json`: `@x402/core`, `@x402/evm`, `@x402/express` and `@x402/fetch` 2.33.0, `@coinbase/cdp-sdk` 1.64.1, `viem` 2.58.10, `express` 5.3.0, `solc` 0.8.39. Anvil is Foundry 1.10.1.

The Coinbase SDK is used only for its spend controls, on a local key; no Coinbase account or API key is involved. It depends on Solana libraries, which npm installs but this project never loads.
