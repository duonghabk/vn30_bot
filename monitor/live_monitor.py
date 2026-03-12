"""
monitor/live_monitor.py
=======================
Class LiveMonitor: quét tín hiệu định kỳ CHỈ TRONG GIỜ GIAO DỊCH VN.

Hỗ trợ 2 chế độ strategy (chọn qua Telegram hoặc khi khởi tạo):
  - "rsi"     : RSIStrategy   — BUY khi RSI cắt xuống oversold,
                                SELL khi RSI cắt lên overbought
  - "smc_cci" : SMCCCIStrategy — LONG ONLY
                                BUY  khi CHoCH/BOS Bullish + swap==1
                                EXIT khi CHoCH Bearish

Incremental cache:
  - Lần đầu: fetch keep_days ngày toàn bộ VN30
  - Các lần sau: chỉ fetch ngày mới nhất
  - Tự dọn dữ liệu cũ hơn keep_days ngày mỗi ngày GD mới
"""
import threading
import time
from datetime import datetime, timedelta, date
from typing import List, Literal, Union

from config.settings import monitor as cfg, rsi as rsi_cfg, data as data_cfg, smc_cci as smc_cfg
from data.ohlcv_cache import OHLCVCache
from data.stock_downloader import StockDownloader
from strategy.rsi_strategy import RSIStrategy, Signal
from strategy.smc_cci_strategy import SMCCCIStrategy, SMCCCISignal
from notifier.telegram_bot import TelegramBot
from monitor.market_calendar import MarketCalendar

StrategyMode = Literal["rsi", "smc_cci"]
AnySignal    = Union[Signal, SMCCCISignal]


