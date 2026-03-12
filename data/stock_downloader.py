"""
data/stock_downloader.py
========================
Class StockDownloader: download dữ liệu OHLCV từ nhiều nguồn.

Thứ tự thử:
  1. vnstock >= 3.x với API key  (Vnstock — không bị rate-limit)
  2. TCBS public API             (apipubaws.tcbs.com.vn)
  3. SSI iBoard API              (iboard.ssi.com.vn)
  4. vnstock legacy < 3.x        (stock_historical_data)

API key cấu hình tại config/settings.py → VnstockConfig.api_key
"""
import time
import logging

import pandas as pd
import requests

from config.settings import data as cfg, vnstock as vs_cfg

logger = logging.getLogger(__name__)


class StockDownloader:
    """Fetch raw OHLCV — không tự cache. Cache do OHLCVCache quản lý."""

    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept":     "application/json",
    }

    def __init__(self):
        # Khởi tạo Vnstock session 1 lần duy nhất, tái sử dụng cho mọi request
        self._vnstock_obj = self._init_vnstock()

    # ── Public ───────────────────────────────────────────────

    def fetch(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """
        Fetch OHLCV cho symbol (YYYY-MM-DD → YYYY-MM-DD).
        Thử lần lượt các nguồn cho đến khi có dữ liệu.
        """
        sources = [
            ("vnstock",  self._from_vnstock),
            ("TCBS API", self._from_tcbs),
            ("SSI API",  self._from_ssi),
        ]
        for name, fn in sources:
            try:
                df = fn(symbol, start, end)
                if df is not None and not df.empty:
                    return df
            except Exception as e:
                logger.debug(f"  [{name}] {symbol}: {e}")
                continue

        logger.warning(f"  ⚠️  Không lấy được dữ liệu {symbol} ({start}→{end})")
        return pd.DataFrame()

    def as_fetcher(self):
        """Trả về callable(symbol, start, end) với delay — dùng cho OHLCVCache."""
        def _fetch(symbol: str, start: str, end: str) -> pd.DataFrame:
            df = self.fetch(symbol, start, end)
            time.sleep(cfg.request_delay)
            return df
        return _fetch

    # ── Nguồn 1: vnstock (ưu tiên) ──────────────────────────
    def _init_vnstock(self):
        """Khởi tạo Vnstock object 1 lần, inject API key nếu có."""
        try:
            from vnstock import Vnstock
            obj = Vnstock()

            # Inject API key nếu được cấu hình
            api_key = vs_cfg.api_key.strip()
            if api_key:
                # vnstock 3.x: set qua biến môi trường hoặc thuộc tính
                import os
                os.environ["VNSTOCK_API_KEY"] = api_key
                # Một số build dùng thuộc tính trực tiếp
                if hasattr(obj, "api_key"):
                    obj.api_key = api_key
                elif hasattr(obj, "set_api_key"):
                    obj.set_api_key(api_key)
                logger.info("  ✅ vnstock: đã inject API key")
            else:
                logger.info("  ℹ️  vnstock: chạy ở chế độ free (không có API key)")

            return obj
        except ImportError:
            return None
        except Exception as e:
            logger.warning(f"  ⚠️  vnstock init: {e}")
            return None

    def _from_vnstock(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        if self._vnstock_obj is None:
            raise ImportError("vnstock không khả dụng")

        source = vs_cfg.preferred_source   # "VCI" hoặc "TCBS"
        try:
            stock = self._vnstock_obj.stock(symbol=symbol, source=source)
            df    = stock.quote.history(start=start, end=end, interval="1D")
            if df is not None and not df.empty:
                return self._normalize(df)
        except Exception:
            pass

        # Thử nguồn còn lại
        alt_source = "TCBS" if source == "VCI" else "VCI"
        stock = self._vnstock_obj.stock(symbol=symbol, source=alt_source)
        df    = stock.quote.history(start=start, end=end, interval="1D")
        return self._normalize(df) if df is not None and not df.empty else pd.DataFrame()

    # ── Nguồn 2: TCBS public API ────────────────────────────
    def _from_tcbs(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        start_ts = int(pd.Timestamp(start).timestamp())
        end_ts   = int(pd.Timestamp(end).timestamp())
        url = (f"https://apipubaws.tcbs.com.vn/stock-insight/v1/stock/bars-long-term"
               f"?ticker={symbol}&type=stock&resolution=D"
               f"&from={start_ts}&to={end_ts}")
        r    = requests.get(url, headers=self.HEADERS, timeout=vs_cfg.timeout)
        r.raise_for_status()
        bars = r.json().get("data", [])
        if not bars:
            return pd.DataFrame()
        df = pd.DataFrame(bars)
        col_map = {
            "tradingDate": "date", "tradingdate": "date",
            "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume",
        }
        df.rename(columns={k: v for k, v in col_map.items() if k in df.columns}, inplace=True)
        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"])
            df.set_index("date", inplace=True)
        return self._normalize(df)

    # ── Nguồn 3: SSI iBoard API ─────────────────────────────
    def _from_ssi(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        params = {
            "symbol": symbol, "resolution": "D",
            "from":   int(pd.Timestamp(start).timestamp()),
            "to":     int(pd.Timestamp(end).timestamp()),
        }
        headers = {**self.HEADERS, "Referer": "https://iboard.ssi.com.vn"}
        r    = requests.get("https://iboard.ssi.com.vn/dchart/api/history",
                            params=params, headers=headers, timeout=vs_cfg.timeout)
        data = r.json()
        if data.get("s") != "ok" or not data.get("t"):
            return pd.DataFrame()
        df = pd.DataFrame({
            "date":   pd.to_datetime(data["t"], unit="s"),
            "open":   data["o"], "high":   data["h"],
            "low":    data["l"], "close":  data["c"],
            "volume": data["v"],
        })
        df.set_index("date", inplace=True)
        return self._normalize(df)

    # ── Normalize ────────────────────────────────────────────
    def _normalize(self, df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame()
        df = df.copy()
        df.columns = [c.lower() for c in df.columns]
        for alias in ("tradingdate", "time"):
            if alias in df.columns:
                df.rename(columns={alias: "date"}, inplace=True)
        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"])
            df.set_index("date", inplace=True)
        # Bỏ timezone
        if hasattr(df.index, "tz") and df.index.tz is not None:
            df.index = df.index.tz_localize(None)
        df.sort_index(inplace=True)
        cols = [c for c in ["open","high","low","close","volume"] if c in df.columns]
        return df[cols].dropna(subset=["close"])
