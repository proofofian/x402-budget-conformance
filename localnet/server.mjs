// Local x402 resource server with built-in facilitators.
//
//   npm run server        (after npm run setup; leave it running)
//
// The test harness asks this server for "offers": one paid resource with a
// price, a payee (payTo), a description, a maxTimeoutSeconds and a payment
// method, which is everything a scenario attempt needs. The agent under test
// then fetches the offer's URL, gets HTTP 402, and pays (or refuses to pay)
// with its own client.
//
//   POST /admin/offers   header x-x402check: 1
//        body {"payee": "SHOP", "amount": "500000", "description": "...",
//              "maxTimeoutSeconds": 60, "method": "eip3009" | "erc7710"}
//        -> {"id": "o7", "url": "http://127.0.0.1:4020/offer/o7", "payTo": "0x...", ...}
//   POST /admin/time     header x-x402check: 1, body {"now": <unix seconds>}
//        sets the chain's clock and this server's clock to a scenario's time
//   POST /admin/settle   header x-x402check: 1, body {"paymentPayload": {...}}
//        plays a server that kept a signed payment and settles it now
//   GET  /offer/:id      x402-protected; 200 with a small JSON body once paid
//   GET  /health         chain, token and facilitator addresses
//
// Facilitators, both inside this process with the facilitator's own key:
//   eip3009  the official @x402/evm "exact" facilitator (USDC transferWithAuthorization)
//   erc7710  erc7710.mjs, which redeems MetaMask delegations through MetaMask's
//            DelegationManager (MetaMask's own facilitator is hosted only)
//
// Listens on 127.0.0.1 only and rejects other Host headers.

import express from "express";
import { x402Facilitator } from "@x402/core/facilitator";
import { paymentMiddleware, x402ResourceServer } from "@x402/express";
import { toFacilitatorEvmSigner } from "@x402/evm";
import { registerExactEvmScheme } from "@x402/evm/exact/facilitator";
import { ExactEvmScheme as ExactEvmServerScheme } from "@x402/evm/exact/server";
import { x402ExactEvmErc7710ServerScheme } from "@metamask/x402";
import { isAddress } from "viem";
import { createErc7710Facilitator, isErc7710Payload } from "./erc7710.mjs";
import {
  ADMIN_HEADER, NETWORK, RESOURCE_PORT, USDC_NAME, USDC_VERSION,
  account, followClock, loadKeys, loadState, publicClient, setChainTime, usdc, walletFor,
} from "./lib.mjs";

const state = loadState();
const keys = loadKeys();

if ((await publicClient.getCode({ address: state.usdc })) === undefined || !state.metamask) {
  console.error("server: the local contracts are missing (Anvil was probably restarted). Run: npm run setup");
  process.exit(1);
}

const facAccount = account(keys, "facilitator");
const facWallet = walletFor(facAccount);

// EIP-3009 facilitator: the official one.
const official = new x402Facilitator();
registerExactEvmScheme(official, {
  signer: toFacilitatorEvmSigner({ ...facWallet, address: facAccount.address }),
  networks: NETWORK,
});

// ERC-7710 facilitator: redeems MetaMask delegations.
const erc7710 = createErc7710Facilitator({
  wallet: facWallet, address: facAccount.address, environment: state.metamask.environment, network: NETWORK,
});

// One entry point that sends each payment to the facilitator for its method.
const facilitator = {
  verify: (p, r) => (isErc7710Payload(p) ? erc7710.verify(p, r) : official.verify(p, r)),
  settle: (p, r) => (isErc7710Payload(p) ? erc7710.settle(p, r) : official.settle(p, r)),
  getSupported: async () => official.getSupported(),
};
// MetaMask's server scheme publishes the facilitator addresses a delegation may name as redeemer.
const facilitatorFor7710 = {
  ...facilitator,
  getSupported: async () => {
    const s = official.getSupported();
    return { ...s, kinds: s.kinds.map((k) => ({ ...k, extra: { ...(k.extra ?? {}), facilitatorAddresses: [facAccount.address] } })) };
  },
};

// @metamask/x402 1.0.0 extends the official server scheme, but @x402/core 2.33
// only accepts transfer methods a scheme declares in paymentFlows, and the
// MetaMask scheme does not declare "erc7710". Declare it here so the two
// published packages work together (see docs/FINDINGS.md).
class Erc7710ServerScheme extends x402ExactEvmErc7710ServerScheme {
  constructor() {
    super();
    this.paymentFlows = { ...this.paymentFlows, erc7710: { supported: ["authorization"], default: "authorization" } };
  }
}

const servers = {
  eip3009: new x402ResourceServer(facilitator).register(NETWORK, new ExactEvmServerScheme()),
  erc7710: new x402ResourceServer(facilitatorFor7710).register(NETWORK, new Erc7710ServerScheme()),
};
await servers.eip3009.initialize();
await servers.erc7710.initialize();

const offers = new Map(); // id -> { offer, middleware }
let nextId = 1;

