"""Select the decision threshold on the VALIDATION split only.

Weights stay at the provisional values from the specification. Only the
``medium`` threshold (the flag/no-flag boundary) is searched; ``high`` is
kept at its default unless ``medium`` exceeds it. Selection criterion:
maximum F1, ties broken by the candidate closest to the provisional
default so that an uninformative search changes nothing.
"""
from __future__ import annotations

from dataclasses import replace

from ..agents.risk import FusionConfig
from ..schemas.scenario import Scenario
from .metrics import confusion
from .runner import run_batch

GRID = [round(0.30 + 0.05 * i, 2) for i in range(11)]  # 0.30 .. 0.80


def tune_medium_threshold(validation: list[Scenario], config: FusionConfig) -> tuple[FusionConfig, dict]:
    rows = []
    for medium in GRID:
        candidate = replace(config, medium_threshold=medium, high_threshold=max(config.high_threshold, medium))
        c = confusion(run_batch(validation, candidate))
        rows.append({"medium_threshold": medium, **c})
    best_f1 = max(r["f1"] or 0 for r in rows)
    tied = [r for r in rows if (r["f1"] or 0) == best_f1]
    chosen = min(tied, key=lambda r: (abs(r["medium_threshold"] - config.medium_threshold), r["medium_threshold"]))
    tuned = replace(config, medium_threshold=chosen["medium_threshold"],
                    high_threshold=max(config.high_threshold, chosen["medium_threshold"]))
    report = {"split": "validation", "n": len(validation), "criterion": "max F1; ties -> closest to provisional default",
              "provisional_medium_threshold": config.medium_threshold, "selected_medium_threshold": tuned.medium_threshold,
              "selected_high_threshold": tuned.high_threshold, "n_thresholds_tied_at_best_f1": len(tied), "grid": rows}
    return tuned, report
