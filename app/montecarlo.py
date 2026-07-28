"""
Block-bootstrap Monte Carlo for robust, out-of-sample strategy evaluation.

The point: a single backtest number is one draw of luck. This resamples a
strategy's realized daily returns into thousands of synthetic multi-year
paths and reports the DISTRIBUTION of outcomes — so we judge a strategy by
"how does it do across many possible futures," not "what did it do once."

Block sampling (contiguous ~1-month chunks) preserves short-term structure
like momentum and mean-reversion that day-shuffling would destroy.
"""
import numpy as np

TRADING_DAYS = 252


def block_bootstrap_paths(daily_returns, n_paths=2000, years=10, block=21,
                          seed=1, target=0.10):
    r = np.asarray(daily_returns.dropna(), dtype=float)
    if len(r) < block * 3:
        raise ValueError("not enough return history to bootstrap")
    horizon = int(years * TRADING_DAYS)
    n_blocks = int(np.ceil(horizon / block))
    rng = np.random.default_rng(seed)
    max_start = len(r) - block
    cagrs, maxdds = np.empty(n_paths), np.empty(n_paths)
    for i in range(n_paths):
        starts = rng.integers(0, max_start, size=n_blocks)
        path = np.concatenate([r[s:s + block] for s in starts])[:horizon]
        equity = np.cumprod(1 + path)
        cagrs[i] = equity[-1] ** (TRADING_DAYS / len(path)) - 1
        peak = np.maximum.accumulate(equity)
        maxdds[i] = (equity / peak - 1).min()
    return {
        "cagr_median": float(np.median(cagrs)) * 100,
        "cagr_p25": float(np.percentile(cagrs, 25)) * 100,
        "cagr_p05": float(np.percentile(cagrs, 5)) * 100,
        "cagr_p95": float(np.percentile(cagrs, 95)) * 100,
        "prob_beat_target": float((cagrs > target).mean()) * 100,
        "prob_positive": float((cagrs > 0).mean()) * 100,
        "maxdd_median": float(np.median(maxdds)) * 100,
        "maxdd_worst5": float(np.percentile(maxdds, 5)) * 100,
        "n_paths": n_paths, "years_per_path": years,
        "target_pct": target * 100,
    }
