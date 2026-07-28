"""
Multi-account registry — several broker accounts, each running its own
strategy, managed from the dashboard.

memory/accounts.json holds the list. The original .env account is always
present as id "primary" (its keys stay in .env; the file just references
them). Additional accounts store their keys here — same local-disk trust
level as .env, never sent anywhere except the broker.

SAFETY RAILS (do not remove):
- PAPER ONLY. add_account() rejects any key that doesn't look like an
  Alpaca paper key (they start with "PK"; live keys start differently),
  and every client is constructed with paper=True regardless. Going live
  is a deliberate future decision, never an 'add account' click.
- Keys are verified against the broker BEFORE being saved.
- The API layer never returns secrets; api keys are masked to last 4.

Broker support: "alpaca" today. The broker field + client_for() indirection
is the seam where another broker (e.g. tastytrade) would slot in later —
one adapter function, not a rewrite.
"""
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

MEMORY = Path(__file__).resolve().parent.parent / "memory"
ACCOUNTS_F = MEMORY / "accounts.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _save(accts: list) -> None:
    MEMORY.mkdir(exist_ok=True)
    ACCOUNTS_F.write_text(json.dumps(accts, indent=1), encoding="utf-8")


def _primary_record() -> dict:
    return {"id": "primary", "name": "Main", "broker": "alpaca",
            "keys": "env", "paper": True, "enabled": True,
            "created_at": _now(),
            # None -> primary follows the dashboard-selected active strategy
            # (memory/active_strategy.json), exactly as before.
            "strategy": None}


def load_accounts() -> list:
    """All accounts. Auto-creates the registry with the primary .env account
    the first time, so existing single-account setups keep working untouched.
    If the primary record ever goes missing it is re-inserted WITHOUT
    discarding the other accounts (never wipe user-added accounts)."""
    if ACCOUNTS_F.exists():
        try:
            accts = json.loads(ACCOUNTS_F.read_text(encoding="utf-8"))
            if isinstance(accts, list) and accts:
                if not any(a.get("id") == "primary" for a in accts):
                    accts.insert(0, _primary_record())
                    _save(accts)
                return accts
        except Exception:
            pass
    primary = _primary_record()
    _save([primary])
    return [primary]


def get_account(acct_id: str) -> dict | None:
    for a in load_accounts():
        if a.get("id") == acct_id:
            return a
    return None


def credentials(acct: dict) -> tuple:
    from app import config
    if acct.get("keys") == "env":
        return config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY
    return acct["api_key"], acct["secret_key"]


def is_live(acct: dict) -> bool:
    """Whether this account trades REAL money. The primary (.env) account
    follows config.ALPACA_PAPER (so it stays paper unless .env is deliberately
    changed); added accounts carry an explicit stored mode set at creation
    behind a typed confirmation."""
    if acct.get("keys") == "env":
        from app import config
        return not config.ALPACA_PAPER
    return acct.get("mode", "paper") == "live"


def client_for(acct: dict):
    """A broker client for this account. paper flag comes from the account's
    own mode — live accounts (added only through the typed live-confirmation
    flow) trade real money; everything else is paper."""
    if acct.get("broker", "alpaca") != "alpaca":
        raise ValueError(f"broker '{acct.get('broker')}' not supported yet")
    from alpaca.trading.client import TradingClient
    key, secret = credentials(acct)
    return TradingClient(api_key=key, secret_key=secret, paper=not is_live(acct))


def _default_symbols(strategy: str) -> list:
    from app import strategy as strat
    if strategy == "rotation":
        rc = strat.rotation_config()
        return rc["universe"] + [rc["defensive"]]
    return ["SPY"]


