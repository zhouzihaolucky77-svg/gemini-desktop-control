#!/usr/bin/env python3
"""Tier 0.5 Chrome DevTools Protocol (CDP) Direct Bridge for Browsers & Electron Apps (desktop-control v7.5).

Directly controls Chromium-based browsers (Edge / Chrome / Brave / Arc) and Electron desktop apps
(VS Code, QQ, Obsidian, Notion, Discord, Figma Desktop, etc.) over localhost CDP with:
  - 0.0px physical cursor movement & 0 window focus steal (even when occluded or minimized!)
  - Native Light DOM + Open Shadow DOM + Same-Origin Iframe element discovery (`c1..cN` ElementIR/v7)
  - Direct live element handles (`window.__agyCdpRefs`) so Shadow DOM nodes never break on CSS selectors
  - React/Vue/Angular-compatible native value setter + `input`/`change` event dispatch
  - Capture-layer privacy guard blocking password vaults, wallet/payment URLs, and masking password inputs
  - Cross-call Semantic Delta Diff (`diff_only=True`) and core `act_element(ref="c*")` integration
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from PIL import Image, ImageDraw
import websocket

from kernel import element_ir, privacy_guard
import reliability

DEFAULT_CDP_PORTS = [9222, 9223, 9224, 9225, 9229, 9333]

# URL-level hard privacy patterns (in addition to window title privacy_guard rules)
_HARD_BLOCKED_URL_PATTERNS = (
    "chrome://settings/passwords",
    "edge://settings/passwords",
    "edge://wallet",
    "checkout.stripe.com",
    "cashier.alipay.com",
    "alipay.com/standard/lightpay",
    "pay.weixin.qq.com",
    "vault.bitwarden.com",
    "my.1password.com",
    "accounts.google.com/signin",
    "login.live.com",
)

# Per-target CDP snapshot registry for Semantic Delta Diffs & ref resolution
_CDP_SNAPSHOTS: dict[str, dict[str, Any]] = {}
_LAST_CDP_TARGET: dict[str, Any] = {}
_CDP_LOCK = threading.Lock()

# Injected DOM + Open Shadow DOM + Same-Origin Iframe ElementIR extractor
_DOM_EXTRACT_JS = r"""
((maxElements) => {
  const refMap = (window.__agyCdpRefs = new Map());
  const vw = window.innerWidth || document.documentElement.clientWidth || 1280;
  const vh = window.innerHeight || document.documentElement.clientHeight || 800;
  const dpr = window.devicePixelRatio || 1;

  const INTERACTIVE_TAGS = new Set(['A', 'BUTTON', 'INPUT', 'TEXTAREA', 'SELECT', 'SUMMARY', 'OPTION']);
  const INTERACTIVE_ROLES = new Set([
    'button', 'link', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio',
    'checkbox', 'radio', 'switch', 'textbox', 'searchbox', 'combobox',
    'listbox', 'option', 'slider', 'spinbutton', 'treeitem'
  ]);
  const SENSITIVE_RE = /(password|passwd|pwd|passcode|pin|secret|token|otp|totp|2fa|cvv|密码|口令|验证码|安全码|卡号)/i;

  function isVisible(el) {
    if (!el || el.nodeType !== 1) return false;
    const style = window.getComputedStyle(el);
    if (!style) return false;
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') < 0.05) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) return false;
    if (r.bottom < -40 || r.right < -40 || r.top > vh + 40 || r.left > vw + 40) return false;
    return true;
  }

  function isInteractive(el) {
    if (!el || el.nodeType !== 1) return false;
    const tag = el.tagName;
    if (INTERACTIVE_TAGS.has(tag)) {
      if (tag === 'INPUT' && (el.type || '').toLowerCase() === 'hidden') return false;
      return true;
    }
    const role = (el.getAttribute('role') || '').toLowerCase().trim();
    if (INTERACTIVE_ROLES.has(role)) return true;
    if (el.isContentEditable) return true;
    if (typeof el.onclick === 'function' || el.hasAttribute('onclick')) return true;
    const ti = el.getAttribute('tabindex');
    if (ti !== null && parseInt(ti, 10) >= 0) {
      const style = window.getComputedStyle(el);
      if (style && style.cursor === 'pointer') return true;
    }
    return false;
  }

  function getLabel(el) {
    const aria = (el.getAttribute('aria-label') || '').trim();
    if (aria) return aria;
    const labelledBy = (el.getAttribute('aria-labelledby') || '').trim();
    if (labelledBy) {
      const parts = labelledBy.split(/\s+/).map(id => {
        const n = el.getRootNode().getElementById ? el.getRootNode().getElementById(id) : document.getElementById(id);
        return n ? (n.innerText || n.textContent || '').trim() : '';
      }).filter(Boolean);
      if (parts.length) return parts.join(' ');
    }
    if (el.id) {
      try {
        const lbl = (el.getRootNode().querySelector ? el.getRootNode() : document).querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl) {
          const lt = (lbl.innerText || lbl.textContent || '').trim();
          if (lt) return lt;
        }
      } catch (e) {}
    }
    const ph = (el.getAttribute('placeholder') || '').trim();
    const title = (el.getAttribute('title') || '').trim();
    const alt = (el.getAttribute('alt') || '').trim();
    const txt = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT') {
      return ph || title || (el.getAttribute('name') || '') || el.id || '';
    }
    return txt.slice(0, 72) || title || alt || ph || (el.getAttribute('name') || '') || '';
  }

  function cssHint(el) {
    if (el.id) return '#' + el.id;
    const tid = el.getAttribute('data-testid') || el.getAttribute('data-test') || el.getAttribute('name');
    if (tid) return `${el.tagName.toLowerCase()}[name="${tid}"]`;
    const cls = (typeof el.className === 'string' ? el.className : '').trim().split(/\s+/).filter(Boolean).slice(0, 2);
    return el.tagName.toLowerCase() + (cls.length ? '.' + cls.join('.') : '');
  }

  const out = [];
  const seenPts = [];
  let idx = 0;

  function walk(root, inShadow, offsetX, offsetY) {
    if (!root || out.length >= maxElements) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let node = walker.currentNode;
    while (node && out.length < maxElements) {
      if (node.nodeType === 1) {
        // Recurse into open Shadow DOM
        if (node.shadowRoot) {
          walk(node.shadowRoot, true, offsetX, offsetY);
        }
        // Recurse into same-origin visible iframes
        if (node.tagName === 'IFRAME' && isVisible(node)) {
          try {
            const idoc = node.contentDocument;
            if (idoc && idoc.body) {
              const ir = node.getBoundingClientRect();
              walk(idoc.body, inShadow, offsetX + ir.left, offsetY + ir.top);
            }
          } catch (e) {}
        }
        if (isInteractive(node) && isVisible(node)) {
          const r = node.getBoundingClientRect();
          const x1 = Math.round(r.left + offsetX);
          const y1 = Math.round(r.top + offsetY);
          const x2 = Math.round(r.right + offsetX);
          const y2 = Math.round(r.bottom + offsetY);
          const cx = Math.round((x1 + x2) / 2);
          const cy = Math.round((y1 + y2) / 2);
          if (!seenPts.some(p => Math.abs(p[0] - cx) < 8 && Math.abs(p[1] - cy) < 8)) {
            seenPts.push([cx, cy]);
            idx += 1;
            const ref = 'c' + idx;
            refMap.set(ref, node);

            const tag = node.tagName.toLowerCase();
            const itype = (node.getAttribute('type') || '').toLowerCase();
            const role = (node.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' ? 'button' : tag === 'select' ? 'combobox' : (tag === 'input' || tag === 'textarea' || node.isContentEditable) ? 'textbox' : tag)).toLowerCase();
            const label = getLabel(node).slice(0, 80);
            const nameAttr = (node.getAttribute('name') || node.id || '').slice(0, 48);
            const isPwd = (tag === 'input' && itype === 'password') ||
              ((tag === 'input') && (y2 - y1) <= 96 && SENSITIVE_RE.test(label + ' ' + nameAttr));

            const state = {};
            if (tag === 'input' || tag === 'textarea' || tag === 'select') {
              if (itype === 'checkbox' || itype === 'radio') {
                state.checked = !!node.checked;
              } else {
                state.value = isPwd ? '[REDACTED]' : String(node.value || '').slice(0, 120);
              }
            } else if (node.isContentEditable) {
              state.value = String(node.innerText || '').trim().slice(0, 120);
            }
            if (node.disabled || node.getAttribute('aria-disabled') === 'true') state.disabled = true;
            const exp = node.getAttribute('aria-expanded');
            if (exp !== null) state.expanded = (exp === 'true' ? 'expanded' : 'collapsed');
            const sel = node.getAttribute('aria-selected');
            if (sel === 'true') state.selected = true;
            const chk = node.getAttribute('aria-checked');
            if (chk !== null) state.checked = (chk === 'true');

            const patterns = ['cdp_click'];
            if (tag === 'input' || tag === 'textarea' || node.isContentEditable) patterns.push('cdp_fill');
            if (tag === 'select') patterns.push('cdp_select');
            if (itype === 'checkbox' || itype === 'radio' || role === 'switch' || role === 'checkbox') patterns.push('cdp_toggle');

            out.push({
              ref,
              tag,
              input_type: itype,
              role,
              name: label,
              automation_id: nameAttr,
              css_hint: cssHint(node),
              in_shadow_dom: !!inShadow,
              is_password: !!isPwd,
              href: tag === 'a' ? String(node.getAttribute('href') || '').slice(0, 160) : '',
              patterns,
              state,
              rect: [x1, y1, x2, y2],
              center: [cx, cy],
            });
          }
        }
      }
      node = walker.nextNode();
    }
  }

  walk(document.body || document.documentElement, false, 0, 0);
  return {
    title: document.title || '',
    url: location.href || '',
    ready_state: document.readyState || '',
    viewport: [vw, vh],
    dpr,
    screen_offset: [
      Math.round((window.screenX || 0) + Math.max(0, (window.outerWidth - vw) / 2)),
      Math.round((window.screenY || 0) + Math.max(0, (window.outerHeight - vh))),
    ],
    elements: out,
  };
})
"""


def check_cdp_privacy(title: str = "", url: str = "") -> privacy_guard.PrivacyVerdict:
    """Enforce capture-layer privacy blacklist against BOTH target title AND URL before any CDP RPC."""
    url_l = (url or "").strip().lower()
    for pat in _HARD_BLOCKED_URL_PATTERNS:
        if pat in url_l:
            return privacy_guard.PrivacyVerdict(
                blocked=True,
                reason=f"CDP capture blocked by hard privacy URL blacklist ('{pat}')",
                rule_type="hard_cdp_url",
                matched_rule=pat,
                process_name="cdp",
                title=title,
                tags=["hard_blacklist", "cdp_url"],
            )
    return privacy_guard.check_window_privacy(hwnd=0, title=f"{title} {url}".strip(), process_name="")


def _http_json(url: str, timeout: float = 1.2) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _probe_port_open(port: int, timeout: float = 0.12) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex(("127.0.0.1", int(port))) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def discover_cmdline_cdp_ports() -> list[int]:
    """Quickly scan running Chromium/Electron command lines for `--remote-debugging-port=N`."""
    found: set[int] = set()
    try:
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ps = (
            "Get-CimInstance Win32_Process -Filter \"CommandLine LIKE '%remote-debugging-port%'\" "
            "| Select-Object -ExpandProperty CommandLine"
        )
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=creation,
        )
        for m in re.finditer(r"--remote-debugging-port[=\s]+(\d{2,5})", proc.stdout or ""):
            p = int(m.group(1))
            if 1024 <= p <= 65535:
                found.add(p)
    except Exception:
        pass
    return sorted(found)


def discover_cdp_endpoints(
    ports: Optional[list[int]] = None,
    scan_process_cmdlines: bool = False,
) -> dict[str, Any]:
    """Discover active localhost Chromium/Edge/Chrome/Electron CDP endpoints and page/webview targets."""
    probe_ports = list(dict.fromkeys([int(p) for p in (ports or DEFAULT_CDP_PORTS)]))
    if scan_process_cmdlines:
        for p in discover_cmdline_cdp_ports():
            if p not in probe_ports:
                probe_ports.append(p)

    endpoints: list[dict[str, Any]] = []
    all_targets: list[dict[str, Any]] = []

    for port in probe_ports:
        if not _probe_port_open(port):
            continue
        try:
            ver = _http_json(f"http://127.0.0.1:{port}/json/version", timeout=0.9)
            raw_targets = _http_json(f"http://127.0.0.1:{port}/json/list", timeout=0.9)
        except Exception:
            continue

        browser_str = str(ver.get("Browser") or "")
        is_electron = "electron" in browser_str.lower() or any(
            t.get("type") == "webview" for t in (raw_targets or [])
        )
        ep_targets = []
        for t in (raw_targets or []):
            ttype = str(t.get("type") or "")
            if ttype not in ("page", "webview", "iframe"):
                continue
            ws_url = str(t.get("webSocketDebuggerUrl") or "")
            if not ws_url:
                continue
            raw_title = str(t.get("title") or "")
            raw_url = str(t.get("url") or "")
            verdict = check_cdp_privacy(title=raw_title, url=raw_url)
            safe_title, _ = privacy_guard.redact_text(raw_title[:120]) if not verdict.blocked else ("[PRIVACY_BLOCKED]", ["blocked"])
            safe_url, _ = privacy_guard.redact_text(raw_url[:200]) if not verdict.blocked else ("[PRIVACY_BLOCKED]", ["blocked"])
            item = {
                "target_id": str(t.get("id") or ""),
                "port": port,
                "type": ttype,
                "title": safe_title,
                "url": safe_url,
                "ws_url": ws_url,
                "browser": browser_str,
                "is_electron": is_electron,
                "privacy_blocked": verdict.blocked,
            }
            ep_targets.append(item)
            all_targets.append(item)

        endpoints.append({
            "port": port,
            "browser": browser_str,
            "protocol_version": str(ver.get("Protocol-Version") or ""),
            "is_electron": is_electron,
            "target_count": len(ep_targets),
        })

    return {
        "ok": True,
        "endpoint_count": len(endpoints),
        "target_count": len(all_targets),
        "endpoints": endpoints,
        "targets": all_targets,
        "hint": (
            "No live CDP port found. Start Edge/Chrome or an Electron app with "
            "`--remote-debugging-port=9222`, or pass `launch_if_none=True` to `cdp_discover`."
            if not endpoints else ""
        ),
    }


def launch_debug_browser(
    port: int = 9222,
    url: str = "about:blank",
    browser: str = "auto",
    headless: bool = False,
) -> dict[str, Any]:
    """Launch an isolated Edge/Chrome CDP debug instance (dedicated temp profile, zero cookie/session interference)."""
    if _probe_port_open(port):
        disc = discover_cdp_endpoints(ports=[port])
        if disc["endpoint_count"] > 0:
            return {"ok": True, "already_running": True, "port": port, **disc}

    candidates = []
    b_l = (browser or "auto").strip().lower()
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    if b_l == "chrome":
        candidates = chrome_paths + edge_paths
    elif b_l == "edge":
        candidates = edge_paths + chrome_paths
    else:
        candidates = edge_paths + chrome_paths

    exe = next((p for p in candidates if os.path.exists(p)), "")
    if not exe:
        return {"ok": False, "error": "No Chromium browser (Edge/Chrome) found on system."}

    user_dir = os.path.join(tempfile.gettempdir(), f"agy_cdp_profile_{int(port)}")
    os.makedirs(user_dir, exist_ok=True)
    cmd = [
        exe,
        f"--remote-debugging-port={int(port)}",
        f"--user-data-dir={user_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
    ]
    if headless:
        cmd.append("--headless=new")
    cmd.append(url or "about:blank")

    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 8.0
    while time.time() < deadline:
        if _probe_port_open(port, timeout=0.15):
            disc = discover_cdp_endpoints(ports=[port])
            if disc["target_count"] > 0:
                return {"ok": True, "launched": True, "pid": proc.pid, "exe": exe, "port": port, **disc}
        time.sleep(0.18)

    return {"ok": False, "error": f"Browser launched (PID {proc.pid}) but CDP port {port} did not become ready within 8s."}


class CDPSession:
    """Lightweight synchronous WebSocket CDP client (zero asyncio deadlocks, ~2ms per RPC)."""

    def __init__(self, ws_url: str, timeout: float = 8.0):
        self.ws_url = ws_url
        self._id = 0
        self.ws = websocket.create_connection(
            ws_url,
            timeout=timeout,
            suppress_origin=True,
        )

    def call(self, method: str, params: Optional[dict[str, Any]] = None, timeout: float = 8.0) -> dict[str, Any]:
        self._id += 1
        req_id = self._id
        payload: dict[str, Any] = {"id": req_id, "method": method}
        if params:
            payload["params"] = params
        self.ws.settimeout(timeout)
        self.ws.send(json.dumps(payload, ensure_ascii=False))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.ws.recv()
            if not raw:
                continue
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result") or {}
        raise TimeoutError(f"CDP {method} timed out after {timeout}s")

    def eval_js(self, expression: str, await_promise: bool = True, return_by_value: bool = True) -> Any:
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": return_by_value,
                "awaitPromise": bool(await_promise),
                "userGesture": True,
            },
        )
        if "exceptionDetails" in res:
            ex = res["exceptionDetails"]
            desc = (ex.get("exception") or {}).get("description") or ex.get("text") or "JS exception"
            raise RuntimeError(str(desc)[:300])
        return (res.get("result") or {}).get("value")

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass

    def __enter__(self) -> "CDPSession":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


def _resolve_target(
    target: str = "",
    port: int = 0,
    url_keyword: str = "",
    title_keyword: str = "",
) -> tuple[Optional[dict[str, Any]], str]:
    ports = [int(port)] if port else None
    disc = discover_cdp_endpoints(ports=ports)
    targets = disc.get("targets") or []
    if not targets:
        return None, disc.get("hint") or "No active CDP target found."

    if target:
        t_low = target.strip().lower()
        for t in targets:
            if t["target_id"].lower() == t_low or t["ws_url"].lower() == t_low or t_low in t["target_id"].lower():
                return t, ""
    if url_keyword:
        uk = url_keyword.strip().lower()
        for t in targets:
            if uk in t["url"].lower():
                return t, ""
    if title_keyword:
        tk = title_keyword.strip().lower()
        for t in targets:
            if tk in t["title"].lower():
                return t, ""

    # Prefer last used target if still alive, else first non-devtools page
    if _LAST_CDP_TARGET.get("target_id"):
        for t in targets:
            if t["target_id"] == _LAST_CDP_TARGET["target_id"]:
                return t, ""
    for t in targets:
        if not t["url"].startswith(("devtools://", "chrome-extension://")):
            return t, ""
    return targets[0], ""


def observe_cdp_target(
    target: str = "",
    port: int = 0,
    url_keyword: str = "",
    title_keyword: str = "",
    max_elements: int = 80,
    diff_only: bool = False,
    include_screenshot: bool = False,
    save_path: str = "",
    max_width: int = 1440,
) -> dict[str, Any]:
    """Tier 0.5 atomic CDP DOM + Shadow-DOM + Iframe observation emitting unified ElementIR/v7 (`c1..cN`)."""
    t0 = time.time()
    tgt, err = _resolve_target(target=target, port=port, url_keyword=url_keyword, title_keyword=title_keyword)
    if not tgt:
        return {"ok": False, "error": err}
    if tgt.get("privacy_blocked"):
        return {
            "ok": False,
            "schema": "ElementIR/v7",
            "privacy_blocked": True,
            "error": f"CDP target blocked by capture-layer privacy guard ({tgt['target_id']})",
        }

    try:
        with CDPSession(tgt["ws_url"]) as sess:
            raw_dom = sess.eval_js(f"({_DOM_EXTRACT_JS})({max(10, min(150, int(max_elements)))})", await_promise=False)
            if not isinstance(raw_dom, dict):
                return {"ok": False, "error": "DOM extraction returned non-object payload."}

            # Re-verify live URL/title after navigation!
            live_title = str(raw_dom.get("title") or "")
            live_url = str(raw_dom.get("url") or "")
            verdict = check_cdp_privacy(title=live_title, url=live_url)
            if verdict.blocked:
                return {
                    "ok": False,
                    "schema": "ElementIR/v7",
                    "privacy_blocked": True,
                    "error": verdict.reason,
                    "privacy": verdict.to_dict(),
                }

            vw, vh = raw_dom.get("viewport") or [1280, 800]
            vw, vh = max(1, int(vw)), max(1, int(vh))
            dpr = float(raw_dom.get("dpr") or 1.0)
            entries: list[dict[str, Any]] = []
            sensitive_rects: list[list[int]] = []
            redacted_count = 0

            for el in (raw_dom.get("elements") or []):
                rect = [int(v) for v in (el.get("rect") or [0, 0, 0, 0])[:4]]
                center = [int(v) for v in (el.get("center") or [0, 0])[:2]]
                role = str(el.get("role") or el.get("tag") or "element")
                aid = str(el.get("automation_id") or "")
                raw_name = str(el.get("name") or "")
                safe_name, nm_tags = privacy_guard.redact_text(raw_name)
                st = dict(el.get("state") or {})
                ptags = list(nm_tags)

                if el.get("is_password"):
                    ptags.append("cdp_password")
                    sensitive_rects.append([int(v * dpr) for v in rect])
                    if "value" in st:
                        st["value"] = "[REDACTED]"
                elif isinstance(st.get("value"), str) and st["value"]:
                    rv, vt = privacy_guard.redact_text(st["value"])
                    st["value"] = rv
                    if vt:
                        ptags.extend(vt)
                        if (rect[3] - rect[1]) <= 72:
                            sensitive_rects.append([int(v * dpr) for v in rect])

                ptags = list(dict.fromkeys(ptags))
                if ptags:
                    redacted_count += 1

                sid = element_ir.make_stable_id(role, aid, safe_name, center[0] / vw, center[1] / vh)
                ir = element_ir.ElementIR(
                    ref=str(el["ref"]),
                    stable_id=sid,
                    source="cdp",
                    role=role,
                    name=safe_name,
                    automation_id=aid,
                    patterns=list(el.get("patterns") or ["cdp_click"]),
                    state=st,
                    rect=rect,
                    center=center,
                    hwnd=0,
                    confidence=1.0,
                    redacted=bool(ptags),
                    privacy_tags=ptags,
                    extra={
                        "tag": el.get("tag", ""),
                        "css_hint": el.get("css_hint", ""),
                        "in_shadow_dom": bool(el.get("in_shadow_dom")),
                        "href": el.get("href", ""),
                        "cdp_target_id": tgt["target_id"],
                        "cdp_ws_url": tgt["ws_url"],
                        "cdp_port": tgt["port"],
                    },
                )
                entries.append(ir.to_dict())

            # Optional lossless CDP Page.captureScreenshot (with capture-layer pixel masking!)
            out_path = ""
            masked_pixels = 0
            if include_screenshot and save_path:
                shot_res = sess.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
                b64 = shot_res.get("data") or ""
                if b64:
                    img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
                    if sensitive_rects:
                        img, masked_pixels = privacy_guard.mask_sensitive_regions(img, (0, 0, img.width, img.height), sensitive_rects)
                    # Draw clean cyan CDP badges (`c1..cN`)
                    canvas = img.convert("RGBA")
                    draw = ImageDraw.Draw(canvas)
                    scale_x = canvas.width / vw
                    scale_y = canvas.height / vh
                    for e in entries:
                        rx1 = max(0, int(e["rect"][0] * scale_x))
                        ry1 = max(0, int(e["rect"][1] * scale_y))
                        rx2 = min(canvas.width - 1, int(e["rect"][2] * scale_x))
                        ry2 = min(canvas.height - 1, int(e["rect"][3] * scale_y))
                        col = (14, 165, 233) if not e.get("extra", {}).get("in_shadow_dom") else (168, 85, 247)
                        draw.rounded_rectangle([rx1, ry1, rx2, ry2], radius=4, outline=(*col, 220), width=2)
                        lbl = e["ref"]
                        tw = 10 + len(lbl) * 7
                        draw.rounded_rectangle([rx1, max(0, ry1 - 15), rx1 + tw, max(15, ry1)], radius=4, fill=(*col, 238))
                        draw.text((rx1 + 4, max(1, ry1 - 14)), lbl, fill=(255, 255, 255, 255))
                    out_img = canvas.convert("RGB")
                    if max_width > 0 and out_img.width > max_width:
                        out_img = out_img.resize((max_width, int(out_img.height * max_width / out_img.width)), Image.LANCZOS)
                    os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
                    out_img.save(save_path, optimize=True)
                    out_path = os.path.abspath(save_path)
    except Exception as e:
        return {"ok": False, "error": f"CDP observe failed: {type(e).__name__}: {e}"}

    # Semantic Delta Diff + State Hash
    parts = [f"{e['stable_id']}:{e['name']}:{json.dumps(e['state'], sort_keys=True, ensure_ascii=False)}" for e in entries]
    state_hash = hashlib.sha1((live_url + "\n" + "\n".join(parts)).encode("utf-8", errors="ignore")).hexdigest()[:12]

    with _CDP_LOCK:
        prev = _CDP_SNAPSHOTS.get(tgt["target_id"])
        prev_map = (prev.get("by_stable") or {}) if prev else {}
        curr_map = {e["stable_id"]: e for e in entries}
        added, changed, removed = [], [], []
        if prev:
            for sid, e in curr_map.items():
                if sid not in prev_map:
                    added.append({"ref": e["ref"], "role": e["role"], "name": e["name"]})
                elif prev_map[sid].get("state") != e.get("state") or prev_map[sid].get("name") != e.get("name"):
                    changed.append({"ref": e["ref"], "role": e["role"], "name": e["name"], "before": prev_map[sid].get("state"), "after": e.get("state")})
            for sid, pe in prev_map.items():
                if sid not in curr_map:
                    removed.append({"prev_ref": pe["ref"], "role": pe["role"], "name": pe["name"]})
        delta = {
            "is_initial": prev is None,
            "added_count": len(added) if prev else len(entries),
            "removed_count": len(removed),
            "changed_count": len(changed),
            "added": added[:20],
            "removed": removed[:20],
            "changed": changed[:20],
        }
        _CDP_SNAPSHOTS[tgt["target_id"]] = {
            "ts": time.time(),
            "target": tgt,
            "url": live_url,
            "title": live_title,
            "state_hash": state_hash,
            "tokens": {e["ref"]: e for e in entries},
            "by_stable": curr_map,
        }
        _LAST_CDP_TARGET.clear()
        _LAST_CDP_TARGET.update(tgt)

    # Register c* tokens into unified state_engine so core `act_element(ref="c3")` works out-of-the-box!
    try:
        import state_engine
        state_engine.register_external_tokens(
            source_key=f"cdp:{tgt['target_id']}",
            entries=entries,
            title=live_title,
            state_hash=state_hash,
        )
    except Exception:
        pass

    safe_title, _ = privacy_guard.redact_text(live_title[:140])
    safe_url, _ = privacy_guard.redact_text(live_url[:240])
    if diff_only and prev is not None:
        ch_refs = {x["ref"] for x in delta["added"]} | {x["ref"] for x in delta["changed"]}
        md_lines = [element_ir.ElementIR.from_dict(e).to_markdown() for e in entries if e["ref"] in ch_refs]
        if not md_lines:
            md_lines = ["(no DOM ElementIR change since previous CDP snapshot)"]
    else:
        md_lines = [element_ir.ElementIR.from_dict(e).to_markdown() for e in entries]

    return {
        "ok": True,
        "schema": "ElementIR/v7",
        "tier": "0.5_cdp",
        "target_id": tgt["target_id"],
        "port": tgt["port"],
        "browser": tgt["browser"],
        "is_electron": tgt["is_electron"],
        "title": safe_title,
        "url": safe_url,
        "viewport": [vw, vh],
        "state_hash": state_hash,
        "unchanged": (prev is not None and prev.get("state_hash") == state_hash),
        "total_tokens": len(entries),
        "shadow_dom_tokens": sum(1 for e in entries if e.get("extra", {}).get("in_shadow_dom")),
        "screenshot_path": out_path,
        "privacy": {
            "blocked": False,
            "redacted_count": redacted_count,
            "masked_pixel_regions": masked_pixels,
        },
        "elapsed_ms": int((time.time() - t0) * 1000),
        "delta": delta,
        "markdown_tree": "\n".join(md_lines),
        "elements": entries,
    }


def act_cdp_target(
    action: str = "click",
    ref: str = "",
    selector: str = "",
    text: str = "",
    value: str = "",
    target: str = "",
    port: int = 0,
    url_keyword: str = "",
    title_keyword: str = "",
    confirm_destructive: bool = False,
) -> dict[str, Any]:
    """Tier 0.5 zero-cursor background CDP DOM action (click, fill, type, select_option, check, scroll, navigate, read_text, press_key)."""
    act = (action or "click").strip().lower()
    t0 = time.time()

    # Resolve target from token metadata first if ref is supplied
    tgt: Optional[dict[str, Any]] = None
    ref_entry: Optional[dict[str, Any]] = None
    if ref:
        with _CDP_LOCK:
            for snap in _CDP_SNAPSHOTS.values():
                if ref in snap["tokens"]:
                    ref_entry = snap["tokens"][ref]
                    tgt = snap["target"]
                    break
                if ref in snap["by_stable"]:
                    ref_entry = snap["by_stable"][ref]
                    tgt = snap["target"]
                    break

    if tgt is None:
        tgt, err = _resolve_target(target=target, port=port, url_keyword=url_keyword, title_keyword=title_keyword)
        if not tgt:
            return {"ok": False, "error": err}

    if tgt.get("privacy_blocked"):
        return {"ok": False, "privacy_blocked": True, "error": "CDP action blocked by capture-layer privacy guard."}

    # Pre-action Destructive Blast-Radius Guard!
    label_probe = (ref_entry.get("name", "") if ref_entry else "") or text or selector
    if act in ("click", "dblclick", "submit") and label_probe:
        g = reliability.check_destructive_guard(label_probe, action=act, confirm_destructive=confirm_destructive)
        if g is not None:
            g["ref"] = ref
            return g

    # Navigation actions require URL privacy verification first
    if act == "navigate":
        dest = str(value or text or "").strip()
        if not dest:
            return {"ok": False, "error": "navigate requires `value` (URL)."}
        verdict = check_cdp_privacy(url=dest)
        if verdict.blocked:
            return {"ok": False, "privacy_blocked": True, "error": verdict.reason, "privacy": verdict.to_dict()}

    try:
        with CDPSession(tgt["ws_url"]) as sess:
            if act == "navigate":
                sess.call("Page.enable")
                nav = sess.call("Page.navigate", {"url": str(value or text).strip()})
                time.sleep(0.35)
                return {
                    "ok": True,
                    "tier": "0.5_cdp",
                    "action": "navigate",
                    "frame_id": nav.get("frameId", ""),
                    "url": str(value or text).strip(),
                    "real_mouse_untouched": True,
                    "elapsed_ms": int((time.time() - t0) * 1000),
                }
            if act in ("back", "forward", "reload"):
                if act == "reload":
                    sess.call("Page.reload", {"ignoreCache": False})
                elif act == "back":
                    sess.eval_js("history.back(); true;")
                else:
                    sess.eval_js("history.forward(); true;")
                return {"ok": True, "tier": "0.5_cdp", "action": act, "real_mouse_untouched": True}

            if act == "scroll":
                dy = 480
                v_str = str(value or "down").strip().lower()
                if v_str in ("up", "page_up"):
                    dy = -480
                elif v_str in ("top", "home"):
                    sess.eval_js("window.scrollTo({top: 0, behavior: 'instant'}); true;")
                    return {"ok": True, "tier": "0.5_cdp", "action": "scroll", "direction": "top", "real_mouse_untouched": True}
                elif v_str in ("bottom", "end"):
                    sess.eval_js("window.scrollTo({top: document.body.scrollHeight, behavior: 'instant'}); true;")
                    return {"ok": True, "tier": "0.5_cdp", "action": "scroll", "direction": "bottom", "real_mouse_untouched": True}
                else:
                    try:
                        dy = int(v_str)
                    except Exception:
                        dy = 480
                pos = sess.eval_js(f"window.scrollBy(0, {dy}); [Math.round(window.scrollX), Math.round(window.scrollY)];")
                return {"ok": True, "tier": "0.5_cdp", "action": "scroll", "delta_y": dy, "scroll_pos": pos, "real_mouse_untouched": True}

            if act == "press_key":
                key_name = str(value or text or "Enter")
                sess.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": key_name})
                sess.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": key_name})
                return {"ok": True, "tier": "0.5_cdp", "action": "press_key", "key": key_name, "real_mouse_untouched": True}

            # Element-targeted DOM action (supports Shadow DOM refs, CSS selectors, or visible text search!)
            js_payload = json.dumps({
                "act": act,
                "ref": ref,
                "selector": selector,
                "text": text,
                "value": str(value or ""),
            }, ensure_ascii=False)

            action_js = f"""
            (() => {{
              const req = {js_payload};
              function findEl() {{
                if (req.ref && window.__agyCdpRefs && window.__agyCdpRefs.has(req.ref)) {{
                  const n = window.__agyCdpRefs.get(req.ref);
                  if (n && n.isConnected) return n;
                }}
                if (req.selector) {{
                  const q = document.querySelector(req.selector);
                  if (q) return q;
                  // Deep search open Shadow Roots for selector
                  const stack = [document.body || document.documentElement];
                  while (stack.length) {{
                    const cur = stack.pop();
                    if (!cur) continue;
                    if (cur.shadowRoot) {{
                      const sq = cur.shadowRoot.querySelector(req.selector);
                      if (sq) return sq;
                      stack.push(...cur.shadowRoot.querySelectorAll('*'));
                    }}
                    if (cur.children) {{
                      for (let i = 0; i < cur.children.length; i++) stack.push(cur.children[i]);
                    }}
                  }}
                }}
                if (req.text) {{
                  const kw = req.text.toLowerCase();
                  const cands = [];
                  function walk(root) {{
                    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
                    let n = w.currentNode;
                    while (n) {{
                      if (n.shadowRoot) walk(n.shadowRoot);
                      const txt = ((n.getAttribute && n.getAttribute('aria-label')) || n.innerText || n.textContent || '').trim();
                      if (txt && txt.toLowerCase().includes(kw)) {{
                        const r = n.getBoundingClientRect();
                        if (r.width >= 4 && r.height >= 4) cands.push([txt.length, n]);
                      }}
                      n = w.nextNode();
                    }}
                  }}
                  walk(document.body || document.documentElement);
                  cands.sort((a, b) => a[0] - b[0]);
                  if (cands.length) return cands[0][1];
                }}
                return null;
              }}

              const el = findEl();
              if (!el) return {{ ok: false, error: 'Target element not found in DOM/ShadowDOM (try calling cdp_observe first).' }};

              el.scrollIntoView({{ block: 'center', inline: 'center', behavior: 'instant' }});
              const r = el.getBoundingClientRect();
              const cx = Math.round(r.left + r.width / 2);
              const cy = Math.round(r.top + r.height / 2);
              const tag = el.tagName.toLowerCase();
              const name = (el.getAttribute('aria-label') || el.innerText || el.getAttribute('placeholder') || el.id || '').trim().slice(0, 64);

              function setNativeValue(node, val) {{
                const proto = node.tagName === 'TEXTAREA'
                  ? window.HTMLTextAreaElement.prototype
                  : window.HTMLInputElement.prototype;
                const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                if (desc && desc.set) desc.set.call(node, val);
                else node.value = val;
                node.dispatchEvent(new Event('input', {{ bubbles: true, composed: true }}));
                node.dispatchEvent(new Event('change', {{ bubbles: true, composed: true }}));
              }}

              if (req.act === 'read_text' || req.act === 'read') {{
                const isPwd = (tag === 'input' && (el.type || '').toLowerCase() === 'password');
                const val = isPwd ? '[REDACTED]' : (el.value !== undefined && (tag === 'input' || tag === 'textarea' || tag === 'select') ? String(el.value) : String(el.innerText || el.textContent || '').trim());
                return {{ ok: true, action: 'read_text', tag, name, text: val.slice(0, 4000), center: [cx, cy] }};
              }}
              if (req.act === 'focus') {{
                el.focus();
                return {{ ok: true, action: 'focus', tag, name, center: [cx, cy] }};
              }}
              if (req.act === 'fill' || req.act === 'set_value' || req.act === 'type' || req.act === 'clear') {{
                el.focus();
                const nv = req.act === 'clear' ? '' : (req.act === 'type' ? String(el.value || '') + req.value : req.value);
                if (el.isContentEditable) {{
                  el.innerText = nv;
                  el.dispatchEvent(new Event('input', {{ bubbles: true, composed: true }}));
                }} else {{
                  setNativeValue(el, nv);
                }}
                const isPwd = (tag === 'input' && (el.type || '').toLowerCase() === 'password');
                return {{ ok: true, action: req.act, tag, name, value_after: isPwd ? '[REDACTED]' : String(el.isContentEditable ? el.innerText : el.value).slice(0, 120), center: [cx, cy], verified_effect: true }};
              }}
              if (req.act === 'select_option') {{
                el.focus();
                let matched = false;
                for (const opt of Array.from(el.options || [])) {{
                  if (opt.value === req.value || opt.text.trim() === req.value || opt.text.toLowerCase().includes(req.value.toLowerCase())) {{
                    el.value = opt.value;
                    matched = true;
                    break;
                  }}
                }}
                el.dispatchEvent(new Event('input', {{ bubbles: true, composed: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true, composed: true }}));
                return {{ ok: matched, action: 'select_option', tag, name, value_after: String(el.value || ''), center: [cx, cy], verified_effect: matched }};
              }}
              if (req.act === 'check' || req.act === 'uncheck' || req.act === 'toggle') {{
                const want = req.act === 'toggle' ? !el.checked : (req.act === 'check');
                if (el.checked !== want) el.click();
                return {{ ok: true, action: req.act, tag, name, checked: !!el.checked, center: [cx, cy], verified_effect: true }};
              }}
              // Click / dblclick / hover -> prefer CDP browser-trusted Input.dispatchMouseEvent (`isTrusted: true`,
              // fires full pointerdown->mousedown->mouseup->click for React/Radix/Electron) when unobstructed;
              // gracefully fall back to DOM el.click() if covered by sticky chrome!
              if (req.act === 'click' || req.act === 'invoke') {{
                el.focus();
                const hit = document.elementFromPoint(cx, cy);
                const rootHost = (el.getRootNode && el.getRootNode().host) ? el.getRootNode().host : null;
                const unobstructed = !!(hit && (hit === el || el.contains(hit) || (rootHost && (hit === rootHost || rootHost.contains(hit)))));
                if (unobstructed && cx >= 0 && cy >= 0 && cx <= window.innerWidth && cy <= window.innerHeight) {{
                  return {{ ok: true, action: 'click', need_cdp_mouse: true, click_delivery: 'cdp_trusted_mouse', tag, name, center: [cx, cy] }};
                }}
                el.click();
                return {{ ok: true, action: 'click', need_cdp_mouse: false, click_delivery: 'dom_click_fallback', tag, name, center: [cx, cy], verified_effect: true }};
              }}
              return {{ ok: true, action: req.act, need_cdp_mouse: true, click_delivery: 'cdp_trusted_mouse', tag, name, center: [cx, cy] }};
            }})()
            """
            res = sess.eval_js(action_js, await_promise=False)
            if not isinstance(res, dict):
                return {"ok": False, "error": "Unexpected CDP action response."}
            if not res.get("ok"):
                return res

            # Fire real browser-trusted CDP Input.dispatchMouseEvent (still 0.0px OS cursor movement & 0 focus steal!)
            if res.get("need_cdp_mouse") and res.get("center"):
                cx, cy = int(res["center"][0]), int(res["center"][1])
                sess.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy})
                if act in ("click", "invoke"):
                    sess.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
                    sess.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})
                elif act == "dblclick":
                    for cnt in (1, 2):
                        sess.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": cnt})
                        sess.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": cnt})
                res["verified_effect"] = True

            # Redact any returned text/value before leaving capture layer
            if "text" in res and isinstance(res["text"], str):
                res["text"], rtags = privacy_guard.redact_text(res["text"])
                if rtags:
                    res["redacted"] = True
            if "value_after" in res and isinstance(res["value_after"], str):
                res["value_after"], vtags = privacy_guard.redact_text(res["value_after"])
                if vtags:
                    res["redacted"] = True

            res["tier"] = "0.5_cdp"
            res["target_id"] = tgt["target_id"]
            res["ref"] = ref
            res["real_mouse_untouched"] = True
            res["focus_untouched"] = True
            res["elapsed_ms"] = int((time.time() - t0) * 1000)
            return res
    except Exception as e:
        return {"ok": False, "error": f"CDP act failed: {type(e).__name__}: {e}"}


def eval_cdp_js(
    expression: str,
    target: str = "",
    port: int = 0,
    url_keyword: str = "",
    title_keyword: str = "",
    await_promise: bool = True,
) -> dict[str, Any]:
    """Run controlled JavaScript in a Chromium/Electron CDP target with privacy enforcement & output redaction."""
    tgt, err = _resolve_target(target=target, port=port, url_keyword=url_keyword, title_keyword=title_keyword)
    if not tgt:
        return {"ok": False, "error": err}
    if tgt.get("privacy_blocked"):
        return {"ok": False, "privacy_blocked": True, "error": "CDP eval blocked by capture-layer privacy guard."}

    t0 = time.time()
    try:
        with CDPSession(tgt["ws_url"]) as sess:
            live_url = str(sess.eval_js("location.href", await_promise=False) or "")
            live_title = str(sess.eval_js("document.title", await_promise=False) or "")
            verdict = check_cdp_privacy(title=live_title, url=live_url)
            if verdict.blocked:
                return {"ok": False, "privacy_blocked": True, "error": verdict.reason, "privacy": verdict.to_dict()}
            val = sess.eval_js(expression, await_promise=await_promise)
        raw_str = json.dumps(val, ensure_ascii=False) if not isinstance(val, str) else val
        safe_str, tags = privacy_guard.redact_text(raw_str, max_len=8000)
        return {
            "ok": True,
            "tier": "0.5_cdp",
            "target_id": tgt["target_id"],
            "redacted": bool(tags),
            "result": safe_str if tags or isinstance(val, str) else val,
            "elapsed_ms": int((time.time() - t0) * 1000),
        }
    except Exception as e:
        return {"ok": False, "error": f"CDP eval failed: {type(e).__name__}: {e}"}
