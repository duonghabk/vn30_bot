"""
strategy/rsi_strategy.py
========================
Class RSIStrategy: tính RSI và tạo tín hiệu BUY/SELL/HOLD.
"""
from dataclasses import dataclass
from typing import Literal

import pandas as pd
import pandas_ta as ta

from config.settings import rsi as cfg


@dataclass
class Signal:
    """Đại diện một tín hiệu giao dịch."""
    symbol:    str
    action:    Literal["BUY", "SELL", "HOLD"]
    rsi:       float
    price:     float
    prev_rsi:  float
    date:      pd.Timestamp

    @property
    def is_actionable(self) -> bool:
        return self.action != "HOLD"

    def __str__(self) -> str:
        emoji = "🟢" if self.action == "BUY" else "🔴" if self.action == "SELL" else "⚪"
        return (f"{emoji} {self.symbol} | {self.action} | "
                f"RSI={self.rsi:.1f} (prev={self.prev_rsi:.1f}) | "
                f"Giá={self.price:,.0f}")


class RSIStrategy:
    """
    Chiến lược RSI:
    - BUY  khi RSI vượt xuống dưới ngưỡng oversold
    - SELL khi RSI vượt lên trên ngưỡng overbought
    """

    def __init__(self,
                 period:     int   = cfg.period,
                 oversold:   float = cfg.oversold,
                 overbought: float = cfg.overbought):
        self.period     = period
        self.oversold   = oversold
        self.overbought = overbought

    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        """Thêm cột rsi, signal vào DataFrame. Trả về DataFrame mới."""
        df = df.copy()
        df["rsi"]    = ta.rsi(df["close"], length=self.period)
        df["signal"] = 0
        df.loc[df["rsi"] < self.oversold,   "signal"] = 1    # BUY
        df.loc[df["rsi"] > self.overbought, "signal"] = -1   # SELL
        return df

    def get_latest_signal(self, symbol: str, df: pd.DataFrame) -> Signal:
        """Tính tín hiệu tại thanh nến cuối cùng."""
        df = self.compute(df)
        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else last

        if pd.isna(last["rsi"]):
            return Signal(symbol, "HOLD", float("nan"), last["close"],
                          float("nan"), last.name)

        # Chỉ phát tín hiệu khi RSI vừa cắt qua ngưỡng (crossover)
        crossed_oversold   = last["rsi"] < self.oversold   and prev["rsi"] >= self.oversold
        crossed_overbought = last["rsi"] > self.overbought and prev["rsi"] <= self.overbought

        action = "BUY" if crossed_oversold else "SELL" if crossed_overbought else "HOLD"
        return Signal(
            symbol   = symbol,
            action   = action,
            rsi      = last["rsi"],
            price    = last["close"],
            prev_rsi = prev["rsi"],
            date     = last.name,
        )

    def scan(self, data: dict[str, pd.DataFrame]) -> list[Signal]:
        """
        Quét toàn bộ dict {symbol: df}, trả về list Signal (kể cả HOLD).
        """
        signals = []
        for symbol, df in data.items():
            if df.empty or len(df) < self.period + 5:
                continue
            sig = self.get_latest_signal(symbol, df)
            signals.append(sig)
            print(f"    {symbol}: RSI={sig.rsi:.1f} → {sig.action}")
        return signals
