"""FastAPI application.  Run:  ``uvicorn app.main:app --reload --port 8000``"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.routes import router
from .evaluation.dataset import DATA_DIR
from .schemas.core import PoolState
from .simulator.amm import ONE_TOKEN
from .storage.store import Store

DEMO_POOL = PoolState(pool_id="demo-pool", token0="TKA", token1="TKB",
                      reserve0=1_000_000 * ONE_TOKEN, reserve1=1_000_000 * ONE_TOKEN, fee_bps=30)


def create_app(db_path: str | Path | None = None, results_dir: str | Path | None = None) -> FastAPI:
    app = FastAPI(
        title="MEVGuard Shield API",
        version="0.1.0",
        description="Student research prototype. Heuristic risk scores, synthetic scenarios, no real funds.",
    )
    origins = os.environ.get("MEVGUARD_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in origins if o.strip()],
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
    app.state.store = Store(db_path or os.environ.get("MEVGUARD_DB", DATA_DIR / "mevguard.sqlite3"))
    app.state.results_dir = Path(results_dir or os.environ.get("MEVGUARD_RESULTS_DIR", DATA_DIR / "results"))
    if app.state.store.get("pool", DEMO_POOL.pool_id) is None:
        app.state.store.put("pool", DEMO_POOL.pool_id, DEMO_POOL.model_dump_json())
    app.include_router(router)
    return app


app = create_app()
# abcd 