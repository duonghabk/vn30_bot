"""
main.py
=======
Entry point VN30 Trading Bot — điều khiển qua Telegram.

Lệnh Telegram:
  /start          — Chào mừng + help
  /status         — Trạng thái hệ thống + phiên GD
  /market         — Lịch phiên hôm nay
  /scan           — Force scan ngay (bỏ qua giờ GD)
  /backtest       — Backtest toàn VN30
  /vn30           — Danh sách mã VN30
  /refresh        — Cập nhật lại VN30
  /monitor_on     — Bật live monitor
  /monitor_off    — Tắt live monitor
  /strategy       — Xem chiến lược đang dùng
  /strategy_list  — Liệt kê tất cả chiến lược
  /strategy_rsi   — Đổi sang RSI
  /strategy_smc_cci — Đổi sang SMC+CCI (Long Only)
  /settings       — Xem toàn bộ cấu hình
  /cache_stats    — Thống kê cache OHLCV
  /cache_purge    — Dọn dữ liệu cũ
  /help           — Danh sách lệnh
"""
import signal
import sys
import time
from datetime import datetime

from config.settings import (
    telegram as tg_cfg,
    vnstock  as vs_cfg,
    rsi      as rsi_cfg,
    backtest as bt_cfg,
    monitor  as mon_cfg,
    data     as data_cfg,
    smc_cci  as smc_cfg,
)

# Import strategy package → tự động đăng ký RSI + SMC_CCI vào registry
import strategy as _strat_pkg

from data.vn30_fetcher    import VN30Fetcher
from data.stock_downloader import StockDownloader
from backtest.backtester   import Backtester
from notifier.telegram_bot import TelegramBot
from monitor.live_monitor  import LiveMonitor
from monitor.market_calendar import MarketCalendar


# ── Khởi tạo ────────────────────────────────────────────────
fetcher      = VN30Fetcher()
downloader   = StockDownloader()
bot          = TelegramBot()
backtester   = Backtester()
calendar     = MarketCalendar(auto_fetch_holidays=mon_cfg.auto_fetch_holidays)
vn30_symbols = fetcher.get()
monitor      = LiveMonitor(bot=bot, symbols=vn30_symbols,
                           interval=mon_cfg.scan_interval_sec,
                           strategy="rsi")


# ════════════════════════════════════════════════════════════
# COMMAND HANDLERS
# ════════════════════════════════════════════════════════════

def cmd_status(args):
    mode = monitor.get_strategy_name().upper()
    mon_status = "🟢 Đang chạy" if monitor.is_running else "🔴 Đã dừng"
    if calendar.is_trading_time():
        timing = "✅ Trong giờ GD"
    else:
        wait = calendar.seconds_until_next_open()
        h, m = wait // 3600, (wait % 3600) // 60
        timing = f"⏳ Còn {h}h{m:02d}m đến phiên tiếp"
    bot.send(
        f"📡 <b>Trạng thái hệ thống</b>\n\n"
        f"🤖 Monitor    : {mon_status}\n"
        f"📊 Chiến lược : {mode}\n"
        f"📋 Mã VN30    : {len(vn30_symbols)} mã\n"
        f"🔄 Interval   : {mon_cfg.scan_interval_sec // 3600}h / lần\n\n"
        f"🏦 Thị trường: {calendar.session_description()}\n"
        f"{timing}\n"
        f"⏰ {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
    )


def cmd_market(args):
    now  = datetime.now()
    desc = calendar.session_description(now)
    lines = [f"🏦 <b>Thị trường VN — {now.strftime('%A %d/%m/%Y')}</b>\n",
             f"Trạng thái: {desc}\n"]
    if calendar.is_trading_day():
        lines.append("📅 <b>Lịch phiên hôm nay</b>\n"
                     "  🟢 Sáng:    09:00 – 11:30\n"
                     "  🟡 Trưa:    11:30 – 13:00\n"
                     "  🟢 Chiều:   13:00 – 14:30\n"
                     "  🔔 ATC:     14:30 – 14:45\n"
                     "  🔴 Đóng cửa: 14:45")
    else:
        nxt = calendar.next_trading_open(now)
        lines.append(f"📅 Phiên GD tiếp: <b>{nxt.strftime('%A %d/%m/%Y %H:%M')}</b>")
    bot.send("\n".join(lines))


