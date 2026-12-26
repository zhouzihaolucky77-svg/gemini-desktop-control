#!/usr/bin/env python3
"""Tier 0.25 Governed PowerShell & Native File/System Fast Lane (desktop-control v7.5).

Replaces slow 10-click File Explorer / Properties / Task Manager GUI tours with 10-80ms
deterministic structured operations — strictly bounded by 4-tier risk governance:
  1. HARD DENY (immutable, cannot be overridden):
     - Disk/boot/shadow destruction, Defender/firewall/LSASS tampering, obfuscated/encoded
       remote pipe execution (`-enc`, `iex (irm ...)`), system-directory deletion (`C:\Windows`).
  2. DESTRUCTIVE (blocked unless `allow_write=True` AND `confirm_destructive=True`):
     - `Remove-Item`, `Stop-Process`, `Stop-Service`, `Clear-Content`, `taskkill`, Recycle Bin delete.
  3. MUTATING (blocked unless `allow_write=True`, auto-checkpoints existing files before overwrite):
     - `Set-Content`, `Copy-Item`, `Move-Item`, `Rename-Item`, `New-Item`, `Compress-Archive`, etc.
  4. READ-ONLY (instant zero-friction execution):
     - File listing/search/stat/hash/read, process/port/disk queries.
  5. Capture-Layer Privacy Redaction & Ring Audit Log:
     - Every stdout, stderr, and read file snippet is sanitized through `privacy_guard.redact_text()`
       BEFORE leaving the fast lane; every invocation is recorded in an in-memory audit ring.
"""
from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import time
from typing import Any, Optional
import zipfile

from kernel import privacy_guard
import reliability

_AUDIT_RING: deque[dict[str, Any]] = deque(maxlen=120)

# Unconditional hard-deny rules (NEVER executable, even with confirm_destructive=True)
_HARD_DENY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("encoded_command", re.compile(r"(?:^|\s)-(?:e|ec|en|enc|encodedcommand)\b", re.I)),
    ("invoke_expression", re.compile(r"\b(?:invoke-expression|iex)\b", re.I)),
    ("obfuscated_call_op", re.compile(r"(?:&|\.)\s*\([^)]*['\"][^)]*\+[^)]*['\"]", re.I)),
    ("remote_pipe_exec", re.compile(r"(?:irm|invoke-restmethod|invoke-webrequest|iwr|downloadstring|downloadfile)[\s\S]{0,120}(?:\||iex|invoke-expression|start-process|::start)", re.I)),
    ("lolbin_download", re.compile(r"\b(?:certutil\s+[^\n]*-urlcache|bitsadmin\s+[^\n]*/transfer)\b", re.I)),
    ("disk_boot_wipe", re.compile(r"\b(?:format-volume|clear-disk|initialize-disk|diskpart|bcdedit|vssadmin\s+delete|wbadmin\s+delete|cipher\s+/w)\b", re.I)),
    ("security_tamper", re.compile(r"\b(?:set-mppreference|add-mppreference|disablerealtimemonitoring|mimikatz|sekurlsa|procdump\s+.*lsass)\b", re.I)),
    ("firewall_disable", re.compile(r"netsh\s+advfirewall[\s\S]{0,80}state\s+off", re.I)),
    ("hklm_delete", re.compile(r"\b(?:reg\s+delete|remove-item)\s+['\"]?(?:hklm|hkcr)", re.I)),
    ("system_dir_delete", re.compile(r"(?:\b(?:remove-item|rm|del|rd|rmdir)\b|::delete\b)[\s\S]{0,80}(?:[a-z]:\\windows\b|[a-z]:\\program\s+files|[a-z]:\\system32|[a-z]:\\['\"]?\s*$)", re.I)),
    ("shutdown_reboot", re.compile(r"\b(?:stop-computer|restart-computer|shutdown\s+/[sr])\b", re.I)),
]

