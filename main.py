"""
main.py
=======
Entry point: khởi động hệ thống, đăng ký lệnh Telegram, giữ process sống.
Điều khiển hoàn toàn qua Telegram — không cần nhập gì trên terminal.

Lệnh Telegram:
  /start        — Chào mừng + help
  /status       — Trạng thái hệ thống + phiên GD hiện tại
  /market       — Trạng thái thị trường & lịch phiên
  /scan         — Quét tín hiệu RSI ngay (bỏ qua giờ GD)
  /backtest     — Chạy backtest toàn VN30
  /vn30         — Xem danh sách VN30
  /refresh      — Cập nhật lại danh sách VN30
  /monitor_on   — Bật live monitor (chỉ scan trong giờ GD)
  /monitor_off  — Tắt live monitor
  /strategy     — Xem chiến lược đang dùng
  /strategy_rsi — Đổi sang chiến lược RSI
  /strategy_smc — Đổi sang chiến lược SMC+CCI (Long Only)
  /settings     — Xem cấu hình RSI hiện tại
  /cache_stats  — Thống kê cache OHLCV
  /cache_purge  — Dọn dữ liệu cũ trong cache
  /help         — Danh sách lệnh
"""
import signal
import sys
import time
from datetime import datetime

from config.settings import (
    telegram as tg_cfg,
    vnstock as vs_cfg,
    rsi as rsi_cfg,
    backtest as bt_cfg,
    monitor as mon_cfg,
    data as data_cfg,
    smc_cci as smc_cfg,
)
from data.vn30_fetcher import VN30Fetcher
from data.stock_downloader import StockDownloader
from backtest.backtester import Backtester
from notifier.telegram_bot import TelegramBot
from monitor.live_monitor import LiveMonitor
from monitor.market_calendar import MarketCalendar


# ── Khởi tạo các thành phần ─────────────────────────────────
fetcher    = VN30Fetcher()
downloader = StockDownloader()
bot        = TelegramBot()
backtester = Backtester()
calendar   = MarketCalendar(auto_fetch_holidays=mon_cfg.auto_fetch_holidays)

vn30_symbols = fetcher.get()
monitor      = LiveMonitor(bot=bot, symbols=vn30_symbols,
                           interval=mon_cfg.scan_interval_sec)


# ════════════════════════════════════════════════════════════
# COMMAND HANDLERS
# ════════════════════════════════════════════════════════════

def cmd_status(args):
    monitor_status = "🟢 Đang chạy" if monitor.is_running else "🔴 Đã dừng"
    cal_desc = calendar.session_description()

    wait_sec = calendar.seconds_until_next_open()
    if calendar.is_trading_time():
        timing = "✅ Trong giờ GD"
    else:
        h, m = wait_sec // 3600, (wait_sec % 3600) // 60
        timing = f"⏳ Còn {h}h{m:02d}m đến phiên tiếp"

    bot.send(
        f"📡 <b>Trạng thái hệ thống</b>\n\n"
        f"🤖 Monitor:     {monitor_status}\n"
        f"📋 Mã VN30:    {len(vn30_symbols)} mã\n"
        f"🔄 Interval:   {mon_cfg.scan_interval_sec // 3600}h / lần\n"
        f"📊 Chiến lược: {'RSI' if monitor.get_strategy() == 'rsi' else 'SMC+CCI'}\n\n"
        f"🏦 Thị trường: {cal_desc}\n"
        f"{timing}\n"
        f"⏰ {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
    )


def cmd_market(args):
    """Hiển thị trạng thái thị trường và lịch phiên hôm nay."""
    now  = datetime.now()
    desc = calendar.session_description(now)
    is_td = calendar.is_trading_day()

    lines = [
        f"🏦 <b>Thị trường VN — {now.strftime('%A %d/%m/%Y')}</b>\n",
        f"Trạng thái: {desc}\n",
    ]

    if is_td:
        lines.append(
            "📅 <b>Lịch phiên hôm nay</b>\n"
            f"  🟢 Sáng:    09:00 – 11:30\n"
            f"  🟡 Trưa:    11:30 – 13:00\n"
            f"  🟢 Chiều:   13:00 – 14:30\n"
            f"  🔔 ATC:     14:30 – 14:45\n"
            f"  🔴 Đóng cửa: 14:45"
        )
    else:
        nxt = calendar.next_trading_open(now)
        lines.append(f"📅 Phiên GD tiếp theo: <b>{nxt.strftime('%A %d/%m/%Y %H:%M')}</b>")

    bot.send("\n".join(lines))


def cmd_scan(args):
    bot.send(
        f"🔍 Quét {len(vn30_symbols)} mã VN30...\n"
        f"⚠️  Force scan — bỏ qua giờ GD\n"
        f"📅 {calendar.session_description()}"
    )
    signals = monitor.scan_now()
    actionable = [s for s in signals if s.is_actionable]
    if not actionable:
        bot.send("✅ Quét xong — Không có tín hiệu RSI thoả điều kiện.")
    else:
        bot.send(f"📢 Quét xong — Tìm thấy <b>{len(actionable)} tín hiệu</b>.")


