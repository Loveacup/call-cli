"""Backend seam contract: the settlement type and the selection rejection.

Backends import these from this leaf module instead of from the routing table, so a
backend never has to depend on the module that instantiates it.
"""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class TurnResult:
    state: str
    exit_code: int | None
    stop_reason: str | None
    note: str | None = None


class ModelSelectionError(ValueError):
    """Public start rejection containing only fixed selection guidance."""
