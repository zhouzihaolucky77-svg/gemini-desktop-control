#!/usr/bin/env python3
"""Unified ElementIR & WindowSnapshotIR intermediate representation (desktop-control v7.0).

Every perception backend (UIA, WinRT OCR, Set-of-Mark, MSAA, Tier-0 COM, Edit Engine)
emits the exact same strongly-typed `ElementIR` schema so downstream planners,
meta-routers, privacy filters, and verification loops never depend on backend-specific dicts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import time
from typing import Any, Literal, Optional

ElementSource = Literal["uia", "winrt_ocr", "som", "msaa", "com", "cdp", "icon_cv", "icon_onnx", "hybrid"]


def make_stable_id(role: str, automation_id: str, name: str, rel_cx: float, rel_cy: float) -> str:
    """Compute cross-frame stable 8-hex fingerprint resilient to window moves and minor reflows."""
    q_x = int(round(rel_cx * 20))
    q_y = int(round(rel_cy * 20))
    raw = f"{role}|{automation_id}|{(name or '')[:32]}|{q_x},{q_y}"
    return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:8]


@dataclass
class ElementIR:
    """Canonical UI element intermediate representation shared across all v7.0 plugins."""

    ref: str
    stable_id: str
    source: str
    role: str
    name: str
    rect: list[int]
    center: list[int]
    hwnd: int = 0
    automation_id: str = ""
    patterns: list[str] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    redacted: bool = False
    privacy_tags: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    # Non-serialized live handle (kept out of to_dict())
    _ctrl: Any = field(default=None, repr=False, compare=False)

    @property
    def type(self) -> str:
        """Backward-compatible alias for `role`."""
        return self.role

    def to_dict(self, include_ctrl: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            "ref": self.ref,
            "stable_id": self.stable_id,
            "source": self.source,
            "role": self.role,
            "type": self.role,  # backward-compatible field for v5/v6 consumers
            "name": self.name,
            "automation_id": self.automation_id,
            "patterns": list(self.patterns),
            "state": dict(self.state),
            "rect": list(self.rect),
            "center": list(self.center),
            "hwnd": int(self.hwnd),
            "confidence": round(float(self.confidence), 3),
        }
        if self.redacted:
            d["redacted"] = True
        if self.privacy_tags:
            d["privacy_tags"] = list(self.privacy_tags)
        if self.extra:
            d["extra"] = dict(self.extra)
        if include_ctrl:
            d["_ctrl"] = self._ctrl
        return d

    def to_markdown(self) -> str:
        st = self.state or {}
        st_parts: list[str] = []
        if "value" in st and st["value"] != "":
            st_parts.append(f'val="{str(st["value"])[:36]}"')
        if "toggle" in st:
            st_parts.append(f"toggle={st['toggle']}")
        if st.get("selected"):
            st_parts.append("selected")
        if "expanded" in st and st["expanded"] != "leaf":
            st_parts.append(str(st["expanded"]))
        if "range" in st:
            r = st["range"]
            st_parts.append(f"range={r[1]:.1f}[{r[0]:.0f}..{r[2]:.0f}]")
        if self.redacted:
            st_parts.append("REDACTED")

        meta = ",".join(self.patterns + st_parts) if (self.patterns or st_parts) else self.source
        cx, cy = self.center
        nm = self.name or "(unnamed)"
        return f'- [{self.ref}] {self.role} "{nm}" ({meta}) @({cx},{cy})'

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ElementIR":
        role = str(raw.get("role") or raw.get("type") or "Unknown")
        rect = [int(v) for v in (raw.get("rect") or [0, 0, 0, 0])[:4]]
        center = [int(v) for v in (raw.get("center") or [int((rect[0] + rect[2]) / 2), int((rect[1] + rect[3]) / 2)])[:2]]
        return cls(
            ref=str(raw.get("ref") or ""),
            stable_id=str(raw.get("stable_id") or ""),
            source=str(raw.get("source") or "uia"),
            role=role,
            name=str(raw.get("name") or ""),
            rect=rect,
            center=center,
            hwnd=int(raw.get("hwnd") or 0),
            automation_id=str(raw.get("automation_id") or ""),
            patterns=list(raw.get("patterns") or []),
            state=dict(raw.get("state") or {}),
            confidence=float(raw.get("confidence", 1.0)),
            redacted=bool(raw.get("redacted", False)),
            privacy_tags=list(raw.get("privacy_tags") or []),
            extra=dict(raw.get("extra") or {}),
            _ctrl=raw.get("_ctrl"),
        )


@dataclass
class WindowSnapshotIR:
    """Canonical snapshot of a captured window containing unified `ElementIR` entries."""

    hwnd: int
    title: str
    class_name: str = ""
    process_name: str = ""
    window_rect: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    capture_mode: str = ""
    screenshot_path: str = ""
    ts: float = field(default_factory=time.time)
    state_hash: str = ""
    elements: list[ElementIR] = field(default_factory=list)
    status_texts: list[dict[str, Any]] = field(default_factory=list)
    delta: dict[str, Any] = field(default_factory=dict)
    privacy_blocked: bool = False
    privacy_reason: str = ""
    redacted_count: int = 0
    masked_pixel_regions: int = 0

    def by_ref(self) -> dict[str, ElementIR]:
        return {e.ref: e for e in self.elements if e.ref}

    def by_stable_id(self) -> dict[str, ElementIR]:
        return {e.stable_id: e for e in self.elements if e.stable_id}

    def compute_state_hash(self) -> str:
        parts = []
        for e in self.elements:
            st = e.state or {}
            parts.append(
                f"{e.stable_id}:{e.name}:{st.get('value', '')}:{st.get('toggle', '')}:"
                f"{st.get('selected', '')}:{st.get('expanded', '')}:{st.get('range', '')}"
            )
        status_sig = "|".join(f"{s.get('automation_id', '')}={s.get('text', '')}" for s in self.status_texts)
        self.state_hash = hashlib.sha1(("\n".join(parts) + "\n" + status_sig).encode("utf-8", errors="ignore")).hexdigest()[:12]
        return self.state_hash

    def to_markdown(self, only_refs: Optional[set[str]] = None) -> str:
        lines: list[str] = []
        if only_refs is None:
            for s in self.status_texts[:8]:
                lines.append(f'- [status:{s.get("automation_id", "")}] "{s.get("text", "")}"')
            lines.extend(e.to_markdown() for e in self.elements)
        else:
            lines.extend(e.to_markdown() for e in self.elements if e.ref in only_refs)
            for sc in (self.delta.get("status_changed") or []):
                lines.append(f'- [status:{sc["automation_id"]}] "{sc["before"]}" -> "{sc["after"]}"')
            if not lines:
                lines.append("(no semantic UI change since previous snapshot)")
        return "\n".join(lines)
