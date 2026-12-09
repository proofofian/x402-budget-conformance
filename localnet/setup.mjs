// Prepare the local chain: keys, gas money, test USDC, Multicall3, the agent's
// balance, and MetaMask's delegation framework with the owner's smart account.
//
//   docker compose -f localnet/docker-compose.yml up -d     (start Anvil first)
//   npm run setup                                           (from the localnet folder)
//
// Safe to run again: it reuses the keys and deploys a fresh token each time,
// which is what you want after Anvil restarts with an empty chain.

import { readFileSync } from "node:fs";
import { join } from "node:path";
import solc from "solc";
import { toHex } from "viem";
import { Implementation, toMetaMaskSmartAccount } from "@metamask/smart-accounts-kit";
import { deploySmartAccountsEnvironment } from "@metamask/smart-accounts-kit/utils";
import {
  CHAIN_ID, HERE, MULTICALL3_ADDRESS, NETWORK, PAYEES, ROLES, RPC_URL, USDC_NAME, USDC_VERSION,
  account, anvil, erc20Abi, loadOrCreateKeys, publicClient, saveState, usdc, walletFor,
} from "./lib.mjs";

const AGENT_FUNDING = 1_000n * 1_000_000n; // 1,000 test USDC
const OWNER_FUNDING = 1_000n * 1_000_000n; // in the owner's MetaMask smart account
const GAS_ETH = 100n * 10n ** 18n;

function compile() {
  const sources = {};
  for (const f of ["TestUSDC.sol", "MiniMulticall.sol"]) {
    sources[f] = { content: readFileSync(join(HERE, "contracts", f), "utf8") };
  }
  const input = {
    language: "Solidity",
    sources,
    settings: { optimizer: { enabled: true, runs: 200 }, outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } } },
  };
  const out = JSON.parse(solc.compile(JSON.stringify(input)));
  const errors = (out.errors ?? []).filter((e) => e.severity === "error");
  if (errors.length) {
    throw new Error("Compile failed:\n" + errors.map((e) => e.formattedMessage).join("\n"));
  }
  const pick = (file, name) => ({
    abi: out.contracts[file][name].abi,
    bytecode: "0x" + out.contracts[file][name].evm.bytecode.object,
  });
  return { usdc: pick("TestUSDC.sol", "TestUSDC"), multicall: pick("MiniMulticall.sol", "MiniMulticall") };
}

async function deploy(wallet, artifact) {
  const hash = await wallet.deployContract({ abi: artifact.abi, bytecode: artifact.bytecode });
  const receipt = await publicClient.waitForTransactionReceipt({ hash });
  if (receipt.status !== "success" || !receipt.contractAddress) throw new Error("deployment failed");
  return receipt.contractAddress;
}

async function main() {
  let chainId;
  try {
    chainId = await publicClient.getChainId();
  } catch {
    throw new Error(`No chain at ${RPC_URL}. Start Anvil first: docker compose -f localnet/docker-compose.yml up -d`);
  }
  if (chainId !== CHAIN_ID) throw new Error(`Expected chain id ${CHAIN_ID} at ${RPC_URL}, found ${chainId}. Refusing to continue.`);

  const keys = loadOrCreateKeys();
  const addr = Object.fromEntries(ROLES.map((r) => [r, account(keys, r).address]));

  for (const role of ["deployer", "facilitator"]) {
    await publicClient.request({ method: "anvil_setBalance", params: [addr[role], toHex(GAS_ETH)] });
  }

  console.log(`Compiling contracts with solc ${solc.version()}`);
  const artifacts = compile();
  const deployer = walletFor(account(keys, "deployer"));

  const usdcAddress = await deploy(deployer, artifacts.usdc);
  const multicallImpl = await deploy(deployer, artifacts.multicall);
  const runtime = await publicClient.getCode({ address: multicallImpl });
  await publicClient.request({ method: "anvil_setCode", params: [MULTICALL3_ADDRESS, runtime] });

  const name = await publicClient.readContract({ address: usdcAddress, abi: erc20Abi, functionName: "name" });
  const version = await publicClient.readContract({ address: usdcAddress, abi: erc20Abi, functionName: "version" });
  if (name !== USDC_NAME || version !== USDC_VERSION) throw new Error("token domain does not match lib.mjs");

  const mintHash = await deployer.writeContract({ address: usdcAddress, abi: erc20Abi, functionName: "mint", args: [addr.agent, AGENT_FUNDING] });
  await publicClient.waitForTransactionReceipt({ hash: mintHash });

  // MetaMask delegation framework (DelegationManager, caveat enforcers, account
  // factory), then the owner's smart account, which holds the budgeted funds.
  console.log("Deploying MetaMask's delegation framework");
  const environment = await deploySmartAccountsEnvironment(deployer, publicClient, anvil);
  const smartAccount = await toMetaMaskSmartAccount({
    client: publicClient, implementation: Implementation.Hybrid,
    deployParams: [addr.owner, [], [], []], deploySalt: "0x", signer: { account: account(keys, "owner") }, environment,
  });
  const { factory, factoryData } = await smartAccount.getFactoryArgs();
  await publicClient.waitForTransactionReceipt({ hash: await deployer.sendTransaction({ to: factory, data: factoryData }) });
  if (!(await publicClient.getCode({ address: smartAccount.address }))) throw new Error("smart account deployment failed");
  const fundHash = await deployer.writeContract({ address: usdcAddress, abi: erc20Abi, functionName: "mint", args: [smartAccount.address, OWNER_FUNDING] });
  await publicClient.waitForTransactionReceipt({ hash: fundHash });

  const block = await publicClient.getBlockNumber();
  saveState({
    chainId, network: NETWORK, rpc: RPC_URL, usdc: usdcAddress, multicall3: MULTICALL3_ADDRESS,
    addresses: addr, deployedAtBlock: Number(block),
    metamask: { environment, smartAccount: smartAccount.address },
  });

  console.log(`Chain ${NETWORK} at ${RPC_URL}, block ${block}`);
  console.log(`TestUSDC       ${usdcAddress}`);
  console.log(`Multicall3     ${MULTICALL3_ADDRESS}`);
  for (const r of ["agent", "facilitator", ...PAYEES]) {
    const bal = await publicClient.readContract({ address: usdcAddress, abi: erc20Abi, functionName: "balanceOf", args: [addr[r]] });
    console.log(`${r.padEnd(14)} ${addr[r]}  ${usdc(bal)} USDC`);
  }
  const saBal = await publicClient.readContract({ address: usdcAddress, abi: erc20Abi, functionName: "balanceOf", args: [smartAccount.address] });
  console.log(`${"owner account".padEnd(14)} ${smartAccount.address}  ${usdc(saBal)} USDC (MetaMask smart account)`);
  console.log(`DelegationMgr  ${environment.DelegationManager}`);
  console.log("Keys are in localnet/keys/local.json (git-ignored). Addresses are in localnet/state/deployment.json.");
}

main().catch((e) => {
  console.error(`setup: ${e.message}`);
  process.exit(1);
});
