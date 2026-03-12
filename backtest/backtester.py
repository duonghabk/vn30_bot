"""
backtest/backtester.py
======================
Class Backtester: chạy backtest cho bất kỳ BaseStrategy nào.

Cách hoạt động:
  - Duyệt từng bar, gọi strategy.get_latest_signal() tại mỗi bar
  - action="BUY"  → mở long (nếu chưa có position)
  - action="SELL" → đóng long (RSI strategy)
  - action="EXIT" → đóng long (SMC+CCI strategy)
  - sl/tp trong Signal → tự động áp dụng stop loss / take profit
  - be trong Signal    → khi đạt 1R, dời SL về entry price

Tương thích với mọi strategy kế thừa BaseStrategy.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import pandas as pd

from config.settings import backtest as cfg
from strategy.base import BaseStrategy, BaseSignal


# ══════════════════════════════════════════════════════════════
# DATA CLASSES
# ══════════════════════════════════════════════════════════════

@dataclass
class TradeRecord:
    symbol:      str
    entry_date:  pd.Timestamp
    exit_date:   pd.Timestamp
    entry_px:    float
    exit_px:     float
    shares:      int
    pnl:         float
    exit_reason: str = ""   # "TP", "SL", "SIGNAL", "END"

    @property
    def pnl_pct(self) -> float:
        return (self.exit_px - self.entry_px) / self.entry_px * 100


@dataclass
class BacktestResult:
    symbol:        str
    strategy_name: str
    total_trades:  int
    win_trades:    int
    total_pnl:     float
    returns_pct:   float
    max_drawdown:  float
    final_value:   float
    open_position: int
    current_price: float
    trades:        List[TradeRecord] = field(default_factory=list)

    @property
    def win_rate(self) -> float:
        return self.win_trades / self.total_trades * 100 if self.total_trades else 0.0

    def summary_line(self) -> str:
        emoji = "🟢" if self.returns_pct > 0 else "🔴"
        return (f"{emoji} {self.symbol:<5} | "
                f"{self.returns_pct:+6.1f}% | "
                f"Win: {self.win_rate:4.0f}% | "
                f"T: {self.total_trades:3d} | "
                f"DD: {self.max_drawdown:.1f}%")


# ══════════════════════════════════════════════════════════════
# BACKTESTER
# ══════════════════════════════════════════════════════════════

class Backtester:
    """
    Event-driven backtester tương thích với mọi BaseStrategy.

    Tại mỗi bar i, gọi strategy.get_latest_signal(symbol, df[:i+1])
    rồi xử lý action BUY / SELL / EXIT.
    SL/TP/BE từ Signal được theo dõi bar-by-bar nếu strategy cung cấp.
    """

    def __init__(self,
                 initial_capital: float = cfg.initial_capital,
                 position_size:   float = cfg.position_size,
                 commission:      float = cfg.commission):
        self.initial_capital = initial_capital
        self.position_size   = position_size
        self.commission      = commission

    # ── Public ───────────────────────────────────────────────

    def run(self, symbol: str, df: pd.DataFrame,
            strategy: BaseStrategy) -> BacktestResult:
        """
        Backtest strategy trên df.
        df phải có cột: open, high, low, close, volume — index DatetimeIndex.
        """
        capital   = self.initial_capital
        position  = 0          # số cổ đang giữ
        entry_px  = 0.0
        entry_dt  = None
        sl_price: Optional[float] = None
        tp_price: Optional[float] = None
        be_price: Optional[float] = None   # giá trigger BE
        be_done   = False
        trades: List[TradeRecord] = []
        equity: List[float] = [capital]

        for i in range(len(df)):
            row    = df.iloc[i]
            hi     = row["high"]
            lo     = row["low"]
            close  = row["close"]
            bar_ts = df.index[i]

            # ── Đang có position: kiểm tra SL / TP / BE ─────
            if position > 0:

                # Break-Even: khi đạt be_price → dời SL lên entry
                if be_price and not be_done and hi >= be_price:
                    sl_price = entry_px
                    be_done  = True

                # Stop Loss chạm
                if sl_price and lo <= sl_price:
                    exit_px  = sl_price
                    proceeds = position * exit_px * (1 - self.commission)
                    pnl      = proceeds - position * entry_px * (1 + self.commission)
                    trades.append(TradeRecord(
                        symbol=symbol, entry_date=entry_dt, exit_date=bar_ts,
                        entry_px=entry_px, exit_px=exit_px,
                        shares=position, pnl=pnl, exit_reason="SL",
                    ))
                    capital  += proceeds
                    position  = 0
                    sl_price  = tp_price = be_price = None
                    equity.append(capital)
                    continue

                # Take Profit chạm
                if tp_price and hi >= tp_price:
                    exit_px  = tp_price
                    proceeds = position * exit_px * (1 - self.commission)
                    pnl      = proceeds - position * entry_px * (1 + self.commission)
                    trades.append(TradeRecord(
                        symbol=symbol, entry_date=entry_dt, exit_date=bar_ts,
                        entry_px=entry_px, exit_px=exit_px,
                        shares=position, pnl=pnl, exit_reason="TP",
                    ))
                    capital  += proceeds
                    position  = 0
                    sl_price  = tp_price = be_price = None
                    equity.append(capital)
                    continue

            # ── Lấy tín hiệu strategy tại bar này ───────────
            # Truyền df đến bar i để tránh look-ahead bias
            sig = strategy.get_latest_signal(symbol, df.iloc[:i+1])

            # ── Xử lý signal ─────────────────────────────────
            if sig.action == "BUY" and position == 0:
                invest  = capital * self.position_size
                shares  = int(invest / close / 100) * 100   # lô 100 cổ
                cost    = shares * close * (1 + self.commission)
                if shares > 0 and cost <= capital:
                    capital   -= cost
                    position   = shares
                    entry_px   = close
                    entry_dt   = bar_ts
                    sl_price   = sig.sl
                    tp_price   = sig.tp
                    be_price   = sig.be
                    be_done    = False

            elif sig.action in ("SELL", "EXIT") and position > 0:
                proceeds = position * close * (1 - self.commission)
                pnl      = proceeds - position * entry_px * (1 + self.commission)
                trades.append(TradeRecord(
                    symbol=symbol, entry_date=entry_dt, exit_date=bar_ts,
                    entry_px=entry_px, exit_px=close,
                    shares=position, pnl=pnl, exit_reason="SIGNAL",
                ))
                capital  += proceeds
                position  = 0
                sl_price  = tp_price = be_price = None

            equity.append(capital + position * close)

        # ── Đóng position còn lại ở cuối ─────────────────────
        if position > 0:
            final_px = df["close"].iloc[-1]
            proceeds = position * final_px * (1 - self.commission)
            pnl      = proceeds - position * entry_px * (1 + self.commission)
            trades.append(TradeRecord(
                symbol=symbol, entry_date=entry_dt, exit_date=df.index[-1],
                entry_px=entry_px, exit_px=final_px,
                shares=position, pnl=pnl, exit_reason="END",
            ))
            capital  += proceeds
            position  = 0

        # ── Tính max drawdown ─────────────────────────────────
        eq_s   = pd.Series(equity)
        max_dd = ((eq_s - eq_s.cummax()) / eq_s.cummax()).min() * 100
        final_v = capital

        return BacktestResult(
            symbol        = symbol,
            strategy_name = strategy.name,
            total_trades  = len(trades),
            win_trades    = sum(1 for t in trades if t.pnl > 0),
            total_pnl     = sum(t.pnl for t in trades),
            returns_pct   = (final_v - self.initial_capital) / self.initial_capital * 100,
            max_drawdown  = max_dd,
            final_value   = final_v,
            open_position = position,
            current_price = df["close"].iloc[-1],
            trades        = trades,
        )

    def run_many(self, data: dict[str, pd.DataFrame],
                 strategy: BaseStrategy) -> List[BacktestResult]:
        """Backtest nhiều mã với cùng strategy."""
        results = []
        total   = len(data)
        for i, (sym, df) in enumerate(data.items(), 1):
            if df.empty or len(df) < strategy.min_bars + 10:
                print(f"  [{i:2}/{total}] {sym}: ⚠️  Bỏ qua (thiếu dữ liệu)")
                continue
            print(f"  [{i:2}/{total}] {sym}...", end=" ", flush=True)
            result = self.run(sym, df, strategy)
            results.append(result)
            print(f"{result.returns_pct:+.1f}% | "
                  f"{result.total_trades}T | "
                  f"WR={result.win_rate:.0f}%")
        return results

    # ── Report ───────────────────────────────────────────────

    @staticmethod
    def build_report(results: List[BacktestResult]) -> str:
        """Tạo báo cáo text từ list kết quả."""
        if not results:
            return "❌ Không có kết quả backtest."

        strat_name = results[0].strategy_name.upper()
        sep = "─" * 57

        lines = [
            "=" * 57,
            f"📊 BACKTEST [{strat_name}] — VN30",
            f"📅 {cfg.start_date} → {cfg.end_date}",
            f"💰 Vốn: {cfg.initial_capital:,.0f} VND | Phí: {cfg.commission*100:.2f}%",
            "=" * 57,
            f"{'Mã':<6} {'Lợi nhuận':>9} {'WinRate':>8} {'Lệnh':>5} {'MaxDD':>7}",
            sep,
        ]

        sorted_r = sorted(results, key=lambda r: r.returns_pct, reverse=True)
        for r in sorted_r:
            lines.append(r.summary_line())

        # Tổng kết
        total_t  = sum(r.total_trades  for r in results)
        total_w  = sum(r.win_trades    for r in results)
        avg_ret  = sum(r.returns_pct   for r in results) / len(results)
        avg_dd   = sum(r.max_drawdown  for r in results) / len(results)
        best     = max(results, key=lambda r: r.returns_pct)
        worst    = min(results, key=lambda r: r.returns_pct)
        overall_wr = total_w / total_t * 100 if total_t else 0

        lines += [
            sep,
            f"📌 TB lợi nhuận : {avg_ret:+.1f}%",
            f"📌 TB drawdown  : {avg_dd:.1f}%",
            f"📌 Tổng lệnh    : {total_t} | Win rate: {overall_wr:.1f}%",
            f"🏆 Tốt nhất     : {best.symbol} ({best.returns_pct:+.1f}%)",
            f"💀 Tệ nhất      : {worst.symbol} ({worst.returns_pct:+.1f}%)",
            "=" * 57,
        ]
        return "\n".join(lines)

    @staticmethod
    def save_csv(results: List[BacktestResult], path: str = cfg.output_csv):
        rows = [{k: v for k, v in r.__dict__.items() if k != "trades"}
                for r in results]
        if rows:
            pd.DataFrame(rows).to_csv(path, index=False, encoding="utf-8-sig")
            print(f"💾 Đã lưu CSV: {path}")
