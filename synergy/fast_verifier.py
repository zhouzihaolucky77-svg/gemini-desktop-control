#!/usr/bin/env python3
"""Big-Small Model Synergy Sidecar: S0 Deterministic -> S1 Local VLM/LLM -> S2 Cloud Flash-Lite (desktop-control v8.0).

Offloads routine local verification, screen-state classification, and noisy UIA/OCR extraction
from expensive Flagship models onto 3 cascaded ultra-fast tiers:
  - Tier S0 (Deterministic Local, 0ms-40ms, 0 tokens, $0):
      Exact UIA ElementIR, WinRT OCR, Win32 title & filesystem assertions.
  - Tier S1 (Local OpenAI-Compatible Small Model, $0 cloud):
      Ollama (`127.0.0.1:11434`), LM Studio (`127.0.0.1:1234`), or `DESKTOP_CONTROL_LOCAL_VLM_URL`.
  - Tier S2 (Cloud Flash-Lite Sidecar, ~0.8-1.5s, tiny quota footprint):
      Current `google-genai` SDK (`gemini-flash-lite-latest` / `DESKTOP_CONTROL_SMALL_MODEL`)
      strictly gated by capture-layer `privacy_guard` (blacklisted windows refused, password boxes
      pixel-blurred, text secrets redacted) and optional `local_only=True` hard offline lock.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import socket
import threading
import time
from typing import Any, Optional

from PIL import Image
import win32gui

from kernel import privacy_guard
import state_engine
import vision_tools

DEFAULT_GEMINI_SMALL_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
]


class SynergyTelemetry:
    """Thread-safe quota-saving telemetry for Big-Small Model Synergy."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.s0_hits = 0
        self.s1_hits = 0
        self.s2_hits = 0
        self.total_small_tokens = 0
        self.flagship_tokens_saved_est = 0
        self.total_latency_ms = 0.0
        self.last_model = ""
        self.last_tier = ""

    def record(self, tier: str, model: str, elapsed_ms: float, small_tokens: int, saved_est: int) -> None:
        with self._lock:
            if tier.startswith("S0"):
                self.s0_hits += 1
            elif tier.startswith("S1"):
                self.s1_hits += 1
            elif tier.startswith("S2"):
                self.s2_hits += 1
            self.total_small_tokens += int(small_tokens)
            self.flagship_tokens_saved_est += int(saved_est)
            self.total_latency_ms += float(elapsed_ms)
            self.last_model = model
            self.last_tier = tier

    def reset(self) -> None:
        with self._lock:
            self.s0_hits = self.s1_hits = self.s2_hits = 0
            self.total_small_tokens = 0
            self.flagship_tokens_saved_est = 0
            self.total_latency_ms = 0.0
            self.last_model = ""
            self.last_tier = ""

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            total = self.s0_hits + self.s1_hits + self.s2_hits
            return {
                "total_calls": total,
                "s0_local_zero_token_hits": self.s0_hits,
                "s1_local_model_hits": self.s1_hits,
                "s2_flash_lite_hits": self.s2_hits,
                "small_model_tokens_used": self.total_small_tokens,
                "flagship_tokens_saved_est": self.flagship_tokens_saved_est,
                "avg_latency_ms": round(self.total_latency_ms / max(1, total), 1),
                "last_tier": self.last_tier,
                "last_model": self.last_model,
            }


SYNERGY_STATS = SynergyTelemetry()


