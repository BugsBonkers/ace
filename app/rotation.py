"""
Cross-sectional momentum rotation (vectorized).

Hold the top-N assets by trailing return, rebalanced monthly. Optional
absolute-momentum filter (dual momentum): a pick must also beat cash (its own
trailing return > 0), else that slot goes to cash. This family has the
strongest historical case for beating buy-and-hold with controlled drawdown.

This is "learning from what the market did" directly: each month it looks at
what has actually been going up and rotates toward it — no forecasting model,
just measured trailing behavior.
"""
import numpy as np
import pandas as pd

TRADING_DAYS = 252


def rotation_backtest(price_panel, lookback=126, top_n=2, cost_bps=5.0,
                      abs_filter=True):
    """price_panel: DataFrame of daily closes (columns = symbols).
    Returns the strategy's net daily return Series."""
    px = price_panel.dropna(how="all").ffill()
    daily = px.pct_change().fillna(0)
    mom = px / px.shift(lookback) - 1.0
    rebal = px.resample("ME").last().index

    w = pd.DataFrame(np.nan, index=px.index, columns=px.columns)
    for dt, row in mom.reindex(rebal).dropna(how="all").iterrows():
        m = row.dropna()
        if abs_filter:
            m = m[m > 0]
        picks = m.sort_values(ascending=False).head(top_n).index
        w.loc[dt] = 0.0
        if len(picks):
            w.loc[dt, picks] = 1.0 / len(picks)
    # act the day AFTER the signal (no lookahead); hold until next rebalance
    w = w.shift(1).ffill().fillna(0.0)

    turnover = w.diff().abs().sum(axis=1).fillna(0)
    return (w * daily).sum(axis=1) - turnover * (cost_bps / 10000)


def summarize(returns):
    r = returns.dropna()
    if len(r) == 0 or r.std() == 0:
        return {"cagr_pct": 0, "sharpe": 0, "maxdd_pct": 0, "total_pct": 0}
    eq = (1 + r).cumprod()
    yrs = len(r) / TRADING_DAYS
    return {
        "total_pct": (eq.iloc[-1] - 1) * 100,
        "cagr_pct": (eq.iloc[-1] ** (1 / yrs) - 1) * 100 if yrs > 0 else 0,
        "sharpe": float(r.mean() / r.std() * np.sqrt(TRADING_DAYS)),
        "maxdd_pct": float((eq / eq.cummax() - 1).min()) * 100,
    }