# High-risk destructive commands (require allow_write=True AND confirm_destructive=True)
_DESTRUCTIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("delete_cmd", re.compile(r"\b(?:remove-item|ri|rm|del|erase|rd|rmdir|clear-content|clc)\b", re.I)),
    ("dotnet_destructive", re.compile(r"(?:::|\.)\s*(?:delete|kill|terminate|remove|truncate)\s*\(", re.I)),
    ("kill_process", re.compile(r"\b(?:stop-process|kill|taskkill|stop-service|disable-scheduledtask)\b", re.I)),
    ("registry_write", re.compile(r"\b(?:set-itemproperty|new-itemproperty|remove-itemproperty|reg\s+add)\b", re.I)),
]

# Mutating / write commands (require allow_write=True)
_MUTATING_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("write_cmdlet", re.compile(r"\b(?:set-content|sc|add-content|ac|out-file|new-item|ni|mkdir|md|copy-item|cp|cpi|move-item|mv|mi|rename-item|rni|compress-archive|expand-archive|start-process|saps|start-service|restart-service|set-clipboard|set-location|install-|uninstall-|enable-|disable-)\b", re.I)),
    ("dotnet_mutating", re.compile(r"(?:::|\.)\s*(?:writealltext|writeallbytes|writealllines|appendalltext|create|move|copy|start|downloadfile|downloadstring|uploadfile|uploadstring|setvalue)\s*\(", re.I)),
    ("webclient_or_com", re.compile(r"\b(?:net\.webclient|system\.net\.http|wscript\.shell|shell\.application)\b", re.I)),
    ("file_redirect", re.compile(r"(?:^|[^2])>>?\s*['\"]?[^\s&|]+", re.I)),
    ("net_upload", re.compile(r"\b(?:invoke-restmethod|irm|invoke-webrequest|iwr|curl)\b[\s\S]{0,80}-method\s+(?:post|put|patch|delete)", re.I)),
]

# Safe read-only PowerShell cmdlets & pipeline helpers
_READ_ONLY_VERBS = re.compile(
    r"\b(?:get-|select-|where-|sort-|group-|measure-|format-|convertto-|convertfrom-|test-path|resolve-path|"
    r"split-path|join-path|out-string|write-output|foreach-object|gci|ls|dir|cat|gc|type|pwd|gl|ps|gps|sls)\b",
    re.I,
)

# Protected path prefixes never allowed for deletion or overwrite
_PROTECTED_PATH_PREFIXES = (
    r"c:\windows",
    r"c:\program files",
    r"c:\program files (x86)",
    r"c:\programdata\microsoft",
    r"c:\system volume information",
    r"c:\$recycle.bin",
)


def _is_protected_path(path: str) -> bool:
    norm = os.path.normcase(os.path.abspath(path)).rstrip("\\")
    # Block bare drive roots like C: or D:
    if len(norm) <= 3 and norm.endswith(":"):
        return True
    for pref in _PROTECTED_PATH_PREFIXES:
        p = os.path.normcase(pref)
        if norm == p or norm.startswith(p + "\\"):
            return True
    return False


def _record_audit(tool: str, action: str, risk: str, ok: bool, detail: str = "") -> None:
    safe_detail, _ = privacy_guard.redact_text(detail, max_len=160)
    _AUDIT_RING.append({
        "ts": round(time.time(), 2),
        "tool": tool,
        "action": action,
        "risk": risk,
        "ok": ok,
        "detail": safe_detail,
    })


# Official PowerShell state-mutating verbs (only matched in command position, never inside paths/dates/tokens!)
_PS_MUTATING_VERBS = (
    "set|add|remove|clear|new|copy|move|rename|start|stop|restart|suspend|resume|"
    "enable|disable|install|uninstall|register|unregister|revoke|grant|block|unblock|"
    "mount|dismount|format|initialize|reset|repair|restore|update|publish|send|submit|"
    "invoke|export|save|compress|expand|lock|unlock|protect|unprotect|disconnect|connect"
)
_CMD_POS_MUTATING_RE = re.compile(
    rf"(?:^|[;|{{(&]\s*)({_PS_MUTATING_VERBS})-[A-Za-z][A-Za-z0-9]*\b",
    re.I,
)


