"""Explicit registry for current v2 projection strategies."""

from __future__ import annotations

from ..errors import InvalidContractError
from .contextual_resources import ContextualResourcesStrategy
from .indexed_bundle import IndexedBundleStrategy
from .minimal_contract import MinimalContractStrategy
from .simplified_documents import SimplifiedDocumentsStrategy

DEFAULT_PROJECTION_STRATEGY_ID = "indexed_bundle"

_STRATEGIES = {
    strategy.strategy_id: strategy
    for strategy in (
        MinimalContractStrategy(),
        IndexedBundleStrategy(),
        ContextualResourcesStrategy(),
        SimplifiedDocumentsStrategy(),
    )
}


def get_projection_strategy(strategy_id: str):
    normalized = str(strategy_id or "").strip()
    strategy = _STRATEGIES.get(normalized)
    if strategy is None:
        raise InvalidContractError(
            f"unknown Agent Handoff projection strategy: {normalized}"
        )
    return strategy


def projection_strategy_ids() -> tuple[str, ...]:
    return tuple(_STRATEGIES)
