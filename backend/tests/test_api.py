"""API tests (FastAPI TestClient, temporary database)."""
import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.simulator.amm import ONE_TOKEN, get_amount_out

from .helpers import sandwich


@pytest.fixture()
def client(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "t.sqlite3", results_dir=tmp_path / "results")) as c:
        yield c


def make(client, family="profitable_sandwich", **kw):
    r = client.post("/api/scenarios", json={"family": family, "seed": 3, "index": 1, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_config(client):
    assert client.get("/api/health").json()["status"] == "ok"
    cfg = client.get("/api/config").json()
    assert cfg["score_is_probability"] is False and abs(sum(cfg["weights"].values()) - 1) < 1e-9


def test_create_scenario_is_labelled_deterministic_and_stored(client):
    a, b = make(client), make(client)
    assert a == b and a["ground_truth"]["is_sandwich_attack"] is True
    assert isinstance(a["pool"]["reserve0"], str)                        # amounts are strings in JSON
    assert client.get(f"/api/scenarios/{a['scenario_id']}").json() == a
    assert len(client.get("/api/scenarios/families").json()) == 10


def test_scenario_validation(client):
    assert client.post("/api/scenarios", json={"family": "rug_pull"}).status_code == 422
    assert client.post("/api/scenarios", json={"family": "normal_swap", "overrides": {"hack": 1}}).status_code == 422
    assert client.post("/api/scenarios", json={"family": "normal_swap", "extra": 1}).status_code == 422
    assert client.get("/api/scenarios/nope").status_code == 404


def test_quote_matches_amm_formula(client):
    amount = 1234 * ONE_TOKEN
    q = client.get("/api/pools/demo-pool/quote", params={"token_in": "TKA", "amount_in": str(amount), "tolerance_bps": 100}).json()
    expected = get_amount_out(amount, 10**6 * ONE_TOKEN, 10**6 * ONE_TOKEN, 30)
    assert q["expected_amount_out"] == str(expected) and q["reserves_source"] == "registered_pool"
    assert q["min_amount_out_at_tolerance"] == str(expected * 9900 // 10000) and q["token_out"] == "TKB"


def test_quote_with_supplied_reserves_and_errors(client):
    p = {"token_in": "TKB", "amount_in": "1000", "reserve0": "50000", "reserve1": "100000", "fee_bps": 0}
    q = client.get("/api/pools/demo-pool/quote", params=p).json()
    assert q["expected_amount_out"] == str(1000 * 50000 // 101000) and q["reserves_source"] == "query_parameters"
    bad = [{"token_in": "TKA", "amount_in": "0"}, {"token_in": "TKA", "amount_in": "1.5"}, {"token_in": "XXX", "amount_in": "5"},
           {"token_in": "TKA", "amount_in": "-5"}, {"token_in": "TKA", "amount_in": "5", "reserve0": "9"}]
    for params in bad:
        assert client.get("/api/pools/demo-pool/quote", params=params).status_code == 422, params
    assert client.get("/api/pools/unknown/quote", params={"token_in": "TKA", "amount_in": "5"}).status_code == 404


def test_analyze_stored_scenario_and_raw_context(client):
    s = make(client)
    a = client.post("/api/analyze", json={"scenario_id": s["scenario_id"]}).json()
    assert a["risk_category"] == "High" and a["candidate_sandwich"] is True and a["score_is_probability"] is False
    assert a["timing_evidence"]["evidence"] and a["graph_evidence"]["evidence"] and a["economic_evidence"]["calculation_trace"]
    assert a["recommendation"]["min_amount_out"].isdigit()
    ctx = json.loads(sandwich().model_dump_json())
    b = client.post("/api/analyze", json={"context": ctx}).json()
    assert b["risk_category"] == "High"
    c = client.post("/api/analyze", json={"context": ctx, "enabled_agents": ["graph"], "use_rules": False}).json()
    assert c["enabled_agents"] == ["graph"] and c["timing_evidence"] is None


def test_analyze_rejects_bad_requests(client):
    ctx = json.loads(sandwich().model_dump_json())
    assert client.post("/api/analyze", json={}).status_code == 422
    assert client.post("/api/analyze", json={"scenario_id": "x", "context": ctx}).status_code == 422
    assert client.post("/api/analyze", json={"scenario_id": "missing"}).status_code == 404
    assert client.post("/api/analyze", json={"context": {**ctx, "victim_tx_id": "ghost"}}).status_code == 422
    ctx["transactions"][0]["amount_in"] = 1.5
    assert client.post("/api/analyze", json={"context": ctx}).status_code == 422


def test_client_cannot_supply_outcomes(client):
    s = make(client)
    for forged in ({"victim_actual_out": "1"}, {"attacker_net_profit": "0"}, {"outcomes": {}}):
        r = client.post("/api/experiments/run", json={"scenario_id": s["scenario_id"], **forged})
        assert r.status_code == 422


def test_experiment_run_is_paired_and_retrievable(client):
    s = make(client)
    r = client.post("/api/experiments/run", json={"scenario_id": s["scenario_id"]})
    assert r.status_code == 201
    exp = r.json()
    o = exp["outcomes"]
    assert set(o) == {"baseline", "fixed", "agent_assisted"}
    assert len({m["victim_quote_at_submission"] for m in o.values()}) == 1          # identical starting conditions
    assert o["baseline"]["victim_status"] == "success" and int(o["baseline"]["victim_loss"]) > 0
    assert o["baseline"]["victim_actual_out"] == s["ground_truth"]["victim_out_unprotected"]
    assert o["agent_assisted"]["victim_status"] == "reverted" and o["agent_assisted"]["victim_loss"] == "0"
    assert exp["assessment"]["risk_category"] == exp["risk_category"] == "High"
    assert client.get(f"/api/experiments/{exp['experiment_id']}").json() == exp
    assert client.get("/api/experiments/none").status_code == 404
    assert client.post("/api/experiments/run", json={"scenario_id": "none"}).status_code == 404


def test_user_edit_of_recommendation_changes_outcome(client):
    s = make(client)
    loose = client.post("/api/experiments/run", json={"scenario_id": s["scenario_id"], "modes": ["agent_assisted"],
                                                      "edited_min_amount_out": "1"}).json()
    assert loose["user_edited_recommendation"] is True
    assert loose["outcomes"]["agent_assisted"]["victim_status"] == "success"
    assert loose["outcomes"]["agent_assisted"]["min_amount_out"] == "1"


def test_live_metrics_aggregate_stored_experiments(client):
    assert client.get("/api/metrics").json()["n_scenarios"] == 0
    for family in ("profitable_sandwich", "normal_swap", "multi_wallet_unlinked"):
        s = make(client, family)
        client.post("/api/experiments/run", json={"scenario_id": s["scenario_id"]})
    m = client.get("/api/metrics").json()
    h = m["detection"]["headline"]
    assert (m["n_scenarios"], h["tp"], h["tn"], h["fn"], h["fp"]) == (3, 1, 1, 1, 0)
    assert m["detection"]["uncertain"]["labelled_attack"] == 1
    assert client.get("/api/metrics", params={"family": "normal_swap"}).json()["n_scenarios"] == 1
    assert client.get("/api/metrics", params={"source": "batch"}).status_code == 404
    assert client.get("/api/metrics", params={"source": "other"}).status_code == 422


def test_plot_endpoint_only_serves_whitelisted_files(client):
    assert client.get("/api/results/plots/..%2F..%2Fsecret").status_code == 404
    assert client.get("/api/results/plots/confusion_matrix.png").status_code == 404   # not generated in tmp dir
