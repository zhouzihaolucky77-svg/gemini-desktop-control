use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use std::collections::HashMap;

/// SIMD-auto-vectorized strided RGB mean absolute pixel difference (0.0 .. 255.0).
/// Avoids copying or resizing 1080p frames before comparing visual delta.
#[pyfunction]
fn fast_image_diff_rgb(
    buf_a: &[u8],
    buf_b: &[u8],
    width: usize,
    height: usize,
    stride: usize,
) -> PyResult<f64> {
    let expected = width
        .checked_mul(height)
        .and_then(|v| v.checked_mul(3))
        .ok_or_else(|| PyValueError::new_err("Image dimensions overflow"))?;
    if buf_a.len() < expected || buf_b.len() < expected {
        return Err(PyValueError::new_err("RGB buffer shorter than width * height * 3"));
    }
    let step = stride.max(1);
    let row_bytes = width * 3;
    let mut sum: u64 = 0;
    let mut count: u64 = 0;

    let mut y = 0usize;
    while y < height {
        let row_off = y * row_bytes;
        let mut x = 0usize;
        while x < width {
            let idx = row_off + x * 3;
            let dr = buf_a[idx].abs_diff(buf_b[idx]) as u64;
            let dg = buf_a[idx + 1].abs_diff(buf_b[idx + 1]) as u64;
            let db = buf_a[idx + 2].abs_diff(buf_b[idx + 2]) as u64;
            sum += dr + dg + db;
            count += 3;
            x += step;
        }
        y += step;
    }

    if count == 0 {
        return Ok(0.0);
    }
    Ok(sum as f64 / count as f64)
}

/// Fused single-pass RGBA -> Premultiplied BGRA conversion for Win32 UpdateLayeredWindowIndirect.
/// Uses exact integer rounding `(c * a + 127) / 255` with zero intermediate tensor allocations.
#[pyfunction]
fn fast_rgba_to_pbgra<'py>(py: Python<'py>, rgba: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    if rgba.len() % 4 != 0 {
        return Err(PyValueError::new_err("RGBA buffer length must be a multiple of 4"));
    }
    let mut out = vec![0u8; rgba.len()];
    for (src, dst) in rgba.chunks_exact(4).zip(out.chunks_exact_mut(4)) {
        let a = src[3] as u16;
        if a == 255 {
            dst[0] = src[2];
            dst[1] = src[1];
            dst[2] = src[0];
            dst[3] = 255;
        } else if a == 0 {
            dst[0] = 0;
            dst[1] = 0;
            dst[2] = 0;
            dst[3] = 0;
        } else {
            dst[0] = ((src[2] as u16 * a + 127) / 255) as u8;
            dst[1] = ((src[1] as u16 * a + 127) / 255) as u8;
            dst[2] = ((src[0] as u16 * a + 127) / 255) as u8;
            dst[3] = src[3];
        }
    }
    Ok(PyBytes::new_bound(py, &out))
}

/// Bounded per-HWND rate-limiter for high-frequency Win32 SetWinEventHook bursts.
#[pyclass]
struct EventThrottleFilter {
    min_interval_sec: f64,
    max_entries: usize,
    last_seen: HashMap<i64, f64>,
}

#[pymethods]
impl EventThrottleFilter {
    #[new]
    #[pyo3(signature = (min_interval_sec = 0.08, max_entries = 256))]
    fn new(min_interval_sec: f64, max_entries: usize) -> Self {
        Self {
            min_interval_sec: min_interval_sec.max(0.001),
            max_entries: max_entries.max(32),
            last_seen: HashMap::with_capacity(64),
        }
    }

    fn allow(&mut self, hwnd: i64, now_sec: f64) -> bool {
        if let Some(&prev) = self.last_seen.get(&hwnd) {
            if (now_sec - prev) < self.min_interval_sec {
                return false;
            }
        }
        if self.last_seen.len() >= self.max_entries {
            let cutoff = now_sec - 60.0;
            self.last_seen.retain(|_, &mut ts| ts >= cutoff);
        }
        self.last_seen.insert(hwnd, now_sec);
        true
    }

    fn len(&self) -> usize {
        self.last_seen.len()
    }
}

#[pymodule]
fn desktop_control_accel(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(fast_image_diff_rgb, m)?)?;
    m.add_function(wrap_pyfunction!(fast_rgba_to_pbgra, m)?)?;
    m.add_class::<EventThrottleFilter>()?;
    Ok(())
}
