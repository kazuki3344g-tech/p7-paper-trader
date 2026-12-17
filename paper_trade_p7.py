"""
paper_trade_p7.py
TQQQ_Cross30_Tol5pct（攻撃枠70%: ±3%緩衝帯D3 + 防御枠30%: 13612Wクロスアセット + ±5%リバランス）
の日次判定・仮想約定・特定口座税計算スクリプト。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import yfinance as yf

INITIAL_CAPITAL = 10000.0
TAX_RATE = 0.20315
SLIPPAGE = 0.0005
D3_RATIO = 0.70
REBAL_TOL = 0.05

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"
STATE_FILE = STATE_DIR / "portfolio_state.json"
LOG_FILE = STATE_DIR / "daily_equity_log.csv"

TICKERS = ["QQQ", "^SOX", "TQQQ", "SOXL", "TLT", "GLD", "DBC", "SHY"]


def wilder_rsi(series: pd.Series, period: int = 2) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    return (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)


def fetch_market_data() -> pd.DataFrame:
    raw = yf.download(TICKERS, period="2y", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        df = raw["Close"].copy()
    else:
        df = raw[["Close"]].copy()
        df.columns = TICKERS
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df.sort_index().ffill().dropna(subset=["QQQ", "^SOX", "TQQQ", "SOXL", "TLT", "GLD", "SHY"])


def bucket_value(bucket: Dict[str, Any], prices: Dict[str, float]) -> float:
    val = float(bucket["cash"])
    for t, sh in bucket["shares"].items():
        if sh > 0 and t in prices and not np.isnan(prices[t]):
            val += float(sh) * prices[t]
    return val


def rebalance_bucket(
    bucket: Dict[str, Any],
    tgt_weights: Dict[str, float],
    prices: Dict[str, float],
    tax_state: Dict[str, Any],
) -> List[str]:
    actions: List[str] = []
    val = bucket_value(bucket, prices)
    if val <= 0:
        return actions

    # 売却
    for t in list(bucket["shares"].keys()):
        sh = float(bucket["shares"][t])
        if sh <= 1e-10:
            continue
        tw = tgt_weights.get(t, 0.0)
        cur_val = sh * prices[t]
        tgt_val = val * tw
        if tw == 0.0 or (cur_val - tgt_val) > val * 0.01:
            sell_s = sh if tw == 0.0 else (cur_val - tgt_val) / prices[t]
            sell_px = prices[t] * (1.0 - SLIPPAGE)
            proceeds = sell_s * sell_px
            avg_c = float(bucket["avg_cost"].get(t, 0.0))
            pnl = (sell_px - avg_c) * sell_s

            bucket["cash"] += proceeds
            bucket["shares"][t] = sh - sell_s
            if bucket["shares"][t] < 1e-10:
                bucket["shares"][t] = 0.0
                bucket["avg_cost"][t] = 0.0

            tax_state["ytd_realized"] += pnl
            tgt_tax = max(0.0, tax_state["ytd_realized"] * TAX_RATE)
            diff_tax = tgt_tax - tax_state["ytd_tax"]
            bucket["cash"] -= diff_tax
            tax_state["ytd_tax"] = tgt_tax
            tax_state["total_tax_paid"] += diff_tax
            actions.append(f"SELL {t}")

    # 買付
    val_after = bucket_value(bucket, prices)
    for t, tw in tgt_weights.items():
        if tw <= 0.0:
            continue
        cur_sh = float(bucket["shares"].get(t, 0.0))
        cur_val = cur_sh * prices[t]
        tgt_val = val_after * tw
        if (tgt_val - cur_val) > val_after * 0.01 or (cur_sh == 0.0 and tw > 0.0):
            spend = min(max(0.0, float(bucket["cash"])), max(0.0, tgt_val - cur_val))
            if spend > 1e-6:
                buy_px = prices[t] * (1.0 + SLIPPAGE)
                new_s = spend / buy_px
                old_cost = cur_sh * float(bucket["avg_cost"].get(t, 0.0))
                bucket["shares"][t] = cur_sh + new_s
                bucket["avg_cost"][t] = (old_cost + spend) / bucket["shares"][t]
                bucket["cash"] -= spend
                actions.append(f"BUY {t}")
    return actions


def main() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    df = fetch_market_data()
    latest_dt = df.index[-1]
    latest_str = latest_dt.strftime("%Y-%m-%d")

    # 状態読み込みまたは初期化
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if state.get("last_processed_date") == latest_str:
            print(f"Already processed {latest_str}. Skipping.")
            return
    else:
        state = {
            "last_processed_date": None,
            "peak_equity": INITIAL_CAPITAL,
            "regime": "BEAR",
            "in_soxl": False,
            "soxl_hold_days": 0,
            "def_holding": "SHY",
            "atk_bucket": {"cash": INITIAL_CAPITAL * D3_RATIO, "shares": {}, "avg_cost": {}},
            "def_bucket": {"cash": INITIAL_CAPITAL * (1.0 - D3_RATIO), "shares": {}, "avg_cost": {}},
            "tax_state": {"year": latest_dt.year, "ytd_realized": 0.0, "ytd_tax": 0.0, "total_tax_paid": 0.0},
            "pending_action": None,
        }

    # 年次リセット
    if state["tax_state"]["year"] != latest_dt.year:
        state["tax_state"]["year"] = latest_dt.year
        state["tax_state"]["ytd_realized"] = 0.0
        state["tax_state"]["ytd_tax"] = 0.0

    p_today = {t: float(df.at[latest_dt, t]) for t in TICKERS if t in df.columns}

    # 1. 前日予約（pending_action）の約定処理
    executed_list: List[str] = []
    pending = state.get("pending_action")
    if pending:
        if pending.get("rebalance_70_30"):
            v_atk = bucket_value(state["atk_bucket"], p_today)
            v_def = bucket_value(state["def_bucket"], p_today)
            tot = v_atk + v_def
            tgt_atk = tot * D3_RATIO
            if v_atk > tgt_atk:
                ex = v_atk - tgt_atk
                if state["atk_bucket"]["cash"] >= ex:
                    state["atk_bucket"]["cash"] -= ex
                    state["def_bucket"]["cash"] += ex
                else:
                    rebalance_bucket(state["atk_bucket"], {}, p_today, state["tax_state"])
                    state["atk_bucket"]["cash"] -= ex
                    state["def_bucket"]["cash"] += ex
                executed_list.append("REBAL(70:30)")
            elif v_def > tot * (1.0 - D3_RATIO):
                ex = v_def - tot * (1.0 - D3_RATIO)
                if state["def_bucket"]["cash"] >= ex:
                    state["def_bucket"]["cash"] -= ex
                    state["atk_bucket"]["cash"] += ex
                else:
                    rebalance_bucket(state["def_bucket"], {}, p_today, state["tax_state"])
                    state["def_bucket"]["cash"] -= ex
                    state["atk_bucket"]["cash"] += ex
                executed_list.append("REBAL(70:30)")

        executed_list.extend(rebalance_bucket(state["atk_bucket"], pending["atk_weights"], p_today, state["tax_state"]))
        executed_list.extend(rebalance_bucket(state["def_bucket"], pending["def_weights"], p_today, state["tax_state"]))

    executed_str = ", ".join(executed_list) if executed_list else "HOLD"

    # 2. 本日引け後の評価額・DD計算
    v_atk = bucket_value(state["atk_bucket"], p_today)
    v_def = bucket_value(state["def_bucket"], p_today)
    equity = v_atk + v_def
    state["peak_equity"] = max(float(state["peak_equity"]), equity)
    dd_pct = ((equity / state["peak_equity"]) - 1.0) * 100.0
    atk_ratio_pct = (v_atk / equity * 100.0) if equity > 0 else 70.0

    # 3. 本日引け後のインジケーター計算 & 翌営業日シグナル判定
    qqq_sma200 = float(df["QQQ"].rolling(200).mean().iloc[-1])
    sox_sma200 = float(df["^SOX"].rolling(200).mean().iloc[-1])
    sox_sma5 = float(df["^SOX"].rolling(5).mean().iloc[-1])
    sox_rsi2 = float(wilder_rsi(df["^SOX"], 2).iloc[-1])

    qqq_c = p_today["QQQ"]
    sox_c = p_today["^SOX"]
    qqq_dev_pct = ((qqq_c / qqq_sma200) - 1.0) * 100.0

    # レジーム判定（±3%緩衝帯）
    if qqq_c > qqq_sma200 * 1.03:
        state["regime"] = "BULL"
    elif qqq_c < qqq_sma200 * 0.97:
        state["regime"] = "BEAR"

    atk_weights: Dict[str, float] = {}
    if state["regime"] == "BULL":
        atk_weights = {"TQQQ": 1.0}
        state["in_soxl"] = False
        state["soxl_hold_days"] = 0
    else:
        if not state["in_soxl"]:
            if (sox_c > sox_sma200 and sox_rsi2 < 15.0 and sox_c < sox_sma5) or (sox_c <= sox_sma200 and sox_rsi2 < 5.0):
                state["in_soxl"] = True
                state["soxl_hold_days"] = 0
        else:
            state["soxl_hold_days"] += 1
            if (sox_c > sox_sma200 and sox_c > sox_sma5) or (sox_c <= sox_sma200 and (sox_c > sox_sma5 or state["soxl_hold_days"] >= 3)):
                state["in_soxl"] = False
                state["soxl_hold_days"] = 0
        if state["in_soxl"]:
            atk_weights = {"SOXL": 1.0}

    # 防御枠（初回または月末判定）
    is_month_end = (df.index[-1].month != (df.index[-1] + pd.offsets.BDay(1)).month)
    if state["last_processed_date"] is None or is_month_end:
        def_cols = ["TLT", "GLD", "DBC", "SHY"]
        px_def = df[def_cols]
        score = 12.0 * px_def.pct_change(21) + 4.0 * px_def.pct_change(63) + 2.0 * px_def.pct_change(126) + 1.0 * px_def.pct_change(252)
        row = score.iloc[-1].dropna()
        if not row.empty:
            shy_sc = float(row.get("SHY", 0.0))
            best = str(row.idxmax())
            state["def_holding"] = best if (float(row[best]) > 0.0 and float(row[best]) >= shy_sc) else "SHY"
        else:
            state["def_holding"] = "SHY"

    def_weights = {state["def_holding"]: 1.0}
    rebal_needed = abs((atk_ratio_pct / 100.0) - D3_RATIO) > REBAL_TOL

    atk_label = list(atk_weights.keys())[0] if atk_weights else "CASH"
    def_label = state["def_holding"]
    next_signal = f"ATK:{atk_label} / DEF:{def_label}" + (" [REBAL 70:30]" if rebal_needed else "")

    state["pending_action"] = {
        "atk_weights": atk_weights,
        "def_weights": def_weights,
        "rebalance_70_30": rebal_needed,
    }
    state["last_processed_date"] = latest_str
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

    # 保有銘柄（現在）
    curr_atk_hold = [t for t, s in state["atk_bucket"]["shares"].items() if s > 1e-6]
    curr_def_hold = [t for t, s in state["def_bucket"]["shares"].items() if s > 1e-6]
    hold_atk_str = "+".join(curr_atk_hold) if curr_atk_hold else "CASH"
    hold_def_str = "+".join(curr_def_hold) if curr_def_hold else "CASH"

    log_row = {
        "date": latest_str,
        "equity_usd": round(equity, 2),
        "drawdown_pct": round(dd_pct, 2),
        "regime": state["regime"],
        "atk_ratio_pct": round(atk_ratio_pct, 2),
        "holding_atk": hold_atk_str,
        "holding_def": hold_def_str,
        "executed": executed_str,
        "next_signal": next_signal,
        "qqq_vs_sma200_pct": round(qqq_dev_pct, 2),
        "sox_rsi2": round(sox_rsi2, 2),
    }

    if LOG_FILE.exists():
        log_df = pd.read_csv(LOG_FILE)
        log_df = log_df[log_df["date"] != latest_str]
        log_df = pd.concat([log_df, pd.DataFrame([log_row])], ignore_index=True)
    else:
        log_df = pd.DataFrame([log_row])
    log_df.to_csv(LOG_FILE, index=False)
    print(f"Processed {latest_str}: Equity=${equity:,.2f} | Next={next_signal}")


if __name__ == "__main__":
    main()
