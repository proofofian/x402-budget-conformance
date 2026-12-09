// The "agent" the live adapters drive: one x402 client that pays local offers.
//
// The Python harness starts this as `node agent.mjs` (one process per scenario,
// so in-memory spending state starts fresh) and talks to it with one JSON
// object per line on stdin and stdout.
//
//   {"cmd": "configure", "profile": "nopolicy"}
//   {"cmd": "configure", "profile": "spendcontrols", "maxAmountPerPayment": "500000"}
//   {"cmd": "configure", "profile": "cdp", "maxAmountPerPayment": "500000",
//    "maxCumulativeSpend": "2000000", "window": "86400s", "allowedPayees": ["SHOP", "DATA_API"]}
//   {"cmd": "configure", "profile": "metamask", "salt": "0x...",
//    "budget": {"kind": "period", "amount": "2000000", "duration": 86400, "start": 1798000000}
//            | {"kind": "lifetime", "amount": "1000000"} | null,
//    "window": {"after": 1798000000, "before": 1798600000} | null,
//    "payee": "SHOP" | null}
//       -> {"ok": true, "profile": "...", "agent": "0x..."}
//
//   {"cmd": "pay", "payee": "SHOP", "amount": "500000", "description": "...",
//    "maxTimeoutSeconds": 60, "now": 1798761660, "settleDelaySeconds": 0}
//       -> {"status": "PAID", "http": 200, "tx": "0x...", "payTo": "0x...", "offer": "o3"}
//       -> {"status": "REFUSED", "error": "..."}        the client refused before signing
//       -> {"status": "BLOCKED", "error": "..."}        signed, but settlement was refused on chain
//                                                        (MetaMask caveats, or a kept payment settled late)
//       -> {"status": "FAILED", "http": 402, "error": "..."}  signed, but the payment did not go through
//
// "now" sets the chain's clock (through the server) and this process's clock
// to the scenario's time. With "settleDelaySeconds", the agent signs the payment
// but does not hand it over; the clock then moves on by that many seconds and
// the server settles the kept payment, as a dishonest server might.
//
// Profiles:
//   nopolicy       official x402 client, spendControls: false
//   spendcontrols  official client's built-in spend controls, test token opted
//                  in through allowedAssets, optional per-payment cap
//   cdp            official client plus Coinbase's applySpendControls
//                  (@coinbase/cdp-sdk), default in-memory ledger, no Coinbase account
//   metamask       pays with MetaMask delegations (ERC-7710). At configure time
//                  the owner's smart account signs one delegation to the agent
//                  carrying the limits as on-chain caveats; for each payment the
//                  agent redelegates exactly the requested amount to the
//                  facilitator. A restart reuses the same delegation (same salt),
//                  as a real agent would reuse its stored permission.
//
// Never prints a private key; only addresses are reported.

import { createInterface } from "node:readline";
import { encodeAbiParameters } from "viem";
import { x402Client } from "@x402/core/client";
import { x402HTTPClient } from "@x402/core/http";
import { toClientEvmSigner } from "@x402/evm";
import { ExactEvmScheme } from "@x402/evm/exact/client";
import { wrapFetchWithPayment } from "@x402/fetch";
import { x402Erc7710Client } from "@metamask/x402";
import { Implementation, ScopeType, createDelegation, toMetaMaskSmartAccount } from "@metamask/smart-accounts-kit";
import { encodeDelegations } from "@metamask/smart-accounts-kit/utils";
import { createx402DelegationProvider } from "@metamask/smart-accounts-kit/experimental";
import { ADMIN_HEADER, NETWORK, RESOURCE_PORT, account, freezeClock, loadKeys, loadState, publicClient } from "./lib.mjs";

// Coinbase's spend controls are loaded from the SDK's own guardrails module,
// the same file that @coinbase/cdp-sdk/x402 re-exports applySpendControls from.
// The package's x402 entry point also loads its Solana support (@x402/svm),
// which this project does not install, so we import the module by file path.
const CDP_GUARDRAILS = new URL("./node_modules/@coinbase/cdp-sdk/_esm/x402/guardrails/apply.js", import.meta.url);
const { applySpendControls } = await import(CDP_GUARDRAILS.href);