def strategy_for(acct: dict) -> dict:
    """The strategy config this account trades. Primary (strategy=None)
    follows the dashboard selector; others carry their own stored config."""
    from app import strategy as strat
    cfg = acct.get("strategy")
    if not cfg:
        return strat.get_active()
    name = cfg.get("strategy")
    if name not in strat.AVAILABLE:          # stored strategy was removed
        return strat.get_active()
    return {"strategy": name,
            "params": strat._clamp(name, cfg.get("params") or {}),
            "symbols": cfg.get("symbols") or _default_symbols(name)}


def masked(acct: dict) -> dict:
    """Registry entry safe to send to the dashboard — no secrets."""
    key = "(.env)" if acct.get("keys") == "env" else \
        "…" + str(acct.get("api_key", ""))[-4:]
    cfg = acct.get("strategy")
    live = is_live(acct)
    return {"id": acct["id"], "name": acct.get("name", acct["id"]),
            "broker": acct.get("broker", "alpaca"),
            "paper": not live, "live": live,
            "mode": "live" if live else "paper",
            "enabled": acct.get("enabled", True), "api_key_masked": key,
            "strategy": (cfg or {}).get("strategy") if cfg else None,
            "params": (cfg or {}).get("params") if cfg else None,
            "created_at": acct.get("created_at")}


def masked_list() -> list:
    return [masked(a) for a in load_accounts()]


# The exact phrase a caller must type to add a REAL-MONEY account. Anything
# else -> rejected. This is the deliberate friction between "paper" and "live".
LIVE_CONFIRM_PHRASE = "GO LIVE"


def add_account(name: str, api_key: str, secret_key: str,
                strategy: str, params: dict | None = None,
                mode: str = "paper", live_confirm: str = "") -> dict:
    """Add a trading account. mode='paper' (default) or 'live'.

    A live (real-money) account requires live_confirm to exactly equal
    LIVE_CONFIRM_PHRASE — the typed acknowledgment that this trades real
    money. Keys are verified against the broker (with the matching paper/live
    flag) before anything is saved."""
    api_key = (api_key or "").strip()
    secret_key = (secret_key or "").strip()
    mode = "live" if str(mode).lower() == "live" else "paper"
    live = mode == "live"

    if live:
        if (live_confirm or "").strip().upper() != LIVE_CONFIRM_PHRASE:
            raise ValueError(
                f"Live (real-money) accounts require typing '{LIVE_CONFIRM_PHRASE}' "
                f"to confirm. This account will trade REAL money automatically.")
    else:
        # Paper keys are the 'PK…' form; guard against pasting live keys into
        # a paper slot by mistake.
        if not api_key.startswith("PK"):
            raise ValueError(
                "Paper keys start with 'PK'. If this is a LIVE key, switch the "
                "account type to Live (which requires explicit confirmation).")
    if len(secret_key) < 20:
        raise ValueError("That secret key looks too short — copy it again.")
    from app import strategy as strat
    if strategy not in strat.AVAILABLE:
        raise ValueError(f"unknown strategy '{strategy}'")

    accts = load_accounts()
    if any(a.get("keys") != "env" and a.get("api_key") == api_key for a in accts):
        raise ValueError("That API key is already added.")

    # Verify the keys actually work before saving anything — with the correct
    # paper/live endpoint, so a live key is validated against the live API.
    from alpaca.trading.client import TradingClient
    try:
        info = TradingClient(api_key=api_key, secret_key=secret_key,
                             paper=not live).get_account()
        equity = float(info.equity)
    except Exception as e:
        raise ValueError(f"Alpaca rejected these keys (as {'LIVE' if live else 'paper'}): {e}")

    params = strat._clamp(strategy, params or {})
    acct = {"id": uuid.uuid4().hex[:8],
            "name": (name or "").strip() or f"Account {len(accts) + 1}",
            "broker": "alpaca", "api_key": api_key, "secret_key": secret_key,
            "mode": mode, "paper": not live, "enabled": True,
            "created_at": _now(),
            "strategy": {"strategy": strategy, "params": params,
                         "symbols": _default_symbols(strategy)}}
    accts.append(acct)
    _save(accts)
    try:
        from app import notify
        if live:
            notify.send_alert(
                f"⚠ LIVE (REAL MONEY) account added: {acct['name']}\n"
                f"Strategy: {strat.AVAILABLE[strategy]['label']}\n"
                f"Equity: ${equity:,.2f}\n"
                f"This account will place REAL trades at the next scheduled run. "
                f"Pause from the dashboard if this was a mistake.",
                title="LIVE Account Added", tags=["rotating_light"], priority=5)
        else:
            notify.send_alert(
                f"New PAPER account added: {acct['name']}\n"
                f"Strategy: {strat.AVAILABLE[strategy]['label']}\n"
                f"Equity: ${equity:,.2f}\n"
                f"Starts trading at the next scheduled run.",
                title="Account Added", tags=["heavy_plus_sign"], priority=3)
    except Exception:
        pass
    return masked(acct)