def cmd_scan(args):
    mode = monitor.get_strategy_name().upper()
    bot.send(f"🔍 Force scan {len(vn30_symbols)} mã VN30...\n"
             f"📊 Chiến lược: {mode}\n"
             f"⚠️ Bỏ qua giờ GD")
    signals    = monitor.scan_now()
    actionable = [s for s in signals if s.is_actionable]
    if not actionable:
        bot.send(f"✅ [{mode}] Scan xong — Không có tín hiệu.")
    else:
        bot.send(f"📢 [{mode}] Scan xong — <b>{len(actionable)} tín hiệu</b>.")


def cmd_backtest(args):
    from strategy.base import StrategyRegistry
    from data.ohlcv_cache import OHLCVCache
    import pandas as pd

    # Dùng strategy đang được chọn trong monitor
    strat_name = monitor.get_strategy_name()
    strat      = StrategyRegistry.get_instance().get(strat_name)

    bot.send(
        f"⚙️ Đang chạy backtest...\n"
        f"📊 Chiến lược: <b>{strat_name.upper()}</b>\n"
        f"📋 {len(vn30_symbols)} mã | {bt_cfg.start_date} → {bt_cfg.end_date}"
    )

    bt_cache = OHLCVCache()
    data = bt_cache.get_many(vn30_symbols, min_days=0, fetcher=downloader.as_fetcher())
    start_ts = pd.Timestamp(bt_cfg.start_date)
    end_ts   = pd.Timestamp(bt_cfg.end_date)
    data     = {s: df[start_ts:end_ts] for s, df in data.items() if not df.empty}

    results = backtester.run_many(data, strategy=strat)
    if not results:
        bot.send("❌ Backtest thất bại — Không có dữ liệu.")
        return

    report = Backtester.build_report(results)
    bot.send_backtest_report(report)
    Backtester.save_csv(results)


def cmd_vn30(args):
    bot.send(f"📋 <b>Danh sách VN30 ({len(vn30_symbols)} mã)</b>\n\n"
             f"<code>{' | '.join(vn30_symbols)}</code>")


def cmd_refresh(args):
    global vn30_symbols
    bot.send("🔄 Đang cập nhật danh sách VN30...")
    vn30_symbols = fetcher.get(force_refresh=True)
    monitor.update_symbols(vn30_symbols)
    bot.send(f"✅ Cập nhật xong!\n"
             f"📋 {len(vn30_symbols)} mã:\n<code>{' | '.join(vn30_symbols)}</code>")


def cmd_monitor_on(args):
    monitor.start()


def cmd_monitor_off(args):
    monitor.stop()


# ── Strategy commands ────────────────────────────────────────

def cmd_strategy(args):
    bot.send(monitor.get_strategy_info())


def cmd_strategy_list(args):
    bot.send(monitor.list_strategies())


def _make_strategy_handler(name: str):
    """Factory tạo handler cho mỗi strategy — tránh closure bug."""
    def handler(args):
        try:
            monitor.set_strategy(name)
            info = monitor.get_strategy_info()
            was_running = monitor.is_running
            suffix = ("\n\n🔄 Monitor đang chạy — dùng chiến lược mới từ scan kế tiếp."
                      if was_running else
                      "\n\nℹ️ Monitor chưa chạy. Gõ /monitor_on để bắt đầu.")
            bot.send(f"✅ Đã đổi chiến lược!\n\n{info}{suffix}")
        except KeyError as e:
            bot.send(f"❌ {e}")
    return handler


