"""HTTP API. Outcomes are always derived server-side from the simulator;
no endpoint accepts a client-supplied actual output, loss or attacker profit."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from ..agents.pipeline import analyze
from ..agents.risk import load_config
from ..evaluation.dataset import DATA_DIR
from ..evaluation.metrics import summarize
from ..evaluation.runner import run_paired_experiment
from ..schemas.agents import RiskAssessment
from ..schemas.api import AnalyzeRequest, ExperimentRunRequest, QuoteResponse, ScenarioCreateRequest
from ..schemas.core import SCHEMA_VERSION, AnalysisContext, PoolState
from ..schemas.experiment import ExperimentRecord
from ..schemas.scenario import FAMILIES, Scenario
from ..simulator.amm import AMMError, get_amount_out, min_out_for_tolerance, price_impact_bps
from ..simulator.scenarios import FAMILY_DESCRIPTIONS, GENERATOR_VERSION, generate_scenario

router = APIRouter(prefix="/api")
PLOT_NAMES = ("confusion_matrix.png", "protection_by_mode.png", "ablation.png", "category_by_family.png", "gas_by_mode.png")


def _store(request: Request):
    return request.app.state.store


def _results_dir(request: Request) -> Path:
    return Path(request.app.state.results_dir)


@router.get("/health")
def health() -> dict:
    cfg = load_config()
    return {"status": "ok", "schema_version": SCHEMA_VERSION, "generator_version": GENERATOR_VERSION,
            "model_version": cfg.model_version, "rule_version": cfg.rule_version}


@router.get("/config")
def config() -> dict:
    cfg = load_config()
    return {"model_version": cfg.model_version, "rule_version": cfg.rule_version, "weights": cfg.weights,
            "thresholds": {"medium": cfg.medium_threshold, "high": cfg.high_threshold},
            "recommendation": {"tolerance_divisor": cfg.tolerance_divisor, "min_tolerance_bps": cfg.min_tolerance_bps,
                               "deadline_cap_seconds": cfg.deadline_cap_seconds},
            "provenance": cfg.provenance, "score_is_probability": False}


@router.get("/scenarios/families")
def families() -> list[dict]:
    return [{"family": f, "description": FAMILY_DESCRIPTIONS[f]} for f in FAMILIES]


@router.post("/scenarios", response_model=Scenario, status_code=201)
def create_scenario(body: ScenarioCreateRequest, request: Request) -> Scenario:
    try:
        scenario = generate_scenario(body.family, body.seed, body.index, body.overrides, split="api")
    except (ValueError, RuntimeError, AMMError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    store = _store(request)
    store.put("scenario", scenario.scenario_id, scenario.model_dump_json())
    store.put("pool", scenario.pool.pool_id, scenario.pool.model_dump_json())
    return scenario


@router.get("/scenarios/{scenario_id}", response_model=Scenario)
def get_scenario(scenario_id: str, request: Request) -> Scenario:
    doc = _store(request).get("scenario", scenario_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"scenario {scenario_id!r} not found")
    return Scenario.model_validate(doc)


@router.get("/pools/{pool_id}/quote", response_model=QuoteResponse)
def quote(
    pool_id: str, request: Request,
    token_in: str = Query(min_length=1, max_length=64),
    amount_in: str = Query(pattern=r"^\d{1,78}$", description="base units"),
    tolerance_bps: int = Query(default=50, ge=0, le=5000),
    reserve0: str | None = Query(default=None, pattern=r"^\d{1,78}$"),
    reserve1: str | None = Query(default=None, pattern=r"^\d{1,78}$"),
    fee_bps: int | None = Query(default=None, ge=0, le=1000),
) -> QuoteResponse:
    doc = _store(request).get("pool", pool_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"pool {pool_id!r} not found")
    pool = PoolState.model_validate(doc)
    supplied = [reserve0, reserve1, fee_bps]
    if any(v is not None for v in supplied):
        if any(v is None for v in supplied):
            raise HTTPException(status_code=422, detail="supply reserve0, reserve1 and fee_bps together, or none of them")
        pool = pool.model_copy(update={"reserve0": int(reserve0), "reserve1": int(reserve1), "fee_bps": fee_bps})
        source = "query_parameters"
    else:
        source = "registered_pool"
    if token_in not in (pool.token0, pool.token1):
        raise HTTPException(status_code=422, detail=f"token_in must be {pool.token0} or {pool.token1}")
    r_in, r_out = (pool.reserve0, pool.reserve1) if token_in == pool.token0 else (pool.reserve1, pool.reserve0)
    try:
        amount = int(amount_in)
        out = get_amount_out(amount, r_in, r_out, pool.fee_bps)
        impact = price_impact_bps(amount, r_in, r_out, pool.fee_bps)
    except AMMError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return QuoteResponse(
        pool_id=pool_id, reserves_source=source, token_in=token_in,
        token_out=pool.token1 if token_in == pool.token0 else pool.token0, amount_in=amount, reserve_in=r_in,
        reserve_out=r_out, fee_bps=pool.fee_bps, expected_amount_out=out, price_impact_bps_estimate=impact,
        tolerance_bps=tolerance_bps, min_amount_out_at_tolerance=min_out_for_tolerance(out, tolerance_bps),
        formula="floor(amount_in * (10000 - fee_bps) * reserve_out / (reserve_in * 10000 + amount_in * (10000 - fee_bps)))",
    )


@router.post("/analyze", response_model=RiskAssessment)
def analyze_endpoint(body: AnalyzeRequest, request: Request) -> RiskAssessment:
    store = _store(request)
    if body.scenario_id is not None:
        doc = store.get("scenario", body.scenario_id)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"scenario {body.scenario_id!r} not found")
        context: AnalysisContext = Scenario.model_validate(doc).observation
    else:
        context = body.context
    cfg = load_config()
    try:
        if body.enabled_agents is not None or not body.use_rules:
            cfg = cfg.with_ablation(tuple(dict.fromkeys(body.enabled_agents or ("timing", "graph", "economic"))), body.use_rules)
        assessment = analyze(context, cfg)
    except (ValueError, AMMError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    store.put("analysis", f"an-{uuid.uuid4().hex[:12]}", assessment.model_dump_json())
    return assessment


@router.post("/experiments/run", response_model=ExperimentRecord, status_code=201)
def run_experiment(body: ExperimentRunRequest, request: Request) -> ExperimentRecord:
    store = _store(request)
    doc = store.get("scenario", body.scenario_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"scenario {body.scenario_id!r} not found")
    record = run_paired_experiment(
        Scenario.model_validate(doc), modes=tuple(dict.fromkeys(body.modes)), fixed_tolerance_bps=body.fixed_tolerance_bps,
        edited_min_amount_out=body.edited_min_amount_out, edited_deadline_seconds=body.edited_deadline_seconds,
        keep_assessment=True,
    )
    store.put("experiment", record.experiment_id, record.model_dump_json())
    return record


@router.get("/experiments", response_model=list[ExperimentRecord])
def list_experiments(request: Request, limit: int = Query(default=50, ge=1, le=500)) -> list[ExperimentRecord]:
    return [ExperimentRecord.model_validate(d).model_copy(update={"assessment": None}) for d in _store(request).list("experiment", limit)]


@router.get("/experiments/{experiment_id}", response_model=ExperimentRecord)
def get_experiment(experiment_id: str, request: Request) -> ExperimentRecord:
    doc = _store(request).get("experiment", experiment_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"experiment {experiment_id!r} not found")
    return ExperimentRecord.model_validate(doc)


@router.get("/metrics")
def metrics(
    request: Request,
    source: str = Query(default="live", pattern="^(live|batch)$"),
    family: str | None = Query(default=None, max_length=64),
    scenario_id: str | None = Query(default=None, max_length=128),
) -> dict:
    """``live``: aggregate over experiments run through this API. ``batch``: the exported evaluation file."""
    if source == "batch":
        path = _results_dir(request) / "metrics.json"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="no exported batch results; run `python -m app.evaluation.run_all`")
        return {"source": "batch", **json.loads(path.read_text())}
    records = [ExperimentRecord.model_validate(d) for d in _store(request).list("experiment", 5000)]
    records = [r for r in records if (family is None or r.family == family) and (scenario_id is None or r.scenario_id == scenario_id)]
    return {"source": "live", "filters": {"family": family, "scenario_id": scenario_id}, **summarize(records)}


@router.get("/results/plots/{name}")
def plot(name: str, request: Request) -> FileResponse:
    if name not in PLOT_NAMES:
        raise HTTPException(status_code=404, detail="unknown plot")
    path = _results_dir(request) / "plots" / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="plot not generated yet")
    return FileResponse(path, media_type="image/png")
