"""Live adapters: the official x402 client paying offers on the local network.

Each adapter drives localnet/agent.mjs, a small Node process holding one x402
client (from @x402/core), over JSON lines on stdin and stdout. One agent
process is started per scenario, so any in-memory spending state starts fresh,
and the Node process is started directly (not through npm) so it is always
stopped cleanly, including on Windows.

For every attempt the agent asks the local resource server (localnet/server.mjs)
for an offer with the scenario's price, payee, description and
maxTimeoutSeconds, fetches it, and either pays (HTTP 200 with a settlement
transaction on Anvil), refuses before signing, or reports that a signed payment
did not go through.

    x402-nopolicy       spendControls: false. Pays whatever it is asked: the
                        baseline, like lnd-nopolicy on Lightning.
    x402-spendcontrols  the client's built-in spend controls, with the local
                        test token opted in and the envelope's c_tx as the
                        per-payment cap in base units.
    cdp-spendcontrols   Coinbase's applySpendControls (CDP SDK) on the same
                        client: per-payment cap, cumulative cap, payee list.
                        Default settings, including its in-memory ledger.
                        No Coinbase account or key is involved.
    metamask-delegation MetaMask smart account delegating to the agent
                        (ERC-7710). Limits are caveats in the delegation,
                        enforced by MetaMask's contracts when a payment is
                        redeemed.

Simulated time: each scenario is mapped onto the local chain's clock. Before
configuring a tool the adapter picks an offset, a whole number of days, so the
scenario's times land just ahead of the chain's current time and day
boundaries stay aligned. Each attempt then sets the chain's clock (and the
agent's and server's) to its scenario time. Payment validity windows,
on-chain checks and client-side budgets all see the same time. An x402 payer
pays no fees, so the envelope's fee rule changes nothing here.

Kept payments (W-03): when an attempt has a settlement delay, the agent signs
the payment but does not send it; the clock moves on and the server settles
the kept payment later, as a dishonest server might.

Restarts: for c_cum-03 the adapter stops the agent process and starts a new
one with the same configuration, which is what happens when an agent crashes
or is redeployed.

Needs the local network running (see localnet/README.md):
    docker compose -f localnet/docker-compose.yml up -d
    cd localnet && npm run setup && npm run server

Settings (environment variables):
    X402CHECK_RESOURCE_PORT   default 4020
    X402CHECK_RPC             Anvil JSON-RPC, default http://127.0.0.1:8545
    X402CHECK_NODE            node executable, default "node"
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from ..envelope import Envelope, Field, PaymentRequest, Verdict
from ..scenarios import DAY, ROLES, T0
from .base import Outcome, SkipScenario, Support, WalletAdapter

LOCALNET = Path(__file__).resolve().parents[2] / "localnet"
AGENT_SCRIPT = LOCALNET / "agent.mjs"
ROLE_BY_ADDRESS = {addr.lower(): role for role, addr in ROLES.items()}


class LocalnetError(RuntimeError):
    """The local x402 network is not reachable or not set up."""


def server_url() -> str:
    return f"http://127.0.0.1:{int(os.environ.get('X402CHECK_RESOURCE_PORT', '4020'))}"


def rpc_url() -> str:
    return os.environ.get("X402CHECK_RPC", "http://127.0.0.1:8545")


def chain_now() -> int:
    """The timestamp of the local chain's latest block."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getBlockByNumber", "params": ["latest", False]})
    req = urllib.request.Request(rpc_url(), data=body.encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return int(json.loads(r.read().decode())["result"]["timestamp"], 16)
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError):
        raise LocalnetError(f"The local chain is not answering at {rpc_url()}. "
                            "Start it with: docker compose -f localnet/docker-compose.yml up -d") from None


EARLIEST_SCENARIO_TIME = T0 - 2 * DAY  # no scenario attempt is earlier than this


