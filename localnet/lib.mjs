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
export const ROLES = ["deployer", "facilitator", "agent", "SHOP", "DATA_API", "STRANGER", "MIRROR"];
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
  if (existsSync(KEYS_FILE)) {
    return JSON.parse(readFileSync(KEYS_FILE, "utf8"));
  }
  const keys = Object.fromEntries(ROLES.map((r) => [r, generatePrivateKey()]));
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
