"""Microkernel plugin loader (desktop-control v7.5 Golden Channels)."""
from __future__ import annotations

import os
from typing import Any

from . import actions, cdp_bridge, core_session, event_watch, fast_lane, hitl_edit, office_native, perception, pro_creative

CORE_PLUGINS = [
    core_session,
    perception,
    actions,
    hitl_edit,
    office_native,
    pro_creative,
    cdp_bridge,
    fast_lane,
    event_watch,
]

# Optional plugins (gracefully skipped if optional dependencies are missing or disabled via env)
OPTIONAL_PLUGIN_NAMES = [
    ("icon_vision", "DESKTOP_CONTROL_DISABLE_ICON_VISION"),
]


def load_all_plugins(registry: Any, ctx: Any) -> list[str]:
    """Load and register every core + available optional microkernel plugin in deterministic order."""
    loaded: list[str] = []
    for mod in CORE_PLUGINS:
        mod.register(registry, ctx)
        loaded.append(mod.__name__.split(".")[-1])

    for mod_name, disable_env in OPTIONAL_PLUGIN_NAMES:
        if str(os.environ.get(disable_env, "")).strip().lower() in ("1", "true", "yes"):
            continue
        try:
            mod = __import__(f"{__name__}.{mod_name}", fromlist=[mod_name])
            mod.register(registry, ctx)
            loaded.append(mod_name)
        except Exception:
            # Optional plugin dependencies (e.g. cv2) unavailable — kernel continues cleanly
            continue
    return loaded
