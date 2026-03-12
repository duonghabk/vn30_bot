"""
monitor/live_monitor.py
=======================
Class LiveMonitor: quét RSI định kỳ CHỈ TRONG GIỜ GIAO DỊCH VN.
Dùng OHLCVCache — mỗi lần scan chỉ tải dữ liệu MỚI, không tải lại toàn bộ.

Lịch hoạt động:
  - Thứ 2 – Thứ 6, không nghỉ lễ
  - Phiên sáng:  09:00 – 11:30
  - Phiên chiều: 13:00 – 14:45
  - Ngoài giờ: ngủ đến phiên kế tiếp
  - Dọn cache cũ vào đầu mỗi ngày GD mới
"""
import threading
import time
from datetime import datetime, timedelta, date
from typing import List

from config.settings import monitor as cfg, rsi as rsi_cfg, data as data_cfg
from data.ohlcv_cache import OHLCVCache
from data.stock_downloader import StockDownloader
from strategy.rsi_strategy import RSIStrategy, Signal
from notifier.telegram_bot import TelegramBot
from monitor.market_calendar import MarketCalendar


class LiveMonitor:
    """
    Background monitor với incremental cache:
    - Lần đầu: fetch đủ keep_days ngày cho toàn bộ VN30
    - Các lần sau: chỉ fetch những ngày chưa có trong cache
    - Tự dọn dữ liệu cũ hơn keep_days ngày vào đầu ngày GD mới
    - Tự ngủ/thức đúng lịch HOSE/HNX/UPCoM
    """

    def __init__(self, bot: TelegramBot, symbols: List[str],
                 interval: int = cfg.scan_interval_sec):
        self.bot      = bot
        self.symbols  = symbols
        self.interval = interval

        self._running  = False
        self._thread: threading.Thread | None = None
        self._last_purge_date: date | None = None   # ngày cuối đã dọn cache

        self._cache      = OHLCVCache()
        self._downloader = StockDownloader()
        self._strategy   = RSIStrategy()
        self._calendar   = MarketCalendar(auto_fetch_holidays=cfg.auto_fetch_holidays)

    # ── Public controls ──────────────────────────────────────

    def start(self):
        if self._running:
            self.bot.send("⚠️  Monitor đã đang chạy rồi!")
            return
        self._running = True
        self._thread  = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

        cal_status = self._calendar.session_description()
        self.bot.send(
            f"✅ <b>Live Monitor đã bật!</b>\n"
            f"📋 Theo dõi {len(self.symbols)} mã VN30\n"
            f"🔄 Scan mỗi {self.interval // 3600}h trong giờ GD\n"
            f"💾 Cache: chỉ fetch dữ liệu mới, dọn cũ hơn {data_cfg.keep_days} ngày\n"
            f"📊 RSI({rsi_cfg.period}) | OS={rsi_cfg.oversold} | OB={rsi_cfg.overbought}\n"
            f"📅 {cal_status}"
        )

    def stop(self):
        if not self._running:
            self.bot.send("⚠️  Monitor chưa chạy.")
            return
        self._running = False
        self.bot.send("⛔ <b>Live Monitor đã dừng.</b>")

    def scan_now(self) -> List[Signal]:
        """Quét ngay (gọi từ /scan — bỏ qua kiểm tra giờ GD)."""
        return self._do_scan(notify=True, force=True)

    def cache_stats(self) -> str:
        """Trả về thống kê cache để gửi Telegram."""
        return self._cache.stats()

    def purge_cache(self):
        """Dọn dữ liệu cũ theo yêu cầu thủ công."""
        self._cache.purge_old()

    @property
    def is_running(self) -> bool:
        return self._running

    def update_symbols(self, symbols: List[str]):
        self.symbols = symbols

    # ── Main loop ────────────────────────────────────────────

    def _loop(self):
        _notified_sleep = False

        while self._running:
            now = datetime.now()

            if self._calendar.is_trading_time(now):
                _notified_sleep = False

                # Dọn cache 1 lần mỗi ngày GD mới
                self._daily_purge(now.date())

                self._do_scan(notify=True)

                next_scan = now + timedelta(seconds=self.interval)
                print(f"⏳ Scan tiếp: {next_scan.strftime('%H:%M:%S')}")
                self._sleep_interruptible(self.interval)

            else:
                nxt_open = self._calendar.next_trading_open(now)
                wait_sec = self._calendar.seconds_until_next_open(now)
                cal_desc = self._calendar.session_description(now)

                if not _notified_sleep:
                    self.bot.send(
                        f"😴 <b>Thị trường đóng cửa</b>\n"
                        f"{cal_desc}\n"
                        f"⏰ Bot tự scan lại lúc <b>{nxt_open.strftime('%H:%M %d/%m/%Y')}</b>"
                    )
                    h, m = wait_sec // 3600, (wait_sec % 3600) // 60
                    print(f"\n😴 Chờ {h}h{m:02d}m đến {nxt_open.strftime('%H:%M %d/%m')}")
                    _notified_sleep = True

                self._sleep_until(nxt_open)

                if self._running:
                    self.bot.send(
                        f"🔔 <b>Thị trường mở cửa!</b>\n"
                        f"📅 {datetime.now().strftime('%A %d/%m/%Y')}\n"
                        f"🔍 Bắt đầu scan {len(self.symbols)} mã VN30..."
                    )

    def _daily_purge(self, today: date):
        """Chỉ chạy purge 1 lần/ngày GD để dọn dữ liệu cũ."""
        if self._last_purge_date == today:
            return
        print(f"\n🗑️  Dọn cache cũ hơn {data_cfg.keep_days} ngày...")
        purged = self._cache.purge_old()
        if purged:
            self.bot.send(f"🗑️  Đã dọn {purged} hàng dữ liệu cũ khỏi cache.")
        self._last_purge_date = today

    # ── Scan ────────────────────────────────────────────────

    def _do_scan(self, notify: bool = True, force: bool = False) -> List[Signal]:
        now = datetime.now()
        cal = self._calendar.session_description(now)
        print(f"\n🔍 [{now.strftime('%H:%M:%S %d/%m')}] {len(self.symbols)} mã | {cal}")

        if not force and not self._calendar.is_trading_time(now):
            msg = f"⚠️  Bỏ qua scan — ngoài giờ GD\n{cal}"
            print(f"  {msg}")
            if notify:
                self.bot.send(msg)
            return []

        # ── Lấy dữ liệu qua cache: chỉ fetch phần còn thiếu ──
        fetcher = self._downloader.as_fetcher()
        data    = self._cache.get_many(
            self.symbols,
            min_days  = data_cfg.min_days_for_rsi,
            fetcher   = fetcher,
            verbose   = True,
        )

        signals    = self._strategy.scan(data)
        actionable = [s for s in signals if s.is_actionable]

        if actionable and notify:
            for sig in actionable:
                self.bot.send_signal_alert(sig.symbol, sig.action, sig.rsi, sig.price)
        else:
            print("  Không có tín hiệu mới.")

        return signals

    # ── Sleep helpers ────────────────────────────────────────

    def _sleep_interruptible(self, seconds: int):
        for _ in range(seconds):
            if not self._running:
                break
            time.sleep(1)

    def _sleep_until(self, target: datetime):
        while self._running:
            remaining = (target - datetime.now()).total_seconds()
            if remaining <= 0:
                break
            time.sleep(min(60, remaining))
