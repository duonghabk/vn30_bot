"""
data/ohlcv_cache.py
===================
Class OHLCVCache: lưu/đọc/cập nhật dữ liệu OHLCV theo từng mã chứng khoán.

Chiến lược cache:
  - Mỗi mã lưu 1 file Parquet:  data_cache/ACB.parquet
  - Khi cần dữ liệu:
      1. Đọc cache hiện có
      2. Xác định ngày cuối cache
      3. Chỉ fetch những ngày MỚI HƠN ngày cuối đó
      4. Merge & lưu lại
  - Tự động XÓA các hàng cũ hơn `keep_days` ngày
  - Thread-safe với per-symbol lock
"""
import os
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import pandas as pd

from config.settings import data as cfg


class OHLCVCache:
    """
    Cache OHLCV dạng Parquet, incremental update.

    Sử dụng:
        cache = OHLCVCache()
        df = cache.get("ACB", min_days=60)   # tự fetch nếu thiếu
        df = cache.get_many(["ACB","HPG"], min_days=60)
    """

    COLUMNS = ["open", "high", "low", "close", "volume"]

    def __init__(self, cache_dir: str = cfg.ohlcv_cache_dir,
                 keep_days: int = cfg.keep_days):
        self.cache_dir = Path(cache_dir)
        self.keep_days = keep_days
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.Lock] = {}
        self._global_lock = threading.Lock()

    # ── Public ───────────────────────────────────────────────

    def get(self, symbol: str, min_days: int = cfg.min_days_for_rsi,
            fetcher=None) -> pd.DataFrame:
        """
        Trả về DataFrame đủ ít nhất min_days ngày gần nhất.
        fetcher: callable(symbol, start, end) → DataFrame
                 Nếu None thì chỉ đọc cache, không fetch thêm.
        """
        with self._lock_for(symbol):
            df = self._read(symbol)

            if fetcher is not None:
                df = self._update(symbol, df, fetcher)

            # Trả về min_days ngày gần nhất
            if not df.empty and min_days:
                df = df.tail(min_days)
            return df

    def get_many(self, symbols: list[str], min_days: int = cfg.min_days_for_rsi,
                 fetcher=None, verbose: bool = True) -> dict[str, pd.DataFrame]:
        """Lấy nhiều mã, in tiến trình nếu verbose=True."""
        result = {}
        total  = len(symbols)
        for i, sym in enumerate(symbols, 1):
            df = self.get(sym, min_days=min_days, fetcher=fetcher)
            result[sym] = df
            if verbose:
                status = f"✅ {len(df)} ngày" if not df.empty else "⚠️  Trống"
                # Phân biệt cache hit vs fetch
                print(f"  [{i:2}/{total}] {sym}: {status}")
        return result

    def purge_old(self, symbol: Optional[str] = None):
        """
        Xoá dữ liệu cũ hơn keep_days ngày.
        symbol=None → áp dụng toàn bộ cache.
        """
        targets = [symbol] if symbol else self._cached_symbols()
        cutoff  = pd.Timestamp(date.today() - timedelta(days=self.keep_days))
        purged  = 0
        for sym in targets:
            with self._lock_for(sym):
                df = self._read(sym)
                if df.empty:
                    continue
                before = len(df)
                df = df[df.index >= cutoff]
                after  = len(df)
                if after < before:
                    self._write(sym, df)
                    purged += (before - after)
                    print(f"  🗑️  {sym}: xoá {before - after} hàng cũ (còn {after})")
        if purged:
            print(f"  ✅ Đã dọn {purged} hàng cũ hơn {self.keep_days} ngày")
        return purged

    def purge_all(self):
        """Xoá toàn bộ cache (dùng khi debug / reset)."""
        for f in self.cache_dir.glob("*.parquet"):
            f.unlink()
        print(f"🗑️  Đã xoá toàn bộ cache trong {self.cache_dir}/")

    def stats(self) -> str:
        """Trả về thống kê cache dạng string."""
        files = list(self.cache_dir.glob("*.parquet"))
        if not files:
            return "📂 Cache trống"
        lines = [f"📂 Cache: {self.cache_dir}/ ({len(files)} mã)"]
        total_rows = 0
        for f in sorted(files):
            try:
                df = pd.read_parquet(f)
                rows = len(df)
                total_rows += rows
                oldest = df.index.min().strftime("%d/%m/%Y") if rows else "—"
                newest = df.index.max().strftime("%d/%m/%Y") if rows else "—"
                size   = f.stat().st_size // 1024
                lines.append(f"  {f.stem:<5}: {rows:4d} ngày | {oldest} → {newest} | {size}KB")
            except Exception:
                lines.append(f"  {f.stem}: ❌ Lỗi đọc file")
        lines.append(f"  Tổng: {total_rows} hàng")
        return "\n".join(lines)

    def last_date(self, symbol: str) -> Optional[pd.Timestamp]:
        """Ngày cuối cùng có trong cache của symbol."""
        df = self._read(symbol)
        return df.index.max() if not df.empty else None

    # ── Internal ─────────────────────────────────────────────

    def _update(self, symbol: str, existing: pd.DataFrame, fetcher) -> pd.DataFrame:
        """
        Xác định khoảng cần fetch, gọi fetcher, merge vào cache.
        Chỉ fetch nếu thiếu dữ liệu.
        """
        today  = date.today()
        cutoff = today - timedelta(days=self.keep_days)

        if existing.empty:
            # Lần đầu: fetch toàn bộ keep_days ngày
            fetch_start = cutoff.strftime("%Y-%m-%d")
            fetch_end   = today.strftime("%Y-%m-%d")
            reason      = f"Lần đầu cache ({self.keep_days} ngày)"
        else:
            last = existing.index.max().date()
            if last >= today:
                # Cache đã có đến hôm nay → không cần fetch
                return existing
            # Chỉ fetch từ ngày hôm sau ngày cuối cache
            fetch_start = (last + timedelta(days=1)).strftime("%Y-%m-%d")
            fetch_end   = today.strftime("%Y-%m-%d")
            days_missing = (today - last).days
            reason       = f"+{days_missing} ngày mới ({last} → {today})"

        print(f"    ↳ Fetch {symbol}: {reason}", end=" ", flush=True)

        try:
            new_df = fetcher(symbol, fetch_start, fetch_end)
        except Exception as e:
            print(f"❌ {e}")
            return existing

        if new_df is None or (hasattr(new_df, 'empty') and new_df.empty):
            print("⚠️  Không có dữ liệu mới")
            return existing

        # Merge: ưu tiên dữ liệu mới nếu trùng ngày
        merged = pd.concat([existing, new_df])
        merged = merged[~merged.index.duplicated(keep="last")]
        merged.sort_index(inplace=True)

        # Xoá dữ liệu quá cũ
        merged = merged[merged.index >= pd.Timestamp(cutoff)]

        self._write(symbol, merged)
        rows_added = len(merged) - len(existing)
        print(f"✅ +{max(0, rows_added)} hàng (tổng {len(merged)})")
        return merged

    def _read(self, symbol: str) -> pd.DataFrame:
        path = self._path(symbol)
        if not path.exists():
            return pd.DataFrame(columns=self.COLUMNS)
        try:
            df = pd.read_parquet(path)
            df.index = pd.to_datetime(df.index)
            df.sort_index(inplace=True)
            return df
        except Exception:
            return pd.DataFrame(columns=self.COLUMNS)

    def _write(self, symbol: str, df: pd.DataFrame):
        if df.empty:
            return
        df.to_parquet(self._path(symbol), engine="pyarrow", compression="snappy")

    def _path(self, symbol: str) -> Path:
        return self.cache_dir / f"{symbol}.parquet"

    def _cached_symbols(self) -> list[str]:
        return [f.stem for f in self.cache_dir.glob("*.parquet")]

    def _lock_for(self, symbol: str) -> threading.Lock:
        with self._global_lock:
            if symbol not in self._locks:
                self._locks[symbol] = threading.Lock()
            return self._locks[symbol]