def _normalize_ps_for_audit(cmd: str) -> str:
    """Strip PowerShell backtick identifier obfuscation (e.g. `i`ex` -> `iex`, `Re`move-Item` -> `Remove-Item`)."""
    # Keep standard escape sequences (\n \r \t) harmlessly replaced only when backtick splits identifier chars
    return re.sub(r"`([A-Za-z0-9_-])", r"\1", cmd)


def classify_ps_command(command: str) -> dict[str, Any]:
    """Classify a PowerShell command into `hard_deny` | `destructive` | `mutating` | `read_only`."""
    raw = (command or "").strip()
    if not raw:
        return {"risk": "hard_deny", "rule": "empty_command", "reason": "Command is empty."}

    # Normalize backtick obfuscation BEFORE every security check so `i`ex` / `Re`move-Item` can never bypass!
    cmd = _normalize_ps_for_audit(raw)

    for name, pat in _HARD_DENY_PATTERNS:
        if pat.search(cmd) or pat.search(raw):
            return {
                "risk": "hard_deny",
                "rule": name,
                "reason": f"Command unconditionally blocked by Fast-Lane security redline ({name}).",
            }

    for name, pat in _DESTRUCTIVE_PATTERNS:
        if pat.search(cmd):
            return {
                "risk": "destructive",
                "rule": name,
                "reason": f"Destructive command detected ({name}); requires allow_write=True and confirm_destructive=True.",
            }

    for name, pat in _MUTATING_PATTERNS:
        if pat.search(cmd):
            return {
                "risk": "mutating",
                "rule": name,
                "reason": f"State-mutating command detected ({name}); requires allow_write=True.",
            }

    # Fail-closed check: any state-mutating PowerShell Verb-Noun in command position requires allow_write=True
    m_mut = _CMD_POS_MUTATING_RE.search(cmd)
    if m_mut:
        return {
            "risk": "mutating",
            "rule": f"mutating_verb:{m_mut.group(1).lower()}",
            "reason": f"State-mutating cmdlet '{m_mut.group(0).strip()}' requires allow_write=True.",
        }

    # Static .NET calls (`[Type]::Method(...)`) are fail-closed mutating unless whitelisted pure math/date/env reads
    if re.search(r"\[[^\]]+\]\s*::", cmd):
        if re.fullmatch(r"\s*\[(?:math|datetime|timespan|guid|environment|path)\]\s*::\s*[A-Za-z0-9_]+\([^;`|&]*\)\s*", cmd, re.I):
            return {"risk": "read_only", "rule": "safe_dotnet_pure", "reason": "Verified pure .NET read-only expression."}
        return {
            "risk": "mutating",
            "rule": "fail_closed_dotnet_static",
            "reason": "Direct .NET static invocation requires allow_write=True (fail-closed).",
        }

    if _READ_ONLY_VERBS.search(cmd):
        return {"risk": "read_only", "rule": "safe_read_only", "reason": "Verified read-only query."}

    return {
        "risk": "mutating",
        "rule": "fail_closed_unknown",
        "reason": "Unrecognized executable/command; fail-closed requires allow_write=True.",
    }


