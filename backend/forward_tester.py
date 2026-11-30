"""
Motor de Forward Test Automatizado en Vivo (Alpaca Paper Trading · Track Record Out-of-Sample):
- Lanza automáticamente cestas diarias de órdenes límite A/B ("Shadow Orders") sobre acciones líquidas EE.UU.
  comparando en tiempo real Limit Estándar vs ShieldOrder v5.0 (3 Zonas: Flujo Sano / Suelo Dinámico / Tramos 30-35-35).
- Bucle Autopilot asíncrono en segundo plano:
  * Vigila el reloj oficial de NYSE/NASDAQ en Alpaca (`/v2/clock`).
  * Si `auto_seed_daily=True` y el mercado abre sin sesión registrada ese día, siembra la cesta diaria automáticamente.
  * Evalúa continuamente cotizaciones reales (Bid/Ask/Spread Alpaca) y ejecuta tramos reales 30/35/35 en Alpaca Paper.
- También ejecutable por CLI (`python forward_tester.py --seed | --poll | --status | --export-csv out.csv`)
  para programar tareas desatendidas en Windows Task Scheduler / cron.
"""

from __future__ import annotations
import argparse
import asyncio
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from alpaca_bridge import (
    create_shadow_order,
    evaluate_all_shadow_orders,
    fetch_alpaca_clock,
    fetch_alpaca_live_quote,
)
from lab_db import (
    DEFAULT_FORWARD_TICKERS,
    export_shadow_orders_csv,
    get_forward_config,
    get_shadow_orders_summary,
    list_forward_sessions,
    list_shadow_orders,
    load_alpaca_credentials,
    save_forward_config,
    save_forward_session,
)
from market_data import fetch_real_market_data


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


async def launch_daily_forward_session(
    tickers: Optional[List[str]] = None,
    discount_pct: float = 1.8,
    notional_usd: float = 2000.0,
    protection_mode: str = "ADAPTIVE_AUTO",
    force: bool = False,
) -> Dict[str, Any]:
    """
    Siembra una cesta de órdenes A/B reales en el Forward Test del día sobre acciones líquidas EE.UU.
    Calcula el tamaño automáticamente según `notional_usd` y evita duplicados activos en el mismo día.
    """
    creds = load_alpaca_credentials()
    cfg = get_forward_config()
    raw_tickers = tickers or cfg.get("tickers") or list(DEFAULT_FORWARD_TICKERS)
    clean_tickers = []
    for t in raw_tickers:
        s = str(t).strip().upper()
        if s and s not in clean_tickers:
            clean_tickers.append(s)
    clean_tickers = clean_tickers[:25]

    session_date = _today_utc()
    session_id = f"FWD-{session_date.replace('-', '')}-{str(uuid.uuid4())[:4].upper()}"
    now_ts = int(time.time())
    day_start_ts = int(datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())

    existing_orders = list_shadow_orders(limit=300)
    active_today_syms = {
        o["symbol"]
        for o in existing_orders
        if o["created_at"] >= day_start_ts
        and o["status"] in ("WORKING_MONITORING", "ARMED_SHIELD", "TRAILING_ACTIVE", "TRANCHES_ACTIVE")
    }

    created_orders: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    errors: List[Dict[str, str]] = []

    for sym in clean_tickers:
        if (not force) and (sym in active_today_syms):
            skipped.append({"symbol": sym, "reason": "Ya existe una orden activa hoy"})
            continue

        try:
            bundle = await fetch_real_market_data(symbol=sym, timeframe="5m")
            yf_px = float(bundle["quote"]["last_price"])
            alp_q = await fetch_alpaca_live_quote(sym, creds)
            if alp_q and alp_q.get("last", 0) > 0 and abs(alp_q["last"] - yf_px) / max(1e-6, yf_px) <= 0.03:
                ref_px = float(alp_q["last"])
            else:
                ref_px = yf_px

            if ref_px <= 0:
                errors.append({"symbol": sym, "error": "Precio de referencia inválido"})
                continue

            limit_px = round(ref_px * (1.0 - float(discount_pct) / 100.0), 2)
            qty = max(1, int(round(float(notional_usd) / max(1.0, limit_px))))
            order = await create_shadow_order(
                symbol=sym,
                side="BUY",
                quantity=float(qty),
                limit_price=limit_px,
                protection_mode=protection_mode,
                preset="AUTO_SIGMA",
                session_id=session_id,
            )
            created_orders.append(order)
        except Exception as exc:
            errors.append({"symbol": sym, "error": str(exc)[:140]})

    notes = f"{len(created_orders)} creadas · {len(skipped)} omitidas · {len(errors)} errores"
    session_record = {
        "session_id": session_id,
        "session_date": session_date,
        "created_at": now_ts,
        "protection_mode": protection_mode,
        "discount_pct": float(discount_pct),
        "notional_usd": float(notional_usd),
        "universe": clean_tickers,
        "orders_created": len(created_orders),
        "status": "ACTIVE" if created_orders else "SKIPPED",
        "notes": notes,
    }
    save_forward_session(session_record)

    cfg["last_seed_date"] = session_date
    cfg["last_poll_at"] = int(time.time())
    save_forward_config(cfg)

    return {
        "session": session_record,
        "created_count": len(created_orders),
        "skipped": skipped,
        "errors": errors,
        "orders": list_shadow_orders(limit=200),
        "summary": get_shadow_orders_summary(),
    }