def cmd_settings(args):
    bot.send(
        f"⚙️ <b>Cấu hình hiện tại</b>\n\n"
        f"<b>📊 RSI Strategy</b>\n"
        f"  Period:      {rsi_cfg.period}\n"
        f"  Oversold:    {rsi_cfg.oversold}  → BUY\n"
        f"  Overbought:  {rsi_cfg.overbought} → SELL\n\n"
        f"<b>📐 SMC+CCI Strategy</b>\n"
        f"  Swing Len:   {smc_cfg.swing_len}\n"
        f"  CCI Period:  {smc_cfg.cci_len}\n"
        f"  R:R Ratio:   {smc_cfg.rr_ratio:.1f}\n"
        f"  SL Buffer:   {smc_cfg.sl_atr_multi}× ATR(14)\n\n"
        f"<b>🔁 Backtest</b>\n"
        f"  Vốn:         {bt_cfg.initial_capital:,.0f} VND\n"
        f"  Position:    {bt_cfg.position_size*100:.0f}%/lệnh\n"
        f"  Commission:  {bt_cfg.commission*100:.2f}%\n\n"
        f"<b>🔍 Monitor</b>\n"
        f"  Interval:    {mon_cfg.scan_interval_sec // 3600}h\n"
        f"  Lookback:    {data_cfg.min_days_for_rsi} ngày\n"
        f"  Cache giữ:   {data_cfg.keep_days} ngày\n\n"
        f"<b>📡 vnstock</b>\n"
        f"  API Key:     {'✅ Đã cấu hình' if vs_cfg.api_key else '⚠️  Chưa có (free mode)'}\n"
        f"  Source:      {vs_cfg.preferred_source}\n\n"
        f"<b>📱 Telegram</b>\n"
        f"  Chat ID:     {tg_cfg.chat_id}"
    )


def cmd_cache_stats(args):
    bot.send(f"<pre>{monitor.cache_stats()}</pre>")


def cmd_cache_purge(args):
    bot.send("🗑️ Đang dọn dữ liệu cũ trong cache...")
    monitor.purge_cache()
    bot.send("✅ Dọn xong!\n<pre>" + monitor.cache_stats() + "</pre>")


# ════════════════════════════════════════════════════════════
# MAIN
# ════════════════════════════════════════════════════════════

def main():
    print("=" * 55)
    print("🚀 VN30 TRADING BOT")
    print(f"   Chat ID: {tg_cfg.chat_id} | VN30: {len(vn30_symbols)} mã")
    print(f"   Interval: {mon_cfg.scan_interval_sec//3600}h | 09:00–11:30, 13:00–14:45")
    print("=" * 55)

    if not vs_cfg.api_key:
        print("⚠️  vnstock API key chưa cấu hình → có thể bị rate-limit")

    # ── Đăng ký lệnh ────────────────────────────────────────
    bot.register("/status",        cmd_status)
    bot.register("/market",        cmd_market)
    bot.register("/scan",          cmd_scan)
    bot.register("/backtest",      cmd_backtest)
    bot.register("/vn30",          cmd_vn30)
    bot.register("/refresh",       cmd_refresh)
    bot.register("/monitor_on",    cmd_monitor_on)
    bot.register("/monitor_off",   cmd_monitor_off)
    bot.register("/strategy",      cmd_strategy)
    bot.register("/strategy_list", cmd_strategy_list)
    bot.register("/settings",      cmd_settings)
    bot.register("/cache_stats",   cmd_cache_stats)
    bot.register("/cache_purge",   cmd_cache_purge)

    # Tự động tạo /strategy_<name> cho mỗi strategy trong registry
    from strategy.base import StrategyRegistry
    registry = StrategyRegistry.get_instance()
    for name in registry.list_names():
        bot.register(f"/strategy_{name}", _make_strategy_handler(name))
        print(f"  📌 Đã đăng ký lệnh: /strategy_{name}")

    bot.start_polling()

    # Startup message
    strats = " | ".join(f"/{n}" for n in registry.list_names())
    bot.send(
        f"🟢 <b>VN30 Trading Bot đã khởi động!</b>\n\n"
        f"📋 {len(vn30_symbols)} mã VN30\n"
        f"📊 Chiến lược mặc định: <b>RSI</b>\n"
        f"📐 Có sẵn: {strats}\n\n"
        f"🏦 {calendar.session_description()}\n\n"
        f"Gõ /help để xem danh sách lệnh."
    )

    def shutdown(sig, frame):
        print("\n⛔ Đang dừng...")
        if monitor.is_running:
            monitor.stop()
        bot.send("🔴 <b>Bot đã tắt.</b>")
        bot.stop_polling()
        sys.exit(0)

    signal.signal(signal.SIGINT,  shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    print("✅ Bot đang chạy. Ctrl+C để dừng.\n")
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