def _probe_tcp(host: str, port: int, timeout: float = 0.12) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((host, int(port))) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def discover_synergy_backends() -> dict[str, Any]:
    """Inspect available S0 / S1 / S2 verification backends without leaking any secret keys."""
    local_url = (os.environ.get("DESKTOP_CONTROL_LOCAL_VLM_URL") or "").strip()
    local_kind = "custom_local" if local_url else ""
    if not local_url:
        if _probe_tcp("127.0.0.1", 11434):
            local_url = "http://127.0.0.1:11434/v1"
            local_kind = "ollama"
        elif _probe_tcp("127.0.0.1", 1234):
            local_url = "http://127.0.0.1:1234/v1"
            local_kind = "lm_studio"

    has_gemini_key = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    has_genai_sdk = False
    try:
        import google.genai  # noqa: F401
        has_genai_sdk = True
    except Exception:
        pass

    pref_model = (os.environ.get("DESKTOP_CONTROL_SMALL_MODEL") or "").strip() or DEFAULT_GEMINI_SMALL_MODELS[0]
    oai_small_url = (os.environ.get("DESKTOP_CONTROL_SMALL_API_URL") or "").strip()
    oai_small_key = (os.environ.get("DESKTOP_CONTROL_SMALL_API_KEY") or "").strip()
    oai_small_model = (os.environ.get("DESKTOP_CONTROL_SMALL_API_MODEL") or "").strip()
    if not oai_small_url and os.environ.get("DEEPSEEK_API_KEY"):
        oai_small_url = "https://api.deepseek.com/v1"
        oai_small_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        oai_small_model = oai_small_model or "deepseek-chat"
    elif not oai_small_url and os.environ.get("ARK_API_KEY") and os.environ.get("ARK_SMALL_MODEL"):
        oai_small_url = "https://ark.cn-beijing.volces.com/api/v3"
        oai_small_key = os.environ.get("ARK_API_KEY", "").strip()
        oai_small_model = os.environ.get("ARK_SMALL_MODEL", "").strip()

    return {
        "S0_deterministic": {"available": True, "cost": "$0 / 0 tokens"},
        "S1_local_small_model": {
            "available": bool(local_url),
            "provider": local_kind or "none",
            "base_url": local_url,
            "model": (os.environ.get("DESKTOP_CONTROL_LOCAL_VLM_MODEL") or "qwen2.5vl:3b").strip(),
        },
        "S2_cloud_flash_lite": {
            "available": bool(has_gemini_key and has_genai_sdk),
            "provider": "google-genai" if (has_gemini_key and has_genai_sdk) else "unavailable",
            "default_model": pref_model,
        },
        "S2_cloud_openai_compat": {
            "available": bool(oai_small_url and oai_small_key and oai_small_model),
            "base_url": oai_small_url,
            "model": oai_small_model,
        },
    }