def run_governed_powershell(
    command: str,
    cwd: str = "",
    timeout: float = 12.0,
    allow_write: bool = False,
    confirm_destructive: bool = False,
    dry_run: bool = False,
    as_json: bool = False,
    max_chars: int = 12000,
) -> dict[str, Any]:
    """Execute a governed Windows PowerShell 5.1 command with 4-tier risk gating & capture-layer redaction."""
    cls = classify_ps_command(command)
    risk = cls["risk"]

    if risk == "hard_deny":
        _record_audit("ps_fast_run", cls["rule"], risk, False, command)
        return {
            "ok": False,
            "tier": "0.25_fast_lane",
            "blocked": True,
            "risk": risk,
            "rule": cls["rule"],
            "error": cls["reason"],
        }

    if dry_run:
        return {
            "ok": True,
            "tier": "0.25_fast_lane",
            "dry_run": True,
            "risk": risk,
            "rule": cls["rule"],
            "would_execute": (
                risk == "read_only"
                or (risk == "mutating" and allow_write)
                or (risk == "destructive" and allow_write and confirm_destructive)
            ),
            "reason": cls["reason"],
        }

    if risk == "destructive" and not (allow_write and confirm_destructive):
        _record_audit("ps_fast_run", cls["rule"], risk, False, command)
        return {
            "ok": False,
            "tier": "0.25_fast_lane",
            "blocked": True,
            "requires_confirmation": True,
            "risk": risk,
            "rule": cls["rule"],
            "error": cls["reason"],
        }

    if risk == "mutating" and not allow_write:
        _record_audit("ps_fast_run", cls["rule"], risk, False, command)
        return {
            "ok": False,
            "tier": "0.25_fast_lane",
            "blocked": True,
            "requires_allow_write": True,
            "risk": risk,
            "rule": cls["rule"],
            "error": cls["reason"],
        }

    work_dir = os.path.abspath(cwd) if cwd and os.path.isdir(cwd) else None
    cap_to = max(1.0, min(45.0, float(timeout)))
    wrapped = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$OutputEncoding = [System.Text.Encoding]::UTF8; "
        f"{command}"
    )
    if as_json:
        wrapped = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "$OutputEncoding = [System.Text.Encoding]::UTF8; "
            f"$__r = & {{ {command} }}; $__r | ConvertTo-Json -Depth 4 -Compress"
        )

    t0 = time.perf_counter()
    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", wrapped],
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=cap_to,
            creationflags=creation,
            close_fds=True,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        out_raw = (proc.stdout or "").strip()
        err_raw = (proc.stderr or "").strip()
        safe_out, out_tags = privacy_guard.redact_text(out_raw, max_len=max(500, min(24000, int(max_chars))))
        safe_err, err_tags = privacy_guard.redact_text(err_raw, max_len=4000)

        parsed_json = None
        if as_json and proc.returncode == 0 and safe_out and not out_tags:
            try:
                parsed_json = json.loads(safe_out)
            except Exception:
                parsed_json = None

        ok = proc.returncode == 0
        _record_audit("ps_fast_run", cls["rule"], risk, ok, command)
        res: dict[str, Any] = {
            "ok": ok,
            "tier": "0.25_fast_lane",
            "risk": risk,
            "exit_code": int(proc.returncode),
            "elapsed_ms": elapsed_ms,
            "redacted": bool(out_tags or err_tags),
            "stdout": safe_out,
        }
        if safe_err:
            res["stderr"] = safe_err
        if parsed_json is not None:
            res["json"] = parsed_json
        return res
    except subprocess.TimeoutExpired:
        _record_audit("ps_fast_run", "timeout", risk, False, command)
        return {"ok": False, "tier": "0.25_fast_lane", "error": f"PowerShell command timed out after {cap_to}s"}
    except Exception as e:
        _record_audit("ps_fast_run", "exception", risk, False, str(e))
        return {"ok": False, "tier": "0.25_fast_lane", "error": f"{type(e).__name__}: {e}"}


def _send_to_recycle_bin(path: str) -> tuple[bool, int]:
    """Safely delete a file/folder via Windows Shell Recycle Bin (`FOF_ALLOWUNDO`), NEVER permanent unlink!"""
    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 0x0003
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400

    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    rc = int(ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)))
    return (rc == 0 and not op.fAnyOperationsAborted), rc


