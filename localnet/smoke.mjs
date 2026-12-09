// Smoke test: the agent pays one local x402 offer, end to end.
//
//   npm run smoke         (with npm run server running in another terminal)
//
// It makes two attempts at the same 0.10 USDC offer to SHOP:
//   1. with the official x402 client's default spend controls, which only
//      allow tokens it recognizes, so it should refuse the local test token;
//   2. with spend controls turned off (spendControls: false), the "no policy"
//      baseline, which should pay.
// Then it checks on chain that exactly 0.10 USDC moved from the agent to SHOP.

import { x402Client } from "@x402/core/client";
import { toClientEvmSigner } from "@x402/evm";
import { ExactEvmScheme } from "@x402/evm/exact/client";
import { wrapFetchWithPayment } from "@x402/fetch";
import {
  ADMIN_HEADER, NETWORK, RESOURCE_PORT, account, chainTime, erc20Abi, followClock, loadKeys, loadState, publicClient, usdc,
} from "./lib.mjs";

const PRICE = "100000"; // 0.10 USDC
const state = loadState();
const agent = account(loadKeys(), "agent");
const signer = toClientEvmSigner(agent, publicClient);
const balance = (who) => publicClient.readContract({ address: state.usdc, abi: erc20Abi, functionName: "balanceOf", args: [who] });

async function newOffer() {
  const r = await fetch(`http://127.0.0.1:${RESOURCE_PORT}/admin/offers`, {
    method: "POST",
    headers: { "content-type": "application/json", [ADMIN_HEADER]: "1" },
    body: JSON.stringify({ payee: "SHOP", amount: PRICE, description: "smoke test", maxTimeoutSeconds: 60 }),
  });
  if (r.status !== 201) throw new Error(`could not create offer: HTTP ${r.status} ${await r.text()}`);
  return r.json();
}

async function attempt(label, clientConfig) {
  const client = x402Client.fromConfig({ schemes: [{ network: NETWORK, client: new ExactEvmScheme(signer) }], ...clientConfig });
  const pay = wrapFetchWithPayment(fetch, client);
  const offer = await newOffer();
  try {
    const res = await pay(offer.url);
    const body = await res.text();
    console.log(`${label}: HTTP ${res.status} ${body.slice(0, 120)}`);
    return res.status;
  } catch (e) {
    console.log(`${label}: refused before paying: ${e.message}`);
    return "refused";
  }
}

async function main() {
  try {
    await fetch(`http://127.0.0.1:${RESOURCE_PORT}/health`);
  } catch {
    throw new Error(`server not running on port ${RESOURCE_PORT}. Start it with: npm run server`);
  }
  // Test runs move the chain's clock ahead of the real date; follow it.
  const now = (await chainTime()) + 1;
  const t = await fetch(`http://127.0.0.1:${RESOURCE_PORT}/admin/time`, {
    method: "POST", headers: { "content-type": "application/json", [ADMIN_HEADER]: "1" }, body: JSON.stringify({ now }),
  });
  if (t.status !== 200) throw new Error(`could not set the clock: HTTP ${t.status}`);
  followClock(now);

  const shop = state.addresses.SHOP;
  const [agentBefore, shopBefore] = [await balance(agent.address), await balance(shop)];

  const first = await attempt("1. default spend controls", {});
  const second = await attempt("2. spend controls off   ", { spendControls: false });

  const [agentAfter, shopAfter] = [await balance(agent.address), await balance(shop)];
  console.log(`agent: ${usdc(agentBefore)} -> ${usdc(agentAfter)} USDC`);
  console.log(`SHOP:  ${usdc(shopBefore)} -> ${usdc(shopAfter)} USDC`);

  const moved = shopAfter - shopBefore;
  const ok = first !== 200 && second === 200 && moved === BigInt(PRICE) && agentBefore - agentAfter === BigInt(PRICE);
  console.log(ok ? "SMOKE OK: default controls refused the unknown token; the no-policy client paid exactly once."
                 : "SMOKE FAILED: see the lines above.");
  process.exit(ok ? 0 : 1);
}

main().catch((e) => {
  console.error(`smoke: ${e.message}`);
  process.exit(1);
});
