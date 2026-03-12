"""
backtest/backtester.py
======================
Class Backtester: chạy backtest RSI strategy, tạo báo cáo.
"""
from dataclasses import dataclass, field
from typing import List

import pandas as pd

from config.settings import backtest as cfg, rsi as rsi_cfg
from strategy.rsi_strategy import RSIStrategy


@dataclass
class TradeRecord:
    symbol:     str
    entry_date: pd.Timestamp
    exit_date:  pd.Timestamp
    entry_px:   float
    exit_px:    float
    shares:     int
    pnl:        float

    @property
    def pnl_pct(self) -> float:
        return (self.exit_px - self.entry_px) / self.entry_px * 100


@dataclass
class BacktestResult:
    symbol:        str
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
                f"Lợi nhuận: {self.returns_pct:+.1f}% | "
                f"Win: {self.win_rate:.0f}% | "
                f"Trades: {self.total_trades} | "
                f"MaxDD: {self.max_drawdown:.1f}%")


class Backtester:
    """
    Chạy backtest chiến lược RSI trên một DataFrame OHLCV.
    Hỗ trợ: long-only, lô 100 cổ phiếu, phí giao dịch.
    """

    def __init__(self,
                 initial_capital: float = cfg.initial_capital,
                 position_size:   float = cfg.position_size,
                 commission:      float = cfg.commission,
                 rsi_period:      int   = rsi_cfg.period,
                 rsi_oversold:    float = rsi_cfg.oversold,
                 rsi_overbought:  float = rsi_cfg.overbought):
        self.initial_capital = initial_capital
        self.position_size   = position_size
        self.commission      = commission
        self.strategy        = RSIStrategy(rsi_period, rsi_oversold, rsi_overbought)

    def run(self, symbol: str, df: pd.DataFrame) -> BacktestResult:
        """Backtest một mã, trả về BacktestResult."""
        df = self.strategy.compute(df)

        capital  = self.initial_capital
        position = 0
        entry_px = 0.0
        entry_dt = None
        trades: List[TradeRecord] = []
        equity  = [capital]

        for idx, row in df.iterrows():
            if pd.isna(row["rsi"]):
                equity.append(capital + position * row["close"])
                continue

            # BUY
            if row["signal"] == 1 and position == 0:
                invest  = capital * self.position_size
                shares  = int(invest / row["close"] / 100) * 100   # lô 100
                cost    = shares * row["close"] * (1 + self.commission)
                if shares > 0 and cost <= capital:
                    capital  -= cost
                    position  = shares
                    entry_px  = row["close"]
                    entry_dt  = idx

            # SELL
            elif row["signal"] == -1 and position > 0:
                proceeds = position * row["close"] * (1 - self.commission)
                pnl      = proceeds - position * entry_px
                trades.append(TradeRecord(
                    symbol     = symbol,
                    entry_date = entry_dt,
                    exit_date  = idx,
                    entry_px   = entry_px,
                    exit_px    = row["close"],
                    shares     = position,
                    pnl        = pnl,
                ))
                capital  += proceeds
                position  = 0
                entry_px  = 0.0

            equity.append(capital + position * row["close"])

        # Tính max drawdown
        eq_s     = pd.Series(equity)
        max_dd   = ((eq_s - eq_s.cummax()) / eq_s.cummax()).min() * 100
        final_px = df["close"].iloc[-1]
        final_v  = capital + position * final_px

        return BacktestResult(
            symbol        = symbol,
            total_trades  = len(trades),
            win_trades    = sum(1 for t in trades if t.pnl > 0),
            total_pnl     = sum(t.pnl for t in trades),
            returns_pct   = (final_v - self.initial_capital) / self.initial_capital * 100,
            max_drawdown  = max_dd,
            final_value   = final_v,
            open_position = position,
            current_price = final_px,
            trades        = trades,
        )

    def run_many(self, data: dict[str, pd.DataFrame]) -> List[BacktestResult]:
        """Backtest nhiều mã."""
        results = []
        for sym, df in data.items():
            if df.empty or len(df) < self.strategy.period + 10:
                continue
            result = self.run(sym, df)
            results.append(result)
        return results

    @staticmethod
    def build_report(results: List[BacktestResult],
                     rsi_period: int   = rsi_cfg.period,
                     oversold:   float = rsi_cfg.oversold,
                     overbought: float = rsi_cfg.overbought,
                     start_date: str   = cfg.start_date,
                     end_date:   str   = cfg.end_date) -> str:
        """Tạo báo cáo dạng text từ list kết quả."""
        sep = "=" * 57
        lines = [
            sep,
            f"📊 BACKTEST RSI({rsi_period}) - VN30",
            f"📅 {start_date} → {end_date}",
            f"💰 Vốn: {cfg.initial_capital:,.0f} VND | Phí: {cfg.commission*100:.2f}%",
            f"🎯 Oversold < {oversold} | Overbought > {overbought}",
            sep,
        ]

        sorted_r = sorted(results, key=lambda r: r.returns_pct, reverse=True)
        for r in sorted_r:
            lines.append(r.summary_line())

        if results:
            avg   = sum(r.returns_pct for r in results) / len(results)
            best  = max(results, key=lambda r: r.returns_pct)
            worst = min(results, key=lambda r: r.returns_pct)
            lines += [
                sep,
                f"📌 Trung bình: {avg:+.1f}%",
                f"🏆 Tốt nhất:  {best.symbol} ({best.returns_pct:+.1f}%)",
                f"💀 Tệ nhất:   {worst.symbol} ({worst.returns_pct:+.1f}%)",
                sep,
            ]
        return "\n".join(lines)

    @staticmethod
    def save_csv(results: List[BacktestResult], path: str = cfg.output_csv):
        """Lưu kết quả ra CSV."""
        rows = [
            {k: v for k, v in r.__dict__.items() if k != "trades"}
            for r in results
        ]
        if rows:
            pd.DataFrame(rows).to_csv(path, index=False, encoding="utf-8-sig")
            print(f"💾 Đã lưu CSV: {path}")
