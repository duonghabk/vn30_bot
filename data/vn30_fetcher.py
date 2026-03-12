"""
data/vn30_fetcher.py
====================
Class VN30Fetcher: tự động lấy & cache danh sách cổ phiếu VN30.

Thứ tự ưu tiên:
  1. Cache file (còn hiệu lực)
  2. vnstock >= 3.x với API key
  3. TCBS API trực tiếp
  4. FireAnt API
  5. Hardcoded fallback
"""
import json
import os
from datetime import datetime
from typing import List

import requests

from config.settings import data as cfg, vnstock as vs_cfg, VN30_FALLBACK

_MIN_SYMBOLS = 25


class VN30Fetcher:

    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json",
    }

    def get(self, force_refresh: bool = False) -> List[str]:
        print("\n📋 Cập nhật danh sách VN30...")

        if not force_refresh:
            cached = self._load_cache()
            if cached:
                return cached

        for fn in [
            self._from_vnstock_v3,
            self._from_tcbs,
            self._from_fireant,
        ]:
            symbols = fn()
            if symbols:
                self._save_cache(symbols)
                return symbols

        print(f"  ⚠️  Tất cả nguồn thất bại → dùng fallback ({len(VN30_FALLBACK)} mã)")
        return list(VN30_FALLBACK)

    # ── Nguồn 1: vnstock >= 3.x ─────────────────────────────
    def _from_vnstock_v3(self) -> List[str]:
        try:
            from vnstock import Vnstock

            # Inject API key nếu có
            api_key = vs_cfg.api_key.strip()
            if api_key:
                import os as _os
                _os.environ["VNSTOCK_API_KEY"] = api_key

            obj = Vnstock()
            # Thử lấy danh sách VN30 theo group
            for source in [vs_cfg.preferred_source, "TCBS", "VCI"]:
                try:
                    stock = obj.stock(symbol="ACB", source=source)
                    df = stock.listing.symbols_by_group("VN30")
                    if df is None or (hasattr(df, '__len__') and len(df) == 0):
                        continue
                    # df có thể là Series, list, hoặc DataFrame
                    if hasattr(df, 'tolist'):
                        syms = df.tolist()
                    elif hasattr(df, 'values'):
                        col = next(
                            (c for c in df.columns
                             if c.lower() in ("ticker","symbol","code","stockcode")),
                            df.columns[0]
                        )
                        syms = df[col].dropna().str.strip().tolist()
                    else:
                        syms = [str(s) for s in df]
                    result = self._validate(syms, f"vnstock 3.x ({source})")
                    if result:
                        return result
                except Exception:
                    continue
        except ImportError:
            pass
        except Exception as e:
            print(f"  ⚠️  vnstock 3.x: {e}")
        return []

    # ── Nguồn 2: TCBS API trực tiếp ─────────────────────────
    def _from_tcbs(self) -> List[str]:
        try:
            url = "https://apipubaws.tcbs.com.vn/stock-insight/v1/index/index-component?indexId=VN30"
            r   = requests.get(url, headers=self.HEADERS, timeout=10)
            r.raise_for_status()
            items = r.json().get("data", [])
            syms  = [i.get("ticker","") for i in items if i.get("ticker")]
            return self._validate(syms, "TCBS API")
        except Exception as e:
            print(f"  ⚠️  TCBS API: {e}")
        return []

    # ── Nguồn 3: FireAnt ────────────────────────────────────
    def _from_fireant(self) -> List[str]:
        try:
            url = "https://restv2.fireant.vn/symbols?type=1&marketCode=HOSE&count=200"
            r   = requests.get(url, headers=self.HEADERS, timeout=10)
            r.raise_for_status()
            syms = []
            for item in r.json():
                if "VN30" in str(item.get("indices", [])):
                    sym = item.get("symbol","")
                    if sym:
                        syms.append(sym)
            return self._validate(syms, "FireAnt API")
        except Exception as e:
            print(f"  ⚠️  FireAnt: {e}")
        return []

    # ── Cache ────────────────────────────────────────────────
    def _load_cache(self) -> List[str]:
        path = cfg.vn30_cache_file
        if not os.path.exists(path):
            return []
        try:
            with open(path) as f:
                cache = json.load(f)
            updated  = datetime.fromisoformat(cache.get("updated", "2000-01-01"))
            age_days = (datetime.today() - updated).days
            syms     = cache.get("symbols", [])
            if len(syms) >= _MIN_SYMBOLS and age_days <= cfg.vn30_cache_ttl:
                print(f"  ✅ Cache ({age_days}d cũ): {len(syms)} mã")
                return syms
            print(f"  ℹ️  Cache hết hạn ({age_days}d), tải mới...")
        except Exception:
            pass
        return []

    def _save_cache(self, symbols: List[str]):
        path = cfg.vn30_cache_file
        try:
            with open(path, "w") as f:
                json.dump({"updated": datetime.today().isoformat(), "symbols": symbols}, f, indent=2)
            print(f"  💾 Đã lưu cache: {path}")
        except Exception as e:
            print(f"  ⚠️  Lưu cache thất bại: {e}")

    def _validate(self, syms: List[str], source: str) -> List[str]:
        syms = sorted(set(s.strip() for s in syms if s and isinstance(s, str)))
        if len(syms) >= _MIN_SYMBOLS:
            print(f"  ✅ {source}: {len(syms)} mã")
            return syms
        if syms:
            print(f"  ⚠️  {source}: chỉ có {len(syms)} mã (cần >= {_MIN_SYMBOLS})")
        return []