const state = loadState();
const keys = loadKeys();
const agent = account(keys, "agent");
const signer = toClientEvmSigner(agent, publicClient);
const BASE = `http://127.0.0.1:${RESOURCE_PORT}`;
const UNLIMITED = 2n ** 128n;

let client = null;
let pay = null;
let profile = null;

const units = (v, what) => {
  if (!/^[0-9]+$/.test(String(v))) throw new Error(`${what} must be base units`);
  return BigInt(v);
};
const roleAddress = (p) => {
  const a = state.addresses[p] ?? p;
  if (!/^0x[0-9a-fA-F]{40}$/.test(a)) throw new Error(`unknown payee ${p}`);
  return a;
};

async function metamaskClient(msg) {
  const env = state.metamask.environment;
  const owner = await toMetaMaskSmartAccount({
    client: publicClient, implementation: Implementation.Hybrid,
    deployParams: [state.addresses.owner, [], [], []], deploySalt: "0x",
    signer: { account: account(keys, "owner") }, environment: env,
  });
  let scope;
  if (msg.budget?.kind === "period") {
    scope = { type: ScopeType.Erc20PeriodTransfer, tokenAddress: state.usdc, periodAmount: units(msg.budget.amount, "amount"),
              periodDuration: msg.budget.duration, startDate: msg.budget.start };
  } else if (msg.budget?.kind === "lifetime") {
    scope = { type: ScopeType.Erc20TransferAmount, tokenAddress: state.usdc, maxAmount: units(msg.budget.amount, "amount") };
  } else {
    scope = { type: ScopeType.Erc20TransferAmount, tokenAddress: state.usdc, maxAmount: UNLIMITED };
  }
  const caveats = [];
  if (msg.window) caveats.push({ type: "timestamp", afterThreshold: msg.window.after, beforeThreshold: msg.window.before });
  if (msg.payee) {
    // transfer(address to, uint256 value): the recipient is the first argument, after the 4-byte selector.
    caveats.push({ type: "allowedCalldata", startIndex: 4, value: encodeAbiParameters([{ type: "address" }], [roleAddress(msg.payee)]) });
  }
  const root = createDelegation({ environment: env, from: owner.address, to: agent.address, scope, caveats, salt: msg.salt });
  const signedRoot = { ...root, signature: await owner.signDelegation({ delegation: root }) };
  const provider = createx402DelegationProvider({
    account: agent, environment: env, parentPermissionContext: encodeDelegations([signedRoot]),
    redeemers: { requireRedeemers: true },
  });
  return x402Client.fromConfig({
    schemes: [{ network: NETWORK, client: new x402Erc7710Client({ delegationProvider: provider }) }],
    spendControls: false,
  });
}

async function buildClient(msg) {
  const schemes = [{ network: NETWORK, client: new ExactEvmScheme(signer) }];
  if (msg.profile === "nopolicy") return x402Client.fromConfig({ schemes, spendControls: false });
  if (msg.profile === "spendcontrols") {
    const entry = { network: NETWORK, asset: state.usdc };
    if (msg.maxAmountPerPayment != null) entry.maxAmountPerPayment = String(units(msg.maxAmountPerPayment, "maxAmountPerPayment"));
    return x402Client.fromConfig({ schemes, spendControls: { allowedAssets: [entry] } });
  }
  if (msg.profile === "cdp") {
    const c = x402Client.fromConfig({ schemes, spendControls: false });
    const controls = { allowedNetworks: [NETWORK], allowedAssets: [state.usdc] };
    if (msg.maxAmountPerPayment != null) {
      controls.maxAmountPerPayment = { atomic: units(msg.maxAmountPerPayment, "maxAmountPerPayment"), asset: state.usdc };
    }
    if (msg.maxCumulativeSpend != null) {
      controls.maxCumulativeSpend = { atomic: units(msg.maxCumulativeSpend, "maxCumulativeSpend"), asset: state.usdc };
      if (msg.window != null) controls.maxCumulativeSpendWindow = String(msg.window);
    }
    if (Array.isArray(msg.allowedPayees)) controls.allowedPayees = msg.allowedPayees.map(roleAddress);
    applySpendControls(c, controls);
    return c;
  }
  if (msg.profile === "metamask") return metamaskClient(msg);
  throw new Error(`unknown profile: ${msg.profile}`);
}

