"""
Long-history daily data layer.

Alpaca's history only goes back to ~2016. For 20+ years of daily bars we use
Yahoo Finance (via yfinance; SPY back to 1993), with Stooq as a fallback.
Cached locally in memory/data/ so we hit the network at most once a day
per symbol.

    from app.data import get_long_history
    bars = get_long_history("SPY", start="2005-01-01")

Test:  python -m app.data SPY
"""
import io
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

CACHE_DIR = Path(__file__).resolve().parent.parent / "memory" / "data"
COLUMNS = ["open", "high", "low", "close", "volume"]


def _cache_path(symbol: str) -> Path:
    return CACHE_DIR / f"{symbol.lower()}_daily.csv"


def _fresh(path: Path) -> bool:
    if not path.exists():
        return False
    age_h = (datetime.now(timezone.utc).timestamp() - path.stat().st_mtime) / 3600
    return age_h < 20  # refresh roughly daily


def _from_yahoo(symbol: str) -> pd.DataFrame:
    import yfinance as yf
    df = yf.download(symbol, period="max", auto_adjust=True, progress=False)
    if df is None or df.empty:
        raise RuntimeError(f"yfinance returned no data for {symbol}")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.columns = [str(c).lower() for c in df.columns]
    df.index = pd.to_datetime(df.index).tz_localize(None)
    df.index.name = "date"
    return df[[c for c in COLUMNS if c in df.columns]].sort_index()


def _from_stooq(symbol: str) -> pd.DataFrame:
    url = f"https://stooq.com/q/d/l/?s={symbol.lower()}.us&i=d"
    r = requests.get(url, timeout=30,
                     headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    if "Close" not in df.columns or df.empty:
        raise RuntimeError(f"Stooq returned no data for {symbol}")
    df.columns = [c.lower() for c in df.columns]
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    return df[[c for c in COLUMNS if c in df.columns]]


def get_long_history(symbol: str, start: str = "2005-01-01") -> pd.DataFrame:
    """Daily OHLCV back as far as available, filtered to >= start."""
    path = _cache_path(symbol)
    df = None
    if _fresh(path):
        try:
            df = pd.read_csv(path, index_col=0, parse_dates=True)
            if df is None or df.empty:
                df = None
        except Exception:
            df = None  # truncated/corrupt cache -> treat as stale and re-fetch
    if df is None:
        errors = []
        for fetch in (_from_yahoo, _from_stooq):
            try:
                df = fetch(symbol)
                break
            except Exception as e:
                errors.append(f"{fetch.__name__}: {e}")
        if df is None:
            raise RuntimeError(
                f"All data sources failed for {symbol}: {' | '.join(errors)}")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        df.to_csv(path)
    return df[df.index >= pd.Timestamp(start)]


if __name__ == "__main__":
    import sys
    sym = sys.argv[1] if len(sys.argv) > 1 else "SPY"
    bars = get_long_history(sym, "2000-01-01")
    print(f"{sym}: {len(bars)} daily bars, "
          f"{bars.index[0].date()} -> {bars.index[-1].date()}, "
          f"latest close {bars['close'].iloc[-1]:.2f}")
