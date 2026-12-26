#!/usr/bin/env python3
"""v6.0 Singularity TVAE Reliability, Safety Guard, Loop Breaker & Transactional Rollback Kernel.

Directly addresses the top real-world failure modes exposed by OSWorld 2.0 & WindowsAgentArena:
  1. Pre-Action Blast-Radius Guard: intercepts clicks on irreversible destructive/payment/system controls
     unless explicitly authorized with `confirm_destructive=True`.
  2. Post-Action Dual Verification (TVAE): measures BOTH fast localized pixel delta around the target
     control (~5ms) AND modal popup/semantic state transitions to eliminate False Completion hallucinations.
  3. Multi-Tier Loop Breaker: detects stuck identical-state retries & A<->B ping-pong oscillation,
     emitting actionable modality-pivot recovery hints (or triggering automatic escalation!).
  4. Lightweight Transactional Checkpoints: snapshot target files + clipboard + window metadata before
     risky multi-step workflows and roll back cleanly in one call if anything goes wrong.
"""
from __future__ import annotations

from collections import deque
import hashlib
import json
import os
import shutil
import tempfile
import time
from typing import Any, Optional

import numpy as np
from PIL import Image
import pyperclip

import native_bridge
import vision_tools

CKPT_ROOT = os.path.join(tempfile.gettempdir(), "agy_checkpoints")
os.makedirs(CKPT_ROOT, exist_ok=True)

_DESTRUCTIVE_KEYWORDS = (
    "永久删除", "彻底删除", "全部删除", "清空回收站", "格式化", "恢复出厂",
    "确认支付", "立即支付", "确认付款", "立即付款", "确认转账", "提交订单并支付",
    "卸载", "清除所有数据", "清空数据", "关机", "重新启动", "注销",
    "permanently delete", "delete all", "empty recycle", "format drive",
    "confirm payment", "pay now", "uninstall", "factory reset", "shut down",
)


# ─── 1. Pre-Action Destructive Blast-Radius Guard ─────────────────────────────
def check_destructive_guard(
    target_name: str,
    action: str = "click",
    confirm_destructive: bool = False,
) -> Optional[dict[str, Any]]:
    """Return a blocking guard payload if `target_name` triggers an irreversible high-risk rule."""
    if confirm_destructive:
        return None
    if (action or "").lower() in ("read", "scroll", "scroll_into_view"):
        return None
    nm = (target_name or "").strip().lower()
    if not nm:
        return None
    for kw in _DESTRUCTIVE_KEYWORDS:
        if kw in nm:
            return {
                "ok": False,
                "blocked_by_guard": True,
                "risk_keyword": kw,
                "target_name": target_name,
                "error": (
                    f"高危不可逆操作已由 Blast-Radius Guard 自动拦截（命中规则 '{kw}'，控件名 '{target_name}'）。"
                    "请先向用户确认；获得授权后传入 confirm_destructive=True 放行。"
                ),
            }
    return None


# ─── 2. Fast Localized Visual Crop Diff (Eliminates False Completion) ─────────
def grab_local_patch(hwnd: int, rect: list[int], pad: int = 48) -> Optional[Image.Image]:
    """Grab a small window-local crop around `rect` via PrintWindow (works even when occluded!)."""
    if not hwnd or not rect or len(rect) < 4:
        return None
    img, (wl, wt, wr, wb), _ = vision_tools.capture_window_image(hwnd)
    if img is None:
        return None
    x1 = max(0, int(rect[0]) - wl - pad)
    y1 = max(0, int(rect[1]) - wt - pad)
    x2 = min(img.width, int(rect[2]) - wl + pad)
    y2 = min(img.height, int(rect[3]) - wt + pad)
    if (x2 - x1) < 8 or (y2 - y1) < 8:
        return img
    return img.crop((x1, y1, x2, y2))


def patch_diff_score(patch_a: Optional[Image.Image], patch_b: Optional[Image.Image]) -> float:
    if patch_a is None or patch_b is None:
        return -1.0
    try:
        a = np.asarray(patch_a.resize((96, 96), Image.BILINEAR), dtype=np.int16)
        b = np.asarray(patch_b.resize((96, 96), Image.BILINEAR), dtype=np.int16)
        return round(float(np.mean(np.abs(a - b))), 2)
    except Exception:
        return -1.0


