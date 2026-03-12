# Hướng dẫn thêm Strategy mới vào VN30 Bot

## Tổng quan kiến trúc

```
strategy/
├── base.py              ← BaseSignal, BaseStrategy, StrategyRegistry
├── rsi_strategy.py      ← Ví dụ: RSIStrategy (đã có)
├── smc_cci_strategy.py  ← Ví dụ: SMCCCIStrategy (đã có)
└── your_strategy.py     ← Strategy mới của bạn
```

`LiveMonitor` dùng `StrategyRegistry` để chạy strategy đang được chọn.  
Bạn chỉ cần **4 bước** để thêm strategy mới, không cần sửa `LiveMonitor`.

---

## Bước 1 — Tạo file strategy

Tạo `strategy/my_strategy.py`:

```python
from __future__ import annotations
import pandas as pd
from strategy.base import BaseStrategy, BaseSignal
from config.settings import my_strat as cfg   # config riêng (xem Bước 3)


class MyStrategy(BaseStrategy):

    # ── Tên đăng ký — phải unique, chữ thường, dùng _ ──────
    @property
    def name(self) -> str:
        return "my_strat"   # key dùng trong /strategy_my_strat

    # ── Mô tả hiện trong /strategy ──────────────────────────
    @property
    def description(self) -> str:
        return (
            f"📊 My Strategy\n"
            f"  Tham số A: {cfg.param_a}\n"
            f"  Tham số B: {cfg.param_b}\n"
            f"  Long Only: {'✓' if not self.supports_short else '✗'}"
        )

    @property
    def min_bars(self) -> int:
        return 60   # cần ít nhất 60 nến

    @property
    def supports_short(self) -> bool:
        return False   # VN → chỉ LONG

    # ── Logic tín hiệu ──────────────────────────────────────
    def get_latest_signal(self, symbol: str, df: pd.DataFrame) -> BaseSignal:
        if len(df) < self.min_bars:
            return BaseSignal(symbol, "HOLD", df["close"].iloc[-1], df.index[-1])

        # === TÍNH TOÁN CỦA BẠN ===
        last  = df.iloc[-1]
        price = last["close"]
        date  = df.index[-1]

        # Ví dụ đơn giản: dùng cột tự tính
        df = df.copy()
        df["ma"] = df["close"].rolling(cfg.param_a).mean()
        signal_row = df.iloc[-1]

        # BUY condition
        if signal_row["close"] > signal_row["ma"]:
            sl = signal_row["close"] * 0.97   # SL -3%
            tp = signal_row["close"] * 1.09   # TP +9% (R:R = 3:1)
            be = signal_row["close"] * 1.03   # BE +3% (1R)
            return BaseSignal(
                symbol = symbol,
                action = "BUY",
                price  = price,
                date   = date,
                sl     = sl,
                tp     = tp,
                be     = be,
                reason = "Close > MA",
                extra  = {"ma": round(signal_row["ma"], 0)},
            )

        # EXIT condition
        if signal_row["close"] < signal_row["ma"] * 0.98:
            return BaseSignal(
                symbol = symbol,
                action = "EXIT",
                price  = price,
                date   = date,
                reason = "Close < MA − 2%",
            )

        return BaseSignal(symbol, "HOLD", price, date)

    # ── Scan nhiều mã ───────────────────────────────────────
    def scan(self, data: dict[str, pd.DataFrame]) -> list[BaseSignal]:
        signals = []
        for symbol, df in data.items():
            if df.empty or len(df) < self.min_bars:
                continue
            sig = self.get_latest_signal(symbol, df)
            signals.append(sig)
            print(f"    {symbol}: {sig.summary()}")
        return signals
```

---

## Bước 2 — Thêm config (nếu cần)

Trong `config/settings.py`, thêm vào cuối file:

```python
@dataclass
class MyStratConfig:
    param_a: int   = 20    # Mô tả tham số A
    param_b: float = 1.5   # Mô tả tham số B

my_strat = MyStratConfig()   # singleton instance
```

