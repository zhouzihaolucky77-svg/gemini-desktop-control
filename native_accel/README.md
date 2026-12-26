# `desktop_control_accel` — Optional Rust (PyO3) Hot-Path Accelerator

Optional native SIMD extension accelerating the two pixel hot paths identified by `benchmarks/profile_hotpaths.py`:

- `fast_image_diff_rgb`: zero-copy strided 1080p RGB pixel diff
- `fast_rgba_to_pbgra`: fused single-pass RGBA → Premultiplied BGRA for `overlay.py` 140FPS compositor
- `EventThrottleFilter`: bounded per-HWND high-frequency WinEvent burst throttler

## Optional Build (requires Rust toolchain + maturin)

```bash
pip install maturin
cd native_accel
maturin develop --release
```

Once built, `kernel/native_accel.py` automatically switches `backend` from `"optimized_numpy_c_fallback"` to `"rust_pyo3_simd"` with zero code changes! Without Rust installed, `desktop-control` transparently runs on the profiled C-Pillow/NumPy fast path.
