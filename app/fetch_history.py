"""
Bulk-download 20+ years of daily history for the research universe into
memory/data/. Run once, then occasionally to refresh (cached files auto-
refresh daily on use anyway).

    python -m app.fetch_history

The universe below is what the nightly researcher and rotation strategies
can draw on. Add symbols freely — each costs ~300KB of disk and one
download.
"""
import time

from app.data import get_long_history

UNIVERSE = {
    # Core US equity indexes
    "SPY": "S&P 500", "QQQ": "Nasdaq 100", "IWM": "Russell 2000 (small caps)",
    "DIA": "Dow Jones",
    # Sectors
    "XLK": "Technology", "XLF": "Financials", "XLE": "Energy",
    "XLV": "Healthcare", "XLI": "Industrials", "XLP": "Consumer staples",
    "XLY": "Consumer discretionary", "XLU": "Utilities", "XLB": "Materials",
    # Defensive / diversifiers
    "TLT": "20y+ Treasuries", "IEF": "7-10y Treasuries", "SHY": "1-3y Treasuries",
    "GLD": "Gold", "SLV": "Silver", "DBC": "Commodities", "VNQ": "Real estate",
    # International
    "EFA": "Developed intl", "EEM": "Emerging markets", "EWJ": "Japan",
    # Style factors
    "VTV": "Value", "VUG": "Growth", "MTUM": "Momentum factor",
    "USMV": "Min volatility",
    # Megacaps (single-name context)
    "AAPL": "Apple", "MSFT": "Microsoft", "GOOGL": "Alphabet",
    "AMZN": "Amazon", "NVDA": "Nvidia", "META": "Meta", "TSLA": "Tesla",
    "BRK-B": "Berkshire", "JPM": "JPMorgan", "JNJ": "Johnson & Johnson",
    "XOM": "Exxon", "WMT": "Walmart",
}


def main() -> None:
    print(f"Fetching daily history for {len(UNIVERSE)} symbols "
          f"(cached in memory/data/)...\n")
    ok, failed = 0, []
    for i, (sym, name) in enumerate(UNIVERSE.items(), 1):
        try:
            bars = get_long_history(sym, "2000-01-01")
            print(f"  [{i:2}/{len(UNIVERSE)}] {sym:6} {name:28} "
                  f"{len(bars):5} bars  {bars.index[0].date()} ->")
            ok += 1
        except Exception as e:
            print(f"  [{i:2}/{len(UNIVERSE)}] {sym:6} FAILED: {e}")
            failed.append(sym)
        time.sleep(0.5)  # be polite to the data source

    print(f"\nDone: {ok} cached, {len(failed)} failed"
          + (f" ({', '.join(failed)})" if failed else ""))
    print("The nightly researcher and rotation backtests can now use all of "
          "these locally.")


if __name__ == "__main__":
    main()
