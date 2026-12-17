"""
notify_discord.py
state/daily_equity_log.csv と state/portfolio_state.json を読み込み、
Discord Webhook へ Embed 形式で通知を送信する。
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

import pandas as pd

INITIAL_CAPITAL = 10000.0
DASHBOARD_URL = "https://kazuki3344g-tech.github.io/p7-paper-trader/"
BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "state" / "portfolio_state.json"
LOG_FILE = BASE_DIR / "state" / "daily_equity_log.csv"


def main() -> None:
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        print("DISCORD_WEBHOOK_URL is not set. Skipping Discord notification.")
        return

    if not LOG_FILE.exists() or not STATE_FILE.exists():
        print("State or log file not found. Skipping.")
        return

    df = pd.read_csv(LOG_FILE)
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    latest = df.iloc[-1]

    curr_eq = float(latest["equity_usd"])
    prev_eq = float(df.iloc[-2]["equity_usd"]) if len(df) > 1 else INITIAL_CAPITAL
    tot_ret = ((curr_eq / INITIAL_CAPITAL) - 1.0) * 100.0
    day_chg = ((curr_eq / prev_eq) - 1.0) * 100.0 if prev_eq > 0 else 0.0

    next_sig = str(latest["next_signal"])
    pending = state.get("pending_action") or {}
    rebal_flag = bool(pending.get("rebalance_70_30", False)) or ("REBAL" in next_sig)

    atk_targets = list((pending.get("atk_weights") or {}).keys())
    def_targets = list((pending.get("def_weights") or {}).keys())
    tgt_atk_str = "+".join(atk_targets) if atk_targets else "CASH"
    tgt_def_str = "+".join(def_targets) if def_targets else "CASH"

    order_required = (
        rebal_flag
        or (str(latest["holding_atk"]) != tgt_atk_str)
        or (str(latest["holding_def"]) != tgt_def_str)
    )

    if order_required:
        color = 0xF87171
        title = f"🚨【要発注｜TQQQ/SOXL 70%＋防御30% 切替戦略】{latest['date']} 引け確定"
        desc = f"**翌営業日の実行内容**: `{next_sig}`"
    else:
        color = 0x34D399
        title = f"【TQQQ/SOXL 70%＋防御30% 切替戦略】{latest['date']} 引け確定"
        desc = f"翌営業日アクション: 維持（`{next_sig}`）"

    payload = {
        "embeds": [
            {
                "title": title,
                "description": desc,
                "color": color,
                "url": DASHBOARD_URL,
                "fields": [
                    {
                        "name": "評価額（税引後）",
                        "value": f"${curr_eq:,.2f}\n前日比: {day_chg:+.2f}% / 累計: {tot_ret:+.2f}% / DD: {latest['drawdown_pct']:.2f}%",
                        "inline": False,
                    },
                    {
                        "name": "保有銘柄（攻 / 防）",
                        "value": f"{latest['holding_atk']} / {latest['holding_def']}（攻撃枠: {latest['atk_ratio_pct']:.1f}%）",
                        "inline": True,
                    },
                    {
                        "name": "レジーム / 指標",
                        "value": f"{latest['regime']} | QQQ乖離: {latest['qqq_vs_sma200_pct']:+.2f}% | ^SOX RSI(2): {latest['sox_rsi2']:.1f}",
                        "inline": True,
                    },
                    {
                        "name": "ダッシュボード",
                        "value": f"[スマホ用ダッシュボードを開く]({DASHBOARD_URL})",
                        "inline": False,
                    },
                ],
            }
        ]
    }

    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "P7-Paper-Trader/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        print(f"Discord notification sent: HTTP {resp.status}")


if __name__ == "__main__":
    main()