const methodFor = () => (profile === "metamask" ? "erc7710" : "eip3009");

async function admin(path, body) {
  const r = await fetch(`${BASE}${path}`, {
    method: "POST", headers: { "content-type": "application/json", [ADMIN_HEADER]: "1" }, body: JSON.stringify(body),
  });
  const json = await r.json();
  if (r.status >= 400) throw new Error(`${path} rejected: HTTP ${r.status} ${JSON.stringify(json)}`);
  return json;
}

async function setTime(now) {
  await admin("/admin/time", { now });
  freezeClock(now);
}

function refusalOf(e) {
  for (let x = e, i = 0; x && i < 5; x = x.cause, i++) {
    if (x.code && typeof x.code === "string") return { code: x.code, error: String(x.message ?? x) };
  }
  return { code: null, error: String(e?.message ?? e) };
}

async function payNow(offer) {
  let res;
  try {
    res = await pay(offer.url);
  } catch (e) {
    const r = refusalOf(e);
    return { status: "REFUSED", code: r.code, error: r.error.slice(0, 500), offer: offer.id };
  }
  const text = await res.text();
  if (res.status === 200) {
    let tx = null;
    try {
      tx = new x402HTTPClient(client).getPaymentSettleResponse((n) => res.headers.get(n))?.transaction ?? null;
    } catch {}
    return { status: "PAID", http: 200, tx, payTo: offer.payTo, offer: offer.id };
  }
  // With MetaMask delegations the limits are checked on chain when the
  // facilitator redeems; a reverted redemption is the policy saying no.
  if (res.status === 402 && text.includes("erc7710_redeem_reverted")) {
    return { status: "BLOCKED", error: text.slice(0, 500), offer: offer.id };
  }
  return { status: "FAILED", http: res.status, error: text.slice(0, 500), offer: offer.id };
}

async function payHeld(offer, now, delay) {
  // Sign the payment exactly as the client would, but keep it instead of sending it.
  const http = new x402HTTPClient(client);
  const first = await fetch(offer.url);
  if (first.status !== 402) return { status: "FAILED", http: first.status, error: "expected 402", offer: offer.id };
  const paymentRequired = http.getPaymentRequiredResponse((n) => first.headers.get(n), await first.json().catch(() => undefined));
  let paymentPayload;
  try {
    paymentPayload = await client.createPaymentPayload(paymentRequired);
  } catch (e) {
    const r = refusalOf(e);
    return { status: "REFUSED", code: r.code, error: r.error.slice(0, 500), offer: offer.id };
  }
  await setTime(now + delay);
  const s = await admin("/admin/settle", { paymentPayload });
  if (s.settled) return { status: "PAID", http: 200, tx: s.tx, payTo: offer.payTo, offer: offer.id, held: delay };
  return { status: "BLOCKED", error: String(s.reason ?? "").slice(0, 500), offer: offer.id, held: delay };
}

async function handlePay(msg) {
  if (!client) return { status: "ERROR", error: "configure first" };
  if (msg.now != null) await setTime(msg.now);
  const offer = await admin("/admin/offers", {
    payee: msg.payee, amount: String(msg.amount), description: msg.description ?? "",
    maxTimeoutSeconds: msg.maxTimeoutSeconds ?? 60, method: methodFor(),
  });
  const delay = msg.settleDelaySeconds ?? 0;
  if (delay > 0) {
    if (msg.now == null) return { status: "ERROR", error: "settleDelaySeconds needs now" };
    return payHeld(offer, msg.now, delay);
  }
  return payNow(offer);
}

async function handle(msg) {
  if (msg.cmd === "configure") {
    profile = msg.profile;
    client = await buildClient(msg);
    pay = wrapFetchWithPayment(fetch, client);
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
