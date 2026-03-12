"""
strategy/smc_cci_strategy.py
=============================
SMCCCIStrategy: kế thừa BaseStrategy — LONG ONLY cho VN30/HOSE.

Rule (từ Pine Script gốc):
  Entry = CHoCH/BOS Bullish (SMC) AND swap == 1 (CCI Buffer Bull)
  SL    = dưới Bullish Order Block gần nhất − sl_atr_multi × ATR(14)
  Exit  = CHoCH Bearish xuất hiện
  TP    = Entry + dist × rr_ratio  (rr_ratio là parameter)
  BE    = Entry + dist × 1.0       (ghi vào signal, dời SL khi đạt 1R)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from config.settings import smc_cci as cfg
from strategy.base import BaseStrategy, BaseSignal


class SMCCCIStrategy(BaseStrategy):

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

    # ── BaseStrategy interface ───────────────────────────────

    @property
    def name(self) -> str:
        return "smc_cci"

    @property
    def description(self) -> str:
        return (
            f"📐 SMC + CCI Strategy\n"
            f"  Swing Length : {self.swing_len}\n"
            f"  CCI Period   : {self.cci_len}\n"
            f"  ATR Mult     : {self.atr_mult}\n"
            f"  SL Buffer    : {self.sl_atr_multi}× ATR(14) dưới OB\n"
            f"  R:R Ratio    : {self.rr_ratio:.1f}\n"
            f"  Entry        : CHoCH/BOS Bull + CCI swap=+1\n"
            f"  Exit         : CHoCH Bearish\n"
            f"  TP           : Entry + dist × {self.rr_ratio:.1f}\n"
            f"  BE           : SL → Entry khi đạt 1R\n"
            f"  Hướng        : LONG ONLY (không SHORT — HOSE)"
        )

    @property
    def min_bars(self) -> int:
        return self.swing_len * 2 + self.cci_len + 10

    @property
    def supports_short(self) -> bool:
        return False   # LONG ONLY — HOSE không cho short

    # ── Signal logic ─────────────────────────────────────────

    def get_latest_signal(self, symbol: str, df: pd.DataFrame) -> BaseSignal:
        if len(df) < self.min_bars:
            return BaseSignal(symbol, "HOLD", df["close"].iloc[-1], df.index[-1])

        df = self._compute(df)
        return self._signal_from_last_bar(symbol, df)

    def scan(self, data: dict[str, pd.DataFrame]) -> list[BaseSignal]:
        signals = []
        for symbol, df in data.items():
            if df.empty:
                continue
            sig = self.get_latest_signal(symbol, df)
            signals.append(sig)
            icon = {"BUY": "🟢", "EXIT": "🔴", "HOLD": "⚪"}.get(sig.action, "❓")
            swap = sig.extra.get("swap", 0)
            print(f"    {symbol}: swap={swap:+d} | {icon} {sig.action}"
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

    def _add_cci_swap(self, df: pd.DataFrame) -> pd.DataFrame:
        close = df["close"].values
        high  = df["high"].values
        low   = df["low"].values
        n     = len(df)

        cci     = self._cci(close, self.cci_len)
        tr      = self._true_range(high, low, close)
        atr     = self._sma(tr, self.atr_period)
        buf_dn  = high + self.atr_mult * atr
        buf_up  = low  - self.atr_mult * atr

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

        df["cci"]    = cci
        df["swap"]   = swap
        df["x_buf"] = x_buf
        df["atr_sl"] = self._atr(high, low, close, 14)
        return df

    def _add_swings(self, df: pd.DataFrame) -> pd.DataFrame:
        h = df["high"].values
        l = df["low"].values
        df["sw_top"],  df["sw_btm"]  = self._detect_swings(h, l, self.swing_len)
        df["isw_top"], df["isw_btm"] = self._detect_swings(h, l, 5)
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

    def _add_structure(self, df: pd.DataFrame) -> pd.DataFrame:
        close  = df["close"].values
        n      = len(df)
        sw_top  = df["sw_top"].values;  sw_btm  = df["sw_btm"].values
        isw_top = df["isw_top"].values; isw_btm = df["isw_btm"].values

        top_y = btm_y = itop_y = ibtm_y = 0.0
        trend = itrend = 0
        top_cross = btm_cross = itop_cross = ibtm_cross = True

        bull_bos    = np.zeros(n, dtype=bool)
        bull_choch  = np.zeros(n, dtype=bool)
        bear_choch  = np.zeros(n, dtype=bool)
        bull_ibos   = np.zeros(n, dtype=bool)
        bull_ichoch = np.zeros(n, dtype=bool)
        bear_ichoch = np.zeros(n, dtype=bool)
        bull_ob_bar = []

        for i in range(1, n):
            if sw_top[i]  > 0: top_y  = sw_top[i];  top_cross  = True
            if sw_btm[i]  > 0: btm_y  = sw_btm[i];  btm_cross  = True
            if isw_top[i] > 0: itop_y = isw_top[i]; itop_cross = True
            if isw_btm[i] > 0: ibtm_y = isw_btm[i]; ibtm_cross = True

            if (itop_y > 0 and itop_cross
                    and close[i] > itop_y and close[i-1] <= itop_y
                    and top_y != itop_y):
                is_ch = itrend < 0
                bull_ichoch[i] = is_ch
                bull_ibos[i]   = not is_ch
                itop_cross = False; itrend = 1
                bull_ob_bar.append(i)

            if (ibtm_y > 0 and ibtm_cross
                    and close[i] < ibtm_y and close[i-1] >= ibtm_y
                    and btm_y != ibtm_y):
                is_ch = itrend > 0
                bear_ichoch[i] = is_ch
                ibtm_cross = False; itrend = -1

            if top_y > 0 and top_cross and close[i] > top_y and close[i-1] <= top_y:
                is_ch = trend < 0
                bull_choch[i] = is_ch; bull_bos[i] = not is_ch
                top_cross = False; trend = 1

            if btm_y > 0 and btm_cross and close[i] < btm_y and close[i-1] >= btm_y:
                is_ch = trend > 0
                bear_choch[i] = is_ch
                btm_cross = False; trend = -1

        df["bull_bos"]    = bull_bos
        df["bull_choch"]  = bull_choch
        df["bear_choch"]  = bear_choch
        df["bull_ibos"]   = bull_ibos
        df["bull_ichoch"] = bull_ichoch
        df["bear_ichoch"] = bear_ichoch
        df["_bull_ob_bar"] = pd.array([i in bull_ob_bar for i in range(n)], dtype="boolean")
        return df

    def _add_order_blocks(self, df: pd.DataFrame) -> pd.DataFrame:
        n   = len(df)
        low = df["low"].values; high = df["high"].values
        ob_low = np.full(n, np.nan)
        mean_range = np.nanmean(high - low)
        bull_ob_bars = [i for i in range(n) if df["_bull_ob_bar"].iloc[i]]

        for idx in bull_ob_bars:
            best_low = np.inf
            for j in range(max(0, idx-10), idx):
                if (high[j] - low[j]) < mean_range * 2 and low[j] < best_low:
                    best_low = low[j]; ob_low[idx] = low[j]

        active_ob = np.nan
        nearest   = np.full(n, np.nan)
        for i in range(n):
            if not np.isnan(ob_low[i]):
                active_ob = ob_low[i]
            if not np.isnan(active_ob) and df["close"].values[i] < active_ob:
                active_ob = np.nan
            nearest[i] = active_ob

        df["nearest_ob_low"] = nearest
        return df

    def _signal_from_last_bar(self, symbol: str, df: pd.DataFrame) -> BaseSignal:
        i     = len(df) - 1
        row   = df.iloc[i]
        price = row["close"]
        ts    = df.index[i]
        swap  = int(row["swap"])

        bull_smc = (row["bull_bos"] or row["bull_choch"]
                    or row["bull_ibos"] or row["bull_ichoch"])

        if bull_smc and swap == 1:
            reason = "CHoCH" if (row["bull_choch"] or row["bull_ichoch"]) else "BOS"
            sl, tp, be = self._calc_sl_tp(df, i, price)
            if sl is not None:
                return BaseSignal(
                    symbol = symbol, action = "BUY",
                    price  = price,  date   = ts,
                    sl = sl, tp = tp, be = be,
                    reason = reason,
                    extra  = {"swap": swap,
                              "rr_ratio": self.rr_ratio,
                              "structure": "internal" if (row["bull_ichoch"] or row["bull_ibos"]) else "swing"},
                )

        if row["bear_choch"] or row["bear_ichoch"]:
            reason = "CHoCH Bear" + (" (internal)" if row["bear_ichoch"] else "")
            return BaseSignal(
                symbol = symbol, action = "EXIT",
                price  = price,  date   = ts,
                reason = reason,
                extra  = {"swap": swap},
            )

        return BaseSignal(symbol, "HOLD", price, ts,
                          extra={"swap": swap})

    def _calc_sl_tp(self, df, i, entry):
        atr_sl = df["atr_sl"].iloc[i]
        ob_low = df["nearest_ob_low"].iloc[i]
        sl     = (ob_low if not np.isnan(ob_low) else df["low"].iloc[i]) - atr_sl * self.sl_atr_multi
        dist   = entry - sl
        if dist <= 0:
            return None, None, None
        return sl, entry + dist * self.rr_ratio, entry + dist

    # ── Math helpers ─────────────────────────────────────────

    @staticmethod
    def _cci(close, length):
        n = len(close); cci = np.full(n, np.nan)
        for i in range(length - 1, n):
            tp = close[i-length+1:i+1]; mean = np.mean(tp)
            mad = np.mean(np.abs(tp - mean))
            cci[i] = 0 if mad == 0 else (close[i] - mean) / (0.015 * mad)
        return cci

    @staticmethod
    def _true_range(high, low, close):
        n = len(high); tr = np.zeros(n); tr[0] = high[0] - low[0]
        for i in range(1, n):
            tr[i] = max(high[i]-low[i], abs(high[i]-close[i-1]), abs(low[i]-close[i-1]))
        return tr

    @staticmethod
    def _sma(arr, length):
        out = np.full(len(arr), np.nan)
        for i in range(length - 1, len(arr)):
            out[i] = np.mean(arr[i-length+1:i+1])
        return out

    def _atr(self, high, low, close, length):
        return self._sma(self._true_range(high, low, close), length)
