"""Live 5-Agent Visual Web Dashboard for Self-Healing AIOps (zero external web dependencies).

Usage:
    python tools/dashboard.py --port 8501
Then open http://127.0.0.1:8501 in your browser.
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Self-Healing AIOps — Trực quan hóa 5 Tác tử</title>
  <style>
    :root {
      --bg: #0b1220;
      --card: #121c2f;
      --border: #24324d;
      --text: #e2e8f0;
      --muted: #94a3b8;
      --blue: #38bdf8;
      --green: #22c55e;
      --red: #ef4444;
      --amber: #f59e0b;
      --purple: #a78bfa;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: "Segoe UI", system-ui, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 20px;
    }
    .header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 18px;
      padding-bottom: 14px;
      border-bottom: 1px solid var(--border);
    }
    .header h1 { margin: 0; font-size: 20px; color: #f8fafc; }
    .header .sub { color: var(--muted); font-size: 13px; margin-top: 4px; }
    .controls { display: flex; gap: 10px; align-items: center; }
    select, button {
      background: var(--card);
      color: var(--text);
      border: 1px solid var(--border);
      padding: 8px 12px;
      border-radius: 8px;
      font-size: 13px;
      cursor: pointer;
    }
    button.primary {
      background: #0284c7;
      border-color: #0ea5e9;
      font-weight: 600;
    }
    .pipeline {
      display: grid;
      grid-template-columns: repeat(5, minmax(210px, 1fr));
      gap: 14px;
      margin-bottom: 18px;
    }
    @media (max-width: 1200px) {
      .pipeline { grid-template-columns: repeat(2, 1fr); }
    }
    .agent-card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      position: relative;
    }
    .agent-card.active-ok { border-color: var(--green); box-shadow: 0 0 0 1px rgba(34,197,94,0.2); }
    .agent-card.active-warn { border-color: var(--amber); box-shadow: 0 0 0 1px rgba(245,158,11,0.25); }
    .agent-card.active-alert { border-color: var(--red); box-shadow: 0 0 0 1px rgba(239,68,68,0.25); }
    .agent-title {
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-weight: 700;
      font-size: 14px;
    }
    .badge {
      font-size: 11px;
      padding: 2px 8px;
      border-radius: 999px;
      font-weight: 600;
      background: #1e293b;
      color: var(--muted);
    }
    .badge.ok { background: rgba(34,197,94,0.18); color: #4ade80; }
    .badge.alert { background: rgba(239,68,68,0.18); color: #f87171; }
    .badge.warn { background: rgba(245,158,11,0.18); color: #fbbf24; }
    .kv { font-size: 12.5px; line-height: 1.55; color: #cbd5e1; }
    .kv b { color: #f8fafc; }
    .shap-row { margin-top: 6px; font-size: 12px; }
    .bar-bg { background: #1e293b; height: 7px; border-radius: 4px; overflow: hidden; margin-top: 3px; }
    .bar-fill { height: 100%; background: var(--blue); border-radius: 4px; }
    .bottom-grid {
      display: grid;
      grid-template-columns: 1.2fr 1fr;
      gap: 14px;
    }
    @media (max-width: 1000px) {
      .bottom-grid { grid-template-columns: 1fr; }
    }
    .panel {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px;
    }
    .panel h3 { margin: 0 0 10px 0; font-size: 14px; color: #f8fafc; }
    pre {
      margin: 0;
      background: #090f1a;
      border: 1px solid #1e293b;
      padding: 12px;
      border-radius: 8px;
      font-size: 12px;
      color: #cbd5e1;
      white-space: pre-wrap;
      max-height: 300px;
      overflow-y: auto;
    }
    table { width: 100%; border-collapse: collapse; font-size: 12px; }
    th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #1e293b; }
    th { color: var(--muted); font-weight: 600; }
    .loop-banner {
      background: rgba(245,158,11,0.12);
      border: 1px solid rgba(245,158,11,0.4);
      color: #fcd34d;
      padding: 10px 14px;
      border-radius: 10px;
      font-size: 13px;
      margin-bottom: 14px;
      display: none;
    }
  </style>
</head>
<body>
  <div class="header">
    <div>
      <h1>Self-Healing AIOps — Trực quan hóa luồng 5 Tác tử</h1>
      <div class="sub" id="statusLine">Đang tải dữ liệu...</div>
    </div>
    <div class="controls">
      <select id="resultSelect"></select>
      <button class="primary" onclick="refreshAll()">Làm mới ngay</button>
    </div>
  </div>

  <div class="loop-banner" id="loopBanner"></div>

  <div class="pipeline">
    <div class="agent-card" id="card1">
      <div class="agent-title"><span>1. Telemetry & ML</span><span class="badge" id="b1">...</span></div>
      <div class="kv" id="c1"></div>
    </div>
    <div class="agent-card" id="card2">
      <div class="agent-title"><span>2. RCA (Ollama LLM)</span><span class="badge" id="b2">...</span></div>
      <div class="kv" id="c2"></div>
    </div>
    <div class="agent-card" id="card3">
      <div class="agent-title"><span>3. Remediation</span><span class="badge" id="b3">...</span></div>
      <div class="kv" id="c3"></div>
    </div>
    <div class="agent-card" id="card4">
      <div class="agent-title"><span>4. Guardian Critic</span><span class="badge" id="b4">...</span></div>
      <div class="kv" id="c4"></div>
    </div>
    <div class="agent-card" id="card5">
      <div class="agent-title"><span>5. Policy & Telegram</span><span class="badge" id="b5">...</span></div>
      <div class="kv" id="c5"></div>
    </div>
  </div>

  <div class="bottom-grid">
    <div class="panel">
      <h3>Telemetry Live gần nhất (1 Hz từ 3 VM)</h3>
      <div style="overflow-x:auto;">
        <table id="liveTable">
          <thead>
            <tr><th>Thời gian</th><th>Nhãn dự đoán</th><th>Tin cậy</th><th>Login sai</th><th>RTT (ms)</th><th>VM2 TX</th></tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
    <div class="panel">
      <h3>Tin nhắn Telegram thực tế (đồng bộ tiếng Việt UTC+7)</h3>
      <pre id="tgPreview">Chưa có dữ liệu</pre>
    </div>
  </div>

<script>
async function loadList() {
  const res = await fetch('/api/results');
  const data = await res.json();
  const sel = document.getElementById('resultSelect');
  const prev = sel.value;
  sel.innerHTML = '';
  for (const name of data.files) {
    const opt = document.createElement('option');
    opt.value = name;
    opt.textContent = name;
    sel.appendChild(opt);
  }
  if (prev && data.files.includes(prev)) sel.value = prev;
  else if (data.files.length > 0) sel.value = data.files[0];
}

function renderAgentData(d) {
  const ctx = d.context || {};
  const diag = d.diagnosis || {};
  const act = d.action || {};
  const guard = d.guardian || {};
  const dec = d.decision || {};
  const retry = d.retry_count || 0;

  // Loop banner
  const banner = document.getElementById('loopBanner');
  if (retry > 0) {
    banner.style.display = 'block';
    banner.textContent = `🔄 Vòng lặp phản hồi Guardian -> Agent 2 đã kích hoạt (retry_count=${retry}): "${d.feedback || 'Kiểm tra lại bằng chứng'}"`;
  } else {
    banner.style.display = 'none';
  }

  // Card 1
  const lbl = ctx.label || 'Unknown';
  const isNormal = lbl === 'Normal';
  document.getElementById('card1').className = 'agent-card ' + (isNormal ? 'active-ok' : 'active-alert');
  document.getElementById('b1').className = 'badge ' + (isNormal ? 'ok' : 'alert');
  document.getElementById('b1').textContent = lbl;
  const probs = ctx.probabilities || {};
  const classOrder = ['BruteForce_Scan', 'Bandwidth_Hog', 'ISP_Degradation', 'Normal'];
  let probHtml = '<div style="margin-top:8px;font-size:11.5px;color:var(--muted);font-weight:600;">Xác suất 4 lớp:</div>';
  for (const cls of classOrder) {
    const pVal = Number(probs[cls] || 0) * 100;
    const barColor = cls === 'Normal' ? 'var(--green)' : (cls === lbl ? 'var(--red)' : '#475569');
    probHtml += `<div class="shap-row"><div style="display:flex;justify-content:space-between;"><span>${cls}</span><b>${pVal.toFixed(2)}%</b></div><div class="bar-bg"><div class="bar-fill" style="width:${Math.max(1, Math.min(100, pVal)).toFixed(1)}%;background:${barColor};"></div></div></div>`;
  }
  let shapHtml = '<div style="margin-top:8px;font-size:11.5px;color:var(--muted);font-weight:600;">Top 3 SHAP:</div>';
  const feats = ctx.top_features || [];
  const maxImp = Math.max(...feats.map(f => Math.abs(f.shap_impact || 0)), 0.001);
  for (const f of feats.slice(0, 3)) {
    const pct = Math.min(100, Math.round((Math.abs(f.shap_impact || 0) / maxImp) * 100));
    const sign = Number(f.shap_impact) >= 0 ? '+' : '';
    shapHtml += `<div class="shap-row"><div>${f.feature}: <b>${Number(f.value).toFixed(1)}</b> (${sign}${Number(f.shap_impact).toFixed(2)})</div><div class="bar-bg"><div class="bar-fill" style="width:${pct}%"></div></div></div>`;
  }
  const ood = ctx.is_ood !== undefined ? `<br/>Isolation Forest OOD: <b>${ctx.is_ood}</b>` : '';
  document.getElementById('c1').innerHTML = `Tin cậy: <b>${((ctx.confidence || 0)*100).toFixed(2)}%</b>${ood}${probHtml}${shapHtml}`;

  // Card 2
  document.getElementById('card2').className = 'agent-card active-ok';
  document.getElementById('b2').className = 'badge ok';
  document.getElementById('b2').textContent = diag.label || 'N/A';
  document.getElementById('c2').innerHTML = `Tóm tắt: ${diag.summary || 'N/A'}<br/>Thiết bị: <b>${diag.device ?? 'null'}</b> | IP: <b>${diag.ip ?? 'null'}</b><br/>Trích dẫn: <b>${(diag.evidence_ids || []).join(', ')}</b>`;

  // Card 3
  document.getElementById('card3').className = 'agent-card active-ok';
  document.getElementById('b3').className = 'badge ok';
  document.getElementById('b3').textContent = act.id || 'N/A';
  document.getElementById('c3').innerHTML = `Hành động YAML: <b>${act.id || 'N/A'}</b><br/>Mô tả: ${act.description || ''}`;

  // Card 4
  const gPass = Boolean(guard.passed);
  document.getElementById('card4').className = 'agent-card ' + (gPass ? 'active-ok' : 'active-alert');
  document.getElementById('b4').className = 'badge ' + (gPass ? 'ok' : 'alert');
  document.getElementById('b4').textContent = gPass ? 'PASS' : 'BLOCKED';
  document.getElementById('c4').innerHTML = `Kiểm duyệt: <b>${gPass ? 'Đạt' : 'Bị chặn'}</b><br/>Số lần retry: <b>${retry}</b><br/>Vấn đề: ${(guard.issues || []).join('; ') || 'Không có'}`;

  // Card 5
  const app = Boolean(dec.approved);
  document.getElementById('card5').className = 'agent-card ' + (app ? 'active-ok' : 'active-warn');
  document.getElementById('b5').className = 'badge ' + (app ? 'ok' : 'warn');
  document.getElementById('b5').textContent = dec.execution || 'dry_run';
  document.getElementById('c5').innerHTML = `Duyệt: <b>${app}</b><br/>Chế độ: <b>${dec.execution || 'dry_run'}</b> (executed=${dec.executed})<br/>Lý do: ${dec.reason || ''}`;
}

async function refreshAll() {
  await loadList();
  const file = document.getElementById('resultSelect').value;
  if (file) {
    const r = await fetch('/api/detail?file=' + encodeURIComponent(file));
    const detail = await r.json();
    if (detail.result) {
      renderAgentData(detail.result);
      document.getElementById('tgPreview').textContent = detail.telegram_preview || '';
    }
  }
  const lr = await fetch('/api/live');
  const live = await lr.json();
  const tbody = document.querySelector('#liveTable tbody');
  tbody.innerHTML = '';
  for (const row of live.rows || []) {
    const tr = document.createElement('tr');
    const timeStr = (row.ts || '').slice(11, 19);
    tr.innerHTML = `<td>${timeStr}</td><td><b>${row.predicted_label || row.label}</b></td><td>${((row.predicted_confidence || 0)*100).toFixed(1)}%</td><td>${row.failed_login_10s ?? ''}</td><td>${row.probe_rtt_ms ?? ''}</td><td>${row.vm2_tx_bytes_rate ?? ''}</td>`;
    tbody.appendChild(tr);
  }
  document.getElementById('statusLine').textContent = `Cập nhật lúc ${new Date().toLocaleTimeString('vi-VN')} • Nguồn: ${live.csv_file || 'N/A'}`;
}

document.getElementById('resultSelect').addEventListener('change', refreshAll);
refreshAll();
setInterval(refreshAll, 2000);
</script>
</body>
</html>
"""


