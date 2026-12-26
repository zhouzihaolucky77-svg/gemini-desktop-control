#!/usr/bin/env python3
"""Quantitative Hot-Path Profiler for desktop-control v8.5 (Pixel Diff, RGBA->PBGRA, Redaction & Event Filtering)."""
from __future__ import annotations

import json
import os
import sys
import time

import numpy as np
from PIL import Image

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import overlay
from kernel import privacy_guard
import vision_tools


def bench_fn(fn, iters: int) -> dict[str, float]:
    # Warmup
    fn()
    ts = []
    for _ in range(iters):
        t0 = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t0) * 1000.0)
    arr = np.array(ts)
    return {
        "iters": iters,
        "mean_ms": round(float(arr.mean()), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "ops_per_sec": round(1000.0 / max(1e-6, float(arr.mean())), 1),
    }


def main() -> None:
    rng = np.random.default_rng(7)
    arr_a = rng.integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
    arr_b = arr_a.copy()
    arr_b[200:500, 400:900] = rng.integers(0, 255, size=(300, 500, 3), dtype=np.uint8)
    img_a = Image.fromarray(arr_a, mode="RGB")
    img_b = Image.fromarray(arr_b, mode="RGB")

    # Stride-subsampled pure NumPy diff candidate (0 PIL resize overhead!)
    def fast_stride_diff() -> float:
        a = np.asarray(img_a, dtype=np.uint8)[::6, ::6]
        b = np.asarray(img_b, dtype=np.uint8)[::6, ::6]
        return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16))))

    sprite_im = Image.fromarray(rng.integers(0, 255, size=(240, 340, 4), dtype=np.uint8), mode="RGBA")
    big_im = Image.fromarray(rng.integers(0, 255, size=(1080, 1920, 4), dtype=np.uint8), mode="RGBA")

    sample_text = (
        "Window: VS Code - config.yaml | user=13912345678 | "
        "token=sk-abcdef1234567890xyz | normal status line without secrets " * 25
    )

    # High-frequency WinEvent filter simulation (1000 events burst)
    throttle: dict[int, float] = {}
    def event_burst_1000():
        kept = 0
        now_m = time.monotonic()
        for i in range(1000):
            h = (i % 16) + 1000
            if (now_m - throttle.get(h, 0.0)) >= 0.08:
                throttle[h] = now_m
                kept += 1
        return kept

    results = {
        "pixel_diff_1080p_current_pil": bench_fn(lambda: vision_tools.image_diff_score(img_a, img_b), 40),
        "pixel_diff_1080p_stride_numpy": bench_fn(fast_stride_diff, 40),
        "rgba_to_pbgra_pip_340x240": bench_fn(lambda: overlay.pil_to_pbgra(sprite_im), 80),
        "rgba_to_pbgra_1080p": bench_fn(lambda: overlay.pil_to_pbgra(big_im), 20),
        "redact_text_4kb": bench_fn(lambda: privacy_guard.redact_text(sample_text), 100),
        "winevent_throttle_1000_burst": bench_fn(event_burst_1000, 50),
    }
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
