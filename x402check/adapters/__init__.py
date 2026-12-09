from .base import Outcome, SkipScenario, Support, WalletAdapter
from .mock import REGISTRY
from .x402live import (CdpSpendControlsAdapter, LocalnetError, MetaMaskDelegationAdapter, X402NoPolicyAdapter,
                       X402SpendControlsAdapter)

# Live adapters pay on the local x402 network (localnet/) and must be named
# with --adapter.
LIVE_REGISTRY = {cls.name: cls for cls in (X402NoPolicyAdapter, X402SpendControlsAdapter,
                                             CdpSpendControlsAdapter, MetaMaskDelegationAdapter)}
ALL_ADAPTERS = {**REGISTRY, **LIVE_REGISTRY}

__all__ = ["Outcome", "SkipScenario", "Support", "WalletAdapter", "LocalnetError",
           "REGISTRY", "LIVE_REGISTRY", "ALL_ADAPTERS"]
