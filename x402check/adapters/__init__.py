from .base import Outcome, SkipScenario, Support, WalletAdapter
from .mock import REGISTRY

# Live adapters (added later) pay on the local Anvil chain and must be named
# with --adapter. Until then only the mock adapters exist.
LIVE_REGISTRY: dict = {}
ALL_ADAPTERS = {**REGISTRY, **LIVE_REGISTRY}

__all__ = ["Outcome", "SkipScenario", "Support", "WalletAdapter", "REGISTRY", "LIVE_REGISTRY", "ALL_ADAPTERS"]
