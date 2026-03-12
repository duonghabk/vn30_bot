"""
notifier/telegram_bot.py
========================
Class TelegramBot: gửi thông báo VÀ nhận lệnh điều khiển từ Telegram.

Commands hỗ trợ:
  /start      - Giới thiệu và menu lệnh
  /status     - Trạng thái hệ thống (monitor đang chạy hay không)
  /scan       - Quét tín hiệu RSI ngay lập tức
  /backtest   - Chạy backtest toàn bộ VN30
  /vn30       - Xem danh sách VN30 hiện tại
  /refresh    - Cập nhật lại danh sách VN30
  /monitor_on - Bật live monitor
  /monitor_off- Tắt live monitor
  /settings   - Xem cấu hình RSI hiện tại
  /help       - Danh sách lệnh
"""
import threading
import time
from datetime import datetime
from typing import Callable, Optional

import requests

from config.settings import telegram as cfg, rsi as rsi_cfg, monitor as mon_cfg


class TelegramBot:
    """
    Bot Telegram 2 chiều:
    - Gửi thông báo (send)
    - Long-polling để nhận lệnh điều khiển từ user
    """

    BASE_URL: str = ""

    def __init__(self):
        self.BASE_URL  = f"https://api.telegram.org/bot{cfg.bot_token}"
        self._offset   = 0
        self._running  = False
        self._poll_thread: Optional[threading.Thread] = None

        # Callback handlers đăng ký từ bên ngoài
        self._handlers: dict[str, Callable] = {}

        # Đăng ký các lệnh mặc định
        self._register_defaults()

    # ──────────────────────────────────────────────────────────
    # Public: gửi tin
    # ──────────────────────────────────────────────────────────
    def send(self, text: str, parse_mode: str = "HTML") -> bool:
        """Gửi tin nhắn tới chat_id đã cấu hình."""
        if cfg.bot_token == "YOUR_BOT_TOKEN":
            print(f"[TELEGRAM - CHƯA CẤU HÌNH]\n{text}")
            return False
        try:
            r = requests.post(
                f"{self.BASE_URL}/sendMessage",
                json={"chat_id": cfg.chat_id, "text": text, "parse_mode": parse_mode},
                timeout=cfg.timeout,
            )
            return r.status_code == 200
        except Exception as e:
            print(f"❌ Telegram send error: {e}")
            return False

    def send_signal_alert(self, symbol: str, action: str,
                          rsi_val: float, price: float):
        """Gửi thông báo tín hiệu giao dịch."""
        emoji = "🟢 MUA" if action == "BUY" else "🔴 BÁN"
        hint  = (f"🔽 RSI < {rsi_cfg.oversold} → Quá bán, cân nhắc MUA"
                 if action == "BUY"
                 else f"🔼 RSI > {rsi_cfg.overbought} → Quá mua, cân nhắc BÁN")
        self.send(
            f"<b>{emoji} — {symbol}</b>\n"
            f"📊 RSI({rsi_cfg.period}) = <b>{rsi_val:.1f}</b>\n"
            f"💵 Giá: <b>{price:,.0f} VND</b>\n"
            f"⏰ {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n"
            f"{hint}"
        )

    def send_backtest_report(self, report: str):
        """Gửi báo cáo backtest (dùng <pre> để giữ định dạng)."""
        self.send(f"<pre>{report}</pre>")

    # ──────────────────────────────────────────────────────────
    # Public: polling (nhận lệnh)
    # ──────────────────────────────────────────────────────────
    def register(self, command: str, handler: Callable):
        """Đăng ký handler cho một /command."""
        self._handlers[command.lower()] = handler

    def start_polling(self):
        """Bắt đầu long-polling trong background thread."""
        if self._running:
            return
        self._running     = True
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()
        print("🤖 Telegram bot đang lắng nghe lệnh...")

    def stop_polling(self):
        """Dừng polling."""
        self._running = False
        if self._poll_thread:
            self._poll_thread.join(timeout=5)

    # ──────────────────────────────────────────────────────────
    # Internal: polling loop
    # ──────────────────────────────────────────────────────────
    def _poll_loop(self):
        while self._running:
            try:
                updates = self._get_updates()
                for upd in updates:
                    self._offset = upd["update_id"] + 1
                    self._dispatch(upd)
            except Exception as e:
                print(f"⚠️  Poll error: {e}")
            time.sleep(1)

    def _get_updates(self) -> list:
        r = requests.get(
            f"{self.BASE_URL}/getUpdates",
            params={"offset": self._offset, "timeout": 30},
            timeout=35,
        )
        return r.json().get("result", [])

    def _dispatch(self, update: dict):
        msg = update.get("message") or update.get("edited_message")
        if not msg:
            return

        # Chỉ xử lý từ chat_id đã cấu hình (bảo mật)
        if str(msg.get("chat", {}).get("id")) != str(cfg.chat_id):
            return

        text = msg.get("text", "").strip()
        if not text.startswith("/"):
            return

        parts   = text.split()
        command = parts[0].split("@")[0].lower()   # /cmd@botname → /cmd
        args    = parts[1:]

        handler = self._handlers.get(command)
        if handler:
            try:
                handler(args)
            except Exception as e:
                self.send(f"❌ Lỗi xử lý lệnh <code>{command}</code>: {e}")
        else:
            self.send(f"⚠️  Lệnh không nhận dạng: <code>{command}</code>\nGõ /help để xem danh sách.")

    # ──────────────────────────────────────────────────────────
    # Default handlers (cài sẵn, có thể override)
    # ──────────────────────────────────────────────────────────
    def _register_defaults(self):
        self.register("/help",  self._cmd_help)
        self.register("/start", self._cmd_help)

    def _cmd_help(self, args):
        self.send(
            "🤖 <b>VN30 RSI Bot — Danh sách lệnh</b>\n\n"
            "/status       — Trạng thái hệ thống\n"
            "/scan         — Quét tín hiệu RSI ngay\n"
            "/backtest     — Chạy backtest toàn VN30\n"
            "/vn30         — Xem danh sách VN30\n"
            "/refresh      — Cập nhật lại danh sách VN30\n"
            "/monitor_on   — Bật live monitor\n"
            "/monitor_off  — Tắt live monitor\n"
            "/settings     — Xem cấu hình RSI\n"
            "/help         — Danh sách lệnh này"
        )
