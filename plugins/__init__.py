"""Microkernel plugin loader (desktop-control v7.0)."""
from __future__ import annotations

from typing import Any

from . import actions, core_session, hitl_edit, office_native, perception, pro_creative

PLUGIN_MODULES = [
    core_session,
    perception,
    actions,
    hitl_edit,
    office_native,
    pro_creative,
]


def load_all_plugins(registry: Any, ctx: Any) -> list[str]:
    """Load and register every microkernel plugin in deterministic order."""
    loaded: list[str] = []
    for mod in PLUGIN_MODULES:
        mod.register(registry, ctx)
        loaded.append(mod.__name__.split(".")[-1])
    return loaded
