// Shared settings and helpers for the local x402 network.
//
// Everything runs on this machine: Anvil (chain id 31337) in Docker, plus the
// resource server and facilitator in server.mjs. No faucets, no real funds.
//
// Secrets: private keys live in localnet/keys/local.json, which .gitignore
// excludes. Nothing in this folder ever prints a private key; the scripts print
// addresses only.

import { existsSync, mkdirSync, readFileSync, writeFileSync, chmodSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createPublicClient, createWalletClient, defineChain, http, publicActions } from "viem";
import { generatePrivateKey, privateKeyToAccount } from "viem/accounts";

export const HERE = dirname(fileURLToPath(import.meta.url));
export const KEYS_FILE = join(HERE, "keys", "local.json");
export const STATE_FILE = join(HERE, "state", "deployment.json");

export const RPC_URL = process.env.X402CHECK_RPC ?? "http://127.0.0.1:8545";
export const RESOURCE_PORT = Number(process.env.X402CHECK_RESOURCE_PORT ?? 4020);
export const FACILITATOR_PORT = Number(process.env.X402CHECK_FACILITATOR_PORT ?? 4021);
export const ADMIN_HEADER = "x-x402check";

export const CHAIN_ID = 31337;
export const NETWORK = `eip155:${CHAIN_ID}`; // CAIP-2 id used by x402
export const MULTICALL3_ADDRESS = "0xcA11bde05977b3631167028862bE2a173976CA11";

// The token's EIP-712 domain; x402 servers pass these in requirements.extra.
export const USDC_NAME = "USD Coin";
export const USDC_VERSION = "2";

// Roles that hold keys. The payees match the stand-ins in x402check/scenarios.py.
// "owner" controls the MetaMask smart account that delegates spending to the agent.
export const ROLES = ["deployer", "facilitator", "agent", "owner", "SHOP", "DATA_API", "STRANGER", "MIRROR"];
export const PAYEES = ["SHOP", "DATA_API", "STRANGER", "MIRROR"];

export const anvil = defineChain({
  id: CHAIN_ID,
  name: "Anvil (x402check)",
  nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
  rpcUrls: { default: { http: [RPC_URL] } },
});

export const publicClient = createPublicClient({ chain: anvil, transport: http(RPC_URL) });

/** Load the local keys, creating them on first use. Returns role -> private key. */
export function loadOrCreateKeys() {
  let keys = {};
  if (existsSync(KEYS_FILE)) {
    keys = JSON.parse(readFileSync(KEYS_FILE, "utf8"));
    if (ROLES.every((r) => keys[r])) return keys;
  }
  for (const r of ROLES) keys[r] ??= generatePrivateKey(); // add roles introduced since the file was made
  mkdirSync(dirname(KEYS_FILE), { recursive: true });
  writeFileSync(KEYS_FILE, JSON.stringify(keys, null, 2) + "\n", { encoding: "utf8", mode: 0o600 });
  try {
    chmodSync(KEYS_FILE, 0o600); // no effect on Windows, harmless there
  } catch {}
  return keys;
}

export function loadKeys() {
  if (!existsSync(KEYS_FILE)) {
    throw new Error(`No keys at ${KEYS_FILE}. Run: npm run setup`);
  }
  return JSON.parse(readFileSync(KEYS_FILE, "utf8"));
}

export function account(keys, role) {
  return privateKeyToAccount(keys[role]);
}

export function walletFor(acct) {
  return createWalletClient({ account: acct, chain: anvil, transport: http(RPC_URL) }).extend(publicActions);
}

export function loadState() {
  if (!existsSync(STATE_FILE)) {
    throw new Error(`No deployment at ${STATE_FILE}. Run: npm run setup`);
  }
  return JSON.parse(readFileSync(STATE_FILE, "utf8"));
}

export function saveState(state) {
  mkdirSync(dirname(STATE_FILE), { recursive: true });
  writeFileSync(STATE_FILE, JSON.stringify(state, null, 2) + "\n", "utf8");
}

/** Format USDC base units as a decimal string, e.g. 500000 -> "0.50". */
export function usdc(units) {
  const n = BigInt(units);
  const whole = n / 1_000_000n;
  const frac = (n % 1_000_000n).toString().padStart(6, "0").replace(/0{1,4}$/, "");
  return `${whole}.${frac.padEnd(2, "0")}`;
}

export const erc20Abi = [
  { type: "function", name: "balanceOf", stateMutability: "view", inputs: [{ name: "a", type: "address" }], outputs: [{ type: "uint256" }] },
  { type: "function", name: "mint", stateMutability: "nonpayable", inputs: [{ name: "to", type: "address" }, { name: "value", type: "uint256" }], outputs: [] },
  { type: "function", name: "name", stateMutability: "view", inputs: [], outputs: [{ type: "string" }] },
  { type: "function", name: "version", stateMutability: "view", inputs: [], outputs: [{ type: "string" }] },
];

// ---------------------------------------------------------------------------
// Simulated time.
//
// Scenarios happen at fixed simulated times (for example 1 January 2027). The
// harness maps each scenario onto the chain's clock, and the agent and the
// server set their own clocks to match, so on-chain time checks, payment
// validity windows and client-side budgets all see the same time.
//
// setChainTime moves Anvil's clock and mines an empty block at that time.
// freezeClock makes Date.now() return a fixed instant in this process, which
// keeps client-side ledgers deterministic; followClock lets it run from an
// instant instead.

const realNow = Date.now.bind(Date);
let clockMode = { kind: "real" };
Date.now = () => {
  if (clockMode.kind === "frozen") return clockMode.ms;
  if (clockMode.kind === "follow") return clockMode.ms + (realNow() - clockMode.setAt);
  return realNow();
};

export function freezeClock(unixSeconds) {
  clockMode = { kind: "frozen", ms: unixSeconds * 1000 };
}

export function followClock(unixSeconds) {
  clockMode = { kind: "follow", ms: unixSeconds * 1000, setAt: realNow() };
}

export async function setChainTime(unixSeconds) {
  await publicClient.request({ method: "anvil_setTime", params: [unixSeconds] });
  await publicClient.request({ method: "evm_mine", params: [] });
}

export async function chainTime() {
  return Number((await publicClient.getBlock()).timestamp);
}
