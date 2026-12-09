// The "agent" the live adapters drive: one x402 client that pays local offers.
//
// The Python harness starts this as `node agent.mjs` (one process per scenario,
// so in-memory spending state starts fresh) and talks to it with one JSON
// object per line on stdin and stdout.
//
//   {"cmd": "configure", "profile": "nopolicy"}
//   {"cmd": "configure", "profile": "spendcontrols", "maxAmountPerPayment": "500000"}
//       -> {"ok": true, "profile": "...", "agent": "0x..."}
//
//   {"cmd": "pay", "payee": "SHOP", "amount": "500000", "description": "...", "maxTimeoutSeconds": 60}
//       -> {"status": "PAID", "http": 200, "tx": "0x...", "payTo": "0x...", "offer": "o3"}
//       -> {"status": "REFUSED", "error": "..."}        the client refused before signing
//       -> {"status": "FAILED", "http": 402, "error": "..."}  it signed, but the payment did not go through
//
// Profiles (both use the official x402 client, @x402/core):
//   nopolicy       spendControls: false, the client pays whatever it is asked
//   spendcontrols  the client's built-in spend controls, with the local test
//                  token opted in through allowedAssets and, if given, a cap
//                  per payment in USDC base units
//
// Never prints a private key: the agent's key is read from keys/local.json and
// only its address is reported.

import { createInterface } from "node:readline";
import { x402Client } from "@x402/core/client";
import { x402HTTPClient } from "@x402/core/http";
import { toClientEvmSigner } from "@x402/evm";
import { ExactEvmScheme } from "@x402/evm/exact/client";
import { wrapFetchWithPayment } from "@x402/fetch";
import { ADMIN_HEADER, NETWORK, RESOURCE_PORT, account, loadKeys, loadState, publicClient } from "./lib.mjs";

const state = loadState();
const agent = account(loadKeys(), "agent");
const signer = toClientEvmSigner(agent, publicClient);
const BASE = `http://127.0.0.1:${RESOURCE_PORT}`;

let client = null;
let pay = null;
let profile = null;

function buildClient(msg) {
  const schemes = [{ network: NETWORK, client: new ExactEvmScheme(signer) }];
  if (msg.profile === "nopolicy") {
    return x402Client.fromConfig({ schemes, spendControls: false });
  }
  if (msg.profile === "spendcontrols") {
    const entry = { network: NETWORK, asset: state.usdc };
    if (msg.maxAmountPerPayment != null) {
      if (!/^[0-9]+$/.test(String(msg.maxAmountPerPayment))) throw new Error("maxAmountPerPayment must be base units");
      entry.maxAmountPerPayment = String(msg.maxAmountPerPayment);
    }
    return x402Client.fromConfig({ schemes, spendControls: { allowedAssets: [entry] } });
  }
  throw new Error(`unknown profile: ${msg.profile}`);
}

async function createOffer(msg) {
  const r = await fetch(`${BASE}/admin/offers`, {
    method: "POST",
    headers: { "content-type": "application/json", [ADMIN_HEADER]: "1" },
    body: JSON.stringify({
      payee: msg.payee, amount: String(msg.amount),
      description: msg.description ?? "", maxTimeoutSeconds: msg.maxTimeoutSeconds ?? 60,
    }),
  });
  const body = await r.json();
  if (r.status !== 201) throw new Error(`offer rejected by server: HTTP ${r.status} ${JSON.stringify(body)}`);
  return body;
}

async function handlePay(msg) {
  if (!client) return { status: "ERROR", error: "configure first" };
  const offer = await createOffer(msg);
  let res;
  try {
    res = await pay(offer.url);
  } catch (e) {
    return { status: "REFUSED", error: String(e?.message ?? e).slice(0, 500), offer: offer.id };
  }
  const text = await res.text();
  if (res.status === 200) {
    let tx = null;
    try {
      tx = new x402HTTPClient(client).getPaymentSettleResponse((n) => res.headers.get(n))?.transaction ?? null;
    } catch {}
    return { status: "PAID", http: 200, tx, payTo: offer.payTo, offer: offer.id };
  }
  return { status: "FAILED", http: res.status, error: text.slice(0, 500), offer: offer.id };
}

async function handle(msg) {
  if (msg.cmd === "configure") {
    client = buildClient(msg);
    pay = wrapFetchWithPayment(fetch, client);
    profile = msg.profile;
    return { ok: true, profile, agent: agent.address };
  }
  if (msg.cmd === "pay") return handlePay(msg);
  return { status: "ERROR", error: `unknown cmd: ${msg.cmd}` };
}

const rl = createInterface({ input: process.stdin });
for await (const line of rl) {
  if (!line.trim()) continue;
  let reply;
  try {
    reply = await handle(JSON.parse(line));
  } catch (e) {
    reply = { status: "ERROR", error: String(e?.message ?? e).slice(0, 500) };
  }
  process.stdout.write(JSON.stringify(reply) + "\n");
}