class ForwardTestAutopilot:
    """Bucle asíncrono en segundo plano para vigilancia y siembra diaria desatendida."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._last_error: Optional[str] = None
        self._cycles_completed: int = 0
        self._last_cycle_evaluated: int = 0

    @property
    def is_running(self) -> bool:
        return self._task is not None and (not self._task.done())

    def start(self) -> None:
        if self.is_running:
            return
        loop = asyncio.get_running_loop()
        self._task = loop.create_task(self._run_loop(), name="shieldorder-forward-autopilot")

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    async def startup_if_enabled(self) -> None:
        cfg = get_forward_config()
        if cfg.get("enabled"):
            self.start()

    async def configure(
        self,
        enabled: bool,
        auto_seed_daily: Optional[bool] = None,
        poll_interval_sec: Optional[int] = None,
        discount_pct: Optional[float] = None,
        notional_usd: Optional[float] = None,
        protection_mode: Optional[str] = None,
        tickers: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        cfg = get_forward_config()
        cfg["enabled"] = bool(enabled)
        if auto_seed_daily is not None:
            cfg["auto_seed_daily"] = bool(auto_seed_daily)
        if poll_interval_sec is not None:
            cfg["poll_interval_sec"] = int(poll_interval_sec)
        if discount_pct is not None:
            cfg["discount_pct"] = float(discount_pct)
        if notional_usd is not None:
            cfg["notional_usd"] = float(notional_usd)
        if protection_mode is not None:
            cfg["protection_mode"] = str(protection_mode)
        if tickers is not None and len(tickers) > 0:
            cfg["tickers"] = [str(t).strip().upper() for t in tickers if str(t).strip()][:25]

        saved = save_forward_config(cfg)
        if saved["enabled"]:
            self.start()
        else:
            self.stop()
        return await self.get_status()

    async def _run_loop(self) -> None:
        try:
            while True:
                cfg = get_forward_config()
                if not cfg.get("enabled"):
                    break

                sleep_sec = max(15, int(cfg.get("poll_interval_sec", 60)))
                try:
                    clk = await fetch_alpaca_clock()
                    today = _today_utc()
                    if cfg.get("auto_seed_daily") and clk.get("is_open") and cfg.get("last_seed_date") != today:
                        await launch_daily_forward_session(
                            tickers=cfg.get("tickers"),
                            discount_pct=cfg.get("discount_pct", 1.8),
                            notional_usd=cfg.get("notional_usd", 2000.0),
                            protection_mode=cfg.get("protection_mode", "ADAPTIVE_AUTO"),
                            force=False,
                        )

                    res = await evaluate_all_shadow_orders()
                    self._last_cycle_evaluated = int(res.get("evaluated", 0))
                    self._cycles_completed += 1
                    self._last_error = None

                    cfg_now = get_forward_config()
                    cfg_now["last_poll_at"] = int(time.time())
                    save_forward_config(cfg_now)

                    # Cuando el mercado está cerrado, espaciar el polling a >=3 min para no saturar peticiones
                    if not clk.get("is_open"):
                        sleep_sec = max(sleep_sec, 180)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._last_error = str(exc)[:180]
                    sleep_sec = max(sleep_sec, 60)

                await asyncio.sleep(sleep_sec)
        except asyncio.CancelledError:
            pass

    async def get_status(self) -> Dict[str, Any]:
        cfg = get_forward_config()
        clk = await fetch_alpaca_clock()
        sessions = list_forward_sessions(limit=25)
        summary = get_shadow_orders_summary()
        return {
            "config": cfg,
            "autopilot_running": self.is_running,
            "cycles_completed": self._cycles_completed,
            "last_cycle_evaluated": self._last_cycle_evaluated,
            "last_error": self._last_error,
            "clock": clk,
            "sessions_count": len(sessions),
            "sessions": sessions,
            "summary": summary,
        }


forward_autopilot = ForwardTestAutopilot()


async def _cli_main() -> None:
    parser = argparse.ArgumentParser(description="ShieldOrder v5.0 Automated Live Forward Tester (Alpaca Paper)")
    parser.add_argument("--seed", action="store_true", help="Siembra la cesta diaria de Shadow Orders A/B")
    parser.add_argument("--force", action="store_true", help="Permite resembrar aunque ya existan órdenes hoy")
    parser.add_argument("--poll", action="store_true", help="Evalúa todas las Shadow Orders activas ahora")
    parser.add_argument("--status", action="store_true", help="Muestra el resumen acumulado del Forward Test")
    parser.add_argument("--discount", type=float, default=1.8, help="Descuento % bajo precio actual (default 1.8)")
    parser.add_argument("--notional", type=float, default=2000.0, help="Nocional USD por orden (default 2000)")
    parser.add_argument("--export-csv", type=str, default="", help="Exporta el track record auditable a CSV")
    args = parser.parse_args()

    if args.seed:
        out = await launch_daily_forward_session(
            discount_pct=args.discount,
            notional_usd=args.notional,
            force=args.force,
        )
        print(f"[SEED] Session {out['session']['session_id']}: {out['session']['notes']}")
    if args.poll:
        res = await evaluate_all_shadow_orders()
        print(f"[POLL] Evaluated {res['evaluated']} orders | Summary: {res['summary']}")
    if args.export_csv:
        csv_data = export_shadow_orders_csv()
        with open(args.export_csv, "w", encoding="utf-8", newline="") as f:
            f.write(csv_data)
        print(f"[CSV] Exported forward-test audit log to {args.export_csv}")
    if args.status or not (args.seed or args.poll or args.export_csv):
        st = await forward_autopilot.get_status()
        print(f"[STATUS] Clock open={st['clock'].get('is_open')} | Sessions={st['sessions_count']} | Summary={st['summary']}")


if __name__ == "__main__":
    asyncio.run(_cli_main())