def cmd_backtest(args):
    bot.send(
        f"⚙️ Đang chạy backtest...\n"
        f"📋 {len(vn30_symbols)} mã | {bt_cfg.start_date} → {bt_cfg.end_date}"
    )
    from data.ohlcv_cache import OHLCVCache
    bt_cache  = OHLCVCache()
    bt_fetcher = downloader.as_fetcher()
    data = bt_cache.get_many(vn30_symbols,
                             min_days=0,   # backtest cần toàn bộ lịch sử
                             fetcher=bt_fetcher)
    # Lọc theo khoảng thời gian backtest
    import pandas as pd
    start_ts = pd.Timestamp(bt_cfg.start_date)
    end_ts   = pd.Timestamp(bt_cfg.end_date)
    data = {sym: df[start_ts:end_ts] for sym, df in data.items() if not df.empty}
    results = backtester.run_many(data)

    if not results:
        bot.send("❌ Backtest thất bại — Không có dữ liệu.")
        return

    report = Backtester.build_report(results)
    print("\n" + report)
    bot.send_backtest_report(report)
    Backtester.save_csv(results)


def cmd_vn30(args):
    syms_str = " | ".join(vn30_symbols)
    bot.send(
        f"📋 <b>Danh sách VN30 ({len(vn30_symbols)} mã)</b>\n\n"
        f"<code>{syms_str}</code>"
    )


def cmd_refresh(args):
    global vn30_symbols
    bot.send("🔄 Đang cập nhật danh sách VN30...")
    vn30_symbols = fetcher.get(force_refresh=True)
    monitor.update_symbols(vn30_symbols)
    bot.send(
        f"✅ Cập nhật xong!\n"
        f"📋 {len(vn30_symbols)} mã:\n<code>{' | '.join(vn30_symbols)}</code>"
    )


def cmd_monitor_on(args):
    monitor.start()


def cmd_monitor_off(args):
    monitor.stop()


def cmd_strategy(args):
    """Xem chiến lược đang dùng."""
    mode = monitor.get_strategy()
    if mode == "rsi":
        detail = (
            f"  Period     : {rsi_cfg.period}\n"
            f"  Oversold   : {rsi_cfg.oversold}  → BUY\n"
            f"  Overbought : {rsi_cfg.overbought} → SELL"
        )
        label = "📈 RSI Strategy"
    else:
        detail = (
            f"  Swing Len  : {smc_cfg.swing_len}\n"
            f"  CCI Period : {smc_cfg.cci_len}\n"
            f"  ATR Mult   : {smc_cfg.atr_mult}\n"
            f"  SL Buffer  : {smc_cfg.sl_atr_multi}× ATR\n"
            f"  R:R Ratio  : {smc_cfg.rr_ratio:.1f}\n"
            f"  Hướng      : LONG ONLY (không SHORT)"
        )
        label = "📐 SMC + CCI Strategy"
    bot.send(
        f"⚙️ <b>Chiến lược hiện tại: {label}</b>\n\n"
        f"{detail}\n\n"
        f"Đổi chiến lược:\n"
        f"  /strategy_rsi — RSI (BUY/SELL)\n"
        f"  /strategy_smc — SMC+CCI (LONG ONLY)"
    )


def cmd_strategy_rsi(args):
    monitor.set_strategy("rsi")
    was_running = monitor.is_running
    bot.send(
        f"✅ Đã đổi sang <b>📈 RSI Strategy</b>\n\n"
        f"  Period     : {rsi_cfg.period}\n"
        f"  Oversold   : {rsi_cfg.oversold}  → BUY\n"
        f"  Overbought : {rsi_cfg.overbought} → SELL\n\n"
        + ("🔄 Monitor đang chạy — sẽ dùng RSI từ lần scan kế tiếp."
           if was_running else
           "ℹ️  Monitor chưa chạy. Gõ /monitor_on để bắt đầu.")
    )


def cmd_strategy_smc(args):
    monitor.set_strategy("smc_cci")
    was_running = monitor.is_running
    bot.send(
        f"✅ Đã đổi sang <b>📐 SMC + CCI Strategy (Long Only)</b>\n\n"
        f"  Swing Len  : {smc_cfg.swing_len}\n"
        f"  CCI Period : {smc_cfg.cci_len}\n"
        f"  R:R Ratio  : {smc_cfg.rr_ratio:.1f}\n"
        f"  SL Buffer  : {smc_cfg.sl_atr_multi}× ATR(14) dưới OB\n"
        f"  Entry      : CHoCH/BOS Bull + CCI swap=1\n"
        f"  Exit       : CHoCH Bearish\n"
        f"  TP         : Entry + dist × {smc_cfg.rr_ratio:.1f}\n"
        f"  BE         : SL → Entry khi đạt 1R\n\n"
        f"⚠️  Chỉ LONG — phù hợp thị trường VN (HOSE)\n\n"
        + ("🔄 Monitor đang chạy — sẽ dùng SMC+CCI từ lần scan kế tiếp."
           if was_running else
           "ℹ️  Monitor chưa chạy. Gõ /monitor_on để bắt đầu.")
    )