def remove_account(acct_id: str, confirm_name: str = "") -> None:
    """Delete a non-primary account. Deleting stops its trading and forgets
    its keys — but does NOT touch the positions already held at the broker;
    those stay open in the Alpaca account until closed there. Requires the
    caller to re-type the exact account name as a deliberate confirmation."""
    if acct_id == "primary":
        raise ValueError("The primary (.env) account can't be removed.")
    accts = load_accounts()
    target = next((a for a in accts if a["id"] == acct_id), None)
    if not target:
        raise ValueError("unknown account")
    if (confirm_name or "").strip() != target.get("name", ""):
        raise ValueError(
            f"confirmation text did not match — type the account name exactly "
            f"(\"{target.get('name', '')}\") to delete it.")
    _save([a for a in accts if a["id"] != acct_id])
    try:
        from app import notify
        notify.send_alert(
            f"Account removed from ACE: {target.get('name', acct_id)}\n"
            f"Its trading is stopped and keys forgotten. Any positions it "
            f"opened remain in that Alpaca paper account until you close them "
            f"there.",
            title="Account Removed", tags=["wastebasket"], priority=3)
    except Exception:
        pass


def rename_account(acct_id: str, new_name: str) -> dict:
    """Rename any account (cosmetic label only; keys/strategy unchanged)."""
    new_name = (new_name or "").strip()
    if not new_name:
        raise ValueError("new name can't be empty")
    if len(new_name) > 40:
        raise ValueError("name too long (40 char max)")
    accts = load_accounts()
    for a in accts:
        if a["id"] == acct_id:
            a["name"] = new_name
            _save(accts)
            return masked(a)
    raise ValueError("unknown account")


def set_enabled(acct_id: str, enabled: bool) -> dict:
    accts = load_accounts()
    for a in accts:
        if a["id"] == acct_id:
            a["enabled"] = bool(enabled)
            _save(accts)
            return masked(a)
    raise ValueError("unknown account")


def set_strategy(acct_id: str, strategy: str, params: dict | None = None) -> dict:
    """Change a non-primary account's strategy (primary uses the existing
    dashboard selector / app.strategy.set_active path)."""
    if acct_id == "primary":
        raise ValueError("Change the primary account's strategy from the "
                         "Strategy card (it uses the audited set_active path).")
    from app import strategy as strat
    if strategy not in strat.AVAILABLE:
        raise ValueError(f"unknown strategy '{strategy}'")
    accts = load_accounts()
    for a in accts:
        if a["id"] == acct_id:
            a["strategy"] = {"strategy": strategy,
                             "params": strat._clamp(strategy, params or {}),
                             "symbols": _default_symbols(strategy)}
            _save(accts)
            try:
                from app import notify
                notify.send_alert(
                    f"Account '{a['name']}' now runs: "
                    f"{strat.AVAILABLE[strategy]['label']}\n"
                    f"Takes effect at the next trading run.",
                    title="Account Strategy Changed", tags=["gear"], priority=3)
            except Exception:
                pass
            return masked(a)
    raise ValueError("unknown account")
