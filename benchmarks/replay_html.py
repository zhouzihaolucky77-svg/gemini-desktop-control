#!/usr/bin/env python3
"""Self-Contained Offline HTML Time-Travel Replay Generator (desktop-control v8.5).

Generates a single zero-CDN interactive HTML5 debugger (`latest_replay.html`) with:
  - Top benchmark scorecard (Score %, Duration, Schema Reduction, Tokens Saved, Privacy Blocks)
  - Interactive timeline scrubber (`←` / `→` / `Space` play/pause, `0.5x` / `1x` / `2x` speed)
  - Filterable 12-task sidebar + live embedded JPEG screenshots with click-to-zoom lightbox
  - Structured input/output JSON & assertion inspector for every recorded desktop action
"""
from __future__ import annotations

import base64
import html
import io
import json
import os
from typing import Any

from PIL import Image


def encode_image_data_uri(img_or_path: Any, max_width: int = 1120, quality: int = 82) -> str:
    """Convert a PIL Image or PNG/JPG file path into a compact `data:image/jpeg;base64,...` URI."""
    try:
        if isinstance(img_or_path, str):
            if not img_or_path or not os.path.isfile(img_or_path):
                return ""
            with Image.open(img_or_path) as raw_im:
                im = raw_im.convert("RGB")
        elif isinstance(img_or_path, Image.Image):
            im = img_or_path.convert("RGB")
        else:
            return ""
        if max_width > 0 and im.width > max_width:
            im = im.resize((max_width, max(1, int(im.height * max_width / im.width))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=quality, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        return ""


_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Gemini Desktop Control v8.5 — Benchmark &amp; Time-Travel Replay</title>
<style>
  :root {
    --bg: #070b14;
    --panel: rgba(15, 23, 42, 0.86);
    --panel-2: rgba(30, 41, 59, 0.55);
    --border: rgba(148, 163, 184, 0.18);
    --text: #f1f5f9;
    --muted: #94a3b8;
    --cyan: #38bdf8;
    --violet: #a855f7;
    --green: #10b981;
    --amber: #f59e0b;
    --red: #f43f5e;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: "Segoe UI", "Microsoft YaHei", system-ui, sans-serif;
    background: radial-gradient(circle at 12% 8%, rgba(56,189,248,0.14), transparent 38%),
                radial-gradient(circle at 88% 12%, rgba(168,85,247,0.14), transparent 42%),
                var(--bg);
    color: var(--text); min-height: 100vh; display: flex; flex-direction: column;
  }
  header {
    padding: 16px 24px; border-bottom: 1px solid var(--border);
    background: rgba(7, 11, 20, 0.88); backdrop-filter: blur(14px);
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 16px;
  }
  .brand { display: flex; align-items: center; gap: 12px; }
  .star {
    width: 34px; height: 34px; border-radius: 10px;
    background: linear-gradient(135deg, #4285f4, #38bdf8, #a855f7);
    display: grid; place-items: center; font-weight: 800; font-size: 18px; color: #fff;
    box-shadow: 0 0 20px rgba(56,189,248,0.35);
  }
  .brand h1 { margin: 0; font-size: 18px; letter-spacing: 0.2px; }
  .brand small { color: var(--muted); font-size: 12px; display: block; margin-top: 2px; }
  .kpis { display: flex; flex-wrap: wrap; gap: 10px; }
  .kpi {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 8px 14px; min-width: 112px;
  }
  .kpi .lbl { font-size: 11px; color: var(--muted); text-transform: uppercase; }
  .kpi .val { font-size: 18px; font-weight: 700; margin-top: 2px; }
  .val.pass { color: var(--green); }
  .val.cyan { color: var(--cyan); }
  .val.violet { color: var(--violet); }
  .val.amber { color: var(--amber); }

  .transport {
    padding: 10px 24px; border-bottom: 1px solid var(--border);
    background: rgba(15, 23, 42, 0.72); display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  }
  button {
    background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 6px 12px; font-size: 13px; cursor: pointer; transition: 0.15s;
  }
  button:hover { border-color: var(--cyan); color: #fff; }
  button.primary { background: linear-gradient(135deg, #2563eb, #0ea5e9); border-color: transparent; font-weight: 600; }
  .scrubber-wrap { flex: 1; min-width: 220px; display: flex; align-items: center; gap: 10px; }
  input[type=range] { flex: 1; accent-color: var(--cyan); cursor: pointer; }
  .step-counter { font-variant-numeric: tabular-nums; font-size: 13px; color: var(--cyan); min-width: 96px; text-align: right; }

  main {
    flex: 1; display: grid; grid-template-columns: 300px 1fr 410px; gap: 14px;
    padding: 14px 20px; min-height: 0;
  }
  @media (max-width: 1220px) { main { grid-template-columns: 260px 1fr; } .inspector { grid-column: 1 / -1; } }
  @media (max-width: 820px) { main { grid-template-columns: 1fr; } }

  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
    display: flex; flex-direction: column; overflow: hidden;
  }
  .card-hdr {
    padding: 10px 14px; border-bottom: 1px solid var(--border); font-size: 13px; font-weight: 600;
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    background: rgba(15, 23, 42, 0.9);
  }
  .sidebar-list { overflow-y: auto; max-height: calc(100vh - 210px); padding: 8px; display: flex; flex-direction: column; gap: 6px; }
  .task-item {
    padding: 9px 11px; border-radius: 10px; border: 1px solid transparent;
    background: rgba(30, 41, 59, 0.4); cursor: pointer; transition: 0.15s;
  }
  .task-item:hover { background: rgba(56, 189, 248, 0.12); border-color: rgba(56,189,248,0.3); }
  .task-item.active { background: rgba(56, 189, 248, 0.18); border-color: var(--cyan); }
  .task-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 12.5px; font-weight: 600; }
  .task-sub { font-size: 11px; color: var(--muted); margin-top: 3px; display: flex; justify-content: space-between; }

  .badge {
    display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600;
  }
  .b-pass { background: rgba(16,185,129,0.18); color: #34d399; border: 1px solid rgba(16,185,129,0.35); }
  .b-fail { background: rgba(244,63,94,0.18); color: #fb7185; border: 1px solid rgba(244,63,94,0.35); }
  .b-tier { background: rgba(56,189,248,0.16); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.32); }

  .stage-body {
    flex: 1; padding: 14px; display: flex; flex-direction: column; align-items: center; justify-content: center;
    background: radial-gradient(circle at center, rgba(30,41,59,0.45), rgba(7,11,20,0.9));
    min-height: 360px; position: relative;
  }
  .stage-body img {
    max-width: 100%; max-height: calc(100vh - 300px); border-radius: 10px;
    border: 1px solid rgba(148,163,184,0.28); box-shadow: 0 12px 38px rgba(0,0,0,0.55); cursor: zoom-in;
  }
  .no-shot {
    width: 100%; max-width: 560px; padding: 24px; border-radius: 12px;
    border: 1px dashed rgba(148,163,184,0.3); background: rgba(15,23,42,0.75); text-align: left;
  }
  .no-shot h3 { margin: 0 0 8px 0; color: var(--cyan); font-size: 15px; }
  .no-shot p { margin: 4px 0; color: var(--muted); font-size: 13px; line-height: 1.5; }

  .insp-body { overflow-y: auto; max-height: calc(100vh - 210px); padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; }
  .kv-grid { display: grid; grid-template-columns: 92px 1fr; gap: 6px 10px; font-size: 12.5px; }
  .kv-k { color: var(--muted); }
  pre {
    margin: 0; padding: 10px 12px; border-radius: 10px; background: #040710;
    border: 1px solid rgba(148,163,184,0.16); color: #cbd5e1; font-size: 11.5px;
    font-family: Consolas, "Cascadia Mono", monospace; overflow-x: auto; max-height: 220px; white-space: pre-wrap; word-break: break-word;
  }
  .sec-title { font-size: 11px; text-transform: uppercase; letter-spacing: 0.6px; color: var(--muted); margin-top: 4px; }
  .assert-row { font-size: 12px; padding: 5px 8px; border-radius: 7px; background: rgba(16,185,129,0.1); border-left: 3px solid var(--green); }
  .assert-row.fail { background: rgba(244,63,94,0.12); border-left-color: var(--red); }

  #lightbox {
    position: fixed; inset: 0; background: rgba(2,6,23,0.92); display: none; place-items: center;
    z-index: 9999; padding: 24px; cursor: zoom-out;
  }
  #lightbox img { max-width: 96vw; max-height: 94vh; border-radius: 10px; border: 1px solid var(--cyan); }
</style>
</head>
<body>
<header>
  <div class="brand">
    <div class="star">✦</div>
    <div>
      <h1>Gemini Desktop Control v8.5 — Time-Travel Replay &amp; Benchmark</h1>
      <small id="metaLine">Loading telemetry…</small>
    </div>
  </div>
  <div class="kpis" id="kpiBar"></div>
</header>

<div class="transport">
  <button id="btnPrev" title="Shortcut: Left Arrow">◀ 上一步</button>
  <button id="btnPlay" class="primary" title="Shortcut: Space">▶ 播放回放</button>
  <button id="btnNext" title="Shortcut: Right Arrow">下一步 ▶</button>
  <button id="btnSpeed">1.0x</button>
  <div class="scrubber-wrap">
    <input type="range" id="scrubber" min="0" max="0" value="0" />
    <span class="step-counter" id="stepCounter">0 / 0</span>
  </div>
</div>

<main>
  <section class="card">
    <div class="card-hdr">
      <span>经典 Windows 跑分任务 (<span id="taskCount">0</span>)</span>
      <select id="filterSel" style="background:#0f172a;color:#e2e8f0;border:1px solid #334155;border-radius:6px;padding:2px 6px;font-size:11px;">
        <option value="all">全部</option>
        <option value="pass">仅通过</option>
        <option value="fail">仅失败</option>
      </select>
    </div>
    <div class="sidebar-list" id="taskList"></div>
  </section>

  <section class="card">
    <div class="card-hdr">
      <span id="stageTitle">画面帧时间旅行</span>
      <span id="stageMeta" class="badge b-tier">Ready</span>
    </div>
    <div class="stage-body" id="stageBody"></div>
  </section>

  <section class="card inspector">
    <div class="card-hdr">
      <span>步骤详情与断言检查器</span>
      <span id="inspStatus" class="badge b-pass">PASS</span>
    </div>
    <div class="insp-body" id="inspBody"></div>
  </section>
</main>

<div id="lightbox" onclick="this.style.display='none'"><img id="lbImg" src="" alt="zoom" /></div>

<script>
const REPORT = __REPORT_JSON__;

// Flatten all task steps into a chronological time-travel timeline
const TIMELINE = [];
(REPORT.tasks || []).forEach((task, ti) => {
  (task.steps || []).forEach((st, si) => {
    TIMELINE.push({ taskIndex: ti, stepIndex: si, task, step: st });
  });
});

let curIdx = 0;
let playing = false;
let timer = null;
const speeds = [0.5, 1.0, 2.0];
let speedIdx = 1;

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function renderHeader() {
  const s = REPORT.summary || {};
  document.getElementById('metaLine').textContent =
    `Run ID: ${REPORT.run_id || ''} · Generated: ${REPORT.generated_at || ''} · OS: ${REPORT.platform || 'Windows'} · Version: ${REPORT.version || 'v8.5'}`;
  const kpis = [
    { lbl: '总跑分', val: `${s.passed_tasks || 0}/${s.total_tasks || 0} (${s.score_pct || 0}%)`, cls: s.failed_tasks ? 'amber' : 'pass' },
    { lbl: '总耗时', val: `${s.total_elapsed_sec || 0}s`, cls: 'cyan' },
    { lbl: 'Schema 瘦身', val: `-${s.schema_reduction_pct || 0}%`, cls: 'violet' },
    { lbl: '估算省 Token', val: `${s.tokens_saved_est || 0}`, cls: 'pass' },
    { lbl: '记录时间帧', val: `${TIMELINE.length}`, cls: 'cyan' },
  ];
  document.getElementById('kpiBar').innerHTML = kpis.map(k =>
    `<div class="kpi"><div class="lbl">${esc(k.lbl)}</div><div class="val ${k.cls}">${esc(k.val)}</div></div>`
  ).join('');
  document.getElementById('taskCount').textContent = (REPORT.tasks || []).length;
  const sc = document.getElementById('scrubber');
  sc.max = Math.max(0, TIMELINE.length - 1);
}

function renderSidebar() {
  const filt = document.getElementById('filterSel').value;
  const activeTaskIdx = TIMELINE[curIdx] ? TIMELINE[curIdx].taskIndex : -1;
  const list = document.getElementById('taskList');
  list.innerHTML = (REPORT.tasks || []).map((t, ti) => {
    if (filt === 'pass' && !t.passed) return '';
    if (filt === 'fail' && t.passed) return '';
    const firstStepIdx = TIMELINE.findIndex(x => x.taskIndex === ti);
    return `
      <div class="task-item ${ti === activeTaskIdx ? 'active' : ''}" onclick="jumpTo(${Math.max(0, firstStepIdx)})">
        <div class="task-top">
          <span>${esc(t.id)} · ${esc(t.name)}</span>
          <span class="badge ${t.passed ? 'b-pass' : 'b-fail'}">${t.passed ? 'PASS' : 'FAIL'}</span>
        </div>
        <div class="task-sub">
          <span>${esc(t.tier || '')}</span>
          <span>${esc(t.elapsed_ms || 0)} ms · ${(t.steps || []).length} 帧</span>
        </div>
      </div>`;
  }).join('');
}

function renderFrame() {
  if (!TIMELINE.length) return;
  const item = TIMELINE[curIdx];
  const { task, step } = item;
  document.getElementById('scrubber').value = curIdx;
  document.getElementById('stepCounter').textContent = `帧 ${curIdx + 1} / ${TIMELINE.length}`;
  document.getElementById('stageTitle').textContent = `${task.id} ${task.name} → ${step.title || step.tool || ''}`;
  document.getElementById('stageMeta').textContent = `${step.tier || task.tier || 'MCP'} · ${step.elapsed_ms || 0}ms`;

  const stage = document.getElementById('stageBody');
  if (step.screenshot_uri) {
    stage.innerHTML = `<img src="${step.screenshot_uri}" alt="frame" onclick="openZoom(this.src)" />`;
  } else {
    stage.innerHTML = `
      <div class="no-shot">
        <h3>${esc(step.title || step.tool || 'Headless Step')}</h3>
        <p><strong>通道：</strong>${esc(step.tier || task.tier || '')}</p>
        <p><strong>工具：</strong><code>${esc(step.tool || '-')}</code></p>
        <p><strong>摘要：</strong>${esc(step.summary || '无画面帧（高速无界面原生/API/快车道步骤）')}</p>
      </div>`;
  }

  const stBadge = document.getElementById('inspStatus');
  stBadge.className = 'badge ' + (step.ok ? 'b-pass' : 'b-fail');
  stBadge.textContent = step.ok ? 'STEP OK' : 'STEP FAIL';

  const asserts = (step.assertions || []).map(a =>
    `<div class="assert-row ${a.ok ? '' : 'fail'}">${a.ok ? '✓' : '✗'} ${esc(a.label)}</div>`
  ).join('');

  document.getElementById('inspBody').innerHTML = `
    <div class="kv-grid">
      <div class="kv-k">任务归属</div><div><strong>${esc(task.id)}</strong> ${esc(task.name)}</div>
      <div class="kv-k">调用工具</div><div><code>${esc(step.tool || '-')}</code></div>
      <div class="kv-k">执行层级</div><div><span class="badge b-tier">${esc(step.tier || task.tier || '')}</span></div>
      <div class="kv-k">步骤耗时</div><div>${esc(step.elapsed_ms || 0)} ms</div>
      <div class="kv-k">说明摘要</div><div>${esc(step.summary || '')}</div>
    </div>
    ${asserts ? `<div class="sec-title">断言核验</div>${asserts}` : ''}
    <div class="sec-title">输入参数（已脱敏）</div>
    <pre>${esc(JSON.stringify(step.args || {}, null, 2))}</pre>
    <div class="sec-title">返回结果快照</div>
    <pre>${esc(JSON.stringify(step.result || {}, null, 2))}</pre>
  `;
  renderSidebar();
}

function jumpTo(i) {
  curIdx = Math.max(0, Math.min(TIMELINE.length - 1, i));
  renderFrame();
}

function openZoom(src) {
  document.getElementById('lbImg').src = src;
  document.getElementById('lightbox').style.display = 'grid';
}

function togglePlay() {
  playing = !playing;
  const btn = document.getElementById('btnPlay');
  btn.textContent = playing ? '⏸ 暂停回放' : '▶ 播放回放';
  if (timer) { clearInterval(timer); timer = null; }
  if (playing) {
    timer = setInterval(() => {
      if (curIdx >= TIMELINE.length - 1) { togglePlay(); return; }
      jumpTo(curIdx + 1);
    }, Math.round(1350 / speeds[speedIdx]));
  }
}

document.getElementById('btnPrev').onclick = () => jumpTo(curIdx - 1);
document.getElementById('btnNext').onclick = () => jumpTo(curIdx + 1);
document.getElementById('btnPlay').onclick = togglePlay;
document.getElementById('btnSpeed').onclick = () => {
  speedIdx = (speedIdx + 1) % speeds.length;
  document.getElementById('btnSpeed').textContent = speeds[speedIdx].toFixed(1) + 'x';
  if (playing) { togglePlay(); togglePlay(); }
};
document.getElementById('scrubber').oninput = (e) => jumpTo(parseInt(e.target.value, 10) || 0);
document.getElementById('filterSel').onchange = renderSidebar;

window.addEventListener('keydown', (e) => {
  if (e.key === 'ArrowLeft') jumpTo(curIdx - 1);
  else if (e.key === 'ArrowRight') jumpTo(curIdx + 1);
  else if (e.key === ' ') { e.preventDefault(); togglePlay(); }
  else if (e.key === 'Escape') document.getElementById('lightbox').style.display = 'none';
});

renderHeader();
renderFrame();
</script>
</body>
</html>
"""


def generate_replay_html(report: dict[str, Any], out_html_path: str) -> str:
    """Write a self-contained offline HTML5 Time-Travel Replay page from a benchmark report dict."""
    os.makedirs(os.path.dirname(os.path.abspath(out_html_path)), exist_ok=True)
    # Prevent `</script>` breakout inside embedded JSON
    safe_json = json.dumps(report, ensure_ascii=False).replace("</", "<\\/")
    page = _HTML_TEMPLATE.replace("__REPORT_JSON__", safe_json)
    with open(out_html_path, "w", encoding="utf-8") as f:
        f.write(page)
    return os.path.abspath(out_html_path)
