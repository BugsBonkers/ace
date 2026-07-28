"""
Stage 2 (v2): Backtesting engine with transaction costs and multiple strategies.

Run from the project root (venv active):

    python -m app.backtest --symbol SPY --compare          # all strategies head-to-head
    python -m app.backtest --symbol SPY --strategy rsi     # one strategy in detail
    python -m app.backtest --symbol AAPL --strategy momentum --start 2020-01-01

Strategies (all long/flat, no shorting, no leverage):
    sma       - 20/50 day moving average crossover (trend following)
    rsi       - buy when RSI(14) < 30, exit when RSI > 50 (mean reversion)
    momentum  - long when price is above its level 6 months ago (time-series momentum)

Costs: --cost-bps (default 5) is charged per side on every position change,
approximating slippage + spread. Alpaca commissions are $0, but fills are not.
"""
import argparse
from datetime import datetime

import numpy as np
import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

from app import config

TRADING_DAYS_PER_YEAR = 252


# ---------------------------------------------------------------- data

def fetch_daily_bars(symbol: str, start: str, end: str | None = None) -> pd.DataFrame:
    client = StockHistoricalDataClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY)
    request = StockBarsRequest(
        symbol_or_symbols=symbol,
        timeframe=TimeFrame.Day,
        start=datetime.fromisoformat(start),
        end=datetime.fromisoformat(end) if end else None,
    )
    bars = client.get_stock_bars(request).df
    if bars.empty:
        raise SystemExit(f"No data returned for {symbol} — check symbol/dates.")
    bars = bars.xs(symbol, level="symbol")
    bars.index = pd.to_datetime(bars.index)
    return bars


# ---------------------------------------------------------------- indicators

def rsi(close: pd.Series, window: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window).mean()
    loss = (-delta.clip(upper=0)).rolling(window).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


# ---------------------------------------------------------------- strategies
# Every strategy returns a Series of 1 (long) / 0 (cash), ALREADY shifted by
# one day so a signal seen at today's close is only acted on tomorrow.
# That shift is the guard against lookahead bias — never remove it.

def strat_sma(bars: pd.DataFrame, fast: int = 20, slow: int = 50) -> pd.Series:
    close = bars["close"]
    signal = (close.rolling(fast).mean() > close.rolling(slow).mean()).astype(int)
    return signal.shift(1).fillna(0)


def strat_rsi(bars: pd.DataFrame, buy_below: int = 30, exit_above: int = 50) -> pd.Series:
    r = rsi(bars["close"])
    raw = pd.Series(np.nan, index=bars.index)
    raw[r < buy_below] = 1        # enter on oversold
    raw[r > exit_above] = 0       # exit once recovered
    signal = raw.ffill().fillna(0)
    return signal.shift(1).fillna(0)


def strat_momentum(bars: pd.DataFrame, lookback: int = 126) -> pd.Series:
    close = bars["close"]
    signal = (close > close.shift(lookback)).astype(int)
    return signal.shift(1).fillna(0)


STRATEGIES = {
    "sma": ("SMA 20/50 crossover", strat_sma),
    "rsi": ("RSI(14) mean reversion", strat_rsi),
    "momentum": ("6-month momentum", strat_momentum),
}


# ---------------------------------------------------------------- engine

def run_backtest(bars: pd.DataFrame, signals: pd.Series, cost_bps: float) -> pd.DataFrame:
    daily_ret = bars["close"].pct_change().fillna(0)
    turnover = signals.diff().abs().fillna(signals.iloc[0])  # 1 on each entry/exit
    cost = turnover * (cost_bps / 10_000)
    out = pd.DataFrame(index=bars.index)
    out["signal"] = signals
    out["strategy_ret"] = daily_ret * signals - cost
    out["strategy_equity"] = (1 + out["strategy_ret"]).cumprod()
    out["buyhold_equity"] = (1 + daily_ret).cumprod()
    return out


def summarize(result: pd.DataFrame) -> dict:
    strat, bh = result["strategy_equity"], result["buyhold_equity"]
    rets = result["strategy_ret"]
    years = len(result) / TRADING_DAYS_PER_YEAR

    def max_dd(eq: pd.Series) -> float:
        return float(((eq / eq.cummax()) - 1).min())

    sharpe = float(rets.mean() / rets.std() * TRADING_DAYS_PER_YEAR ** 0.5) if rets.std() > 0 else 0.0
    return {
        "days": len(result),
        "total_pct": (strat.iloc[-1] - 1) * 100,
        "bh_pct": (bh.iloc[-1] - 1) * 100,
        "cagr_pct": ((strat.iloc[-1] ** (1 / years)) - 1) * 100 if years > 0 and strat.iloc[-1] > 0 else 0,
        "max_dd_pct": max_dd(strat) * 100,
        "bh_max_dd_pct": max_dd(bh) * 100,
        "sharpe": sharpe,
        "in_market_pct": result["signal"].mean() * 100,
        "round_trips": int((result["signal"].diff().abs() == 1).sum() // 2),
    }


# ---------------------------------------------------------------- cli

def main() -> None:
    p = argparse.ArgumentParser(description="Backtest strategies with transaction costs.")
    p.add_argument("--symbol", default="SPY")
    p.add_argument("--strategy", choices=list(STRATEGIES), default="sma")
    p.add_argument("--compare", action="store_true", help="run ALL strategies head-to-head")
    p.add_argument("--start", default="2019-01-01")
    p.add_argument("--end", default=None)
    p.add_argument("--cost-bps", type=float, default=5.0,
                   help="cost per side in basis points (5 = 0.05%%)")
    args = p.parse_args()

    print(f"\nFetching {args.symbol} daily bars from {args.start}...")
    bars = fetch_daily_bars(args.symbol, args.start, args.end)
    period = f"{bars.index[0].date()} -> {bars.index[-1].date()}"

    to_run = list(STRATEGIES) if args.compare else [args.strategy]

    print(f"\n=== {args.symbol}  {period}  (cost: {args.cost_bps} bps/side) ===\n")
    header = f"{'strategy':<26}{'return':>10}{'CAGR':>8}{'max DD':>9}{'sharpe':>8}{'exposure':>10}{'trades':>8}"
    print(header)
    print("-" * len(header))
    for key in to_run:
        label, fn = STRATEGIES[key]
        result = run_backtest(bars, fn(bars), args.cost_bps)
        s = summarize(result)
        print(f"{label:<26}{s['total_pct']:>+9.1f}%{s['cagr_pct']:>+7.1f}%"
              f"{s['max_dd_pct']:>8.1f}%{s['sharpe']:>8.2f}{s['in_market_pct']:>9.0f}%"
              f"{s['round_trips']:>8}")
    # buy & hold reference row
    ref = run_backtest(bars, pd.Series(1, index=bars.index, dtype=float), 0.0)
    s = summarize(ref)
    print(f"{'buy & hold (reference)':<26}{s['total_pct']:>+9.1f}%{s['cagr_pct']:>+7.1f}%"
          f"{s['max_dd_pct']:>8.1f}%{s['sharpe']:>8.2f}{100:>9.0f}%{0:>8}")

    print("\nCosts included. Next guard: walk-forward validation before trusting any winner.\n")


if __name__ == "__main__":
    main()
