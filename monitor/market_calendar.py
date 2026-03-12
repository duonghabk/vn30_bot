"""
monitor/market_calendar.py
==========================
Class MarketCalendar: kiểm tra thị trường chứng khoán VN có đang mở cửa không.

Lịch giao dịch HOSE / HNX / UPCoM:
  - Thứ Hai → Thứ Sáu (bỏ Thứ Bảy, Chủ Nhật)
  - Phiên sáng:   09:00 – 11:30
  - Nghỉ trưa:    11:30 – 13:00
  - Phiên chiều:  13:00 – 14:45  (ATC kết thúc 14:45)
  - Ngoài giờ:    không giao dịch
"""
from datetime import date, time, datetime, timedelta
from typing import Optional
import requests


class MarketCalendar:
    """
    Kiểm tra thời gian giao dịch hợp lệ của TTCK Việt Nam.
    Hỗ trợ tự động tải danh sách ngày nghỉ lễ từ API (tuỳ chọn).
    """

    # ── Giờ giao dịch (giờ VN = UTC+7) ───────────────────────
    MORNING_OPEN    = time(9,  0)
    MORNING_CLOSE   = time(11, 30)
    AFTERNOON_OPEN  = time(13, 0)
    AFTERNOON_CLOSE = time(14, 45)   # ATC kết thúc 14:45
    ATC_START       = time(14, 30)   # Phiên ATC bắt đầu

    # ── Ngày nghỉ lễ cố định (MM-DD) ──────────────────────────
    # Tết ÂL biến đổi hàng năm → cập nhật HOLIDAYS_BY_YEAR bên dưới
    FIXED_HOLIDAYS_2024 = {
        "01-01",                                                           # Tết DL
        "02-08","02-09","02-10","02-11","02-12","02-13","02-14",           # Tết Nguyên Đán
        "04-18",                                                           # Giỗ Tổ HV
        "04-30","05-01",                                                   # 30/4 & 1/5
        "09-02","09-03",                                                   # Quốc khánh + nghỉ bù
    }

    FIXED_HOLIDAYS_2025 = {
        "01-01",                                                           # Tết DL
        "01-27","01-28","01-29","01-30","01-31","02-01","02-02",           # Tết Nguyên Đán
        "04-07",                                                           # Giỗ Tổ HV
        "04-30","05-01",                                                   # 30/4 & 1/5
        "09-02",                                                           # Quốc khánh
    }

    FIXED_HOLIDAYS_2026 = {
        "01-01",                                                           # Tết DL
        "02-16","02-17","02-18","02-19","02-20","02-21","02-22",           # Tết Nguyên Đán (dự kiến)
        "03-31",                                                           # Giỗ Tổ HV (dự kiến)
        "04-30","05-01",                                                   # 30/4 & 1/5
        "09-02",                                                           # Quốc khánh
    }

    HOLIDAYS_BY_YEAR: dict[int, set] = {
        2024: FIXED_HOLIDAYS_2024,
        2025: FIXED_HOLIDAYS_2025,
        2026: FIXED_HOLIDAYS_2026,
    }

    def __init__(self, auto_fetch_holidays: bool = True):
        """
        auto_fetch_holidays: thử gọi API date.nager.at lấy ngày lễ VN.
        Nếu thất bại thì fallback về danh sách cứng.
        """
        self._extra_holidays: set[str] = set()   # "YYYY-MM-DD"
        if auto_fetch_holidays:
            self._extra_holidays = self._fetch_holidays()

    # ── Public API ───────────────────────────────────────────

    def is_trading_time(self, dt: Optional[datetime] = None) -> bool:
        """True nếu dt (mặc định = now) nằm trong giờ GD hợp lệ."""
        dt = dt or datetime.now()
        return self.is_trading_day(dt.date()) and self._in_session(dt.time())

    def is_trading_day(self, d: Optional[date] = None) -> bool:
        """True nếu d là ngày GD (Thứ 2–6, không nghỉ lễ)."""
        d = d or date.today()
        if d.weekday() >= 5:
            return False
        return not self._is_holiday(d)

    def next_trading_open(self, dt: Optional[datetime] = None) -> datetime:
        """Thời điểm mở cửa phiên GD tiếp theo."""
        dt = dt or datetime.now()
        t  = dt.time()
        # Còn trước 9h hôm nay và hôm nay là ngày GD
        if self.is_trading_day(dt.date()) and t < self.MORNING_OPEN:
            return datetime.combine(dt.date(), self.MORNING_OPEN)
        # Tìm ngày GD kế tiếp
        next_day = dt.date() + timedelta(days=1)
        while not self.is_trading_day(next_day):
            next_day += timedelta(days=1)
        return datetime.combine(next_day, self.MORNING_OPEN)

    def seconds_until_next_open(self, dt: Optional[datetime] = None) -> int:
        """Số giây đến khi thị trường mở cửa (0 nếu đang GD)."""
        dt = dt or datetime.now()
        if self.is_trading_time(dt):
            return 0
        nxt = self.next_trading_open(dt)
        return max(0, int((nxt - dt).total_seconds()))

    def session_description(self, dt: Optional[datetime] = None) -> str:
        """Mô tả trạng thái phiên hiện tại dạng string ngắn."""
        dt = dt or datetime.now()
        d, t = dt.date(), dt.time()

        if not self.is_trading_day(d):
            nxt = self.next_trading_open(dt)
            return f"📴 Ngoài ngày GD | Mở cửa: {nxt.strftime('%a %d/%m %H:%M')}"
        if t < self.MORNING_OPEN:
            return f"⏰ Chưa mở cửa | Phiên sáng mở lúc {self.MORNING_OPEN.strftime('%H:%M')}"
        if self.MORNING_OPEN <= t < self.MORNING_CLOSE:
            return f"🟢 Phiên sáng ({self.MORNING_OPEN.strftime('%H:%M')}–{self.MORNING_CLOSE.strftime('%H:%M')})"
        if self.MORNING_CLOSE <= t < self.AFTERNOON_OPEN:
            return f"🟡 Nghỉ trưa | Phiên chiều mở lúc {self.AFTERNOON_OPEN.strftime('%H:%M')}"
        if self.AFTERNOON_OPEN <= t < self.ATC_START:
            return f"🟢 Phiên chiều ({self.AFTERNOON_OPEN.strftime('%H:%M')}–{self.ATC_START.strftime('%H:%M')})"
        if self.ATC_START <= t <= self.AFTERNOON_CLOSE:
            return f"🔔 ATC ({self.ATC_START.strftime('%H:%M')}–{self.AFTERNOON_CLOSE.strftime('%H:%M')})"
        nxt = self.next_trading_open(dt)
        return f"🔴 Đã đóng cửa | Mở cửa: {nxt.strftime('%a %d/%m %H:%M')}"

    def is_near_close(self, dt: Optional[datetime] = None,
                      minutes_before: int = 30) -> bool:
        """True nếu còn <minutes_before phút trước khi đóng cửa."""
        dt = dt or datetime.now()
        if not self.is_trading_time(dt):
            return False
        close_dt = datetime.combine(dt.date(), self.AFTERNOON_CLOSE)
        return (close_dt - dt).total_seconds() <= minutes_before * 60

    # ── Internal ─────────────────────────────────────────────

    def _in_session(self, t: time) -> bool:
        morning   = self.MORNING_OPEN   <= t < self.MORNING_CLOSE
        afternoon = self.AFTERNOON_OPEN <= t <= self.AFTERNOON_CLOSE
        return morning or afternoon

    def _is_holiday(self, d: date) -> bool:
        if d.strftime("%Y-%m-%d") in self._extra_holidays:
            return True
        holidays = self.HOLIDAYS_BY_YEAR.get(d.year, set())
        return d.strftime("%m-%d") in holidays

    def _fetch_holidays(self) -> set[str]:
        """Lấy ngày lễ VN từ date.nager.at (fallback về set rỗng)."""
        result = set()
        for year in [date.today().year, date.today().year + 1]:
            try:
                url = f"https://date.nager.at/api/v3/PublicHolidays/{year}/VN"
                r   = requests.get(url, timeout=5)
                if r.status_code == 200:
                    for item in r.json():
                        result.add(item["date"])
                    print(f"  ✅ Ngày lễ {year}: {len([x for x in result if x.startswith(str(year))])} ngày")
            except Exception as e:
                print(f"  ⚠️  Không lấy được lịch nghỉ lễ {year}: {e}")
        return result
