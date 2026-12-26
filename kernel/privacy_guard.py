#!/usr/bin/env python3
"""Capture-Layer Privacy Blacklist & Redaction Engine (desktop-control v7.0).

Pushes security & privacy enforcement all the way down into the capture layer BEFORE
any screenshot pixels, UIA control values, OCR strings, or clipboard contents ever reach
temporary files or the LLM context:
  1. Hard OS/Security/Vault Process & Title Blacklist (cannot be disabled):
     - UAC / Windows Security / Credential UI Broker
     - Password managers (1Password, KeePass, Bitwarden, LastPass, Enpass, Dashlane, etc.)
     - Crypto hardware/browser wallets & private key viewers (MetaMask, Phantom, Ledger, Trezor)
     - Payment/Banking checkout dialogs
  2. User-Extensible Custom Blacklist (`~/.gemini/desktop_control_privacy.json`)
  3. Capture-Layer Pixel Redaction (`mask_sensitive_regions`):
     - Physically blurs and overlays `PRIVACY MASKED` shields over UIA password fields (`IsPassword`)
       and OTP/token/secret boxes directly on captured PIL images BEFORE writing to disk.
  4. Single-Source-of-Truth Text Redaction (`redact_text`):
     - Masks API keys (`sk-`, `brz_`, `ghp_`, `github_pat_`, `AKIA`, `AIza`, `Bearer ...`),
       PEM private keys, password/secret assignments, Chinese mobile numbers, 18-digit ID cards,
       and 16-19 digit bank/card numbers across UIA, OCR, clipboard, and HITL previews.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import ctypes
from ctypes import wintypes
import json
import os
import re
import time
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFilter
import win32gui
import win32process

POLICY_FILE = os.path.join(os.path.expanduser("~"), ".gemini", "desktop_control_privacy.json")

# Immutable hard-blocked processes (OS credential/UAC + dedicated password vaults + crypto wallets)
HARD_BLOCKED_PROCESSES = (
    "consent.exe",
    "credentialuibroker.exe",
    "secHealthUI.exe".lower(),
    "1password.exe",
    "keepass.exe",
    "keepassxc.exe",
    "bitwarden.exe",
    "lastpass.exe",
    "enpass.exe",
    "dashlane.exe",
    "roboform.exe",
    "nordpass.exe",
    "ledger live.exe",
    "trezor-suite.exe",
)

# Immutable hard-blocked title keywords (case-insensitive substring match; browser-safe so dev tabs like
# "Git Credential Manager - Authentication Succeeded" are NOT falsely blocked)
HARD_BLOCKED_TITLE_KEYWORDS = (
    "用户帐户控制",
    "user account control",
    "windows 安全中心",
    "windows security",
    "windows credential manager",
    "凭据管理器",
    "密码管理器",
    "1password -",
    "keepassxc",
    "keepass -",
    "bitwarden web vault",
    "bitwarden -",
    "支付宝收银台",
    "微信支付",
    "网银支付",
    "stripe checkout",
    "银行卡支付",
    "助记词",
    "私钥导出",
    "metamask notification",
    "metamask -",
    "ledger live",
)

# Exact standalone window titles that are always hard-blocked (e.g. English Windows Control Panel applet)
HARD_BLOCKED_EXACT_TITLES = (
    "credential manager",
    "1password",
    "keepass",
    "bitwarden",
    "metamask",
)

# Sensitive UI control hints -> trigger capture-layer pixel masking + value redaction
_SENSITIVE_CONTROL_RE = re.compile(
    r"(password|passwd|pwd|passcode|pin\s*code|secret|api[_\s-]?key|access[_\s-]?token|otp|totp|2fa|"
    r"密码|口令|密钥|验证码|动态码|支付密码|安全码|私钥|助记词|卡号|cvv)",
    re.I,
)

# Text redaction patterns (order matters: more specific first)
_TEXT_REDACTION_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "private_key",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]{10,4000}?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[REDACTED:PRIVATE_KEY]",
    ),
    (
        "api_key",
        re.compile(r"\b(sk-api-|sk-ant-|sk-proj-|sk-|brz_|ghp_|gho_|github_pat_|AKIA|AIza)([A-Za-z0-9_-]{3})[A-Za-z0-9_-]{6,}([A-Za-z0-9_-]{3})\b"),
        r"\1\2••••\3",
    ),
    (
        "bearer_token",
        re.compile(r"(Bearer\s+)([A-Za-z0-9._-]{4})[A-Za-z0-9._-]{8,}([A-Za-z0-9._-]{3})", re.I),
        r"\1\2••••\3",
    ),
    (
        "kv_secret",
        re.compile(r"(密码|口令|password|passwd|secret|api[_-]?key|access[_-]?token|app[_-]?secret|私钥|助记词)(\s*[:：=]\s*)(['\"]?)(\S{2})\S{2,}(\S{2})\3", re.I),
        r"\1\2\3\4••••\5\3",
    ),
    (
        "cn_id_card",
        re.compile(r"(?<!\d)(\d{4})\d{10}(\d{3}[\dXx])(?!\d)"),
        r"\1••••••••••\2",
    ),
    (
        "bank_card",
        re.compile(r"(?<!\d)(\d{4})[\s-]?\d{4}[\s-]?\d{4}[\s-]?(\d{4,7})(?!\d)"),
        r"\1 •••• •••• \2",
    ),
    (
        "cn_mobile",
        re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)"),
        r"\1••••\2",
    ),
]


@dataclass
class PrivacyVerdict:
    blocked: bool
    reason: str = ""
    rule_type: str = ""
    matched_rule: str = ""
    process_name: str = ""
    title: str = ""
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "blocked": self.blocked,
            "reason": self.reason,
            "rule_type": self.rule_type,
            "matched_rule": self.matched_rule,
            "process_name": self.process_name,
            "title": self.title,
            "tags": list(self.tags),
        }


_POLICY_CACHE_SIG: Optional[tuple[bool, int, int]] = None
_POLICY_CACHE_DATA: Optional[dict[str, Any]] = None


def _default_user_policy() -> dict[str, Any]:
    return {
        "enabled": True,
        "redact_text_on_capture": True,
        "mask_password_pixels": True,
        "block_incognito": False,
        "custom_blocked_processes": [],
        "custom_blocked_titles": [],
    }


def _clone_policy(cfg: dict[str, Any]) -> dict[str, Any]:
    out = dict(cfg)
    out["custom_blocked_processes"] = list(cfg.get("custom_blocked_processes") or [])
    out["custom_blocked_titles"] = list(cfg.get("custom_blocked_titles") or [])
    return out


def _load_user_policy() -> dict[str, Any]:
    global _POLICY_CACHE_SIG, _POLICY_CACHE_DATA
    try:
        if os.path.exists(POLICY_FILE):
            st = os.stat(POLICY_FILE)
            sig = (True, int(st.st_mtime_ns), int(st.st_size))
        else:
            sig = (False, 0, 0)
    except OSError:
        sig = (False, 0, 0)

    if _POLICY_CACHE_DATA is not None and _POLICY_CACHE_SIG == sig:
        return _clone_policy(_POLICY_CACHE_DATA)

    cfg = _default_user_policy()
    if sig[0]:
        try:
            with open(POLICY_FILE, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass
    _POLICY_CACHE_SIG = sig
    _POLICY_CACHE_DATA = _clone_policy(cfg)
    return _clone_policy(cfg)


def _save_user_policy(cfg: dict[str, Any]) -> None:
    global _POLICY_CACHE_SIG, _POLICY_CACHE_DATA
    try:
        os.makedirs(os.path.dirname(POLICY_FILE), exist_ok=True)
        tmp = f"{POLICY_FILE}.{os.getpid()}.{id(cfg) & 0xFFFF:04x}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, POLICY_FILE)
        _POLICY_CACHE_SIG = None
        _POLICY_CACHE_DATA = None
    except Exception:
        pass


def get_privacy_policy() -> dict[str, Any]:
    u = _load_user_policy()
    return {
        "policy_file": POLICY_FILE,
        "hard_blocked_processes": list(HARD_BLOCKED_PROCESSES),
        "hard_blocked_title_keywords": list(HARD_BLOCKED_TITLE_KEYWORDS),
        "custom_blocked_processes": list(u.get("custom_blocked_processes") or []),
        "custom_blocked_titles": list(u.get("custom_blocked_titles") or []),
        "redact_text_on_capture": bool(u.get("redact_text_on_capture", True)),
        "mask_password_pixels": bool(u.get("mask_password_pixels", True)),
        "block_incognito": bool(u.get("block_incognito", False)),
    }


def update_privacy_policy(
    action: str,
    rule_kind: str = "title",
    value: str = "",
    block_incognito: Optional[bool] = None,
) -> dict[str, Any]:
    """Safely manage custom capture-layer blacklist rules (hard OS/vault protections remain immutable)."""
    cfg = _load_user_policy()
    act = (action or "status").strip().lower()
    if block_incognito is not None:
        cfg["block_incognito"] = bool(block_incognito)

    key = "custom_blocked_processes" if (rule_kind or "").lower() in ("process", "proc", "exe") else "custom_blocked_titles"
    items: list[str] = [str(x).strip() for x in (cfg.get(key) or []) if str(x).strip()]
    val = (value or "").strip()

    if act == "add_rule" and val:
        if val.lower() not in [x.lower() for x in items]:
            items.append(val)
        cfg[key] = items
        _save_user_policy(cfg)
    elif act == "remove_rule" and val:
        cfg[key] = [x for x in items if x.lower() != val.lower()]
        _save_user_policy(cfg)
    elif block_incognito is not None:
        _save_user_policy(cfg)

    return {"ok": True, "policy": get_privacy_policy()}


_PROC_CACHE: dict[int, tuple[str, float]] = {}
_PROC_CACHE_TTL = 5.0


def get_process_name(hwnd: int) -> str:
    """Resolve executable basename (e.g. 'notepad.exe') for a Win32 HWND with a 5s bounded TTL cache."""
    if not hwnd:
        return ""
    h_int = int(hwnd)
    now = time.monotonic()
    hit = _PROC_CACHE.get(h_int)
    if hit is not None and (now - hit[1]) < _PROC_CACHE_TTL:
        return hit[0]

    result = ""
    try:
        _, pid = win32process.GetWindowThreadProcessId(h_int)
        if pid:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32 = ctypes.windll.kernel32
            hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if hproc:
                try:
                    buf = ctypes.create_unicode_buffer(512)
                    size = wintypes.DWORD(512)
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                        result = os.path.basename(buf.value).lower()
                finally:
                    kernel32.CloseHandle(hproc)
    except Exception:
        pass

    if len(_PROC_CACHE) > 256:
        cutoff = now - _PROC_CACHE_TTL
        for k in [k for k, v in _PROC_CACHE.items() if v[1] < cutoff]:
            _PROC_CACHE.pop(k, None)
        if len(_PROC_CACHE) > 256:
            _PROC_CACHE.clear()
    _PROC_CACHE[h_int] = (result, now)
    return result


def check_window_privacy(hwnd: int = 0, title: str = "", process_name: str = "") -> PrivacyVerdict:
    """Evaluate capture-layer privacy blacklist for a window BEFORE capturing pixels or reading UIA."""
    if hwnd and not title:
        try:
            title = win32gui.GetWindowText(int(hwnd)) or ""
        except Exception:
            title = ""
    if hwnd and not process_name:
        process_name = get_process_name(int(hwnd))

    proc_l = (process_name or "").strip().lower()
    title_l = (title or "").strip().lower()

    # 1. Immutable hard process blacklist
    if proc_l and proc_l in HARD_BLOCKED_PROCESSES:
        return PrivacyVerdict(
            blocked=True,
            reason=f"Capture blocked by hard privacy blacklist (protected process: {proc_l})",
            rule_type="hard_process",
            matched_rule=proc_l,
            process_name=proc_l,
            title=title,
            tags=["hard_blacklist", "protected_process"],
        )

    # 2. Immutable hard title keyword / exact-title blacklist
    if title_l and title_l in HARD_BLOCKED_EXACT_TITLES:
        return PrivacyVerdict(
            blocked=True,
            reason=f"Capture blocked by hard privacy blacklist (protected window title: '{title}')",
            rule_type="hard_title_exact",
            matched_rule=title_l,
            process_name=proc_l,
            title=title,
            tags=["hard_blacklist", "sensitive_window"],
        )

    for kw in HARD_BLOCKED_TITLE_KEYWORDS:
        if kw in title_l:
            return PrivacyVerdict(
                blocked=True,
                reason=f"Capture blocked by hard privacy blacklist (protected window title keyword: '{kw}')",
                rule_type="hard_title",
                matched_rule=kw,
                process_name=proc_l,
                title=title,
                tags=["hard_blacklist", "sensitive_window"],
            )

    # 3. User-defined rules
    cfg = _load_user_policy()
    if cfg.get("block_incognito"):
        for kw in ("inprivate", "incognito", "无痕", "隐私窗口"):
            if kw in title_l:
                return PrivacyVerdict(
                    blocked=True,
                    reason=f"Capture blocked by user privacy policy (private browsing: '{kw}')",
                    rule_type="incognito",
                    matched_rule=kw,
                    process_name=proc_l,
                    title=title,
                    tags=["user_blacklist", "incognito"],
                )

    for p in (cfg.get("custom_blocked_processes") or []):
        pl = str(p).strip().lower()
        if pl and (proc_l == pl or proc_l == f"{pl}.exe"):
            return PrivacyVerdict(
                blocked=True,
                reason=f"Capture blocked by user privacy blacklist (process: {pl})",
                rule_type="custom_process",
                matched_rule=pl,
                process_name=proc_l,
                title=title,
                tags=["user_blacklist"],
            )

    for kw in (cfg.get("custom_blocked_titles") or []):
        kl = str(kw).strip().lower()
        if kl and kl in title_l:
            return PrivacyVerdict(
                blocked=True,
                reason=f"Capture blocked by user privacy blacklist (title keyword: '{kw}')",
                rule_type="custom_title",
                matched_rule=kw,
                process_name=proc_l,
                title=title,
                tags=["user_blacklist"],
            )

    return PrivacyVerdict(blocked=False, process_name=proc_l, title=title)


def redact_text(text: str, max_len: int = 0) -> tuple[str, list[str]]:
    """Redact secrets, tokens, passwords, phone/ID/bank numbers. Returns (sanitized_text, hit_tags)."""
    if not text:
        return "", []
    s = str(text)
    tags: list[str] = []
    for tag, pat, repl in _TEXT_REDACTION_RULES:
        new_s, n = pat.subn(repl, s)
        if n > 0:
            s = new_s
            if tag not in tags:
                tags.append(tag)
    if max_len > 0 and len(s) > max_len:
        s = s[:max_len] + "…"
    return s, tags


def is_sensitive_control(
    ctrl: Any = None,
    name: str = "",
    automation_id: str = "",
    role: str = "",
    rect: Optional[list[int] | tuple[int, int, int, int]] = None,
) -> tuple[bool, list[str]]:
    """Detect whether a UIA control is a password / OTP / secret input box that must be redacted at capture time.

    - Real UIA `IsPassword=True` controls are ALWAYS flagged regardless of size.
    - Heuristic keyword matching only flags compact single-line inputs (`Edit`/`ComboBox`, height <= 96px)
      so large multi-line `Document`/code editors (e.g. Notepad editing `password_notes.txt`) are NOT
      wholly blanked out; their text is redacted inline via `redact_text()` instead.
    """
    tags: list[str] = []
    if ctrl is not None:
        try:
            if bool(getattr(ctrl, "IsPassword", False)):
                tags.append("uia_password")
        except Exception:
            pass

    role_norm = (role or "").replace("Control", "")
    # Multi-line Document panes are editors, not single password fields (inline redact_text handles secrets inside)
    is_compact_input = role_norm in ("Edit", "ComboBox", "")
    if is_compact_input:
        ctrl_h = 0
        if rect is not None and len(rect) >= 4:
            ctrl_h = int(rect[3]) - int(rect[1])
        elif ctrl is not None:
            try:
                br = ctrl.BoundingRectangle
                ctrl_h = int(br.bottom - br.top)
            except Exception:
                ctrl_h = 0
        if ctrl_h > 96:
            is_compact_input = False

    probe = f"{name} {automation_id}".strip()
    if is_compact_input and probe and _SENSITIVE_CONTROL_RE.search(probe):
        tags.append("sensitive_field")
    return bool(tags), tags


def mask_sensitive_regions(
    img: Optional[Image.Image],
    win_rect: tuple[int, int, int, int] | list[int],
    regions: list[list[int] | tuple[int, int, int, int]],
) -> tuple[Optional[Image.Image], int]:
    """Physically blur & shield sensitive screen rectangles on a PIL Image BEFORE saving to disk."""
    if img is None or not regions:
        return img, 0
    cfg = _load_user_policy()
    if not cfg.get("mask_password_pixels", True):
        return img, 0

    wl, wt = int(win_rect[0]), int(win_rect[1])
    out = img.copy().convert("RGBA")
    draw = ImageDraw.Draw(out)
    masked = 0
    for r in regions:
        if not r or len(r) < 4:
            continue
        x1 = max(0, int(r[0]) - wl - 2)
        y1 = max(0, int(r[1]) - wt - 2)
        x2 = min(out.width, int(r[2]) - wl + 2)
        y2 = min(out.height, int(r[3]) - wt + 2)
        if (x2 - x1) < 8 or (y2 - y1) < 8:
            continue
        crop = out.crop((x1, y1, x2, y2)).filter(ImageFilter.GaussianBlur(radius=14))
        out.paste(crop, (x1, y1))
        draw.rounded_rectangle(
            [x1, y1, x2, y2],
            radius=6,
            fill=(15, 23, 42, 220),
            outline=(244, 63, 94, 240),
            width=2,
        )
        if (x2 - x1) >= 72 and (y2 - y1) >= 18:
            draw.text((x1 + 8, y1 + max(2, (y2 - y1 - 12) // 2)), "PRIVACY MASKED", fill=(254, 205, 211, 255))
        masked += 1

    return out.convert("RGB"), masked