def _encode_jpeg_bytes(img: Image.Image, max_width: int = 960, quality: int = 82) -> bytes:
    out = img.convert("RGB")
    if max_width > 0 and out.width > max_width:
        out = out.resize((max_width, max(1, int(out.height * max_width / out.width))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _parse_json_object(raw: str) -> dict[str, Any]:
    txt = (raw or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", txt)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {"raw_text": txt[:600]}


def _call_s1_local_openai(
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    jpeg_bytes: Optional[bytes] = None,
    timeout: float = 15.0,
    api_key: str = "",
) -> tuple[dict[str, Any], int]:
    import httpx

    content: Any
    if jpeg_bytes:
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        content = [
            {"type": "text", "text": user_prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]
    else:
        content = user_prompt

    payload = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    url = base_url.rstrip("/") + "/chat/completions"
    low_u = url.lower()
    is_loopback = any(h in low_u for h in ("//127.0.0.1", "//localhost", "//[::1]"))
    proxy_url = None if is_loopback else _resolve_system_proxy()
    with httpx.Client(
        proxy=proxy_url,
        trust_env=not is_loopback,
        timeout=httpx.Timeout(connect=4.0, read=timeout, write=6.0, pool=4.0),
        follow_redirects=True,
    ) as client:
        r = client.post(url, json=payload, headers=headers)
        r.raise_for_status()
        data = r.json()
    text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    tok = int((data.get("usage") or {}).get("total_tokens") or 0)
    return _parse_json_object(text), tok


def _resolve_system_proxy() -> Optional[str]:
    """Honor standard env proxies or Windows WinINet system proxy (`ProxyEnable=1`) for httpx / google-genai."""
    for k in ("DESKTOP_CONTROL_PROXY", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        v = (os.environ.get(k) or "").strip()
        if v:
            return v if "://" in v else f"http://{v}"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            en, _ = winreg.QueryValueEx(k, "ProxyEnable")
            if int(en) == 1:
                srv, _ = winreg.QueryValueEx(k, "ProxyServer")
                srv_s = str(srv or "").strip()
                if srv_s:
                    # Handle `http=...;https=...` format as well as `host:port`
                    if "=" in srv_s:
                        parts = dict(p.split("=", 1) for p in srv_s.split(";") if "=" in p)
                        srv_s = (parts.get("https") or parts.get("http") or "").strip()
                    if srv_s:
                        return srv_s if "://" in srv_s else f"http://{srv_s}"
    except Exception:
        pass
    return None


def _call_s2_gemini_flash_lite(
    model_candidates: list[str],
    system_prompt: str,
    user_prompt: str,
    jpeg_bytes: Optional[bytes] = None,
    timeout: float = 14.0,
) -> tuple[dict[str, Any], str, int]:
    from google import genai
    from google.genai import types
    import httpx

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    proxy_url = _resolve_system_proxy()
    http_client = httpx.Client(
        proxy=proxy_url,
        timeout=httpx.Timeout(connect=4.0, read=float(timeout), write=6.0, pool=4.0),
        follow_redirects=True,
    )
    try:
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(httpx_client=http_client),
        )
        parts: list[Any] = [user_prompt]
        if jpeg_bytes:
            parts.append(types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"))

        last_err: Optional[Exception] = None
        for mdl in model_candidates:
            try:
                resp = client.models.generate_content(
                    model=mdl,
                    contents=parts,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.1,
                        response_mime_type="application/json",
                        max_output_tokens=512,
                    ),
                )
                txt = (getattr(resp, "text", None) or "").strip()
                usage = getattr(resp, "usage_metadata", None)
                toks = int(getattr(usage, "total_token_count", 0) or 0)
                return _parse_json_object(txt), mdl, toks
            except Exception as e:
                last_err = e
                continue
        raise RuntimeError(f"S2 Gemini Flash-Lite failed on {model_candidates}: {last_err}")
    finally:
        try:
            http_client.close()
        except Exception:
            pass


def _capture_privacy_safe_window_for_synergy(hwnd: int) -> tuple[Optional[Image.Image], str, str]:
    """Capture & privacy-mask window image + compact redacted ElementIR markdown before ANY model sees it."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return None, "", "invalid_hwnd"
    verdict = privacy_guard.check_window_privacy(hwnd)
    if verdict.blocked:
        return None, "", f"privacy_blocked:{verdict.reason}"

    obs = state_engine.observe_window_state(hwnd=hwnd, include_ocr="never", include_screenshot=False, max_elements=50)
    if obs.get("privacy_blocked"):
        return None, "", f"privacy_blocked:{obs.get('error', '')}"

    md_tree = str(obs.get("markdown_tree") or "")[:3000]
    img, win_rect, cap_mode = vision_tools.capture_window_image(hwnd)
    if img is not None:
        # Mask any redacted/password UIA controls on pixels BEFORE encoding JPEG!
        sens_rects = [
            e["rect"] for e in (obs.get("elements") or [])
            if e.get("redacted") and e.get("rect") and ((e["rect"][3] - e["rect"][1]) <= 96 or "uia_password" in (e.get("privacy_tags") or []))
        ]
        if sens_rects:
            img, _ = privacy_guard.mask_sensitive_regions(img, win_rect, sens_rects)
    return img, md_tree, cap_mode


def run_fast_verify(
    goal: str,
    hwnd: int = 0,
    expect_text: str = "",
    forbid_text: str = "",
    expect_file: str = "",
    expect_window_title: str = "",
    include_screenshot: bool = True,
    local_only: bool = False,
    model: str = "",
) -> dict[str, Any]:
    """Cascaded S0 -> S1 -> S2 fast local verification saving flagship model turns & vision tokens."""
    t0 = time.perf_counter()

    # Capture-layer privacy check FIRST
    if hwnd and win32gui.IsWindow(hwnd):
        verdict = privacy_guard.check_window_privacy(hwnd)
        if verdict.blocked:
            return {"ok": False, "privacy_blocked": True, "error": verdict.reason, "privacy": verdict.to_dict()}

    # ── Tier S0: Deterministic Local Zero-Token Checks (0 tokens, $0) ─────────
    s0_checks: list[dict[str, Any]] = []
    if expect_file:
        fp = os.path.abspath(os.path.expandvars(os.path.expanduser(expect_file)))
        ex = os.path.exists(fp)
        s0_checks.append({"check": "expect_file", "target": fp, "passed": ex})

    if expect_window_title and hwnd and win32gui.IsWindow(hwnd):
        wt = win32gui.GetWindowText(hwnd) or ""
        s0_checks.append({"check": "expect_window_title", "actual": wt[:80], "passed": expect_window_title.lower() in wt.lower()})

    md_tree = ""
    safe_img: Optional[Image.Image] = None
    if (expect_text or forbid_text) and hwnd and win32gui.IsWindow(hwnd):
        obs = state_engine.observe_window_state(hwnd=hwnd, include_ocr="auto", include_screenshot=False, max_elements=65)
        md_tree = str(obs.get("markdown_tree") or "")
        hay = md_tree.lower()
        # Also include full status_texts & element values
        for e in (obs.get("elements") or []):
            hay += " " + str(e.get("name") or "").lower()
            st = e.get("state") or {}
            if "value" in st:
                hay += " " + str(st["value"]).lower()
        # If expect_text wasn't in UIA, try fast WinRT OCR (after capture-layer pixel masking) before giving up on S0!
        if expect_text and (expect_text.lower() not in hay):
            img_o, win_rect_o, _ = vision_tools.capture_window_image(hwnd)
            if img_o is not None:
                sens_rects_o = [
                    e["rect"] for e in (obs.get("elements") or [])
                    if e.get("redacted") and e.get("rect") and ((e["rect"][3] - e["rect"][1]) <= 96 or "uia_password" in (e.get("privacy_tags") or []))
                ]
                if sens_rects_o:
                    img_o, _ = privacy_guard.mask_sensitive_regions(img_o, win_rect_o, sens_rects_o)
                wl, wt = win_rect_o[0], win_rect_o[1]
                ores = vision_tools.run_winrt_ocr(img_o, offset_x=wl, offset_y=wt)
                if ores.get("ok"):
                    hay += " " + " ".join(str(ln.get("text") or "").lower() for ln in (ores.get("lines") or []))
        if expect_text:
            s0_checks.append({"check": "expect_text", "needle": expect_text, "passed": expect_text.lower() in hay})
        if forbid_text:
            s0_checks.append({"check": "forbid_text", "needle": forbid_text, "passed": forbid_text.lower() not in hay})

    if s0_checks:
        all_ok = all(c["passed"] for c in s0_checks)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        saved_est = 1400
        SYNERGY_STATS.record("S0_local_deterministic", "deterministic_rules", elapsed_ms, 0, saved_est)
        failed_names = [c["check"] for c in s0_checks if not c["passed"]]
        return {
            "ok": True,
            "passed": all_ok,
            "confidence": 1.0,
            "tier_used": "S0_local_deterministic",
            "model": "deterministic_rules",
            "reason": "All local deterministic assertions passed." if all_ok else f"Failed deterministic checks: {failed_names}",
            "suggested_fix": "" if all_ok else f"Inspect failed checks: {failed_names}",
            "checks": s0_checks,
            "small_model_tokens": 0,
            "flagship_tokens_saved_est": saved_est,
            "elapsed_ms": elapsed_ms,
        }

    # ── Prepare privacy-sanitized visual/text context for S1 / S2 small model ──
    if hwnd and win32gui.IsWindow(hwnd):
        safe_img, md_tree, cap_mode = _capture_privacy_safe_window_for_synergy(hwnd)
        if str(cap_mode).startswith("privacy_blocked"):
            return {"ok": False, "privacy_blocked": True, "error": cap_mode}

    jpeg_bytes = _encode_jpeg_bytes(safe_img, max_width=960) if (include_screenshot and safe_img is not None) else None
    safe_goal, _ = privacy_guard.redact_text(goal, max_len=600)
    safe_md, _ = privacy_guard.redact_text(md_tree, max_len=2800)

    sys_p = (
        "You are an ultra-fast desktop UI verification sidecar. Evaluate whether the desktop state satisfies the goal. "
        "Respond strictly as compact JSON: "
        '{"passed": true/false, "confidence": 0.0-1.0, "reason": "short concise explanation", "suggested_fix": "next action if failed else empty string"}.'
    )
    usr_p = f"Goal to verify: {safe_goal}\n\nWindow ElementIR snapshot:\n{safe_md or '(image-only verification)'}"

    backends = discover_synergy_backends()

    # ── Tier S1: Local OpenAI-Compatible Small Model ($0 cloud) ───────────────
    if backends["S1_local_small_model"]["available"]:
        try:
            s1_url = backends["S1_local_small_model"]["base_url"]
            s1_mdl = model.strip() or backends["S1_local_small_model"]["model"]
            parsed, toks = _call_s1_local_openai(s1_url, s1_mdl, sys_p, usr_p, jpeg_bytes=jpeg_bytes)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            saved_est = 1600 if jpeg_bytes else 900
            SYNERGY_STATS.record("S1_local_small_model", s1_mdl, elapsed_ms, toks, saved_est)
            return {
                "ok": True,
                "passed": bool(parsed.get("passed", False)),
                "confidence": float(parsed.get("confidence", 0.8)),
                "tier_used": "S1_local_small_model",
                "model": s1_mdl,
                "reason": str(parsed.get("reason") or parsed.get("raw_text") or "")[:300],
                "suggested_fix": str(parsed.get("suggested_fix") or "")[:200],
                "small_model_tokens": toks,
                "flagship_tokens_saved_est": saved_est,
                "elapsed_ms": elapsed_ms,
            }
        except Exception:
            if local_only:
                return {"ok": False, "tier_used": "S1_local_small_model", "error": "Local small model call failed and local_only=True."}

    if local_only:
        return {
            "ok": False,
            "tier_used": "S0_local_only",
            "error": "local_only=True and no deterministic assertions or local S1 small model available. Pass expect_text/expect_file or start Ollama/LM Studio.",
        }

    # ── Tier S2: Ultra-Fast Cloud Small Model (`gemini-flash-lite-latest`) ────
    if backends["S2_cloud_flash_lite"]["available"]:
        pref = (model or "").strip() or (os.environ.get("DESKTOP_CONTROL_SMALL_MODEL") or "").strip()
        cands = list(dict.fromkeys(([pref] if pref else []) + DEFAULT_GEMINI_SMALL_MODELS))
        try:
            parsed, used_mdl, toks = _call_s2_gemini_flash_lite(cands, sys_p, usr_p, jpeg_bytes=jpeg_bytes)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            saved_est = 1800 if jpeg_bytes else 1000
            SYNERGY_STATS.record("S2_cloud_flash_lite", used_mdl, elapsed_ms, toks, saved_est)
            return {
                "ok": True,
                "passed": bool(parsed.get("passed", False)),
                "confidence": float(parsed.get("confidence", 0.85)),
                "tier_used": "S2_cloud_flash_lite",
                "model": used_mdl,
                "reason": str(parsed.get("reason") or parsed.get("raw_text") or "")[:300],
                "suggested_fix": str(parsed.get("suggested_fix") or "")[:200],
                "small_model_tokens": toks,
                "flagship_tokens_saved_est": saved_est,
                "elapsed_ms": elapsed_ms,
            }
        except Exception as e:
            if not backends["S2_cloud_openai_compat"]["available"]:
                return {"ok": False, "tier_used": "S2_cloud_flash_lite", "error": f"{type(e).__name__}: {e}"}

    # ── Tier S2-B: OpenAI-Compatible Domestic/Custom Cloud Small Model ────────
    if backends["S2_cloud_openai_compat"]["available"]:
        try:
            cfg_o = backends["S2_cloud_openai_compat"]
            o_key = (os.environ.get("DESKTOP_CONTROL_SMALL_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("ARK_API_KEY") or "").strip()
            o_mdl = model.strip() or cfg_o["model"]
            # DeepSeek text-only models reject image_url; send text-only unless model supports vision
            send_img = jpeg_bytes if any(k in o_mdl.lower() for k in ("vision", "vl", "4o", "4v", "gemini")) else None
            parsed, toks = _call_s1_local_openai(cfg_o["base_url"], o_mdl, sys_p, usr_p, jpeg_bytes=send_img, api_key=o_key)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            saved_est = 1500 if send_img else 1000
            SYNERGY_STATS.record("S2_cloud_openai_compat", o_mdl, elapsed_ms, toks, saved_est)
            return {
                "ok": True,
                "passed": bool(parsed.get("passed", False)),
                "confidence": float(parsed.get("confidence", 0.82)),
                "tier_used": "S2_cloud_openai_compat",
                "model": o_mdl,
                "reason": str(parsed.get("reason") or parsed.get("raw_text") or "")[:300],
                "suggested_fix": str(parsed.get("suggested_fix") or "")[:200],
                "small_model_tokens": toks,
                "flagship_tokens_saved_est": saved_est,
                "elapsed_ms": elapsed_ms,
            }
        except Exception as e:
            return {"ok": False, "tier_used": "S2_cloud_openai_compat", "error": f"{type(e).__name__}: {e}"}

    return {
        "ok": False,
        "error": "No S1 local model or S2 cloud small model configured; pass deterministic expect_text/expect_file for S0 0-token verification.",
        "backends": backends,
    }


def run_fast_extract(
    instruction: str,
    text: str = "",
    hwnd: int = 0,
    schema_hint: str = "",
    local_only: bool = False,
    model: str = "",
) -> dict[str, Any]:
    """Distill noisy raw UIA/OCR/log/page text into tiny structured JSON via small model (saves 80-95% flagship tokens!)."""
    t0 = time.perf_counter()
    raw_src = text or ""
    if not raw_src and hwnd and win32gui.IsWindow(hwnd):
        verdict = privacy_guard.check_window_privacy(hwnd)
        if verdict.blocked:
            return {"ok": False, "privacy_blocked": True, "error": verdict.reason}
        obs = state_engine.observe_window_state(hwnd=hwnd, include_ocr="auto", include_screenshot=False, max_elements=85)
        raw_src = str(obs.get("markdown_tree") or "")

    if not raw_src.strip():
        return {"ok": False, "error": "No source text or window content available to extract."}

    safe_src, red_tags = privacy_guard.redact_text(raw_src, max_len=14000)
    safe_inst, _ = privacy_guard.redact_text(instruction, max_len=500)
    raw_tokens_est = max(1, len(safe_src) // 3)

    sys_p = (
        "You are a precision data extraction sidecar for a flagship desktop agent. "
        "Extract ONLY the requested structured JSON from the provided desktop content, concisely and accurately."
    )
    usr_p = f"Instruction: {safe_inst}\n"
    if schema_hint:
        usr_p += f"Desired JSON shape: {schema_hint}\n"
    usr_p += f"\n--- SOURCE CONTENT ---\n{safe_src}"

    backends = discover_synergy_backends()
    if backends["S1_local_small_model"]["available"]:
        try:
            s1_url = backends["S1_local_small_model"]["base_url"]
            s1_mdl = model.strip() or backends["S1_local_small_model"]["model"]
            parsed, toks = _call_s1_local_openai(s1_url, s1_mdl, sys_p, usr_p, jpeg_bytes=None)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            out_toks = max(1, len(json.dumps(parsed, ensure_ascii=False)) // 3)
            saved_est = max(0, raw_tokens_est - out_toks)
            SYNERGY_STATS.record("S1_local_small_model", s1_mdl, elapsed_ms, toks, saved_est)
            return {
                "ok": True,
                "tier_used": "S1_local_small_model",
                "model": s1_mdl,
                "input_redacted": bool(red_tags),
                "data": parsed,
                "small_model_tokens": toks,
                "flagship_tokens_saved_est": saved_est,
                "elapsed_ms": elapsed_ms,
            }
        except Exception:
            if local_only:
                return {"ok": False, "error": "S1 local small model failed and local_only=True."}

    if local_only:
        return {"ok": False, "error": "local_only=True and no S1 local small model is running."}

    if backends["S2_cloud_flash_lite"]["available"]:
        pref = (model or "").strip() or (os.environ.get("DESKTOP_CONTROL_SMALL_MODEL") or "").strip()
        cands = list(dict.fromkeys(([pref] if pref else []) + DEFAULT_GEMINI_SMALL_MODELS))
        try:
            parsed, used_mdl, toks = _call_s2_gemini_flash_lite(cands, sys_p, usr_p, jpeg_bytes=None)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            out_toks = max(1, len(json.dumps(parsed, ensure_ascii=False)) // 3)
            saved_est = max(0, raw_tokens_est - out_toks)
            SYNERGY_STATS.record("S2_cloud_flash_lite", used_mdl, elapsed_ms, toks, saved_est)
            return {
                "ok": True,
                "tier_used": "S2_cloud_flash_lite",
                "model": used_mdl,
                "input_redacted": bool(red_tags),
                "data": parsed,
                "small_model_tokens": toks,
                "flagship_tokens_saved_est": saved_est,
                "elapsed_ms": elapsed_ms,
            }
        except Exception as e:
            if not backends["S2_cloud_openai_compat"]["available"]:
                return {"ok": False, "tier_used": "S2_cloud_flash_lite", "error": f"{type(e).__name__}: {e}"}

    if backends["S2_cloud_openai_compat"]["available"]:
        try:
            cfg_o = backends["S2_cloud_openai_compat"]
            o_key = (os.environ.get("DESKTOP_CONTROL_SMALL_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("ARK_API_KEY") or "").strip()
            o_mdl = model.strip() or cfg_o["model"]
            parsed, toks = _call_s1_local_openai(cfg_o["base_url"], o_mdl, sys_p, usr_p, jpeg_bytes=None, api_key=o_key)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            out_toks = max(1, len(json.dumps(parsed, ensure_ascii=False)) // 3)
            saved_est = max(0, raw_tokens_est - out_toks)
            SYNERGY_STATS.record("S2_cloud_openai_compat", o_mdl, elapsed_ms, toks, saved_est)
            return {
                "ok": True,
                "tier_used": "S2_cloud_openai_compat",
                "model": o_mdl,
                "input_redacted": bool(red_tags),
                "data": parsed,
                "small_model_tokens": toks,
                "flagship_tokens_saved_est": saved_est,
                "elapsed_ms": elapsed_ms,
            }
        except Exception as e:
            return {"ok": False, "tier_used": "S2_cloud_openai_compat", "error": f"{type(e).__name__}: {e}"}

    return {"ok": False, "error": "No S1 local small model or S2 cloud small model available.", "backends": backends}
