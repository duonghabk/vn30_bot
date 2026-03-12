"""
strategy/rsi_strategy.py
========================
RSIStrategy: kế thừa BaseStrategy.

Entry : RSI cắt xuống dưới oversold  → BUY
Exit  : RSI cắt lên trên overbought  → SELL (hoặc dùng HOLD)
"""
from __future__ import annotations

import pandas as pd
import pandas_ta as ta

from config.settings import rsi as cfg
from strategy.base import BaseStrategy, BaseSignal


class RSIStrategy(BaseStrategy):

    def __init__(self,
                 period:     int   = cfg.period,
                 oversold:   float = cfg.oversold,
                 overbought: float = cfg.overbought):
        self.period     = period
        self.oversold   = oversold
        self.overbought = overbought

    # ── BaseStrategy interface ───────────────────────────────

    @property
    def name(self) -> str:
        return "rsi"

    @property
    def description(self) -> str:
        return (
            f"📈 RSI Strategy\n"
            f"  Period     : {self.period}\n"
            f"  Oversold   : {self.oversold}  → BUY  (RSI cắt xuống)\n"
            f"  Overbought : {self.overbought} → SELL (RSI cắt lên)\n"
            f"  Hướng      : BUY + SELL"
        )

    @property
    def min_bars(self) -> int:
        return self.period + 5

    @property
    def supports_short(self) -> bool:
        return True   # RSI có cả BUY và SELL

    # ── Signal logic ─────────────────────────────────────────

    def get_latest_signal(self, symbol: str, df: pd.DataFrame) -> BaseSignal:
        if len(df) < self.min_bars:
            return BaseSignal(symbol, "HOLD", df["close"].iloc[-1], df.index[-1])

        df = df.copy()
        df["rsi"] = ta.rsi(df["close"], length=self.period)

        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else last

        if pd.isna(last["rsi"]):
            return BaseSignal(symbol, "HOLD", last["close"], last.name)

        crossed_oversold   = last["rsi"] < self.oversold   and prev["rsi"] >= self.oversold
        crossed_overbought = last["rsi"] > self.overbought and prev["rsi"] <= self.overbought

        action = "BUY" if crossed_oversold else "SELL" if crossed_overbought else "HOLD"
        return BaseSignal(
            symbol = symbol,
            action = action,
            price  = last["close"],
            date   = last.name,
            reason = (f"RSI={last['rsi']:.1f} cắt xuống {self.oversold}" if action == "BUY"
                      else f"RSI={last['rsi']:.1f} cắt lên {self.overbought}" if action == "SELL"
                      else ""),
            extra  = {"rsi": round(last["rsi"], 1), "prev_rsi": round(prev["rsi"], 1)},
        )

    def scan(self, data: dict[str, pd.DataFrame]) -> list[BaseSignal]:
        signals = []
        for symbol, df in data.items():
            if df.empty or len(df) < self.min_bars:
                continue
            sig = self.get_latest_signal(symbol, df)
            signals.append(sig)
            rsi_val = sig.extra.get("rsi", "N/A")
            print(f"    {symbol}: RSI={rsi_val} → {sig.action}")
        return signals

    # ── Telegram alert (override để thêm RSI value) ──────────
    # BaseSignal.telegram_alert() đã đủ tốt nhờ extra dict,
    # nhưng có thể override nếu muốn format riêng.