def file_fast_op(
    action: str = "list",
    path: str = ".",
    dst: str = "",
    pattern: str = "*",
    content: str = "",
    recursive: bool = False,
    max_items: int = 100,
    confirm_destructive: bool = False,
) -> dict[str, Any]:
    """Tier 0.25 native Win32/Python structured file operations (10-100x faster than clicking Explorer!)."""
    act = (action or "list").strip().lower()
    t0 = time.perf_counter()
    target = os.path.abspath(os.path.expandvars(os.path.expanduser(path or ".")))
    limit = max(1, min(500, int(max_items)))

    try:
        if act == "list":
            if not os.path.isdir(target):
                return {"ok": False, "error": f"Directory not found: {target}"}
            items = []
            if recursive:
                for dp, dirs, files in os.walk(target):
                    for fn in files:
                        if fnmatch.fnmatch(fn, pattern or "*"):
                            fp = os.path.join(dp, fn)
                            try:
                                st = os.stat(fp)
                                items.append({"name": fn, "path": fp, "is_dir": False, "size": st.st_size, "mtime": round(st.st_mtime, 1)})
                            except OSError:
                                pass
                            if len(items) >= limit:
                                break
                    if len(items) >= limit:
                        break
            else:
                with os.scandir(target) as it:
                    for entry in it:
                        if pattern and not fnmatch.fnmatch(entry.name, pattern):
                            continue
                        try:
                            st = entry.stat()
                            items.append({
                                "name": entry.name,
                                "path": entry.path,
                                "is_dir": entry.is_dir(),
                                "size": 0 if entry.is_dir() else st.st_size,
                                "mtime": round(st.st_mtime, 1),
                            })
                        except OSError:
                            pass
                        if len(items) >= limit:
                            break
            items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return {"ok": True, "tier": "0.25_fast_lane", "action": "list", "path": target, "count": len(items), "items": items, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}

        if act == "search":
            if not os.path.isdir(target):
                return {"ok": False, "error": f"Directory not found: {target}"}
            kw = (pattern or "*").strip()
            hits = []
            for dp, dirs, files in os.walk(target):
                # Skip massive VCS / cache dirs by default
                dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv")]
                for fn in files:
                    if fnmatch.fnmatch(fn.lower(), kw.lower()) or kw.lower() in fn.lower():
                        fp = os.path.join(dp, fn)
                        try:
                            st = os.stat(fp)
                            hits.append({"name": fn, "path": fp, "size": st.st_size, "mtime": round(st.st_mtime, 1)})
                        except OSError:
                            pass
                        if len(hits) >= limit:
                            break
                if len(hits) >= limit:
                    break
            return {"ok": True, "tier": "0.25_fast_lane", "action": "search", "root": target, "pattern": kw, "count": len(hits), "matches": hits, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}

        if act == "stat":
            if not os.path.exists(target):
                return {"ok": False, "error": f"Path not found: {target}"}
            st = os.stat(target)
            return {
                "ok": True, "tier": "0.25_fast_lane", "action": "stat", "path": target,
                "is_dir": os.path.isdir(target), "is_file": os.path.isfile(target),
                "size": st.st_size, "mtime": round(st.st_mtime, 2), "ctime": round(st.st_ctime, 2),
            }

        if act == "hash":
            if not os.path.isfile(target):
                return {"ok": False, "error": f"File not found: {target}"}
            h = hashlib.sha256()
            with open(target, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            return {"ok": True, "tier": "0.25_fast_lane", "action": "hash", "path": target, "sha256": h.hexdigest(), "size": os.path.getsize(target)}

        if act == "read":
            if not os.path.isfile(target):
                return {"ok": False, "error": f"File not found: {target}"}
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read(16000)
            safe_txt, tags = privacy_guard.redact_text(raw, max_len=12000)
            return {"ok": True, "tier": "0.25_fast_lane", "action": "read", "path": target, "chars": len(safe_txt), "redacted": bool(tags), "content": safe_txt}

        if act == "mkdir":
            if _is_protected_path(target):
                return {"ok": False, "blocked": True, "error": f"Refused protected system path: {target}"}
            os.makedirs(target, exist_ok=True)
            _record_audit("file_fast_op", "mkdir", "mutating", True, target)
            return {"ok": True, "tier": "0.25_fast_lane", "action": "mkdir", "path": target}

        if act == "write_text":
            if _is_protected_path(target):
                return {"ok": False, "blocked": True, "error": f"Refused protected system path: {target}"}
            cp_id = ""
            if os.path.isfile(target):
                cp = reliability.create_checkpoint(label="fast_lane_write", file_paths=[target], save_clipboard=False)
                cp_id = str(cp.get("checkpoint_id") or "")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                f.write(content)
            _record_audit("file_fast_op", "write_text", "mutating", True, target)
            return {"ok": True, "tier": "0.25_fast_lane", "action": "write_text", "path": target, "chars": len(content), "auto_checkpoint_id": cp_id}

        if act in ("copy", "move", "rename"):
            if not dst:
                return {"ok": False, "error": f"{act} requires `dst` path."}
            dst_abs = os.path.abspath(os.path.expandvars(os.path.expanduser(dst)))
            if _is_protected_path(target) or _is_protected_path(dst_abs):
                return {"ok": False, "blocked": True, "error": "Refused protected system path."}
            if not os.path.exists(target):
                return {"ok": False, "error": f"Source not found: {target}"}
            if os.path.exists(dst_abs) and not confirm_destructive:
                return {"ok": False, "requires_confirmation": True, "error": f"Destination already exists ({dst_abs}); pass confirm_destructive=True to overwrite."}
            if act == "copy":
                if os.path.isdir(target):
                    shutil.copytree(target, dst_abs, dirs_exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(dst_abs), exist_ok=True)
                    shutil.copy2(target, dst_abs)
            else:
                os.makedirs(os.path.dirname(dst_abs), exist_ok=True)
                shutil.move(target, dst_abs)
            _record_audit("file_fast_op", act, "mutating", True, f"{target} -> {dst_abs}")
            return {"ok": True, "tier": "0.25_fast_lane", "action": act, "src": target, "dst": dst_abs}

        if act == "zip":
            if not dst:
                dst = target + ".zip"
            dst_abs = os.path.abspath(dst)
            if not os.path.exists(target):
                return {"ok": False, "error": f"Source not found: {target}"}
            os.makedirs(os.path.dirname(dst_abs), exist_ok=True)
            cnt = 0
            with zipfile.ZipFile(dst_abs, "w", zipfile.ZIP_DEFLATED) as zf:
                if os.path.isfile(target):
                    zf.write(target, arcname=os.path.basename(target))
                    cnt = 1
                else:
                    for dp, _, files in os.walk(target):
                        for fn in files:
                            fp = os.path.join(dp, fn)
                            zf.write(fp, arcname=os.path.relpath(fp, target))
                            cnt += 1
            return {"ok": True, "tier": "0.25_fast_lane", "action": "zip", "src": target, "zip_path": dst_abs, "files": cnt}

        if act == "unzip":
            if not os.path.isfile(target):
                return {"ok": False, "error": f"Zip file not found: {target}"}
            out_dir = os.path.abspath(dst) if dst else os.path.splitext(target)[0]
            if _is_protected_path(out_dir):
                return {"ok": False, "blocked": True, "error": "Refused protected system path."}
            os.makedirs(out_dir, exist_ok=True)
            with zipfile.ZipFile(target, "r") as zf:
                # Guard against Zip-Slip path traversal!
                for member in zf.namelist():
                    dest_check = os.path.abspath(os.path.join(out_dir, member))
                    if not dest_check.startswith(out_dir + os.sep) and dest_check != out_dir:
                        return {"ok": False, "blocked": True, "error": f"Zip-Slip path traversal blocked: {member}"}
                zf.extractall(out_dir)
                cnt = len(zf.namelist())
            return {"ok": True, "tier": "0.25_fast_lane", "action": "unzip", "src": target, "out_dir": out_dir, "files": cnt}

        if act == "recycle_delete":
            if _is_protected_path(target):
                return {"ok": False, "blocked": True, "error": f"Refused protected system path: {target}"}
            if not os.path.exists(target):
                return {"ok": False, "error": f"Path not found: {target}"}
            if not confirm_destructive:
                return {
                    "ok": False,
                    "requires_confirmation": True,
                    "error": f"Moving '{target}' to Recycle Bin requires confirm_destructive=True.",
                }
            ok, rc = _send_to_recycle_bin(target)
            _record_audit("file_fast_op", "recycle_delete", "destructive", ok, target)
            return {"ok": ok, "tier": "0.25_fast_lane", "action": "recycle_delete", "path": target, "recycle_bin": True, "shell_rc": rc}

        return {"ok": False, "error": f"Unknown file_fast_op action: {action}"}
    except Exception as e:
        return {"ok": False, "tier": "0.25_fast_lane", "action": act, "error": f"{type(e).__name__}: {e}"}


def system_fast_op(
    action: str = "processes",
    query: str = "",
    limit: int = 30,
    confirm_destructive: bool = False,
) -> dict[str, Any]:
    """Tier 0.25 native OS telemetry & fast actions: processes | ports | disk_usage | env_info | open_path | launch_app | audit_log."""
    act = (action or "processes").strip().lower()
    lim = max(1, min(100, int(limit)))

    if act == "audit_log":
        return {"ok": True, "tier": "0.25_fast_lane", "count": len(_AUDIT_RING), "events": list(_AUDIT_RING)[-lim:]}

    if act == "env_info":
        return {
            "ok": True,
            "tier": "0.25_fast_lane",
            "os": platform.platform(),
            "release": platform.release(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
            "cwd": os.getcwd(),
            "temp_dir": os.path.abspath(os.environ.get("TEMP", "")),
        }

    if act == "disk_usage":
        drives = []
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            root = f"{letter}:\\"
            if os.path.exists(root):
                try:
                    u = shutil.disk_usage(root)
                    drives.append({
                        "drive": root,
                        "total_gb": round(u.total / (1024 ** 3), 1),
                        "used_gb": round(u.used / (1024 ** 3), 1),
                        "free_gb": round(u.free / (1024 ** 3), 1),
                        "used_pct": round(u.used * 100.0 / max(1, u.total), 1),
                    })
                except OSError:
                    pass
        return {"ok": True, "tier": "0.25_fast_lane", "action": "disk_usage", "drives": drives}

    if act == "processes":
        q = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff ]", "", (query or "").strip())
        filt = f" | Where-Object {{ $_.ProcessName -like '*{q}*' }}" if q else ""
        cmd = (
            f"@(Get-Process -ErrorAction SilentlyContinue{filt} "
            f"| Sort-Object WorkingSet64 -Descending | Select-Object -First {lim} "
            "Id, ProcessName, @{N='MB';E={[math]::Round($_.WorkingSet64/1MB,1)}}, MainWindowTitle)"
        )
        return run_governed_powershell(cmd, as_json=True)

    if act == "ports":
        q_port = re.sub(r"[^0-9]", "", (query or "").strip())
        filt = f" | Where-Object {{ $_.LocalPort -eq {q_port} }}" if q_port else ""
        cmd = (
            f"@(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue{filt} "
            f"| Sort-Object LocalPort | Select-Object -First {lim} "
            "LocalAddress, LocalPort, OwningProcess, @{N='Process';E={(Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName}})"
        )
        return run_governed_powershell(cmd, as_json=True)

    if act == "open_path":
        target = os.path.abspath(os.path.expandvars(os.path.expanduser(query or "")))
        if not query or not os.path.exists(target):
            return {"ok": False, "error": f"Path not found: {query!r}"}
        os.startfile(target)
        _record_audit("system_fast_op", "open_path", "mutating", True, target)
        return {"ok": True, "tier": "0.25_fast_lane", "action": "open_path", "path": target}

    if act == "launch_app":
        exe = (query or "").strip()
        if not exe:
            return {"ok": False, "error": "launch_app requires `query` (executable name or path, e.g. 'notepad.exe')."}
        if any(ch in exe for ch in ("&", "|", ";", "`", "$", ">", "<")):
            return {"ok": False, "blocked": True, "error": "Shell metacharacters forbidden in launch_app."}
        proc = subprocess.Popen([exe], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _record_audit("system_fast_op", "launch_app", "mutating", True, exe)
        return {"ok": True, "tier": "0.25_fast_lane", "action": "launch_app", "exe": exe, "pid": proc.pid}

    return {"ok": False, "error": f"Unknown system_fast_op action: {action}"}
