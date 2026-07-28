"""
Active-strategy registry: which strategy the live trader runs, selectable
from the dashboard or by ACE (the chatbot) — with guardrails.

- Only whitelisted strategies (AVAILABLE) with clamped parameter ranges.
- Every change is logged to memory/strategy_changes.jsonl and pushed to the
  owner's phone with who changed it and why.
- Execution stays deterministic: this selects WHICH fixed rules run; it
  never lets anyone (human or AI) place discretionary trades.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

MEMORY = Path(__file__).resolve().parent.parent / "memory"
ACTIVE_F = MEMORY / "active_strategy.json"
CHANGES_F = MEMORY / "strategy_changes.jsonl"

AVAILABLE = {
    # The three original toy strategies (momentum / sma / rsi) were retired —
    # they were never competitive and only cluttered the picker. The live
    # menu is now the two vetted strategies only.
    "rotation": {
        "label": "Dual-momentum rotation",
        "description": ("Hold the top-N diversified ETFs by trailing return, "
                        "rebalanced monthly. Any slot whose pick has negative "
                        "absolute momentum rotates to Treasuries (defensive)."),
        "params": {"lookback": {"default": 126, "min": 20, "max": 252},
                   "top_n": {"default": 3, "min": 1, "max": 6},
                   "abs_filter": {"default": 1, "min": 0, "max": 1}},
        "multi_position": True,
    },
    "gp_champion": {
        "label": "GP Champion (machine-invented)",
        "description": ("Long SPY while ANY of: uptrend + very calm vol; "
                        "market breadth rising; near 52-week high; RSI dip "
                        "<28; or tech leading utilities. Else cash. Invented "
                        "by the GP engine; confirmed on the untouched lockbox "
                        "AND the unseen 2000-04 crash. Rule is FROZEN — no "
                        "tunable settings, by design (re-tuning a confirmed "
                        "rule would reintroduce overfitting)."),
        "params": {},
    },
}

# Fixed, diversified ETF menu the rotation strategy ranks each month. Every
# symbol must exist in the local data universe (fetch_history.UNIVERSE).
ROTATION_UNIVERSE = ["SPY", "QQQ", "IWM", "EFA", "EEM", "VNQ", "GLD", "DBC", "TLT"]
# Where a slot goes when nothing is trending up (dual-momentum defensive leg).
ROTATION_DEFENSIVE = "IEF"

DEFAULT = {"strategy": "rotation", "params": {"lookback": 126, "top_n": 3, "abs_filter": 1},
           "symbols": ROTATION_UNIVERSE + [ROTATION_DEFENSIVE],
           "set_by": "default", "reason": "initial"}


def _clamp(strategy: str, params: dict) -> dict:
    spec = AVAILABLE[strategy]["params"]
    out = {}
    for name, s in spec.items():
        try:
            v = int(float((params or {}).get(name, s["default"])))
        except (TypeError, ValueError):
            v = s["default"]
        out[name] = max(s["min"], min(v, s["max"]))
    return out


def rotation_config() -> dict:
    """Universe + defensive asset for the rotation strategy."""
    return {"universe": list(ROTATION_UNIVERSE), "defensive": ROTATION_DEFENSIVE}


def allowed_symbols() -> set:
    try:
        from app.fetch_history import UNIVERSE
        return set(UNIVERSE)
    except Exception:
        return {"SPY", "QQQ", "IWM", "TLT", "GLD"}


def get_active() -> dict:
    if ACTIVE_F.exists():
        try:
            cfg = json.loads(ACTIVE_F.read_text(encoding="utf-8"))
            if cfg.get("strategy") in AVAILABLE:
                cfg["params"] = _clamp(cfg["strategy"], cfg.get("params"))
                cfg["symbols"] = [s.upper() for s in (cfg.get("symbols") or ["SPY"])]
                return cfg
        except Exception:
            pass
    return dict(DEFAULT)


def set_active(strategy: str, params: dict | None = None,
               symbols: list | None = None, set_by: str = "owner",
               reason: str = "") -> dict:
    if strategy not in AVAILABLE:
        raise ValueError(f"unknown strategy '{strategy}' — choose from {list(AVAILABLE)}")
    params = _clamp(strategy, params or {})
    if strategy == "rotation":
        # Rotation picks from a fixed diversified menu, not a user symbol list.
        rc = rotation_config()
        symbols = rc["universe"] + [rc["defensive"]]
    elif strategy == "gp_champion":
        symbols = ["SPY"]   # the rule was invented for and confirmed on SPY only
    elif symbols:
        symbols = [str(s).upper() for s in symbols][:5]
        bad = [s for s in symbols if s not in allowed_symbols()]
        if bad:
            raise ValueError(f"symbols not in local data universe: {bad}")
    else:
        symbols = get_active().get("symbols", ["SPY"])

    prev = get_active()
    cfg = {"strategy": strategy, "params": params, "symbols": symbols,
           "set_by": set_by, "reason": reason,
           "at": datetime.now(timezone.utc).isoformat()}
    MEMORY.mkdir(exist_ok=True)
    ACTIVE_F.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    with CHANGES_F.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"prev": prev, "new": cfg}) + "\n")
    try:
        from app import notify
        notify.send_alert(
            f"Changed by: {set_by}\n"
            f"Now running: {AVAILABLE[strategy]['label']}\n"
            f"Settings: {params}\n"
            f"On: {', '.join(symbols)}\n"
            f"Reason: {reason or 'n/a'}\n\n"
            f"Takes effect at the next trading run (9:45 AM ET).",
            title="⚙ Strategy Changed", tags=["gear"], priority=4)
    except Exception:
        pass
    return cfg


def compute_signal(bars, strategy: str, params: dict) -> bool:
    """Live long/flat decision from daily bars (through yesterday's close)."""
    close = bars["close"]
    p = _clamp(strategy, params)
    if strategy == "gp_champion":
        # FROZEN machine-invented rule (lockbox-confirmed + held up on the
        # unseen 2000-04 crash). Long SPY when ANY branch is true:
        #   (trend_200 AND vol20<12) OR breadth_rising OR near_high
        #   OR rsi14<28 OR techlead_ok
        # Feature math mirrors app.gp.build_features exactly — do not "improve"
        # it here; any drift from the tested rule invalidates the confirmation.
        if len(close) < 260:
            raise RuntimeError("need >=260 bars for the GP champion rule")
        latest = float(close.iloc[-1])
        trend_200 = latest > float(close.rolling(200).mean().iloc[-1])
        vol20 = float(close.pct_change().rolling(20).std().iloc[-1]) * (252 ** 0.5) * 100
        near_high = latest > 0.95 * float(close.rolling(252).max().iloc[-1])
        from app.backtest import rsi
        rsi14 = float(rsi(close).iloc[-1])
        breadth_rising, techlead_ok = _gp_champion_macro()
        return bool((trend_200 and vol20 < 12) or breadth_rising or near_high
                    or (rsi14 < 28) or techlead_ok)
    raise ValueError(strategy)


def signal_explain(cfg: dict) -> dict:
    """Today's signal WITH the reasoning — which condition/branch triggered.
    Read-only companion to compute_signal for the dashboard's signal card.
    Uses the exact same formulas; any drift between the two would lie to
    the owner about what the trader will do."""
    from datetime import datetime, timedelta, timezone
    from app.backtest import fetch_daily_bars, rsi as _rsi
    symbol = (cfg.get("symbols") or ["SPY"])[0]
    start = (datetime.now(timezone.utc) - timedelta(days=600)).date().isoformat()
    bars = fetch_daily_bars(symbol, start)
    close = bars["close"]
    s = cfg["strategy"]
    p = _clamp(s, cfg.get("params") or {})
    from zoneinfo import ZoneInfo
    _last = close.index[-1].date()
    _et_today = datetime.now(ZoneInfo("America/New_York")).date()
    out = {"strategy": s, "symbol": symbol,
           "as_of": str(_last),
           # True when the latest bar is TODAY's still-forming (intraday) bar, so
           # the dashboard won't mislabel a live price as a settled "close".
           "intraday": _last >= _et_today,
           "latest_close": round(float(close.iloc[-1]), 2)}

    if s == "gp_champion":
        latest = float(close.iloc[-1])
        trend_200 = latest > float(close.rolling(200).mean().iloc[-1])
        vol20 = float(close.pct_change().rolling(20).std().iloc[-1]) * (252 ** 0.5) * 100
        near_high = latest > 0.95 * float(close.rolling(252).max().iloc[-1])
        rsi14 = float(_rsi(close).iloc[-1])
        br, tl = _gp_champion_macro()
        branches = {
            "uptrend + calm vol (trend200 & vol20<12)": bool(trend_200 and vol20 < 12),
            "market breadth rising": bool(br),
            "near 52-week high": bool(near_high),
            "RSI dip (<28)": bool(rsi14 < 28),
            "tech leading utilities": bool(tl),
        }
        is_long = any(branches.values())
        out.update(signal="LONG" if is_long else "FLAT", branches=branches,
                   metrics={"vol20_ann_pct": round(vol20, 1),
                            "rsi14": round(rsi14, 1)})
    else:
        raise ValueError(s)
    return out


def _gp_champion_macro() -> tuple:
    """breadth_rising + techlead_ok for the GP champion, from cached daily
    data, with the same extra one-day lag the backtest applied to macro
    signals. Conservative on any data failure: a missing feed reads False,
    so the rule falls back to its price-only branches instead of erroring."""
    breadth_rising = techlead_ok = False
    try:
        from datetime import datetime, timedelta, timezone
        import pandas as pd
        from app.data import get_long_history
        start = (datetime.now(timezone.utc) - timedelta(days=700)).date().isoformat()
        basket = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLP", "XLY", "XLU",
                  "XLB", "SPY", "QQQ", "IWM"]
        closes = {}
        for s in basket:
            try:
                closes[s] = get_long_history(s, start)["close"]
            except Exception:
                pass
        if len(closes) >= 8:   # enough breadth to be meaningful
            px = pd.DataFrame(closes).dropna(how="all").ffill()
            above = (px > px.rolling(200).mean()).sum(axis=1)
            count = px.notna().sum(axis=1).replace(0, pd.NA)
            b = (above / count).astype(float)
            rising = (b > b.shift(20)).dropna()
            if len(rising) >= 2:
                breadth_rising = bool(rising.iloc[-2])  # extra 1-day lag
        if "XLK" in closes and "XLU" in closes:
            ratio = (closes["XLK"] / closes["XLU"]).dropna()
            tl = (ratio > ratio.rolling(100).mean()).dropna()
            if len(tl) >= 2:
                techlead_ok = bool(tl.iloc[-2])         # extra 1-day lag
    except Exception:
        pass
    return breadth_rising, techlead_ok
