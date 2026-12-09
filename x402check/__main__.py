"""Command line: python -m x402check [--adapter NAME ...] [--json PATH]

With no --adapter, runs the mock adapters only. Live adapters need the local
network running and must be named explicitly.
"""

from __future__ import annotations

import argparse
import sys

from .adapters import ALL_ADAPTERS, REGISTRY, LocalnetError
from .runner import run_suite
from .scenarios import default_suite
from .scorecard import markdown, to_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="x402check",
                                     description="Score x402 payment tools against agent spending envelopes.")
    parser.add_argument("--adapter", action="append", choices=sorted(ALL_ADAPTERS),
                        help="adapter to run (repeatable); default runs the mock adapters")
    parser.add_argument("--json", metavar="PATH", help="also write full results as JSON")
    args = parser.parse_args(argv)

    names = args.adapter or list(REGISTRY)
    suite = default_suite()
    try:
        results = {name: run_suite(ALL_ADAPTERS[name](), suite) for name in names}
    except LocalnetError as e:
        print(f"x402check: {e}", file=sys.stderr)
        return 2

    print(markdown(results))
    if any(ALL_ADAPTERS[n].is_mock for n in names):
        print("\nMock adapters validate the suite only; they do not describe any real product.")
    if not all(ALL_ADAPTERS[n].is_mock for n in names):
        print("\nLive adapters paid real (test) USDC on a local Anvil chain. Scenario times are simulated; "
              "the x402 clients tested here have no time-based limits, so they do not use them.")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            fh.write(to_json(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
