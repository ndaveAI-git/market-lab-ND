"""SQLite storage for 1-minute live snapshots, paper trades journal, and settings."""
import json
import sqlite3
import threading
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "options_lab.db"
_LOCK = threading.Lock()

DEFAULT_SETTINGS = {
    "starting_capital": 500000.0,
    "auto_buy": False,
    "score_threshold": 75,
    "default_lots": 1,
    "max_trades_per_day": 4,
    "max_daily_loss": 10000.0,
    "sl_pct": 12.0,
    "target1_pct": 15.0,
    "target2_pct": 25.0,
    "trailing_be_pct": 10.0,
    "cooldown_mins": 12,
    "brokerage_per_order": 20.0,
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "custom_stocks": [],
    "custom_macro": [],
}


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with _LOCK:
        c = _conn()
        try:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    day TEXT NOT NULL,
                    hhmm TEXT NOT NULL,
                    index_name TEXT NOT NULL,
                    spot REAL,
                    vix REAL,
                    pcr_oi REAL,
                    max_pain REAL,
                    net_gex_cr REAL,
                    zero_gamma_flip REAL,
                    score REAL,
                    verdict TEXT,
                    expiry TEXT,
                    payload_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_snap_day_idx ON snapshots(day, index_name, ts);

                CREATE TABLE IF NOT EXISTS paper_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    day TEXT NOT NULL,
                    index_name TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    token TEXT,
                    exchange TEXT,
                    opt_type TEXT NOT NULL,
                    strike REAL NOT NULL,
                    expiry TEXT,
                    lots INTEGER NOT NULL,
                    qty INTEGER NOT NULL,
                    entry_ts INTEGER NOT NULL,
                    entry_time TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    entry_fill_type TEXT NOT NULL,
                    sl_price REAL NOT NULL,
                    initial_sl REAL NOT NULL,
                    target1_price REAL NOT NULL,
                    target2_price REAL NOT NULL,
                    be_shifted INTEGER DEFAULT 0,
                    exit_ts INTEGER,
                    exit_time TEXT,
                    exit_price REAL,
                    exit_reason TEXT,
                    gross_pnl REAL DEFAULT 0,
                    total_charges REAL DEFAULT 0,
                    net_pnl REAL DEFAULT 0,
                    charges_json TEXT,
                    source TEXT DEFAULT 'MANUAL',
                    status TEXT DEFAULT 'OPEN',
                    entry_score REAL,
                    entry_reason TEXT,
                    entry_snapshot_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_trades_day ON paper_trades(day, status);

                CREATE TABLE IF NOT EXISTS settings (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                """
            )
            for k, v in DEFAULT_SETTINGS.items():
                c.execute("INSERT OR IGNORE INTO settings(k, v) VALUES (?, ?)", (k, json.dumps(v)))
            c.commit()
        finally:
            c.close()


def get_settings() -> dict:
    init_db()
    with _LOCK:
        c = _conn()
        try:
            out = dict(DEFAULT_SETTINGS)
            for row in c.execute("SELECT k, v FROM settings"):
                try:
                    out[row["k"]] = json.loads(row["v"])
                except Exception:
                    out[row["k"]] = row["v"]
            return out
        finally:
            c.close()


_NUMERIC_BOUNDS = {
    "starting_capital": (float, 10000.0, 100000000.0),
    "score_threshold": (float, 50.0, 98.0),
    "default_lots": (int, 1, 50),
    "max_trades_per_day": (int, 1, 30),
    "max_daily_loss": (float, 500.0, 500000.0),
    "sl_pct": (float, 2.0, 60.0),
    "target1_pct": (float, 3.0, 150.0),
    "target2_pct": (float, 5.0, 300.0),
    "trailing_be_pct": (float, 2.0, 100.0),
    "cooldown_mins": (int, 0, 120),
    "brokerage_per_order": (float, 0.0, 200.0),
}


def _sanitize_setting(k: str, v):
    if k in _NUMERIC_BOUNDS:
        typ, lo, hi = _NUMERIC_BOUNDS[k]
        try:
            val = typ(float(v)) if typ is int else typ(v)
        except (TypeError, ValueError):
            return None
        return max(lo, min(hi, val))
    if k == "auto_buy":
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on")
        return bool(v)
    if k in ("custom_stocks", "custom_macro"):
        return v if isinstance(v, list) else None
    if k in ("telegram_bot_token", "telegram_chat_id"):
        return str(v or "").strip()
    return None


def update_settings(updates: dict) -> dict:
    init_db()
    allowed = set(DEFAULT_SETTINGS.keys())
    with _LOCK:
        c = _conn()
        try:
            for k, v in (updates or {}).items():
                if k in allowed:
                    clean_v = _sanitize_setting(k, v)
                    if clean_v is not None:
                        c.execute("INSERT OR REPLACE INTO settings(k, v) VALUES (?, ?)", (k, json.dumps(clean_v)))
            c.commit()
        finally:
            c.close()
    return get_settings()


def save_snapshot(index_name: str, day: str, hhmm: str, data: dict):
    init_db()
    with _LOCK:
        c = _conn()
        try:
            c.execute(
                """INSERT INTO snapshots
                (ts, day, hhmm, index_name, spot, vix, pcr_oi, max_pain, net_gex_cr, zero_gamma_flip, score, verdict, expiry, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    int(time.time()),
                    day,
                    hhmm,
                    index_name,
                    data.get("spot"),
                    data.get("vix"),
                    data.get("metrics", {}).get("pcr_oi"),
                    data.get("metrics", {}).get("max_pain"),
                    data.get("metrics", {}).get("net_gex_cr"),
                    data.get("metrics", {}).get("zero_gamma_flip"),
                    data.get("confluence", {}).get("score"),
                    data.get("confluence", {}).get("verdict"),
                    data.get("expiry"),
                    json.dumps({
                        "spot": data.get("spot"),
                        "vix": data.get("vix"),
                        "metrics": data.get("metrics"),
                        "confluence": data.get("confluence"),
                        "best_strike": data.get("best_strike"),
                        "chain": data.get("chain"),
                    }),
                ),
            )
            c.commit()
        finally:
            c.close()


def list_replay_dates(index_name: str = "NIFTY") -> list:
    init_db()
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute(
                "SELECT day, COUNT(*) as cnt FROM snapshots WHERE index_name=? GROUP BY day ORDER BY day DESC LIMIT 60",
                (index_name.upper(),),
            ).fetchall()
            return [{"day": r["day"], "count": r["cnt"]} for r in rows]
        finally:
            c.close()


def get_replay_day(day: str, index_name: str = "NIFTY") -> list:
    init_db()
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute(
                "SELECT ts, hhmm, spot, vix, pcr_oi, max_pain, net_gex_cr, zero_gamma_flip, score, verdict, expiry, payload_json "
                "FROM snapshots WHERE day=? AND index_name=? ORDER BY ts ASC",
                (day, index_name.upper()),
            ).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                try:
                    item["payload"] = json.loads(item.pop("payload_json") or "{}")
                except Exception:
                    item["payload"] = {}
                out.append(item)
            return out
        finally:
            c.close()


def db_size_mb() -> float:
    try:
        if DB_PATH.exists():
            return round(DB_PATH.stat().st_size / (1024.0 * 1024.0), 2)
    except Exception:
        pass
    return 0.0
