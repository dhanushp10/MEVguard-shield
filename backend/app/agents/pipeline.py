"""Run the three evidence agents and the Risk/Decision agent for one context.

Every structural candidate is assessed; the most severe assessment is
returned. The pipeline is a pure function of ``(context, config)``.
"""
from __future__ import annotations

from ..schemas.agents import RiskAssessment
from ..schemas.core import AnalysisContext
from .candidates import find_candidates
from .economic import run_economic_agent
from .graph import run_graph_agent
from .risk import FusionConfig, fuse, load_config
from .timing import run_timing_agent

_SEVERITY = {"High": 3, "Medium": 2, "Uncertain": 1, "Low": 0}


def analyze(ctx: AnalysisContext, config: FusionConfig | None = None) -> RiskAssessment:
    config = config or load_config()
    search = find_candidates(ctx)
    best: RiskAssessment | None = None
    for candidate in (search.candidates or [None]):
        assessment = fuse(
            ctx, search, candidate,
            run_timing_agent(ctx, search, candidate),
            run_graph_agent(ctx, search, candidate),
            run_economic_agent(ctx, search, candidate),
            config, candidates_considered=len(search.candidates),
        )
        if best is None or (_SEVERITY[assessment.risk_category], assessment.risk_score) > (_SEVERITY[best.risk_category], best.risk_score):
            best = assessment
    return best
