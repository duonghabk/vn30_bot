"""
config/settings.py
==================
Toàn bộ cấu hình hệ thống — chỉnh sửa tại đây.
"""
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class TelegramConfig:
    """Cấu hình Telegram Bot."""
    bot_token: str = "8727477806:AAGyHtYajHXA1yS7h5qg9ncUsCTo91UqNRc"   # Lấy từ @BotFather
    chat_id:   str = "1178938176"     # Lấy từ /getUpdates
    timeout:   int = 10


@dataclass
class VnstockConfig:
    """
    Cấu hình vnstock API key.

    Lấy API key tại: https://vnstock.site/
    Đăng ký tài khoản → Dashboard → API Keys → Tạo key mới.

    Nếu để trống (""), vnstock chạy ở chế độ free (giới hạn request).
    Khuyến nghị đặt key để tránh lỗi rate-limit khi fetch 30 mã liên tiếp.
    """
    api_key:          str = "vnstock_664075fee48777a16ecd0c91f23218fc"          # ← Điền API key vnstock tại đây
    preferred_source: str = "VCI"       # "VCI" hoặc "TCBS"
    timeout:          int = 60          # seconds mỗi request


@dataclass
class RsiConfig:
    """Tham số chiến lược RSI."""
    period:     int   = 14
    oversold:   float = 21.0   # RSI < oversold  → BUY
    overbought: float = 60.0   # RSI > overbought → SELL


@dataclass
class BacktestConfig:
    """Cấu hình backtest."""
    initial_capital: float = 100_000_000
    position_size:   float = 0.10
    commission:      float = 0.0015
    start_date:      str   = "2023-01-01"
    end_date:        str   = field(
        default_factory=lambda: datetime.today().strftime("%Y-%m-%d")
    )
    output_csv: str = "backtest_results.csv"


@dataclass
class MonitorConfig:
    """Cấu hình live monitoring."""
    scan_interval_sec:   int  = 3600   # Scan mỗi 1 giờ trong giờ GD
    auto_fetch_holidays: bool = True


@dataclass
class DataConfig:
    """Cấu hình cache dữ liệu OHLCV."""
    ohlcv_cache_dir:  str   = "data_cache"   # Thư mục Parquet (1 file/mã)
    keep_days:        int   = 365            # Xoá hàng cũ hơn N ngày
    min_days_for_rsi: int   = 60             # Số ngày tối thiểu để tính RSI
    request_delay:    float = 0.5            # Giây delay giữa các request
    vn30_cache_file:  str   = "vn30_cache.json"
    vn30_cache_ttl:   int   = 7              # Ngày hiệu lực cache VN30


# ── Singleton instances ──────────────────────────────────────
telegram = TelegramConfig()
vnstock  = VnstockConfig()
rsi      = RsiConfig()
backtest = BacktestConfig()
monitor  = MonitorConfig()
data     = DataConfig()

VN30_FALLBACK = [
    "ACB","BCM","BID","BVH","CTG",
    "FPT","GAS","GVR","HDB","HPG",
    "MBB","MSN","MWG","NVL","PDR",
    "PLX","POW","SAB","SHB","SSB",
    "SSI","STB","TCB","TPB","VCB",
    "VHM","VIB","VIC","VJC","VNM",
]
