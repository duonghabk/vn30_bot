"""
monitor/live_monitor.py
=======================
Class LiveMonitor: quét tín hiệu định kỳ CHỈ TRONG GIỜ GIAO DỊCH VN.

Strategy được quản lý qua StrategyRegistry — đổi runtime không cần restart.
Thêm strategy mới: xem STRATEGY_GUIDE.md
"""
import threading
import time
from datetime import datetime, timedelta, date
from typing import List

from config.settings import monitor as cfg, data as data_cfg
from data.ohlcv_cache import OHLCVCache
from data.stock_downloader import StockDownloader
from strategy.base import BaseStrategy, BaseSignal, StrategyRegistry
from notifier.telegram_bot import TelegramBot
from monitor.market_calendar import MarketCalendar


class LiveMonitor:

    def __init__(self,
                 bot:      TelegramBot,
                 symbols:  List[str],
                 interval: int = cfg.scan_interval_sec,
                 strategy: str = "rsi"):
        self.bot      = bot
        self.symbols  = symbols
        self.interval = interval

        self._running         = False
        self._thread: threading.Thread | None = None
        self._last_purge_date: date | None    = None
        self._strategy_name   = strategy

        self._cache      = OHLCVCache()
        self._downloader = StockDownloader()
        self._calendar   = MarketCalendar(auto_fetch_holidays=cfg.auto_fetch_holidays)
        self._registry   = StrategyRegistry.get_instance()

    # ── Public controls ──────────────────────────────────────

    def start(self):
        if self._running:
            self.bot.send("⚠️  Monitor đã đang chạy rồi!")
            return
        self._running = True
        self._thread  = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

        strat = self._get_strategy()
        self.bot.send(
            f"✅ <b>Live Monitor đã bật!</b>\n"
            f"📋 Theo dõi {len(self.symbols)} mã VN30\n"
            f"🔄 Scan mỗi {self.interval // 3600}h trong giờ GD\n"
            f"💾 Cache incremental (dọn cũ hơn {data_cfg.keep_days} ngày)\n\n"
            f"📊 <b>Chiến lược: {strat.name.upper()}</b>\n"
            f"{strat.description}\n\n"
            f"📅 {self._calendar.session_description()}"
        )

    def stop(self):
        if not self._running:
            self.bot.send("⚠️  Monitor chưa chạy.")
            return
        self._running = False
        self.bot.send("⛔ <b>Live Monitor đã dừng.</b>")

    def set_strategy(self, name: str):
        """Đổi strategy ngay (có thể gọi khi đang chạy)."""
        if name not in self._registry:
            available = ", ".join(f"/{n}" for n in self._registry.list_names())
            raise KeyError(f"Strategy '{name}' không tồn tại. Có: {available}")
        self._strategy_name = name

    def get_strategy_name(self) -> str:
        return self._strategy_name

    def get_strategy_info(self) -> str:
        """Trả về mô tả strategy hiện tại để gửi Telegram."""
        strat = self._get_strategy()
        long_only = "✅ LONG ONLY" if not strat.supports_short else "↕️ LONG + SHORT"
        return (f"<b>Chiến lược: {strat.name.upper()}</b>\n"
                f"{strat.description}\n"
                f"Hướng: {long_only}")

    def list_strategies(self) -> str:
        """Liệt kê tất cả strategy đã đăng ký."""
        lines = ["📋 <b>Danh sách chiến lược</b>\n"]
        for s in self._registry.list_all():
            active = " ◀ <i>đang dùng</i>" if s.name == self._strategy_name else ""
            lines.append(f"  • <code>{s.name}</code>{active}\n    /strategy_{s.name}")
        return "\n".join(lines)

    def scan_now(self) -> List[BaseSignal]:
        return self._do_scan(notify=True, force=True)

    def cache_stats(self) -> str:
        return self._cache.stats()

    def purge_cache(self):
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
                self._daily_purge(now.date())
                self._do_scan(notify=True)
                print(f"⏳ Scan tiếp: {(now + timedelta(seconds=self.interval)).strftime('%H:%M:%S')}")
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
                    print(f"\n😴 Chờ {h}h{m:02d}m → {nxt_open.strftime('%H:%M %d/%m')}")
                    _notified_sleep = True

                self._sleep_until(nxt_open)

                if self._running:
                    strat = self._get_strategy()
                    self.bot.send(
                        f"🔔 <b>Thị trường mở cửa!</b>\n"
                        f"📅 {datetime.now().strftime('%A %d/%m/%Y')}\n"
                        f"📊 Chiến lược: {strat.name.upper()}\n"
                        f"🔍 Bắt đầu scan {len(self.symbols)} mã VN30..."
                    )

    def _daily_purge(self, today: date):
        if self._last_purge_date == today:
            return
        purged = self._cache.purge_old()
        if purged:
            self.bot.send(f"🗑️ Đã dọn {purged} hàng dữ liệu cũ khỏi cache.")
        self._last_purge_date = today

    # ── Scan ─────────────────────────────────────────────────

    def _do_scan(self, notify: bool = True, force: bool = False) -> List[BaseSignal]:
        now   = datetime.now()
        strat = self._get_strategy()
        print(f"\n🔍 [{now.strftime('%H:%M:%S %d/%m')}] "
              f"{len(self.symbols)} mã | {strat.name.upper()} | "
              f"{self._calendar.session_description(now)}")

        if not force and not self._calendar.is_trading_time(now):
            if notify:
                self.bot.send(f"⚠️ Bỏ qua scan — ngoài giờ GD\n"
                              f"{self._calendar.session_description(now)}")
            return []

        fetcher = self._downloader.as_fetcher()
        data    = self._cache.get_many(
            self.symbols,
            min_days = data_cfg.min_days_for_rsi,
            fetcher  = fetcher,
            verbose  = True,
        )

        signals    = strat.scan(data)
        actionable = [s for s in signals if s.is_actionable]

        if actionable and notify:
            for sig in actionable:
                self.bot.send(sig.telegram_alert())
        elif notify:
            self.bot.send(
                f"📊 [{strat.name.upper()}] Scan xong "
                f"— Không có tín hiệu ({now.strftime('%H:%M')})"
            )

        return signals

    # ── Helpers ──────────────────────────────────────────────

    def _get_strategy(self) -> BaseStrategy:
        return self._registry.get(self._strategy_name)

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
