"""
strategy/smc_cci_strategy.py
=============================
Class SMCCCIStrategy: LONG-ONLY cho thị trường Việt Nam.

Rule:
  Entry LONG = CHoCH/BOS Bullish (SMC) AND swap == 1 (CCI Buffer Bull)
  Stop Loss  = dưới Bullish Order Block gần nhất − ATR buffer
  Exit       = khi CHoCH Bearish xuất hiện
  TP         = R:R = rr_ratio (mặc định 3.0)
  Break-Even = khi đạt 1R → ghi chú trong signal (không quản lý vị thế live)

Lưu ý: Class này tính toán tín hiệu từ OHLCV DataFrame, tương thích
với LiveMonitor. Không quản lý vị thế thực — chỉ phát Signal.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

import numpy as np
import pandas as pd

from config.settings import smc_cci as cfg


# ─────────────────────────────────────────────────────────────
# Signal dataclass (dùng chung cho cả RSI và SMC+CCI)
# ─────────────────────────────────────────────────────────────
@dataclass
class SMCCCISignal:
    """Tín hiệu từ chiến lược SMC + CCI."""
    symbol:     str
    action:     Literal["BUY", "EXIT", "HOLD"]
    price:      float
    date:       pd.Timestamp
    sl:         Optional[float] = None   # Stop Loss price
    tp:         Optional[float] = None   # Take Profit price
    be:         Optional[float] = None   # Break-Even trigger price
    rr_ratio:   float           = 3.0
    reason:     str             = ""     # "CHoCH", "BOS", "iCHoCH", "iBOS"
    swap_state: int             = 0      # 1=bull, -1=bear, 0=unknown

    @property
    def is_actionable(self) -> bool:
        return self.action in ("BUY", "EXIT")

    def __str__(self) -> str:
        if self.action == "BUY":
            sl_str = f"{self.sl:,.0f}" if self.sl else "N/A"
            tp_str = f"{self.tp:,.0f}" if self.tp else "N/A"
            return (f"🟢 {self.symbol} | BUY ({self.reason}) | "
                    f"Giá={self.price:,.0f} | SL={sl_str} | TP={tp_str} "
                    f"({self.rr_ratio:.1f}R)")
        elif self.action == "EXIT":
            return f"🔴 {self.symbol} | EXIT | Giá={self.price:,.0f} | {self.reason}"
        return f"⚪ {self.symbol} | HOLD | Giá={self.price:,.0f}"


# ─────────────────────────────────────────────────────────────
# SMCCCIStrategy
# ─────────────────────────────────────────────────────────────
class SMCCCIStrategy:
    """
    Tính toán tín hiệu SMC + CCI trên DataFrame OHLCV.

    Pipeline:
      1. Tính CCI Swap → xu hướng bull/bear
      2. Detect Swing High/Low (f_swings)
      3. Detect Internal Swing (len=5)
      4. Phát hiện BOS/CHoCH Bullish → Entry candidate
      5. Phát hiện CHoCH Bearish     → Exit signal
      6. Tìm Bullish Order Block gần nhất → SL
      7. Tính TP = Entry + dist × rr_ratio
    """

    def __init__(self,
                 swing_len:    int   = cfg.swing_len,
                 cci_len:      int   = cfg.cci_len,
                 atr_period:   int   = cfg.atr_period,
                 atr_mult:     float = cfg.atr_mult,
                 sl_atr_multi: float = cfg.sl_atr_multi,
                 rr_ratio:     float = cfg.rr_ratio):
        self.swing_len    = swing_len
        self.cci_len      = cci_len
        self.atr_period   = atr_period
        self.atr_mult     = atr_mult
        self.sl_atr_multi = sl_atr_multi
        self.rr_ratio     = rr_ratio

    # ── Public ───────────────────────────────────────────────

    def get_latest_signal(self, symbol: str, df: pd.DataFrame) -> SMCCCISignal:
        """Tính tín hiệu tại thanh cuối cùng của df."""
        min_bars = self.swing_len * 2 + self.cci_len + 10
        if len(df) < min_bars:
            return SMCCCISignal(symbol, "HOLD", df["close"].iloc[-1], df.index[-1])

        df = self._compute(df)
        return self._signal_from_last_bar(symbol, df)

    def scan(self, data: dict[str, pd.DataFrame]) -> list[SMCCCISignal]:
        """Quét toàn bộ dict {symbol: df}, trả về list SMCCCISignal."""
        signals = []
        for symbol, df in data.items():
            if df.empty:
                continue
            sig = self.get_latest_signal(symbol, df)
            signals.append(sig)
            icon = "🟢" if sig.action == "BUY" else "🔴" if sig.action == "EXIT" else "⚪"
            print(f"    {symbol}: swap={sig.swap_state:+d} | {icon} {sig.action}"
                  + (f" ({sig.reason})" if sig.reason else ""))
        return signals

    # ── Compute pipeline ─────────────────────────────────────

    def _compute(self, raw: pd.DataFrame) -> pd.DataFrame:
        df = raw.copy()
        df = self._add_cci_swap(df)
        df = self._add_swings(df)
        df = self._add_structure(df)
        df = self._add_order_blocks(df)
        return df

    # ── CCI SWAP ─────────────────────────────────────────────
    def _add_cci_swap(self, df: pd.DataFrame) -> pd.DataFrame:
        close = df["close"].values
        high  = df["high"].values
        low   = df["low"].values
        n     = len(df)

        # CCI
        cci = self._cci(close, self.cci_len)

        # ATR SMA
        tr  = self._true_range(high, low, close)
        atr = self._sma(tr, self.atr_period)

        buf_dn = high + self.atr_mult * atr
        buf_up = low  - self.atr_mult * atr

        # CCI swap buffer logic (giống Pine Script)
        for i in range(1, n):
            if cci[i] >= 0 and cci[i-1] < 0:
                buf_up[i] = buf_dn[i-1]
            if cci[i] <= 0 and cci[i-1] > 0:
                buf_dn[i] = buf_up[i-1]
            if cci[i] >= 0:
                if buf_up[i] < buf_up[i-1]:
                    buf_up[i] = buf_up[i-1]
            elif cci[i] <= 0:
                if buf_dn[i] > buf_dn[i-1]:
                    buf_dn[i] = buf_dn[i-1]

        x_buf = np.where(cci >= 0, buf_up, np.where(cci <= 0, buf_dn, np.nan))
        # forward-fill nan
        for i in range(1, n):
            if np.isnan(x_buf[i]):
                x_buf[i] = x_buf[i-1]

        swap = np.zeros(n)
        for i in range(1, n):
            if x_buf[i] > x_buf[i-1]:
                swap[i] = 1
            elif x_buf[i] < x_buf[i-1]:
                swap[i] = -1
            else:
                swap[i] = swap[i-1]

        df["cci"]   = cci
        df["swap"]  = swap
        df["x_buf"] = x_buf
        df["atr_sl"] = self._atr(high, low, close, 14)  # ATR riêng cho SL
        return df

    # ── SWING HIGH / LOW ─────────────────────────────────────
    def _add_swings(self, df: pd.DataFrame) -> pd.DataFrame:
        high  = df["high"].values
        low   = df["low"].values
        n     = len(df)

        # Swing (swing_len)
        sw_top, sw_btm = self._detect_swings(high, low, self.swing_len)
        # Internal swing (len=5)
        isw_top, isw_btm = self._detect_swings(high, low, 5)

        df["sw_top"]  = sw_top
        df["sw_btm"]  = sw_btm
        df["isw_top"] = isw_top
        df["isw_btm"] = isw_btm
        return df

    def _detect_swings(self, high, low, length):
        n      = len(high)
        sw_top = np.zeros(n)
        sw_btm = np.zeros(n)
        os     = 0
        prev_os = 0

        for i in range(length, n):
            window_h = high[max(0, i-length):i]
            window_l = low [max(0, i-length):i]
            upper = np.max(window_h) if len(window_h) else high[i]
            lower = np.min(window_l) if len(window_l) else low[i]

            prev_os = os
            if high[i-length] > upper:
                os = 0
            elif low[i-length] < lower:
                os = 1

            if os == 0 and prev_os != 0:
                sw_top[i] = high[i-length]
            if os == 1 and prev_os != 1:
                sw_btm[i] = low[i-length]

        return sw_top, sw_btm

    # ── BOS / CHoCH STRUCTURE ────────────────────────────────
    def _add_structure(self, df: pd.DataFrame) -> pd.DataFrame:
        close  = df["close"].values
        n      = len(df)

        sw_top  = df["sw_top"].values
        sw_btm  = df["sw_btm"].values
        isw_top = df["isw_top"].values
        isw_btm = df["isw_btm"].values

        # Tracked levels
        top_y = 0.0; btm_y = 0.0
        itop_y = 0.0; ibtm_y = 0.0
        trend  = 0;  itrend = 0
        top_cross = True; btm_cross = True
        itop_cross = True; ibtm_cross = True

        bull_bos    = np.zeros(n, dtype=bool)
        bull_choch  = np.zeros(n, dtype=bool)
        bear_choch  = np.zeros(n, dtype=bool)
        bull_ibos   = np.zeros(n, dtype=bool)
        bull_ichoch = np.zeros(n, dtype=bool)
        bear_ichoch = np.zeros(n, dtype=bool)

        # Track OB formation bars (internal bullish crossover bar index)
        bull_ob_bar = []   # list of bar indices where bullish OB was formed

        for i in range(1, n):
            # Update levels from swings
            if sw_top[i] > 0:
                top_y = sw_top[i]; top_cross = True
            if sw_btm[i] > 0:
                btm_y = sw_btm[i]; btm_cross = True
            if isw_top[i] > 0:
                itop_y = isw_top[i]; itop_cross = True
            if isw_btm[i] > 0:
                ibtm_y = isw_btm[i]; ibtm_cross = True

            # Internal Bullish crossover
            if (itop_y > 0 and itop_cross
                    and close[i] > itop_y and close[i-1] <= itop_y
                    and top_y != itop_y):
                is_ch = itrend < 0
                if is_ch:
                    bull_ichoch[i] = True
                else:
                    bull_ibos[i] = True
                itop_cross = False
                itrend = 1
                bull_ob_bar.append(i)   # tạo Bullish OB tại đây

            # Internal Bearish crossover (exit only)
            if (ibtm_y > 0 and ibtm_cross
                    and close[i] < ibtm_y and close[i-1] >= ibtm_y
                    and btm_y != ibtm_y):
                is_ch = itrend > 0
                if is_ch:
                    bear_ichoch[i] = True
                ibtm_cross = False
                itrend = -1

            # Swing Bullish crossover
            if top_y > 0 and top_cross and close[i] > top_y and close[i-1] <= top_y:
                is_ch = trend < 0
                if is_ch:
                    bull_choch[i] = True
                else:
                    bull_bos[i] = True
                top_cross = False
                trend = 1

            # Swing Bearish crossover (exit only)
            if btm_y > 0 and btm_cross and close[i] < btm_y and close[i-1] >= btm_y:
                is_ch = trend > 0
                if is_ch:
                    bear_choch[i] = True
                btm_cross = False
                trend = -1

        df["bull_bos"]    = bull_bos
        df["bull_choch"]  = bull_choch
        df["bear_choch"]  = bear_choch
        df["bull_ibos"]   = bull_ibos
        df["bull_ichoch"] = bull_ichoch
        df["bear_ichoch"] = bear_ichoch
        df["_bull_ob_bar"] = pd.array(
            [i in bull_ob_bar for i in range(n)], dtype="boolean"
        )
        return df

    # ── BULLISH ORDER BLOCK ──────────────────────────────────
    def _add_order_blocks(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Tìm đáy Bullish OB gần nhất (thanh nến trước khi xảy ra Internal BOS/CHoCH).
        Lưu vào cột 'bull_ob_low'.
        """
        n    = len(df)
        low  = df["low"].values
        high = df["high"].values
        ob_low  = np.full(n, np.nan)
        ob_high = np.full(n, np.nan)

        bull_ob_bars = df.index[df["_bull_ob_bar"] == True].tolist()

        for ts in bull_ob_bars:
            idx = df.index.get_loc(ts)
            # OB là nến trước điểm crossover có range nhỏ nhất
            best_low = np.inf
            for j in range(max(0, idx-10), idx):
                if (high[j] - low[j]) < np.nanmean(high - low) * 2:
                    if low[j] < best_low:
                        best_low   = low[j]
                        ob_low[idx]  = low[j]
                        ob_high[idx] = high[j]

        # Forward-fill: OB vẫn hợp lệ cho đến khi bị phá vỡ
        active_ob_low  = np.nan
        active_ob_high = np.nan
        nearest_ob_low = np.full(n, np.nan)

        for i in range(n):
            if not np.isnan(ob_low[i]):
                active_ob_low  = ob_low[i]
                active_ob_high = ob_high[i]
            # OB bị phá nếu close xuống dưới đáy OB
            if not np.isnan(active_ob_low) and df["close"].values[i] < active_ob_low:
                active_ob_low  = np.nan
                active_ob_high = np.nan
            nearest_ob_low[i] = active_ob_low

        df["nearest_ob_low"] = nearest_ob_low
        return df

    # ── SIGNAL FROM LAST BAR ─────────────────────────────────
    def _signal_from_last_bar(self, symbol: str, df: pd.DataFrame) -> SMCCCISignal:
        i     = len(df) - 1
        row   = df.iloc[i]
        price = row["close"]
        ts    = df.index[i]
        swap  = int(row["swap"])

        # ── BUY: bull SMC + swap == 1 ──
        bull_smc = (row["bull_bos"] or row["bull_choch"]
                    or row["bull_ibos"] or row["bull_ichoch"])
        if bull_smc and swap == 1:
            reason = ("CHoCH" if (row["bull_choch"] or row["bull_ichoch"]) else "BOS")
            sl, tp, be = self._calc_sl_tp(df, i, price)
            if sl is not None:
                return SMCCCISignal(
                    symbol=symbol, action="BUY", price=price, date=ts,
                    sl=sl, tp=tp, be=be, rr_ratio=self.rr_ratio,
                    reason=reason, swap_state=swap,
                )

        # ── EXIT: bear CHoCH ──
        bear_exit = row["bear_choch"] or row["bear_ichoch"]
        if bear_exit:
            reason = "CHoCH Bear" + (" (internal)" if row["bear_ichoch"] else "")
            return SMCCCISignal(
                symbol=symbol, action="EXIT", price=price, date=ts,
                reason=reason, swap_state=swap,
            )

        return SMCCCISignal(symbol=symbol, action="HOLD", price=price,
                            date=ts, swap_state=swap)

    def _calc_sl_tp(self, df, i, entry_price):
        """Tính SL dưới OB, TP theo R:R, BE tại 1R."""
        atr_sl = df["atr_sl"].iloc[i]
        ob_low = df["nearest_ob_low"].iloc[i]

        if np.isnan(ob_low):
            # Fallback: low của thanh hiện tại − ATR buffer
            sl = df["low"].iloc[i] - atr_sl * self.sl_atr_multi
        else:
            sl = ob_low - atr_sl * self.sl_atr_multi

        dist = entry_price - sl
        if dist <= 0:
            return None, None, None

        tp = entry_price + dist * self.rr_ratio
        be = entry_price + dist          # BE tại 1R
        return sl, tp, be

    # ── Math helpers ─────────────────────────────────────────
    @staticmethod
    def _cci(close: np.ndarray, length: int) -> np.ndarray:
        n   = len(close)
        cci = np.full(n, np.nan)
        for i in range(length - 1, n):
            tp   = close[i-length+1:i+1]
            mean = np.mean(tp)
            mad  = np.mean(np.abs(tp - mean))
            cci[i] = 0 if mad == 0 else (close[i] - mean) / (0.015 * mad)
        return cci

    @staticmethod
    def _true_range(high, low, close):
        n  = len(high)
        tr = np.zeros(n)
        tr[0] = high[0] - low[0]
        for i in range(1, n):
            tr[i] = max(high[i] - low[i],
                        abs(high[i] - close[i-1]),
                        abs(low[i]  - close[i-1]))
        return tr

    @staticmethod
    def _sma(arr: np.ndarray, length: int) -> np.ndarray:
        out = np.full(len(arr), np.nan)
        for i in range(length - 1, len(arr)):
            out[i] = np.mean(arr[i-length+1:i+1])
        return out

    def _atr(self, high, low, close, length):
        tr  = self._true_range(high, low, close)
        return self._sma(tr, length)