class LiveMonitor:
    """
    Background monitor với incremental cache.
    Strategy có thể đổi runtime qua set_strategy().
    """

    def __init__(self,
                 bot:      TelegramBot,
                 symbols:  List[str],
                 interval: int          = cfg.scan_interval_sec,
                 strategy: StrategyMode = "rsi"):
        self.bot      = bot
        self.symbols  = symbols
        self.interval = interval

        self._running          = False
        self._thread: threading.Thread | None = None
        self._last_purge_date: date | None    = None

        self._cache      = OHLCVCache()
        self._downloader = StockDownloader()
        self._calendar   = MarketCalendar(auto_fetch_holidays=cfg.auto_fetch_holidays)

        # Strategy
        self._mode:    StrategyMode = strategy
        self._rsi_strat     = RSIStrategy()
        self._smc_strat     = SMCCCIStrategy()

    # ── Public controls ──────────────────────────────────────

    def start(self):
        if self._running:
            self.bot.send("⚠️  Monitor đã đang chạy rồi!")
            return
        self._running = True
        self._thread  = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

        mode_label = self._mode_label()
        cal_status = self._calendar.session_description()
        self.bot.send(
            f"✅ <b>Live Monitor đã bật!</b>\n"
            f"📋 Theo dõi {len(self.symbols)} mã VN30\n"
            f"🔄 Scan mỗi {self.interval // 3600}h trong giờ GD\n"
            f"💾 Cache incremental, dọn cũ hơn {data_cfg.keep_days} ngày\n"
            f"📊 Chiến lược: {mode_label}\n"
            f"📅 {cal_status}"
        )

    def stop(self):
        if not self._running:
            self.bot.send("⚠️  Monitor chưa chạy.")
            return
        self._running = False
        self.bot.send("⛔ <b>Live Monitor đã dừng.</b>")

    def set_strategy(self, mode: StrategyMode):
        """Đổi chiến lược ngay lập tức (có thể gọi khi đang chạy)."""
        if mode not in ("rsi", "smc_cci"):
            raise ValueError(f"mode phải là 'rsi' hoặc 'smc_cci', nhận: {mode!r}")
        self._mode = mode

    def get_strategy(self) -> StrategyMode:
        return self._mode

    def scan_now(self) -> List[AnySignal]:
        """Force scan ngay (từ /scan — bỏ qua giờ GD)."""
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
                        f"📊 Chiến lược: {self._mode_label()}\n"
                        f"🔍 Bắt đầu scan {len(self.symbols)} mã VN30..."
                    )

    def _daily_purge(self, today: date):
        if self._last_purge_date == today:
            return
        print(f"\n🗑️  Dọn cache cũ hơn {data_cfg.keep_days} ngày...")
        purged = self._cache.purge_old()
        if purged:
            self.bot.send(f"🗑️  Đã dọn {purged} hàng dữ liệu cũ khỏi cache.")
        self._last_purge_date = today

    # ── Scan core ────────────────────────────────────────────

    def _do_scan(self, notify: bool = True, force: bool = False) -> List[AnySignal]:
        now  = datetime.now()
        cal  = self._calendar.session_description(now)
        mode = self._mode_label()
        print(f"\n🔍 [{now.strftime('%H:%M:%S %d/%m')}] {len(self.symbols)} mã | {mode} | {cal}")

        if not force and not self._calendar.is_trading_time(now):
            msg = f"⚠️  Bỏ qua scan — ngoài giờ GD\n{cal}"
            if notify:
                self.bot.send(msg)
            return []

        # Lấy dữ liệu (chỉ fetch phần còn thiếu)
        fetcher = self._downloader.as_fetcher()
        data    = self._cache.get_many(
            self.symbols,
            min_days = data_cfg.min_days_for_rsi,
            fetcher  = fetcher,
            verbose  = True,
        )

        # Chạy strategy đã chọn
        if self._mode == "rsi":
            signals    = self._rsi_strat.scan(data)
            actionable = [s for s in signals if s.is_actionable]
            if actionable and notify:
                for sig in actionable:
                    self.bot.send_signal_alert(sig.symbol, sig.action, sig.rsi, sig.price)
            elif notify:
                self.bot.send(f"📊 RSI Scan xong — Không có tín hiệu mới ({now.strftime('%H:%M')})")
        else:
            signals    = self._smc_strat.scan(data)
            actionable = [s for s in signals if s.is_actionable]
            if actionable and notify:
                for sig in actionable:
                    self._send_smc_alert(sig)
            elif notify:
                self.bot.send(f"📊 SMC+CCI Scan xong — Không có tín hiệu mới ({now.strftime('%H:%M')})")

        return signals

    # ── Telegram alert SMC+CCI ───────────────────────────────

    def _send_smc_alert(self, sig: SMCCCISignal):
        if sig.action == "BUY":
            sl_str = f"{sig.sl:,.0f}" if sig.sl else "N/A"
            tp_str = f"{sig.tp:,.0f}" if sig.tp else "N/A"
            be_str = f"{sig.be:,.0f}" if sig.be else "N/A"
            msg = (
                f"🚀 <b>LONG Signal — {sig.symbol}</b>\n"
                f"📅 {sig.date.strftime('%d/%m/%Y %H:%M')}\n\n"
                f"💰 Entry : <b>{sig.price:,.0f}</b>\n"
                f"🛡️ SL    : <b>{sl_str}</b>\n"
                f"🎯 TP    : <b>{tp_str}</b> ({sig.rr_ratio:.1f}R)\n"
                f"🟡 BE    : <b>{be_str}</b> (1R)\n\n"
                f"📐 SMC   : {sig.reason}\n"
                f"⚡ CCI   : swap = +1 (Bull)\n\n"
                f"⚠️ Chỉ BUY — không SHORT (HOSE)"
            )
        else:  # EXIT
            msg = (
                f"🔴 <b>EXIT Signal — {sig.symbol}</b>\n"
                f"📅 {sig.date.strftime('%d/%m/%Y %H:%M')}\n\n"
                f"💰 Giá thoát : <b>{sig.price:,.0f}</b>\n"
                f"📐 Lý do     : {sig.reason}\n"
                f"⚡ CCI swap  : {sig.swap_state:+d}"
            )
        self.bot.send(msg)

    # ── Helpers ──────────────────────────────────────────────

    def _mode_label(self) -> str:
        if self._mode == "rsi":
            return (f"📈 RSI({rsi_cfg.period}) "
                    f"OS={rsi_cfg.oversold} OB={rsi_cfg.overbought}")
        else:
            return (f"📐 SMC+CCI "
                    f"swing={smc_cfg.swing_len} "
                    f"R:R={smc_cfg.rr_ratio:.1f} "
                    f"SL×{smc_cfg.sl_atr_multi}")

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