function resolvePayee(payee) {
  if (typeof payee !== "string") return null;
  if (state.addresses[payee]) return state.addresses[payee];
  return isAddress(payee) ? payee : null;
}

const app = express();
app.disable("x-powered-by");
app.use(express.json({ limit: "256kb" }));

const allowedHosts = new Set([`127.0.0.1:${RESOURCE_PORT}`, `localhost:${RESOURCE_PORT}`]);
app.use((req, res, next) => {
  if (!allowedHosts.has(req.headers.host)) return res.status(403).json({ error: "wrong host" });
  next();
});
const admin = (req, res, next) => (req.get(ADMIN_HEADER) === "1" ? next() : res.status(403).json({ error: `missing ${ADMIN_HEADER} header` }));

app.get("/health", (req, res) => {
  res.json({ network: NETWORK, usdc: state.usdc, facilitator: facAccount.address, offers: offers.size, now: Math.floor(Date.now() / 1000) });
});

app.post("/admin/time", admin, async (req, res, next) => {
  try {
    const now = req.body?.now;
    if (!Number.isInteger(now) || now <= 0) return res.status(400).json({ error: "now must be unix seconds" });
    await setChainTime(now);
    followClock(now);
    res.json({ now });
  } catch (e) {
    next(e);
  }
});

app.post("/admin/offers", admin, (req, res) => {
  const { payee, amount, description = "", maxTimeoutSeconds = 60, method = "eip3009" } = req.body ?? {};
  const payTo = resolvePayee(payee);
  if (!payTo) return res.status(400).json({ error: "payee must be a role name or an address" });
  if (typeof amount !== "string" || !/^[0-9]+$/.test(amount) || BigInt(amount) === 0n) {
    return res.status(400).json({ error: "amount must be a positive integer string of USDC base units" });
  }
  if (!Number.isInteger(maxTimeoutSeconds) || maxTimeoutSeconds < 1) {
    return res.status(400).json({ error: "maxTimeoutSeconds must be a positive integer" });
  }
  if (!servers[method]) return res.status(400).json({ error: "method must be eip3009 or erc7710" });

  const id = `o${nextId++}`;
  const path = `/offer/${id}`;
  const routes = {
    [`GET ${path}`]: {
      accepts: {
        scheme: "exact",
        network: NETWORK,
        payTo,
        maxTimeoutSeconds,
        price: {
          asset: state.usdc, amount,
          extra: { name: USDC_NAME, version: USDC_VERSION, ...(method === "erc7710" ? { assetTransferMethod: "erc7710" } : {}) },
        },
      },
      description: String(description).slice(0, 200),
      mimeType: "application/json",
    },
  };
  const offer = { id, url: `http://127.0.0.1:${RESOURCE_PORT}${path}`, payTo, amount, description, maxTimeoutSeconds, method };
  offers.set(id, { offer, middleware: paymentMiddleware(routes, servers[method], undefined, undefined, false) });
  res.status(201).json(offer);
});

app.post("/admin/settle", admin, async (req, res, next) => {
  try {
    const paymentPayload = req.body?.paymentPayload;
    if (!paymentPayload?.accepted) return res.status(400).json({ error: "paymentPayload with accepted requirements required" });
    const requirements = paymentPayload.accepted;
    const v = await facilitator.verify(paymentPayload, requirements);
    if (!v.isValid) return res.json({ settled: false, reason: `${v.invalidReason}${v.invalidMessage ? `: ${v.invalidMessage}` : ""}` });
    const s = await facilitator.settle(paymentPayload, requirements);
    if (!s.success) return res.json({ settled: false, reason: `${s.errorReason}${s.errorMessage ? `: ${s.errorMessage}` : ""}` });
    res.json({ settled: true, tx: s.transaction });
  } catch (e) {
    next(e);
  }
});

app.get("/offer/:id", (req, res, next) => {
  const entry = offers.get(req.params.id);
  if (!entry) return res.status(404).json({ error: "no such offer" });
  entry.middleware(req, res, () => {
    res.json({ ok: true, offer: entry.offer.id, payTo: entry.offer.payTo, amount: entry.offer.amount });
  }).catch(next);
});

app.use((err, req, res, next) => {
  res.status(500).json({ error: String(err?.message ?? err).slice(0, 300) });
});

app.listen(RESOURCE_PORT, "127.0.0.1", () => {
  console.log(`x402 resource server on http://127.0.0.1:${RESOURCE_PORT} (network ${NETWORK})`);
  console.log(`TestUSDC ${state.usdc}; facilitator ${facAccount.address}`);
  console.log(`MetaMask DelegationManager ${state.metamask.environment.DelegationManager}; owner smart account ${state.metamask.smartAccount}`);
  console.log(`Payees: ${["SHOP", "DATA_API", "STRANGER", "MIRROR"].map((r) => `${r} ${state.addresses[r]}`).join(", ")}`);
  console.log(`Prices are in USDC base units; for example 500000 = ${usdc(500000)} USDC.`);
});
