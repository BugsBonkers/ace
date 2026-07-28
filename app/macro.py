"""
Macro signal layer — the "new information" beyond price.

An edge has to come from information the price of SPY doesn't already contain.
This assembles a panel of risk-on/risk-off signals from data OUTSIDE SPY:

  RATES
   1. curve_ok        10y minus 3m Treasury yield > 0 (not inverted). (^TNX,^IRX)
  CREDIT
   2. credit_ok       high-yield vs Treasuries (HYG/IEF) above its 50d avg.
   3. creditquality_ok  high-yield vs investment-grade (HYG/LQD) above 50d avg.
  VOLATILITY
   4. vix_ok          VIX below its own 100-day average (calm relative). (^VIX)
   5. vix_low         VIX below 20 (absolute calm).
  BREADTH / PARTICIPATION
   6. breadth_ok      >50% of sector ETFs above their 200-day average.
   7. breadth_rising  breadth higher than it was ~1 month ago.
   8. equalweight_ok  equal-weight vs cap-weight S&P (RSP/SPY) above 100d avg
                      — broad participation, not just megacaps.
   9. smallcap_ok     small caps vs large (IWM/SPY) above 100d avg — risk appetite.
  DEFENSIVE ROTATION
  10. gold_calm_ok    gold NOT outperforming stocks (GLD/SPY below 100d avg)
                      — when gold leads, fear is rising.

Every signal is point-in-time (shifted one day) so there's no lookahead. Data
is cached daily. If a source fails, that signal is simply dropped — the rest
still work. Both engines use these automatically: the Evolver's macro family
scores how many agree, and the GP engine gets each as a building block.

    python -m app.macro          # fetch + print the latest signals
"""
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from app.data import get_long_history

CACHE = Path(__file__).resolve().parent.parent / "memory" / "data"
BREADTH_UNIVERSE = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLP", "XLY", "XLU",
                    "XLB", "SPY", "QQQ", "IWM"]


def _yf_series(symbol, start="2004-01-01"):
    """One symbol's daily close via yfinance, cached ~daily."""
    path = CACHE / f"macro_{symbol.replace('^','').lower()}.csv"
    if path.exists():
        age_h = (datetime.now(timezone.utc).timestamp() - path.stat().st_mtime) / 3600
        if age_h < 20:
            return pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0]
    import yfinance as yf
    df = yf.download(symbol, start=start, auto_adjust=True, progress=False)
    if df is None or df.empty:
        raise RuntimeError(f"no data for {symbol}")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    close = df["Close"].copy()
    close.index = pd.to_datetime(close.index).tz_localize(None)
    CACHE.mkdir(parents=True, exist_ok=True)
    close.to_frame("close").to_csv(path)
    return close


def _breadth(start="2004-01-01"):
    closes = {}
    for s in BREADTH_UNIVERSE:
        try:
            closes[s] = get_long_history(s, start)["close"]
        except Exception:
            pass
    px = pd.DataFrame(closes).dropna(how="all").ffill()
    above = (px > px.rolling(200).mean()).sum(axis=1)
    count = px.notna().sum(axis=1).replace(0, pd.NA)
    return (above / count).astype(float)


def _ratio_above_ma(sym_a, sym_b, ma, start):
    """Boolean: is sym_a/sym_b ratio above its own `ma`-day average?"""
    a, b = _yf_series(sym_a, start), _yf_series(sym_b, start)
    ratio = (a / b).dropna()
    return (ratio > ratio.rolling(ma).mean()).astype(float)


def build_signals(start="2005-01-01") -> pd.DataFrame:
    """Assemble all macro signals into one daily, point-in-time DataFrame."""
    raw, sig, notes = {}, {}, []

    def add(name, fn):
        try:
            sig[name] = fn().astype(float)
        except Exception as e:
            notes.append(f"{name} unavailable: {e}")

    # rates
    def curve():
        tnx, irx = _yf_series("^TNX"), _yf_series("^IRX")
        return ((tnx - irx) > 0)
    add("curve_ok", curve)
    # credit
    add("credit_ok", lambda: _ratio_above_ma("HYG", "IEF", 50, start))
    add("creditquality_ok", lambda: _ratio_above_ma("HYG", "LQD", 50, start))
    # volatility
    def vix_rel():
        v = _yf_series("^VIX"); return (v < v.rolling(100).mean())
    add("vix_ok", vix_rel)
    add("vix_low", lambda: (_yf_series("^VIX") < 20))
    # breadth / participation
    b = None
    try:
        b = _breadth(start)
    except Exception as e:
        notes.append(f"breadth unavailable: {e}")
    if b is not None:
        sig["breadth_ok"] = (b > 0.5).astype(float)
        sig["breadth_rising"] = (b > b.shift(20)).astype(float)
    add("equalweight_ok", lambda: _ratio_above_ma("RSP", "SPY", 100, start))
    add("smallcap_ok", lambda: _ratio_above_ma("IWM", "SPY", 100, start))
    # defensive rotation: gold NOT leading = calm
    def gold_calm():
        r = (_yf_series("GLD", start) / _yf_series("SPY", start)).dropna()
        return (r < r.rolling(100).mean())
    add("gold_calm_ok", gold_calm)
    # sector risk appetite: discretionary over staples, tech over utilities
    add("consumer_ok", lambda: _ratio_above_ma("XLY", "XLP", 100, start))
    add("techlead_ok", lambda: _ratio_above_ma("XLK", "XLU", 100, start))
    # growth: copper (industrial demand) vs gold (fear)
    add("copper_gold_ok", lambda: _ratio_above_ma("CPER", "GLD", 100, start))
    # currency: a NOT-spiking dollar is easier for equities/EM (UUP below its avg)
    def dollar_calm():
        d = _yf_series("UUP", start); return (d < d.rolling(100).mean())
    add("dollar_calm_ok", dollar_calm)
    # commodities/reflation trend
    def commodity_trend():
        d = _yf_series("DBC", start); return (d > d.rolling(100).mean())
    add("commodity_ok", commodity_trend)

    df = pd.DataFrame(sig).sort_index().ffill()
    # everything is a risk-on flag; shift 1 day (decided on yesterday's data)
    df = df.shift(1).fillna(0.0)
    df["score"] = df[[c for c in df.columns if c.endswith("_ok")
                      or c in ("vix_low", "breadth_rising")]].sum(axis=1)
    df.attrs["notes"] = notes
    return df


def _signal_cols(df):
    return [c for c in df.columns if c != "score"]


def risk_on(min_signals=2, start="2005-01-01") -> pd.Series:
    """Boolean daily series: True when >= min_signals agree it's risk-on."""
    df = build_signals(start)
    cols = _signal_cols(df)
    return (df[cols].sum(axis=1) >= min_signals)


def n_available(start="2005-01-01") -> int:
    return len(_signal_cols(build_signals(start)))


if __name__ == "__main__":
    df = build_signals()
    cols = _signal_cols(df)
    print(f"Macro signals available ({len(cols)}): {cols}")
    if df.attrs.get("notes"):
        print("Notes:", "; ".join(df.attrs["notes"]))
    print(f"\nHistory: {df.index[0].date()} -> {df.index[-1].date()}")
    print("\nLatest readings:")
    print(df[cols + ["score"]].tail(5).to_string())