def _list_result_files() -> list[str]:
    files = sorted(
        PROJECT_ROOT.glob("*_agent_result*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return [f.name for f in files]


def _latest_live_csv() -> tuple[str | None, list[dict[str, Any]]]:
    csvs = sorted(
        list(PROJECT_ROOT.glob("WATCH_24_7_*.csv")) + list(PROJECT_ROOT.glob("LIVE_*.csv")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not csvs:
        return None, []
    latest = csvs[0]
    try:
        df = pd.read_csv(latest).tail(10).iloc[::-1]
        return latest.name, df.fillna("").to_dict("records")
    except Exception:
        return latest.name, []


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            raw = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if parsed.path == "/api/results":
            self._send_json({"files": _list_result_files()})
            return

        if parsed.path == "/api/detail":
            from self_healing_aiops.notifier import format_telegram_alert

            name = parsed.query.replace("file=", "")
            target = (PROJECT_ROOT / Path(name).name)
            if not target.is_file():
                self._send_json({"error": "Not found"}, 404)
                return
            data = json.loads(target.read_text(encoding="utf-8"))
            tg_preview = format_telegram_alert(data, session=target.stem.split("_agent_result")[0], incident_no=1)
            self._send_json({"result": data, "telegram_preview": tg_preview})
            return

        if parsed.path == "/api/live":
            csv_name, rows = _latest_live_csv()
            self._send_json({"csv_file": csv_name, "rows": rows})
            return

        self._send_json({"error": "Unknown route"}, 404)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8501)
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"5-Agent Dashboard đang chạy tại: http://{args.host}:{args.port} (Ctrl+C để dừng)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