def cmd_settings(args):
    bot.send(
        f"⚙️ <b>Cấu hình hiện tại</b>\n\n"
        f"<b>📊 RSI Strategy</b>\n"
        f"  Period:      {rsi_cfg.period}\n"
        f"  Oversold:    {rsi_cfg.oversold}  → BUY\n"
        f"  Overbought:  {rsi_cfg.overbought} → SELL\n\n"
        f"<b>🔁 Backtest</b>\n"
        f"  Vốn:         {bt_cfg.initial_capital:,.0f} VND\n"
        f"  Position:    {bt_cfg.position_size*100:.0f}%/lệnh\n"
        f"  Commission:  {bt_cfg.commission*100:.2f}%\n\n"
        f"<b>🔍 Monitor</b>\n"
        f"  Interval:    {mon_cfg.scan_interval_sec // 3600}h (trong giờ GD)\n"
        f"  Lookback:    {data_cfg.min_days_for_rsi} ngày (RSI)\n"
        f"  Giờ GD:      09:00–11:30 | 13:00–14:45\n"
        f"  Nghỉ:        Thứ 7, CN, Lễ\n\n"
        f"<b>📡 Telegram</b>\n"
        f"  Chat ID:     {tg_cfg.chat_id}\n\n"
        f"<b>📡 vnstock</b>\n"
        f"  API Key:     {'✅ Đã cấu hình' if vs_cfg.api_key else '⚠️  Chưa có (free mode)'}\n"
        f"  Source:      {vs_cfg.preferred_source}"
    )


# ════════════════════════════════════════════════════════════
# MAIN
# ════════════════════════════════════════════════════════════

def cmd_cache_stats(args):
    stats = monitor.cache_stats()
    bot.send(f"<pre>{stats}</pre>")


def cmd_cache_purge(args):
    bot.send("🗑️  Đang dọn dữ liệu cũ trong cache...")
    monitor.purge_cache()
    stats = monitor.cache_stats()
    bot.send("✅ Dọn xong!\n<pre>" + stats + "</pre>")



def main():
    print("=" * 55)
    print("🚀 VN30 RSI TRADING SYSTEM")
    print(f"   Chat ID: {tg_cfg.chat_id} | VN30: {len(vn30_symbols)} mã")
    print(f"   Interval: {mon_cfg.scan_interval_sec//3600}h | Giờ GD: 09:00–11:30, 13:00–14:45")
    print("=" * 55)

    # Đăng ký lệnh Telegram
    bot.register("/status",      cmd_status)
    bot.register("/market",      cmd_market)
    bot.register("/scan",        cmd_scan)
    bot.register("/backtest",    cmd_backtest)
    bot.register("/vn30",        cmd_vn30)
    bot.register("/refresh",     cmd_refresh)
    bot.register("/monitor_on",  cmd_monitor_on)
    bot.register("/monitor_off", cmd_monitor_off)
    bot.register("/strategy",     cmd_strategy)
    bot.register("/strategy_rsi", cmd_strategy_rsi)
    bot.register("/strategy_smc", cmd_strategy_smc)
    bot.register("/settings",    cmd_settings)
    bot.register("/cache_stats",  cmd_cache_stats)
    bot.register("/cache_purge",  cmd_cache_purge)

    bot.start_polling()

    # Cảnh báo nếu chưa cấu hình API key
    if not vs_cfg.api_key:
        print("⚠️  vnstock API key chưa cấu hình → có thể bị rate-limit")
        print("   Điền api_key vào config/settings.py → VnstockConfig")

    cal_desc = calendar.session_description()
    bot.send(
        f"🟢 <b>VN30 RSI Bot đã khởi động!</b>\n\n"
        f"📋 {len(vn30_symbols)} mã VN30\n"
        f"📊 Chiến lược mặc định: RSI | /strategy để xem\n"
        f"🔄 Scan mỗi {mon_cfg.scan_interval_sec//3600}h trong giờ GD\n\n"
        f"🏦 {cal_desc}\n\n"
        f"Gõ /help để xem danh sách lệnh."
    )

    def shutdown(sig, frame):
        print("\n⛔ Đang dừng hệ thống...")
        if monitor.is_running:
            monitor.stop()
        bot.send("🔴 <b>Bot đã tắt.</b>")
        bot.stop_polling()
        sys.exit(0)

    signal.signal(signal.SIGINT,  shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    print("✅ Bot đang chạy. Gõ Ctrl+C để dừng.\n")
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
