# VN30 RSI Trading Bot 🤖

Hệ thống giao dịch RSI cho VN30, điều khiển hoàn toàn qua **Telegram**.

## Cấu trúc project

```
vn30_rsi/
├── main.py                    # Entry point — chạy file này
├── requirements.txt
├── config/
│   └── settings.py            # ⚙️  Toàn bộ cấu hình tập trung
├── data/
│   ├── vn30_fetcher.py        # 📋 Tự động lấy & cache danh sách VN30
│   └── stock_downloader.py    # 📥 Download dữ liệu OHLCV
├── strategy/
│   └── rsi_strategy.py        # 📊 Tính RSI, tạo tín hiệu BUY/SELL
├── backtest/
│   └── backtester.py          # 🔁 Backtest & tạo báo cáo
├── notifier/
│   └── telegram_bot.py        # 📡 Gửi thông báo + nhận lệnh Telegram
└── monitor/
    └── live_monitor.py        # 🔍 Quét tín hiệu định kỳ
```

## Cài đặt

```bash
pip install -r requirements.txt
```

## Cấu hình

Mở `config/settings.py` và điền:

```python
@dataclass
class TelegramConfig:
    bot_token: str = "123456789:ABC..."   # ← Token từ @BotFather
    chat_id:   str = "987654321"          # ← Chat ID của bạn
```

### Lấy Bot Token
1. Nhắn tin `@BotFather` trên Telegram
2. Gõ `/newbot` → đặt tên → lấy token

### Lấy Chat ID
1. Nhắn tin bot bất kỳ nội dung
2. Truy cập: `https://api.telegram.org/bot<TOKEN>/getUpdates`
3. Tìm trường `"id"` trong `"chat"`

## Chạy

```bash
cd vn30_rsi
python main.py
```

## Lệnh Telegram

| Lệnh | Chức năng |
|------|-----------|
| `/help` | Danh sách lệnh |
| `/status` | Trạng thái hệ thống |
| `/scan` | Quét tín hiệu RSI ngay lập tức |
| `/backtest` | Chạy backtest toàn bộ VN30 |
| `/vn30` | Xem danh sách 30 mã hiện tại |
| `/refresh` | Cập nhật lại danh sách VN30 từ API |
| `/monitor_on` | Bật live monitor (quét định kỳ) |
| `/monitor_off` | Tắt live monitor |
| `/settings` | Xem cấu hình RSI, vốn, phí... |

## Tín hiệu RSI

| Điều kiện | Tín hiệu |
|-----------|---------|
| RSI vừa cắt xuống dưới **30** | 🟢 **BUY** |
| RSI vừa cắt lên trên **70** | 🔴 **SELL** |

## Tuỳ chỉnh tham số

Tất cả trong `config/settings.py`:

```python
rsi.period     = 14    # Chu kỳ RSI
rsi.oversold   = 30    # Ngưỡng BUY
rsi.overbought = 70    # Ngưỡng SELL

monitor.scan_interval_sec = 300   # Quét mỗi 5 phút
backtest.initial_capital  = 100_000_000
backtest.commission       = 0.0015
```