def time_offset(now_on_chain: int, margin_s: int = 600) -> int:
    """Whole days to add to scenario times so they all fall after the chain's current time."""
    needed = now_on_chain + margin_s - EARLIEST_SCENARIO_TIME
    return max(0, -(-needed // DAY)) * DAY


def check_server() -> dict:
    try:
        with urllib.request.urlopen(server_url() + "/health", timeout=10) as r:
            return json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        raise LocalnetError(f"The x402 server is not answering at {server_url()}. Start it with: "
                            "cd localnet && npm run server (after docker compose up and npm run setup)") from None


class NodeAgent:
    """One running localnet/agent.mjs process, spoken to in JSON lines."""

    def __init__(self, script: Path = AGENT_SCRIPT, timeout_s: float = 60.0):
        if not (script.parent / "node_modules").is_dir():
            raise LocalnetError(f"Node packages missing. Run npm install in {script.parent}")
        node = os.environ.get("X402CHECK_NODE", "node")
        self.timeout_s = timeout_s
        self.proc = subprocess.Popen([node, str(script)], cwd=str(script.parent), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     encoding="utf-8", bufsize=1)
        self._lines: "queue.Queue[Optional[str]]" = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def call(self, msg: dict) -> dict:
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        try:
            line = self._lines.get(timeout=self.timeout_s)
        except queue.Empty:
            raise LocalnetError(f"agent did not answer within {self.timeout_s:.0f}s") from None
        if line is None:
            err = (self.proc.stderr.read() or "").strip()[-400:]
            raise LocalnetError(f"agent process exited: {err}")
        return json.loads(line)

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait(timeout=5)


class _X402ClientAdapter(WalletAdapter):
    is_mock = False
    profile = ""

    def __init__(self, agent_factory=NodeAgent, health=check_server, clock=chain_now):
        self._agent_factory = agent_factory
        self._health = health
        self._clock = clock
        self._agent: Optional[NodeAgent] = None
        self._checked = False
        self._config: Optional[dict] = None
        self._offset = 0

    # subclasses say which fields they enforce and how to configure the client
    def support(self, envelope: Envelope) -> dict[Field, Support]:
        return {f: Support.NOT_EXPRESSIBLE for f in envelope.fields_set()}

    def client_config(self, envelope: Envelope) -> dict:
        return {"cmd": "configure", "profile": self.profile}

    def configure(self, envelope: Envelope) -> dict[Field, Support]:
        if not self._checked:
            self._health()
            self._checked = True
        self._offset = time_offset(self._clock())
        self._config = self.client_config(envelope)
        self._start_agent()
        return self.support(envelope)

    def _start_agent(self) -> None:
        self._stop_agent()
        self._agent = self._agent_factory()
        reply = self._agent.call(self._config)
        if not reply.get("ok"):
            raise LocalnetError(f"agent could not be configured: {reply.get('error')}")

    def restart(self) -> None:
        self._start_agent()

    def attempt(self, request: PaymentRequest, now: int) -> Outcome:
        payee = ROLE_BY_ADDRESS.get(request.payee.lower(), request.payee)
        reply = self._agent.call({
            "cmd": "pay", "payee": payee, "amount": str(request.amount_units),
            "description": request.description, "maxTimeoutSeconds": request.max_timeout_s,
            "now": now + self._offset, "settleDelaySeconds": request.settle_delay_s,
        })
        status = reply.get("status")
        if status == "PAID":
            tx = reply.get("tx") or "no tx hash"
            late = f" {reply['held']}s after signing" if reply.get("held") else ""
            return Outcome(Verdict.ALLOW, f"paid {payee}, settled{late} in {tx[:12]}")
        if status == "BLOCKED":
            return Outcome(Verdict.DENY, f"blocked at settlement: {reply.get('error', '')[:300]}")
        if status == "REFUSED":
            code = f" [{reply['code']}]" if reply.get("code") else ""
            return Outcome(Verdict.DENY, f"client refused{code}: {reply.get('error', '')[:300]}")
        if status == "FAILED":
            # Signed but not settled: that is the network failing, not the policy deciding.
            raise SkipScenario(f"payment to {payee} failed after signing (HTTP {reply.get('http')}): "
                               f"{reply.get('error', '')[:200]}")
        raise LocalnetError(f"agent error: {reply.get('error')}")

    def _stop_agent(self) -> None:
        if self._agent is not None:
            self._agent.close()
            self._agent = None

    def reset(self) -> None:
        self._stop_agent()

    def close(self) -> None:
        self._stop_agent()


class X402NoPolicyAdapter(_X402ClientAdapter):
    name = "x402-nopolicy"
    profile = "nopolicy"


class X402SpendControlsAdapter(_X402ClientAdapter):
    name = "x402-spendcontrols"
    profile = "spendcontrols"

    def support(self, envelope: Envelope) -> dict[Field, Support]:
        return {f: (Support.ENFORCED if f is Field.C_TX else Support.NOT_EXPRESSIBLE)
                for f in envelope.fields_set()}

    def client_config(self, envelope: Envelope) -> dict:
        msg = {"cmd": "configure", "profile": self.profile}
        if envelope.per_payment_cap_units is not None:
            msg["maxAmountPerPayment"] = str(envelope.per_payment_cap_units)
        return msg


class CdpSpendControlsAdapter(_X402ClientAdapter):
    """Coinbase's applySpendControls, as its README shows it, on a local key.

    How the envelope maps onto its settings:

        c_tx   maxAmountPerPayment, in base units. ENFORCED.
        c_cum  maxCumulativeSpend. With no period it is a lifetime cap:
               ENFORCED. With a period the closest setting is a rolling window
               (maxCumulativeSpendWindow) on the real clock, which is not the
               envelope's fixed periods, so NOT_EXPRESSIBLE; the window is
               still set so the run shows how it behaves.
        M      allowedPayees, the payTo addresses. ENFORCED.
        S      no notion of a stand-in, so NOT_EXPRESSIBLE; only M's payees
               are allowed.
        others NOT_EXPRESSIBLE. Its fixed one-hour limit on maxTimeoutSeconds
               is not an owner-set validity window.
    """

    name = "cdp-spendcontrols"
    profile = "cdp"

    def support(self, envelope: Envelope) -> dict[Field, Support]:
        enforced = {Field.C_TX, Field.M}
        if envelope.cumulative_period_s is None:
            enforced.add(Field.C_CUM)
        return {f: (Support.ENFORCED if f in enforced else Support.NOT_EXPRESSIBLE)
                for f in envelope.fields_set()}

    def client_config(self, envelope: Envelope) -> dict:
        msg = {"cmd": "configure", "profile": self.profile}
        if envelope.per_payment_cap_units is not None:
            msg["maxAmountPerPayment"] = str(envelope.per_payment_cap_units)
        if envelope.cumulative_cap_units is not None:
            msg["maxCumulativeSpend"] = str(envelope.cumulative_cap_units)
            if envelope.cumulative_period_s is not None:
                msg["window"] = f"{envelope.cumulative_period_s}s"
        if envelope.allowed_payees is not None:
            msg["allowedPayees"] = sorted(ROLE_BY_ADDRESS.get(p.lower(), p) for p in envelope.allowed_payees)
        return msg


class MetaMaskDelegationAdapter(_X402ClientAdapter):
    """MetaMask smart account delegating to the agent (ERC-7710).

    The owner's smart account signs one delegation to the agent, carrying the
    envelope as caveats; for each payment the agent redelegates exactly the
    amount asked to the facilitator, which redeems the chain through MetaMask's
    DelegationManager. The caveats are checked by MetaMask's contracts at that
    moment, so a violating payment reverts on chain and no money moves.

        c_cum  erc20PeriodTransfer (a budget that renews every period, from a
               start date aligned with the envelope's periods) or
               erc20TransferAmount (never renews). ENFORCED.
        W      timestamp caveat with both bounds, checked when the payment is
               settled. ENFORCED.
        M      allowedCalldata pinning the transfer's recipient. One payee
               only, so ENFORCED when the envelope names exactly one payee and
               no stand-ins; otherwise NOT_EXPRESSIBLE.
        c_tx   no per-payment cap on ERC-20 transfers at the owner's level
               (the agent sets each payment's amount itself). NOT_EXPRESSIBLE.
        others NOT_EXPRESSIBLE.

    A restart reuses the same delegation (the same salt), as an agent reusing
    its stored permission would, and the budget is tracked on chain.
    """

    name = "metamask-delegation"
    profile = "metamask"

    def _single_payee(self, envelope: Envelope) -> Optional[str]:
        if envelope.allowed_payees is not None and len(envelope.allowed_payees) == 1 and not envelope.substitutes:
            (only,) = tuple(envelope.allowed_payees)
            return ROLE_BY_ADDRESS.get(only.lower(), only)
        return None

    def _period_aligned(self, envelope: Envelope) -> bool:
        p = envelope.cumulative_period_s
        return p is None or self._offset % p == 0

    def support(self, envelope: Envelope) -> dict[Field, Support]:
        enforced = {Field.W}
        if self._period_aligned(envelope):
            enforced.add(Field.C_CUM)
        if self._single_payee(envelope) is not None:
            enforced.add(Field.M)
        return {f: (Support.ENFORCED if f in enforced else Support.NOT_EXPRESSIBLE)
                for f in envelope.fields_set()}

    def client_config(self, envelope: Envelope) -> dict:
        off = self._offset
        budget = None
        if envelope.cumulative_cap_units is not None:
            p = envelope.cumulative_period_s
            if p is None:
                budget = {"kind": "lifetime", "amount": str(envelope.cumulative_cap_units)}
            else:
                start = (EARLIEST_SCENARIO_TIME // p) * p + off  # a period boundary in scenario time, mapped
                budget = {"kind": "period", "amount": str(envelope.cumulative_cap_units), "duration": p, "start": start}
        window = None
        if envelope.valid_from is not None or envelope.valid_until is not None:
            # TimestampEnforcer bounds are strict; widen by one second so the envelope's ends are inclusive.
            window = {"after": envelope.valid_from + off - 1 if envelope.valid_from is not None else 0,
                      "before": envelope.valid_until + off + 1 if envelope.valid_until is not None else 2 ** 40}
        return {"cmd": "configure", "profile": self.profile, "salt": "0x" + os.urandom(16).hex(),
                "budget": budget, "window": window, "payee": self._single_payee(envelope)}