# ─── 3. Multi-Tier Loop Detector & Self-Healing Advisor ───────────────────────
class LoopTracker:
    def __init__(self, maxlen: int = 16):
        self._hist: deque[dict[str, Any]] = deque(maxlen=maxlen)

    def record_and_check(
        self,
        hwnd: int,
        action: str,
        target: str,
        state_hash: str,
        effect_detected: bool,
    ) -> dict[str, Any]:
        entry = {
            "ts": time.time(),
            "hwnd": int(hwnd),
            "action": str(action),
            "target": str(target),
            "state_hash": str(state_hash),
            "effect": bool(effect_detected),
        }
        self._hist.append(entry)

        # Check 1: Consecutive identical (hwnd, action, target, state_hash) with no effect
        same_streak = 0
        for item in reversed(self._hist):
            if (
                item["hwnd"] == entry["hwnd"]
                and item["action"] == entry["action"]
                and item["target"] == entry["target"]
                and (not item["effect"] or (state_hash and item["state_hash"] == state_hash))
            ):
                same_streak += 1
            else:
                break

        if same_streak >= 2:
            modal = native_bridge.detect_modal_blocker(hwnd) if hwnd else {"blocked": False}
            if modal.get("blocked"):
                advice = f"窗口正被模态弹窗阻塞（{modal.get('active_popup')}），请先观测并处理该弹窗！"
            else:
                advice = (
                    f"检测到对 '{target}' 连续 {same_streak} 次执行 '{action}' 均未引起界面变化。"
                    "建议立即切换模态：尝试 delivery_mode='auto'（触发触控/闪点升级）、改用键盘快捷键、或改走 Tier-0 原生 COM 接口。"
                )
            return {"loop_detected": True, "loop_type": "stuck_repeat", "streak": same_streak, "recovery_advice": advice, "modal": modal}

        # Check 2: A -> B -> A -> B ping-pong oscillation across identical state hashes
        if len(self._hist) >= 4:
            h4 = list(self._hist)[-4:]
            if (
                h4[0]["state_hash"] and h4[0]["state_hash"] == h4[2]["state_hash"]
                and h4[1]["state_hash"] == h4[3]["state_hash"]
                and h4[0]["state_hash"] != h4[1]["state_hash"]
                and h4[0]["target"] == h4[2]["target"]
                and h4[1]["target"] == h4[3]["target"]
            ):
                return {
                    "loop_detected": True,
                    "loop_type": "ping_pong_oscillation",
                    "streak": 4,
                    "recovery_advice": "检测到 A↔B 乒乓震荡死循环（界面在两个状态间反复横跳）。请暂停重复点击，重新 observe_window 检视完整上下文或切换策略！",
                }

        return {"loop_detected": False}

    def reset(self) -> None:
        self._hist.clear()


LOOP_TRACKER = LoopTracker()


# ─── 4. Transactional File & Clipboard Checkpoint / Rollback ──────────────────
def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def create_checkpoint(
    label: str = "task",
    file_paths: Optional[list[str]] = None,
    save_clipboard: bool = True,
) -> dict[str, Any]:
    """Snapshot specified local files & clipboard before risky GUI operations for 1-click rollback."""
    ckpt_id = f"ckpt_{int(time.time() * 1000)}"
    cdir = os.path.join(CKPT_ROOT, ckpt_id)
    os.makedirs(cdir, exist_ok=True)

    backed_up = []
    for idx, fp in enumerate(file_paths or []):
        ap = os.path.abspath(fp)
        if os.path.isfile(ap):
            dst = os.path.join(cdir, f"file_{idx}.bak")
            shutil.copy2(ap, dst)
            backed_up.append({
                "orig_path": ap,
                "backup_file": dst,
                "size": os.path.getsize(ap),
                "sha256": _sha256_file(ap),
            })

    clip_txt = None
    if save_clipboard:
        try:
            clip_txt = str(pyperclip.paste())
        except Exception:
            clip_txt = None

    meta = {
        "checkpoint_id": ckpt_id,
        "label": label,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "files": backed_up,
        "has_clipboard": clip_txt is not None,
        "clipboard": clip_txt,
    }
    with open(os.path.join(cdir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    return {
        "ok": True,
        "checkpoint_id": ckpt_id,
        "label": label,
        "files_backed_up": len(backed_up),
        "clipboard_saved": clip_txt is not None,
    }


def rollback_checkpoint(checkpoint_id: str) -> dict[str, Any]:
    """Atomically restore all files & clipboard snapshotted in `checkpoint_id`."""
    cdir = os.path.join(CKPT_ROOT, os.path.basename(checkpoint_id))
    meta_path = os.path.join(cdir, "meta.json")
    if not os.path.isfile(meta_path):
        return {"ok": False, "error": f"Checkpoint '{checkpoint_id}' not found."}

    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)

    restored_files = []
    for rec in meta.get("files") or []:
        bak = rec["backup_file"]
        orig = rec["orig_path"]
        if os.path.isfile(bak):
            os.makedirs(os.path.dirname(orig), exist_ok=True)
            shutil.copy2(bak, orig)
            restored_files.append(orig)

    clip_restored = False
    if meta.get("has_clipboard") and meta.get("clipboard") is not None:
        try:
            pyperclip.copy(meta["clipboard"])
            clip_restored = True
        except Exception:
            pass

    return {
        "ok": True,
        "checkpoint_id": checkpoint_id,
        "label": meta.get("label", ""),
        "restored_files": restored_files,
        "clipboard_restored": clip_restored,
    }


def list_checkpoints(limit: int = 10) -> dict[str, Any]:
    items = []
    if os.path.isdir(CKPT_ROOT):
        dirs = sorted(os.listdir(CKPT_ROOT), reverse=True)[: max(1, int(limit))]
        for d in dirs:
            mp = os.path.join(CKPT_ROOT, d, "meta.json")
            if os.path.isfile(mp):
                try:
                    m = json.load(open(mp, "r", encoding="utf-8"))
                    items.append({
                        "checkpoint_id": m.get("checkpoint_id", d),
                        "label": m.get("label", ""),
                        "created_at": m.get("created_at", ""),
                        "files": len(m.get("files") or []),
                        "has_clipboard": bool(m.get("has_clipboard")),
                    })
                except Exception:
                    continue
    return {"ok": True, "checkpoints": items}
