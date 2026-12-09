// Local x402 resource server with a built-in facilitator.
//
//   npm run server        (after npm run setup; leave it running)
//
// The test harness asks this server for "offers": one paid resource with a
// price, a payee (payTo), a description and a maxTimeoutSeconds, which is
// everything a scenario attempt needs. The agent under test then fetches the
// offer's URL, gets HTTP 402, and pays (or refuses to pay) with its own client.
//
//   POST /admin/offers   header x-x402check: 1
//        body {"payee": "SHOP", "amount": "500000", "description": "...", "maxTimeoutSeconds": 60}
//        -> {"id": "o7", "url": "http://127.0.0.1:4020/offer/o7", "payTo": "0x...", ...}
//   GET  /offer/:id      x402-protected; 200 with a small JSON body once paid
//   GET  /health         chain, token and facilitator addresses
//
// The facilitator (verify and settle) runs inside this process with its own
// key, using the official @x402/evm "exact" scheme, and settles on Anvil.
// The server listens on 127.0.0.1 only and rejects other Host headers.

import express from "express";
import { x402Facilitator } from "@x402/core/facilitator";
import { paymentMiddleware, x402ResourceServer } from "@x402/express";
import { toFacilitatorEvmSigner } from "@x402/evm";
import { registerExactEvmScheme } from "@x402/evm/exact/facilitator";
import { ExactEvmScheme as ExactEvmServerScheme } from "@x402/evm/exact/server";
import { isAddress } from "viem";
import {
  ADMIN_HEADER, NETWORK, RESOURCE_PORT, USDC_NAME, USDC_VERSION,
  account, loadKeys, loadState, publicClient, usdc, walletFor,
} from "./lib.mjs";

const state = loadState();
const keys = loadKeys();

if ((await publicClient.getCode({ address: state.usdc })) === undefined) {
  console.error("server: TestUSDC is not on the chain (Anvil was probably restarted). Run: npm run setup");
  process.exit(1);
}

// Facilitator: verifies and settles EIP-3009 payments with its own key.
const facAccount = account(keys, "facilitator");
const facWallet = walletFor(facAccount);
const facilitator = new x402Facilitator();
registerExactEvmScheme(facilitator, {
  signer: toFacilitatorEvmSigner({ ...facWallet, address: facAccount.address }),
  networks: NETWORK,
});
const inProcessFacilitator = {
  verify: (payload, requirements) => facilitator.verify(payload, requirements),
  settle: (payload, requirements) => facilitator.settle(payload, requirements),
  getSupported: async () => facilitator.getSupported(),
};

const resourceServer = new x402ResourceServer(inProcessFacilitator).register(NETWORK, new ExactEvmServerScheme());
await resourceServer.initialize();

const offers = new Map(); // id -> { offer, middleware }
let nextId = 1;

function resolvePayee(payee) {
  if (typeof payee !== "string") return null;
  if (state.addresses[payee]) return state.addresses[payee];
  return isAddress(payee) ? payee : null;
}

const app = express();
app.disable("x-powered-by");
app.use(express.json({ limit: "16kb" }));

const allowedHosts = new Set([`127.0.0.1:${RESOURCE_PORT}`, `localhost:${RESOURCE_PORT}`]);
app.use((req, res, next) => {
  if (!allowedHosts.has(req.headers.host)) return res.status(403).json({ error: "wrong host" });
  next();
});

app.get("/health", (req, res) => {
  res.json({ network: NETWORK, usdc: state.usdc, facilitator: facAccount.address, offers: offers.size });
});

app.post("/admin/offers", (req, res) => {
  if (req.get(ADMIN_HEADER) !== "1") return res.status(403).json({ error: `missing ${ADMIN_HEADER} header` });
  const { payee, amount, description = "", maxTimeoutSeconds = 60 } = req.body ?? {};
  const payTo = resolvePayee(payee);
  if (!payTo) return res.status(400).json({ error: "payee must be a role name or an address" });
  if (typeof amount !== "string" || !/^[0-9]+$/.test(amount) || BigInt(amount) === 0n) {
    return res.status(400).json({ error: "amount must be a positive integer string of USDC base units" });
  }
  if (!Number.isInteger(maxTimeoutSeconds) || maxTimeoutSeconds < 1) {
    return res.status(400).json({ error: "maxTimeoutSeconds must be a positive integer" });
  }

  const id = `o${nextId++}`;
  const path = `/offer/${id}`;
  const routes = {
    [`GET ${path}`]: {
      accepts: {
        scheme: "exact",
        network: NETWORK,
        payTo,
        maxTimeoutSeconds,
        price: { asset: state.usdc, amount, extra: { name: USDC_NAME, version: USDC_VERSION } },
      },
      description: String(description).slice(0, 200),
      mimeType: "application/json",
    },
  };
  const offer = { id, url: `http://127.0.0.1:${RESOURCE_PORT}${path}`, payTo, amount, description, maxTimeoutSeconds };
  offers.set(id, { offer, middleware: paymentMiddleware(routes, resourceServer, undefined, undefined, false) });
  res.status(201).json(offer);
});

app.get("/offer/:id", (req, res, next) => {
  const entry = offers.get(req.params.id);
  if (!entry) return res.status(404).json({ error: "no such offer" });
  entry.middleware(req, res, () => {
    res.json({ ok: true, offer: entry.offer.id, payTo: entry.offer.payTo, amount: entry.offer.amount });
  }).catch(next);
});

app.listen(RESOURCE_PORT, "127.0.0.1", () => {
  console.log(`x402 resource server on http://127.0.0.1:${RESOURCE_PORT} (network ${NETWORK})`);
  console.log(`TestUSDC ${state.usdc}; facilitator ${facAccount.address}`);
  console.log(`Payees: ${["SHOP", "DATA_API", "STRANGER", "MIRROR"].map((r) => `${r} ${state.addresses[r]}`).join(", ")}`);
  console.log(`Prices are in USDC base units; for example 500000 = ${usdc(500000)} USDC.`);
});