---

## Bước 3 — Đăng ký vào Registry

Trong `main.py`, tìm đoạn `# ── Đăng ký strategy` và thêm:

```python
from strategy.my_strategy import MyStrategy

# Trong hàm main() hoặc top-level:
registry = StrategyRegistry.get_instance()
registry.register(MyStrategy())
```

---

## Bước 4 — Thêm lệnh Telegram

Trong `main.py`, thêm handler và đăng ký:

```python
def cmd_strategy_my_strat(args):
    monitor.set_strategy("my_strat")
    bot.send(
        f"✅ Đã đổi sang <b>My Strategy</b>\n\n"
        + monitor._get_current_strategy().description
    )

# Trong main():
bot.register("/strategy_my_strat", cmd_strategy_my_strat)
```

---

## Quy tắc quan trọng

| Quy tắc | Lý do |
|---------|-------|
| `get_latest_signal` không raise exception | Bot sẽ crash nếu 1 mã lỗi |
| `get_latest_signal` không modify `df` | Dùng `df = df.copy()` trước khi thêm cột |
| Trả về `HOLD` khi thiếu dữ liệu | Thay vì crash hay bỏ qua |
| `supports_short = False` mặc định | HOSE không cho phép short |
| `name` phải unique | Dùng prefix nếu cần: `"macd_bb"`, `"vwap_rsi"` |
| Điền `sl`, `tp`, `be` nếu tính được | Alert Telegram sẽ hiển thị đầy đủ |

---

## Ví dụ thực tế: MACD + Bollinger Bands

```python
class MACDBBStrategy(BaseStrategy):
    @property
    def name(self): return "macd_bb"

    @property
    def description(self):
        return "MACD crossover + giá chạm dải Bollinger dưới → BUY"

    @property
    def min_bars(self): return 50

    def get_latest_signal(self, symbol, df):
        if len(df) < self.min_bars:
            return BaseSignal(symbol, "HOLD", df["close"].iloc[-1], df.index[-1])

        import pandas_ta as ta
        df = df.copy()
        macd   = ta.macd(df["close"])
        bb     = ta.bbands(df["close"], length=20)
        df["macd_hist"] = macd["MACDh_12_26_9"]
        df["bb_lower"]  = bb["BBL_20_2.0"]

        last  = df.iloc[-1]
        prev  = df.iloc[-2]
        price = last["close"]

        # BUY: MACD histogram vừa dương + giá gần BB dưới
        cross_up   = last["macd_hist"] > 0 and prev["macd_hist"] <= 0
        near_lower = price <= last["bb_lower"] * 1.01

        if cross_up and near_lower:
            sl = last["bb_lower"] * 0.99
            tp = price + (price - sl) * 3
            return BaseSignal(symbol, "BUY", price, df.index[-1],
                              sl=sl, tp=tp, reason="MACD+BB")

        # EXIT: MACD histogram vừa âm
        if last["macd_hist"] < 0 and prev["macd_hist"] >= 0:
            return BaseSignal(symbol, "EXIT", price, df.index[-1],
                              reason="MACD cross down")

        return BaseSignal(symbol, "HOLD", price, df.index[-1])

    def scan(self, data):
        signals = []
        for sym, df in data.items():
            if df.empty or len(df) < self.min_bars: continue
            sig = self.get_latest_signal(sym, df)
            signals.append(sig)
            print(f"    {sym}: {sig.summary()}")
        return signals
```

---

## Checklist khi thêm strategy mới

- [ ] Tạo `strategy/your_strategy.py` kế thừa `BaseStrategy`
- [ ] Implement `name`, `get_latest_signal`, `scan`
- [ ] Thêm `@dataclass` config vào `config/settings.py` (nếu có tham số)
- [ ] Đăng ký vào `StrategyRegistry` trong `main.py`
- [ ] Thêm lệnh `/strategy_xxx` trong `main.py`
- [ ] Test với `/scan` sau khi `/strategy_xxx`
