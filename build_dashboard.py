"""
build_dashboard.py
state/daily_equity_log.csv と state/portfolio_state.json を読み込み、
スマホ閲覧に最適化した単一HTML（docs/index.html）を生成する。
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

INITIAL_CAPITAL = 10000.0
BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "state" / "portfolio_state.json"
LOG_FILE = BASE_DIR / "state" / "daily_equity_log.csv"
DOCS_DIR = BASE_DIR / "docs"


def main() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    if not LOG_FILE.exists() or not STATE_FILE.exists():
        raise FileNotFoundError("state/daily_equity_log.csv または portfolio_state.json が見つかりません。")

    df = pd.read_csv(LOG_FILE)
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))

    latest = df.iloc[-1]
    prev_eq = float(df.iloc[-2]["equity_usd"]) if len(df) > 1 else INITIAL_CAPITAL
    curr_eq = float(latest["equity_usd"])
    tot_ret = ((curr_eq / INITIAL_CAPITAL) - 1.0) * 100.0
    day_chg = ((curr_eq / prev_eq) - 1.0) * 100.0 if prev_eq > 0 else 0.0
    total_tax = float(state["tax_state"].get("total_tax_paid", 0.0))

    dates_json = json.dumps(df["date"].tolist())
    eq_json = json.dumps(df["equity_usd"].tolist())
    dd_json = json.dumps(df["drawdown_pct"].tolist())

    recent_rows = ""
    for _, r in df.tail(10).iloc[::-1].iterrows():
        recent_rows += (
            f"<tr><td>{r['date']}</td><td>${r['equity_usd']:,.2f}</td>"
            f"<td>{r['drawdown_pct']:.2f}%</td><td>{r['regime']}</td>"
            f"<td>{r['holding_atk']}/{r['holding_def']}</td><td>{r['executed']}</td></tr>\n"
        )

    reg_color = "#10b981" if latest["regime"] == "BULL" else "#ef4444"

    html = f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>TQQQ/SOXL 70%＋防御30% 切替戦略</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <style>
    body {{ background:#0f172a; color:#f8fafc; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; margin:0; padding:14px; }}
    .wrap {{ max-width:720px; margin:0 auto; }}
    .signal-box {{ background:linear-gradient(135deg,#1e293b,#0f172a); border:2px solid #38bdf8; border-radius:12px; padding:14px; margin-bottom:14px; text-align:center; }}
    .signal-title {{ font-size:0.78rem; color:#38bdf8; font-weight:700; letter-spacing:0.05em; }}
    .signal-val {{ font-size:1.15rem; font-weight:800; margin-top:4px; color:#fff; }}
    .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-bottom:14px; }}
    .card {{ background:#1e293b; padding:12px; border-radius:10px; }}
    .lbl {{ font-size:0.75rem; color:#94a3b8; margin-bottom:4px; }}
    .val {{ font-size:1.2rem; font-weight:700; }}
    .chart-card {{ background:#1e293b; padding:12px; border-radius:10px; margin-bottom:14px; }}
    table {{ width:100%; border-collapse:collapse; background:#1e293b; border-radius:10px; overflow:hidden; font-size:0.78rem; }}
    th, td {{ padding:8px 6px; text-align:left; border-bottom:1px solid #334155; }}
    th {{ color:#94a3b8; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1 style="margin:0 0 4px 0;font-size:1.35rem;">TQQQ/SOXL 70%＋防御30% 切替戦略</h1>
    <div style="font-size:0.8rem;color:#94a3b8;margin-bottom:12px;">最終更新: {latest['date']} | TQQQ_Cross30_Tol5pct</div>

    <div class="signal-box">
      <div class="signal-title">翌営業日（t+1日引け）予約シグナル</div>
      <div class="signal-val">{latest['next_signal']}</div>
    </div>

    <div class="grid">
      <div class="card"><div class="lbl">現在評価額（税引後）</div><div class="val">${curr_eq:,.2f}</div></div>
      <div class="card"><div class="lbl">累計リターン / 前日比</div><div class="val">{tot_ret:+.2f}% <span style="font-size:0.85rem;color:#94a3b8;">({day_chg:+.2f}%)</span></div></div>
      <div class="card"><div class="lbl">レジーム / 攻撃枠比率</div><div class="val" style="color:{reg_color};">{latest['regime']} <span style="color:#f8fafc;">({latest['atk_ratio_pct']:.1f}%)</span></div></div>
      <div class="card"><div class="lbl">保有銘柄（攻 / 防）</div><div class="val">{latest['holding_atk']} / {latest['holding_def']}</div></div>
      <div class="card"><div class="lbl">DD / 累計税額</div><div class="val">{latest['drawdown_pct']:.2f}% <span style="font-size:0.85rem;color:#94a3b8;">(${total_tax:,.0f})</span></div></div>
      <div class="card"><div class="lbl">QQQ乖離 / ^SOX RSI(2)</div><div class="val">{latest['qqq_vs_sma200_pct']:+.2f}% / {latest['sox_rsi2']:.1f}</div></div>
    </div>

    <div class="chart-card"><canvas id="eqChart" height="180"></canvas></div>
    <div class="chart-card"><canvas id="ddChart" height="140"></canvas></div>

    <h3 style="margin:12px 0 8px 0;font-size:1rem;">直近10営業日履歴</h3>
    <table>
      <thead><tr><th>日付</th><th>評価額</th><th>DD</th><th>状態</th><th>攻/防</th><th>約定</th></tr></thead>
      <tbody>{recent_rows}</tbody>
    </table>
  </div>

  <script>
    const labels = {dates_json};
    new Chart(document.getElementById('eqChart'), {{
      type: 'line',
      data: {{ labels, datasets: [{{ label: 'Equity ($)', data: {eq_json}, borderColor: '#10b981', tension: 0.1, fill: false }}] }},
      options: {{ plugins: {{ legend: {{ labels: {{ color: '#f8fafc' }} }} }}, scales: {{ x: {{ ticks: {{ color: '#94a3b8' }} }}, y: {{ ticks: {{ color: '#94a3b8' }} }} }} }}
    }});
    new Chart(document.getElementById('ddChart'), {{
      type: 'line',
      data: {{ labels, datasets: [{{ label: 'Drawdown (%)', data: {dd_json}, borderColor: '#ef4444', tension: 0.1, fill: true, backgroundColor: 'rgba(239,68,68,0.15)' }}] }},
      options: {{ plugins: {{ legend: {{ labels: {{ color: '#f8fafc' }} }} }}, scales: {{ x: {{ ticks: {{ color: '#94a3b8' }} }}, y: {{ ticks: {{ color: '#94a3b8' }} }} }} }}
    }});
  </script>
</body>
</html>"""

    out_path = DOCS_DIR / "index.html"
    out_path.write_text(html, encoding="utf-8")
    print(f"Dashboard generated: {out_path}")


if __name__ == "__main__":
    main()
