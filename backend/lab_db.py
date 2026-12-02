"""
Persistencia SQLite para ShieldOrder Live Lab & Quantitative Benchmark:
- Almacena órdenes A/B reales ("Shadow Orders") ejecutadas contra Alpaca Paper Trading
  comparando en vivo Limit Order Estándar vs ShieldOrder (capital ahorrado, toxicidad, volumen preservado, SHA-256).
- Almacena corridas del Backtest Masivo Histórico con datos reales de mercado y sus métricas agregadas
  para auditoría y exportación a CSV/JSON (futuro Whitepaper B2B).
"""

from __future__ import annotations
import csv
import io
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "shieldorder_lab.db"
CREDS_PATH = DATA_DIR / "alpaca_creds.json"


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS shadow_orders (
                order_id TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                limit_price REAL NOT NULL,
                protection_mode TEXT NOT NULL,
                preset TEXT NOT NULL,
                rules_json TEXT NOT NULL,
                status TEXT NOT NULL,
                status_note TEXT,
                alpaca_order_id TEXT,
                alpaca_order_status TEXT,
                std_touched INTEGER DEFAULT 0,
                std_fill_price REAL,
                std_fill_time INTEGER,
                smart_fill_price REAL,
                smart_filled_qty REAL DEFAULT 0,
                tranches_json TEXT DEFAULT '[]',
                trailing_extreme_price REAL,
                last_market_price REAL,
                last_spread_bps REAL,
                toxicity_at_touch REAL,
                triggered_flags_json TEXT DEFAULT '[]',
                capital_saved_usd REAL DEFAULT 0,
                value_added_pct REAL DEFAULT 0,
                broker_volume_preserved_pct REAL DEFAULT 100,
                audit_receipt_json TEXT
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS benchmark_runs (
                run_id TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL,
                universe_size INTEGER NOT NULL,
                total_orders_tested INTEGER NOT NULL,
                total_touches INTEGER NOT NULL,
                toxic_events_detected INTEGER NOT NULL,
                summary_json TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS benchmark_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                sector TEXT NOT NULL,
                entry_date TEXT NOT NULL,
                touch_date TEXT NOT NULL,
                discount_pct REAL NOT NULL,
                limit_price REAL NOT NULL,
                toxicity_score REAL NOT NULL,
                is_toxic INTEGER NOT NULL,
                std_fill_price REAL NOT NULL,
                std_ret_5d_pct REAL NOT NULL,
                std_ret_10d_pct REAL NOT NULL,
                std_ret_20d_pct REAL NOT NULL,
                std_max_dd_pct REAL NOT NULL,
                inv_saved_usd REAL NOT NULL,
                tranche_fill_price REAL,
                tranche_ret_10d_pct REAL,
                tranche_ret_20d_pct REAL,
                tranche_max_dd_pct REAL,
                tranche_saved_usd REAL NOT NULL,
                tranche_vol_preserved_pct REAL NOT NULL,
                trail_fill_price REAL,
                trail_ret_10d_pct REAL,
                trail_ret_20d_pct REAL,
                trail_max_dd_pct REAL,
                trail_saved_usd REAL NOT NULL,
                trail_vol_preserved_pct REAL NOT NULL,
                flags_text TEXT,
                FOREIGN KEY(run_id) REFERENCES benchmark_runs(run_id)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS forward_sessions (
                session_id TEXT PRIMARY KEY,
                session_date TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                protection_mode TEXT NOT NULL,
                discount_pct REAL NOT NULL,
                notional_usd REAL NOT NULL,
                universe_json TEXT NOT NULL,
                orders_created INTEGER DEFAULT 0,
                status TEXT DEFAULT 'ACTIVE',
                notes TEXT
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS forward_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                enabled INTEGER DEFAULT 0,
                auto_seed_daily INTEGER DEFAULT 1,
                poll_interval_sec INTEGER DEFAULT 60,
                discount_pct REAL DEFAULT 1.8,
                notional_usd REAL DEFAULT 2000.0,
                protection_mode TEXT DEFAULT 'ADAPTIVE_AUTO',
                tickers_json TEXT NOT NULL,
                last_poll_at INTEGER,
                last_seed_date TEXT,
                updated_at INTEGER NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS working_orders (
                order_id TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL,
                payload_json TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS user_portfolio_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                updated_at INTEGER NOT NULL,
                payload_json TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS compliance_receipts (
                receipt_id TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL,
                payload_json TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS suite_benchmarks (
                run_id TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL,
                summary_json TEXT NOT NULL
            )
            """
        )
        # Migración segura de columnas opcionales en shadow_orders
        existing_cols = {row[1] for row in cur.execute("PRAGMA table_info(shadow_orders)").fetchall()}
        if "session_id" not in existing_cols:
            cur.execute("ALTER TABLE shadow_orders ADD COLUMN session_id TEXT")
        if "execution_zone" not in existing_cols:
            cur.execute("ALTER TABLE shadow_orders ADD COLUMN execution_zone TEXT DEFAULT 'PENDING'")
        if "earnings_active" not in existing_cols:
            cur.execute("ALTER TABLE shadow_orders ADD COLUMN earnings_active INTEGER DEFAULT 0")
        conn.commit()
    finally:
        conn.close()


init_db()


# --- Gestión local segura de credenciales Alpaca Paper (nunca se sube a Git) ---

def save_alpaca_credentials(api_key: str, api_secret: str, paper: bool = True) -> None:
    payload = {
        "api_key": api_key.strip(),
        "api_secret": api_secret.strip(),
        "paper": bool(paper),
        "saved_at": int(time.time()),
    }
    CREDS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_alpaca_credentials() -> Optional[Dict[str, Any]]:
    env_key = os.environ.get("ALPACA_API_KEY") or os.environ.get("APCA_API_KEY_ID")
    env_sec = os.environ.get("ALPACA_API_SECRET") or os.environ.get("APCA_API_SECRET_KEY")
    if env_key and env_sec:
        return {"api_key": env_key.strip(), "api_secret": env_sec.strip(), "paper": True, "source": "env"}
    if CREDS_PATH.exists():
        try:
            data = json.loads(CREDS_PATH.read_text(encoding="utf-8"))
            if data.get("api_key") and data.get("api_secret"):
                data["source"] = "local_file"
                return data
        except Exception:
            return None
    return None


def clear_alpaca_credentials() -> None:
    if CREDS_PATH.exists():
        CREDS_PATH.unlink()


# --- Shadow Orders (Experimentos A/B en Vivo contra Alpaca Paper) ---

def upsert_shadow_order(order: Dict[str, Any]) -> None:
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT OR REPLACE INTO shadow_orders (
                order_id, created_at, updated_at, symbol, side, quantity, limit_price,
                protection_mode, preset, rules_json, status, status_note,
                alpaca_order_id, alpaca_order_status,
                std_touched, std_fill_price, std_fill_time,
                smart_fill_price, smart_filled_qty, tranches_json, trailing_extreme_price,
                last_market_price, last_spread_bps, toxicity_at_touch, triggered_flags_json,
                capital_saved_usd, value_added_pct, broker_volume_preserved_pct, audit_receipt_json,
                session_id, execution_zone, earnings_active
            ) VALUES (
                :order_id, :created_at, :updated_at, :symbol, :side, :quantity, :limit_price,
                :protection_mode, :preset, :rules_json, :status, :status_note,
                :alpaca_order_id, :alpaca_order_status,
                :std_touched, :std_fill_price, :std_fill_time,
                :smart_fill_price, :smart_filled_qty, :tranches_json, :trailing_extreme_price,
                :last_market_price, :last_spread_bps, :toxicity_at_touch, :triggered_flags_json,
                :capital_saved_usd, :value_added_pct, :broker_volume_preserved_pct, :audit_receipt_json,
                :session_id, :execution_zone, :earnings_active
            )
            """,
            {
                "order_id": order["order_id"],
                "created_at": order["created_at"],
                "updated_at": order.get("updated_at", int(time.time())),
                "symbol": order["symbol"],
                "side": order["side"],
                "quantity": float(order["quantity"]),
                "limit_price": float(order["limit_price"]),
                "protection_mode": order["protection_mode"],
                "preset": order["preset"],
                "rules_json": json.dumps(order.get("rules", {})),
                "status": order["status"],
                "status_note": order.get("status_note", ""),
                "alpaca_order_id": order.get("alpaca_order_id"),
                "alpaca_order_status": order.get("alpaca_order_status"),
                "std_touched": 1 if order.get("std_touched") else 0,
                "std_fill_price": order.get("std_fill_price"),
                "std_fill_time": order.get("std_fill_time"),
                "smart_fill_price": order.get("smart_fill_price"),
                "smart_filled_qty": float(order.get("smart_filled_qty", 0.0)),
                "tranches_json": json.dumps(order.get("tranches", [])),
                "trailing_extreme_price": order.get("trailing_extreme_price"),
                "last_market_price": order.get("last_market_price"),
                "last_spread_bps": order.get("last_spread_bps"),
                "toxicity_at_touch": order.get("toxicity_at_touch"),
                "triggered_flags_json": json.dumps(order.get("triggered_flags", [])),
                "capital_saved_usd": float(order.get("capital_saved_usd", 0.0)),
                "value_added_pct": float(order.get("value_added_pct", 0.0)),
                "broker_volume_preserved_pct": float(order.get("broker_volume_preserved_pct", 100.0)),
                "audit_receipt_json": json.dumps(order["audit_receipt"]) if order.get("audit_receipt") else None,
                "session_id": order.get("session_id"),
                "execution_zone": order.get("execution_zone") or "PENDING",
                "earnings_active": 1 if order.get("earnings_active") else 0,
            },
        )
        conn.commit()
    finally:
        conn.close()


def _row_to_shadow_order(row: sqlite3.Row) -> Dict[str, Any]:
    keys = row.keys()
    return {
        "order_id": row["order_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "symbol": row["symbol"],
        "side": row["side"],
        "quantity": row["quantity"],
        "limit_price": row["limit_price"],
        "protection_mode": row["protection_mode"],
        "preset": row["preset"],
        "rules": json.loads(row["rules_json"] or "{}"),
        "status": row["status"],
        "status_note": row["status_note"] or "",
        "alpaca_order_id": row["alpaca_order_id"],
        "alpaca_order_status": row["alpaca_order_status"],
        "std_touched": bool(row["std_touched"]),
        "std_fill_price": row["std_fill_price"],
        "std_fill_time": row["std_fill_time"],
        "smart_fill_price": row["smart_fill_price"],
        "smart_filled_qty": row["smart_filled_qty"],
        "tranches": json.loads(row["tranches_json"] or "[]"),
        "trailing_extreme_price": row["trailing_extreme_price"],
        "last_market_price": row["last_market_price"],
        "last_spread_bps": row["last_spread_bps"],
        "toxicity_at_touch": row["toxicity_at_touch"],
        "triggered_flags": json.loads(row["triggered_flags_json"] or "[]"),
        "capital_saved_usd": round(float(row["capital_saved_usd"] or 0.0), 2),
        "value_added_pct": round(float(row["value_added_pct"] or 0.0), 2),
        "broker_volume_preserved_pct": round(float(row["broker_volume_preserved_pct"] or 100.0), 1),
        "audit_receipt": json.loads(row["audit_receipt_json"]) if row["audit_receipt_json"] else None,
        "session_id": row["session_id"] if "session_id" in keys else None,
        "execution_zone": (row["execution_zone"] or "PENDING") if "execution_zone" in keys else "PENDING",
        "earnings_active": bool(row["earnings_active"]) if "earnings_active" in keys else False,
    }


def list_shadow_orders(limit: int = 100) -> List[Dict[str, Any]]:
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM shadow_orders ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [_row_to_shadow_order(r) for r in rows]
    finally:
        conn.close()


def delete_shadow_order(order_id: str) -> None:
    conn = _get_conn()
    try:
        conn.execute("DELETE FROM shadow_orders WHERE order_id = ?", (order_id,))
        conn.commit()
    finally:
        conn.close()


def get_shadow_orders_summary() -> Dict[str, Any]:
    orders = list_shadow_orders(limit=500)
    total = len(orders)
    touched = [o for o in orders if o["std_touched"]]
    protected = [
        o for o in orders
        if o["status"] in (
            "BLOCKED_BY_SHIELD",
            "EXECUTED_SMART_TRANCHES",
            "EXECUTED_TRAILING_FLOOR",
            "PAUSED_CONFIRMATION",
            "TRANCHES_ACTIVE",
            "TRAILING_ACTIVE",
        )
    ]
    executed_alpaca = [
        o for o in orders
        if o.get("alpaca_order_id") or any(t.get("alpaca_order_id") for t in (o.get("tranches") or []))
    ]
    tranches_sent = sum(len(o.get("tranches") or []) for o in orders)
    z1 = sum(1 for o in touched if o.get("execution_zone") == "ZONE_1_SAFE")
    z2 = sum(1 for o in touched if o.get("execution_zone") == "ZONE_2_TRAILING_FLOOR")
    z3 = sum(1 for o in touched if o.get("execution_zone") == "ZONE_3_METRIC_TRANCHES")
    spreads = [float(o["last_spread_bps"]) for o in touched if o.get("last_spread_bps") is not None]
    avg_spread_bps = round(sum(spreads) / len(spreads), 1) if spreads else None
    total_saved = round(sum(o["capital_saved_usd"] for o in touched), 2)
    avg_vol_preserved = (
        round(sum(o["broker_volume_preserved_pct"] for o in touched) / len(touched), 1)
        if touched
        else 100.0
    )
    return {
        "total_shadow_orders": total,
        "monitoring_count": sum(
            1 for o in orders
            if o["status"] in ("WORKING_MONITORING", "ARMED_SHIELD", "TRAILING_ACTIVE", "TRANCHES_ACTIVE")
        ),
        "touched_count": len(touched),
        "protected_events_count": len(protected),
        "alpaca_orders_routed": len(executed_alpaca),
        "tranches_executed_total": tranches_sent,
        "zone_breakdown": {"zone_1_safe": z1, "zone_2_trailing": z2, "zone_3_tranches": z3},
        "avg_spread_bps": avg_spread_bps,
        "total_capital_saved_usd": total_saved,
        "avg_broker_volume_preserved_pct": avg_vol_preserved,
    }


DEFAULT_FORWARD_TICKERS = [
    "NVDA", "TSLA", "AAPL", "MSFT", "META", "AMZN",
    "AMD", "ASML", "GOOGL", "SMCI", "INTC", "NFLX",
    "JPM", "COIN", "PLTR",
]


def get_forward_config() -> Dict[str, Any]:
    conn = _get_conn()
    try:
        row = conn.execute("SELECT * FROM forward_config WHERE id = 1").fetchone()
        if not row:
            cfg = {
                "enabled": False,
                "auto_seed_daily": True,
                "poll_interval_sec": 60,
                "discount_pct": 1.8,
                "notional_usd": 2000.0,
                "protection_mode": "ADAPTIVE_AUTO",
                "tickers": list(DEFAULT_FORWARD_TICKERS),
                "last_poll_at": None,
                "last_seed_date": None,
                "updated_at": int(time.time()),
            }
            save_forward_config(cfg)
            return cfg
        return {
            "enabled": bool(row["enabled"]),
            "auto_seed_daily": bool(row["auto_seed_daily"]),
            "poll_interval_sec": int(row["poll_interval_sec"]),
            "discount_pct": float(row["discount_pct"]),
            "notional_usd": float(row["notional_usd"]),
            "protection_mode": row["protection_mode"],
            "tickers": json.loads(row["tickers_json"] or "[]") or list(DEFAULT_FORWARD_TICKERS),
            "last_poll_at": row["last_poll_at"],
            "last_seed_date": row["last_seed_date"],
            "updated_at": row["updated_at"],
        }
    finally:
        conn.close()


def save_forward_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    conn = _get_conn()
    now_ts = int(time.time())
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO forward_config (
                id, enabled, auto_seed_daily, poll_interval_sec, discount_pct,
                notional_usd, protection_mode, tickers_json,
                last_poll_at, last_seed_date, updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                1 if cfg.get("enabled") else 0,
                1 if cfg.get("auto_seed_daily", True) else 0,
                max(15, min(900, int(cfg.get("poll_interval_sec", 60)))),
                max(0.2, min(15.0, float(cfg.get("discount_pct", 1.8)))),
                max(250.0, min(25000.0, float(cfg.get("notional_usd", 2000.0)))),
                str(cfg.get("protection_mode", "ADAPTIVE_AUTO")),
                json.dumps(cfg.get("tickers") or list(DEFAULT_FORWARD_TICKERS)),
                cfg.get("last_poll_at"),
                cfg.get("last_seed_date"),
                now_ts,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return get_forward_config()


def save_forward_session(session: Dict[str, Any]) -> None:
    conn = _get_conn()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO forward_sessions (
                session_id, session_date, created_at, protection_mode,
                discount_pct, notional_usd, universe_json, orders_created, status, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session["session_id"],
                session["session_date"],
                int(session.get("created_at", int(time.time()))),
                session.get("protection_mode", "ADAPTIVE_AUTO"),
                float(session.get("discount_pct", 1.8)),
                float(session.get("notional_usd", 2000.0)),
                json.dumps(session.get("universe", [])),
                int(session.get("orders_created", 0)),
                session.get("status", "ACTIVE"),
                session.get("notes", ""),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def list_forward_sessions(limit: int = 30) -> List[Dict[str, Any]]:
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM forward_sessions ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "session_id": r["session_id"],
                "session_date": r["session_date"],
                "created_at": r["created_at"],
                "protection_mode": r["protection_mode"],
                "discount_pct": r["discount_pct"],
                "notional_usd": r["notional_usd"],
                "universe": json.loads(r["universe_json"] or "[]"),
                "orders_created": r["orders_created"],
                "status": r["status"],
                "notes": r["notes"] or "",
            }
            for r in rows
        ]
    finally:
        conn.close()


def export_shadow_orders_csv() -> str:
    orders = list_shadow_orders(limit=1000)
    buf = io.StringIO()
    fields = [
        "order_id", "session_id", "created_at_utc", "symbol", "side", "quantity",
        "limit_price", "protection_mode", "execution_zone", "earnings_active",
        "status", "std_touched", "std_fill_price", "smart_fill_price",
        "smart_filled_qty", "tranches_count", "tranches_detail",
        "last_market_price", "last_spread_bps", "toxicity_at_touch",
        "capital_saved_usd", "value_added_pct", "broker_volume_preserved_pct",
        "alpaca_order_id", "alpaca_order_status", "receipt_id", "deterministic_sha256",
        "status_note",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for o in orders:
        rec = o.get("audit_receipt") or {}
        trs = o.get("tranches") or []
        tr_txt = " | ".join(
            f"T{t.get('tranche')}({t.get('pct')}%): {t.get('qty')}@${t.get('price')} [{t.get('alpaca_order_id') or 'shadow'}]"
            for t in trs
        )
        writer.writerow({
            "order_id": o["order_id"],
            "session_id": o.get("session_id") or "",
            "created_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(o["created_at"])),
            "symbol": o["symbol"],
            "side": o["side"],
            "quantity": o["quantity"],
            "limit_price": o["limit_price"],
            "protection_mode": o["protection_mode"],
            "execution_zone": o.get("execution_zone") or "PENDING",
            "earnings_active": int(bool(o.get("earnings_active"))),
            "status": o["status"],
            "std_touched": int(bool(o.get("std_touched"))),
            "std_fill_price": o.get("std_fill_price") if o.get("std_fill_price") is not None else "",
            "smart_fill_price": o.get("smart_fill_price") if o.get("smart_fill_price") is not None else "",
            "smart_filled_qty": o.get("smart_filled_qty", 0.0),
            "tranches_count": len(trs),
            "tranches_detail": tr_txt,
            "last_market_price": o.get("last_market_price") if o.get("last_market_price") is not None else "",
            "last_spread_bps": o.get("last_spread_bps") if o.get("last_spread_bps") is not None else "",
            "toxicity_at_touch": o.get("toxicity_at_touch") if o.get("toxicity_at_touch") is not None else "",
            "capital_saved_usd": o.get("capital_saved_usd", 0.0),
            "value_added_pct": o.get("value_added_pct", 0.0),
            "broker_volume_preserved_pct": o.get("broker_volume_preserved_pct", 100.0),
            "alpaca_order_id": o.get("alpaca_order_id") or "",
            "alpaca_order_status": o.get("alpaca_order_status") or "",
            "receipt_id": rec.get("receipt_id") or "",
            "deterministic_sha256": rec.get("deterministic_sha256") or "",
            "status_note": o.get("status_note") or "",
        })
    return buf.getvalue()


# --- Benchmark Masivo Histórico ---

def save_benchmark_run(run_id: str, summary: Dict[str, Any], trades: List[Dict[str, Any]]) -> None:
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT OR REPLACE INTO benchmark_runs (
                run_id, created_at, universe_size, total_orders_tested,
                total_touches, toxic_events_detected, summary_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                int(time.time()),
                int(summary["universe_size"]),
                int(summary["total_orders_tested"]),
                int(summary["total_touches"]),
                int(summary["toxic_events_detected"]),
                json.dumps(summary),
            ),
        )
        cur.execute("DELETE FROM benchmark_trades WHERE run_id = ?", (run_id,))
        for t in trades:
            cur.execute(
                """
                INSERT INTO benchmark_trades (
                    run_id, symbol, sector, entry_date, touch_date, discount_pct, limit_price,
                    toxicity_score, is_toxic, std_fill_price,
                    std_ret_5d_pct, std_ret_10d_pct, std_ret_20d_pct, std_max_dd_pct,
                    inv_saved_usd,
                    tranche_fill_price, tranche_ret_10d_pct, tranche_ret_20d_pct, tranche_max_dd_pct,
                    tranche_saved_usd, tranche_vol_preserved_pct,
                    trail_fill_price, trail_ret_10d_pct, trail_ret_20d_pct, trail_max_dd_pct,
                    trail_saved_usd, trail_vol_preserved_pct, flags_text
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?,
                    ?, ?, ?, ?,
                    ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?
                )
                """,
                (
                    run_id,
                    t["symbol"],
                    t["sector"],
                    t["entry_date"],
                    t["touch_date"],
                    t["discount_pct"],
                    t["limit_price"],
                    t["toxicity_score"],
                    1 if t["is_toxic"] else 0,
                    t["std_fill_price"],
                    t["std_ret_5d_pct"],
                    t["std_ret_10d_pct"],
                    t["std_ret_20d_pct"],
                    t["std_max_dd_pct"],
                    t["inv_saved_usd"],
                    t.get("tranche_fill_price"),
                    t.get("tranche_ret_10d_pct"),
                    t.get("tranche_ret_20d_pct"),
                    t.get("tranche_max_dd_pct"),
                    t["tranche_saved_usd"],
                    t["tranche_vol_preserved_pct"],
                    t.get("trail_fill_price"),
                    t.get("trail_ret_10d_pct"),
                    t.get("trail_ret_20d_pct"),
                    t.get("trail_max_dd_pct"),
                    t["trail_saved_usd"],
                    t["trail_vol_preserved_pct"],
                    t.get("flags_text", ""),
                ),
            )
        conn.commit()
    finally:
        conn.close()

    # También guardar snapshot JSON legible en backend/data/latest_benchmark.json para el futuro Whitepaper
    (DATA_DIR / "latest_benchmark.json").write_text(
        json.dumps({"run_id": run_id, "summary": summary, "sample_trades": trades[:100]}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def get_latest_benchmark_run() -> Optional[Dict[str, Any]]:
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM benchmark_runs ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return {
            "run_id": row["run_id"],
            "created_at": row["created_at"],
            "summary": json.loads(row["summary_json"]),
        }
    finally:
        conn.close()


def export_latest_benchmark_csv() -> Optional[str]:
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT run_id FROM benchmark_runs ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        run_id = row["run_id"]
        rows = conn.execute(
            "SELECT * FROM benchmark_trades WHERE run_id = ? ORDER BY is_toxic DESC, inv_saved_usd DESC",
            (run_id,),
        ).fetchall()
        if not rows:
            return None
        buf = io.StringIO()
        keys = rows[0].keys()
        writer = csv.DictWriter(buf, fieldnames=keys)
        writer.writeheader()
        for r in rows:
            writer.writerow(dict(r))
        return buf.getvalue()
    finally:
        conn.close()


# --- Persistent Platform State (Working Orders, User Portfolio & MiFID II Compliance Receipts) ---

def upsert_working_order(order: Dict[str, Any]) -> None:
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO working_orders (order_id, created_at, payload_json) VALUES (?, ?, ?)",
            (order["order_id"], int(order.get("created_at", int(time.time()))), json.dumps(order)),
        )
        conn.commit()
    finally:
        conn.close()


def delete_working_order(order_id: str) -> None:
    conn = _get_conn()
    try:
        conn.execute("DELETE FROM working_orders WHERE order_id = ?", (order_id,))
        conn.commit()
    finally:
        conn.close()


def list_working_orders(limit: int = 100) -> List[Dict[str, Any]]:
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT payload_json FROM working_orders ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]
    finally:
        conn.close()


def save_user_portfolio_json(payload: Dict[str, Any]) -> None:
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO user_portfolio_state (id, updated_at, payload_json) VALUES (1, ?, ?)",
            (int(time.time()), json.dumps(payload)),
        )
        conn.commit()
    finally:
        conn.close()


def load_user_portfolio_json() -> Optional[Dict[str, Any]]:
    conn = _get_conn()
    try:
        row = conn.execute("SELECT payload_json FROM user_portfolio_state WHERE id = 1").fetchone()
        return json.loads(row["payload_json"]) if row else None
    finally:
        conn.close()


def upsert_compliance_receipt(receipt: Dict[str, Any]) -> None:
    rid = receipt.get("receipt_id")
    if not rid:
        return
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO compliance_receipts (receipt_id, created_at, payload_json) VALUES (?, ?, ?)",
            (rid, int(time.time()), json.dumps(receipt)),
        )
        conn.commit()
    finally:
        conn.close()


def list_compliance_receipts(limit: int = 50) -> List[Dict[str, Any]]:
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT payload_json FROM compliance_receipts ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]
    finally:
        conn.close()


def save_suite_benchmark(run_id: str, summary: Dict[str, Any]) -> None:
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO suite_benchmarks (run_id, created_at, summary_json) VALUES (?, ?, ?)",
            (run_id, int(time.time()), json.dumps(summary)),
        )
        conn.commit()
    finally:
        conn.close()


def get_latest_suite_benchmark() -> Optional[Dict[str, Any]]:
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT run_id, created_at, summary_json FROM suite_benchmarks ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return {
            "run_id": row["run_id"],
            "created_at": row["created_at"],
            "summary": json.loads(row["summary_json"]),
        }
    finally:
        conn.close()


