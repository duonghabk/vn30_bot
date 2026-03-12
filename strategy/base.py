"""
strategy/base.py
================
Abstract base class cho tất cả chiến lược giao dịch VN30.

Để thêm chiến lược mới:
  1. Tạo file mới trong thư mục strategy/
  2. Import và kế thừa BaseStrategy
  3. Implement 3 method bắt buộc: name, scan, get_latest_signal
  4. Đăng ký trong StrategyRegistry (cuối file này)
  5. Thêm config vào config/settings.py (nếu cần)
  6. Thêm lệnh Telegram /strategy_xxx vào main.py

Xem STRATEGY_GUIDE.md để có hướng dẫn chi tiết và ví dụ.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal, Optional, Any

import pandas as pd


# ══════════════════════════════════════════════════════════════
# SIGNAL BASE CLASS
# ══════════════════════════════════════════════════════════════

@dataclass
class BaseSignal:
    """
    Tín hiệu giao dịch chuẩn — tất cả strategy đều trả về kiểu này
    (hoặc subclass kế thừa từ đây).

    Fields bắt buộc:
        symbol  : Mã chứng khoán, ví dụ "HPG"
        action  : "BUY" | "SELL" | "EXIT" | "HOLD"
                  - BUY  : mở lệnh mua
                  - SELL : mở lệnh bán (nếu strategy cho phép short)
                  - EXIT : đóng lệnh đang mở
                  - HOLD : không làm gì
        price   : Giá đóng cửa của thanh tín hiệu
        date    : Timestamp của thanh tín hiệu

    Fields tuỳ chọn (điền nếu strategy tính được):
        sl      : Stop Loss price
        tp      : Take Profit price
        be      : Break-Even trigger price (giá để dời SL về Entry)
        reason  : Mô tả ngắn tại sao phát tín hiệu ("CHoCH", "RSI cross", ...)
        extra   : Dict tuỳ ý để truyền thêm thông tin (RSI value, swap state, ...)
    """
    symbol: str
    action: Literal["BUY", "SELL", "EXIT", "HOLD"]
    price:  float
    date:   pd.Timestamp

    sl:     Optional[float] = None
    tp:     Optional[float] = None
    be:     Optional[float] = None
    reason: str             = ""
    extra:  dict            = field(default_factory=dict)

    @property
    def is_actionable(self) -> bool:
        """True nếu cần gửi alert (không phải HOLD)."""
        return self.action in ("BUY", "SELL", "EXIT")

    def summary(self) -> str:
        """
        Chuỗi tóm tắt ngắn để print ra console.
        Override nếu muốn format khác.
        """
        icons = {"BUY": "🟢", "SELL": "🔴", "EXIT": "🟠", "HOLD": "⚪"}
        icon  = icons.get(self.action, "❓")
        parts = [f"{icon} {self.symbol} | {self.action}",
                 f"Giá={self.price:,.0f}"]
        if self.sl:
            parts.append(f"SL={self.sl:,.0f}")
        if self.tp:
            parts.append(f"TP={self.tp:,.0f}")
        if self.reason:
            parts.append(f"({self.reason})")
        return " | ".join(parts)

    def telegram_alert(self) -> str:
        """
        Nội dung gửi Telegram khi is_actionable == True.
        Override để tuỳ chỉnh format alert.
        """
        lines = [f"<b>{self.action} — {self.symbol}</b>",
                 f"📅 {self.date.strftime('%d/%m/%Y %H:%M')}",
                 f"💰 Giá: <b>{self.price:,.0f}</b>"]
        if self.sl:
            lines.append(f"🛡️ SL : {self.sl:,.0f}")
        if self.tp:
            lines.append(f"🎯 TP : {self.tp:,.0f}")
        if self.be:
            lines.append(f"🟡 BE : {self.be:,.0f} (1R)")
        if self.reason:
            lines.append(f"📌 Lý do: {self.reason}")
        for k, v in self.extra.items():
            lines.append(f"  {k}: {v}")
        return "\n".join(lines)

    def __str__(self) -> str:
        return self.summary()


# ══════════════════════════════════════════════════════════════
# BASE STRATEGY
# ══════════════════════════════════════════════════════════════

class BaseStrategy(ABC):
    """
    Abstract base class cho mọi chiến lược giao dịch.

    Subclass BẮT BUỘC implement:
        name              — property trả về tên ngắn (dùng trong Telegram/log)
        get_latest_signal — tính tín hiệu tại thanh cuối df
        scan              — quét toàn bộ dict {symbol: df}

    Subclass CÓ THỂ override:
        description       — mô tả dài hiện trong /strategy
        min_bars          — số nến tối thiểu để tính được (default 50)
        supports_short    — True nếu strategy có lệnh SELL (default False)
    """

    # ── Bắt buộc implement ───────────────────────────────────

    @property
    @abstractmethod
    def name(self) -> str:
        """
        Tên ngắn, unique, dùng làm key đăng ký.
        Ví dụ: "rsi", "smc_cci", "macd_bb"

        Quy tắc đặt tên:
          - Chữ thường, không dấu, không khoảng trắng
          - Dùng dấu _ để phân cách từ
          - Không trùng với strategy đã có
        """
        ...

    @abstractmethod
    def get_latest_signal(self, symbol: str, df: pd.DataFrame) -> BaseSignal:
        """
        Tính tín hiệu tại thanh nến cuối cùng của df.

        Args:
            symbol : Mã chứng khoán (dùng để gắn vào Signal)
            df     : DataFrame OHLCV với index DatetimeIndex.
                     Cột bắt buộc: open, high, low, close, volume.
                     Đã được chuẩn hoá và sắp xếp tăng dần.

        Returns:
            BaseSignal (hoặc subclass). Nếu không đủ dữ liệu → HOLD.

        Lưu ý:
          - KHÔNG được modify df truyền vào
          - KHÔNG được raise exception với dữ liệu hợp lệ
          - Nếu thiếu dữ liệu → return signal với action="HOLD"
        """
        ...

    @abstractmethod
    def scan(self, data: dict[str, pd.DataFrame]) -> list[BaseSignal]:
        """
        Quét toàn bộ dict {symbol: DataFrame}.

        Args:
            data : dict với key=symbol, value=DataFrame OHLCV

        Returns:
            list[BaseSignal] — kể cả HOLD (để caller lọc is_actionable)

        Implementation mẫu (có thể copy nguyên):
            signals = []
            for symbol, df in data.items():
                if df.empty or len(df) < self.min_bars:
                    continue
                sig = self.get_latest_signal(symbol, df)
                signals.append(sig)
                print(f"    {symbol}: {sig.summary()}")
            return signals
        """
        ...

    # ── Có thể override ──────────────────────────────────────

    @property
    def description(self) -> str:
        """
        Mô tả đầy đủ hiện trong lệnh /strategy trên Telegram.
        Override để cung cấp thông tin chi tiết hơn.
        """
        return f"Chiến lược {self.name}"

    @property
    def min_bars(self) -> int:
        """Số nến tối thiểu cần có để tính tín hiệu. Mặc định 50."""
        return 50

    @property
    def supports_short(self) -> bool:
        """
        False (mặc định) = chỉ LONG, phù hợp thị trường VN (HOSE).
        True = có cả SELL/SHORT.
        """
        return False


# ══════════════════════════════════════════════════════════════
# STRATEGY REGISTRY
# ══════════════════════════════════════════════════════════════

class StrategyRegistry:
    """
    Registry toàn cục — lưu tất cả strategy đã đăng ký.

    Sử dụng:
        registry = StrategyRegistry.get_instance()
        registry.register(MyStrategy())
        strat = registry.get("my_strategy")
        names = registry.list_names()
    """

    _instance: "StrategyRegistry | None" = None
    _strategies: dict[str, BaseStrategy] = {}

    @classmethod
    def get_instance(cls) -> "StrategyRegistry":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def register(self, strategy: BaseStrategy) -> None:
        """
        Đăng ký strategy vào registry.
        Gọi một lần khi khởi động (trong main.py hoặc module level).

        Raises:
            ValueError nếu name đã tồn tại.
        """
        key = strategy.name
        if key in self._strategies:
            raise ValueError(
                f"Strategy '{key}' đã được đăng ký. "
                f"Dùng tên khác hoặc gọi unregister() trước."
            )
        self._strategies[key] = strategy
        print(f"  ✅ Strategy đăng ký: '{key}' ({type(strategy).__name__})")

    def get(self, name: str) -> BaseStrategy:
        """
        Lấy strategy theo tên.

        Raises:
            KeyError nếu không tìm thấy.
        """
        if name not in self._strategies:
            available = ", ".join(f"'{k}'" for k in self._strategies)
            raise KeyError(
                f"Strategy '{name}' không tồn tại. "
                f"Có: {available}"
            )
        return self._strategies[name]

    def list_names(self) -> list[str]:
        """Trả về danh sách tên strategy đã đăng ký."""
        return list(self._strategies.keys())

    def list_all(self) -> list[BaseStrategy]:
        """Trả về danh sách tất cả strategy."""
        return list(self._strategies.values())

    def unregister(self, name: str) -> None:
        """Xoá strategy khỏi registry (dùng khi test)."""
        self._strategies.pop(name, None)

    def __contains__(self, name: str) -> bool:
        return name in self._strategies

    def __repr__(self) -> str:
        names = ", ".join(f"'{k}'" for k in self._strategies)
        return f"StrategyRegistry([{names}])"
