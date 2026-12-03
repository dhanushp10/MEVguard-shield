"""Fixed, documented evaluation splits. Validation and test use different seeds
and are never mixed: thresholds may be selected on validation only."""
from __future__ import annotations

import json
from pathlib import Path

from ..schemas.scenario import Scenario
from ..simulator.scenarios import generate_dataset

VALIDATION_SEED, VALIDATION_PER_FAMILY = 20261, 20
TEST_SEED, TEST_PER_FAMILY = 20262, 40
REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = REPO_ROOT / "data"


def validation_set() -> list[Scenario]:
    return generate_dataset(VALIDATION_SEED, VALIDATION_PER_FAMILY, "validation")


def test_set() -> list[Scenario]:
    return generate_dataset(TEST_SEED, TEST_PER_FAMILY, "test")


def save_scenarios(scenarios: list[Scenario], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([json.loads(s.model_dump_json()) for s in scenarios], indent=1))


def load_scenarios(path: Path) -> list[Scenario]:
    return [Scenario.model_validate(item) for item in json.loads(Path(path).read_text())]
