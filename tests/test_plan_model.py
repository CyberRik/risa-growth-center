"""Plan 2027: the live strategy model must reproduce the slides and behave sensibly when changed."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.plan_model import PlanParamError, param_spec, run_plan, scenario_delta

MODEL_JSON = json.loads((Path(__file__).resolve().parents[1] / "strategy" / "out" / "model.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def plan():
    return run_plan()


def test_defaults_equal_model_json(plan):
    assert plan["is_default"]
    h = plan["headline"]
    assert (h["low"], h["base"], h["stretch"], h["venue_limit"]) == (2762, 4378, 6143, 7682)
    for s in ("low", "base", "stretch"):
        got, exp = plan["scenarios"][s], MODEL_JSON["scenarios"][s]
        assert got["channels"] == exp["channels"]
        assert {k: v for k, v in got["totals"].items() if k != "over_budget_inr"} == exp["totals"]
        assert got["params"] == exp["params"]
    assert plan["prioritization"] == MODEL_JSON["prioritization"]
    assert plan["sensitivity"] == MODEL_JSON["sensitivity"]
    assert plan["baseline_2025_playbook"] == MODEL_JSON["baseline_2025_playbook"]
    assert plan["capacity"] == MODEL_JSON["capacity"]
    pace = [{k: v for k, v in c.items() if k != "date_label"} for c in plan["pace_checkpoints"] if not c.get("close")]
    assert pace == MODEL_JSON["pace_checkpoints"]
    assert plan["warnings"] == []


def test_slide_numbers_for_ideas_and_gates(plan):
    ideas = {x["idea"]: (x["rank"], x["incremental_visitors"], x["civr"]) for x in plan["prioritization"]["ideas"]}
    assert ideas == {"I1": (1, 1334, 253), "I2": (2, 762, 177), "I3": (3, 381, 161), "I4": (4, 353, 142), "I5": (5, 327, 67)}
    g = {x["idea"]: x for x in plan["gates"]}
    assert g["I1"]["numbers"]["crews_gate"] == 61                 # slide 3: >= 61 crews by 9 Jan
    assert g["I2"]["numbers"]["plan_regs_per_ambassador_week"] == 0.84
    assert g["I3"]["numbers"]["drop_at_k_0_17"] == 285            # slide 3 worked gate
    assert g["guard_pace"]["numbers"] == {"pace_target_23_jan": 2716, "pace_floor_23_jan": 2309, "cap90": 6914}
    assert [c["registrations_target"] for c in plan["pace_checkpoints"]] == [1021, 1989, 2716, 3900, 4488, 4869]
    assert plan["compare_2025"]["verified_visitors"] == 2050


@pytest.mark.parametrize("key,lo,hi", [
    ("budget_inr", 450_000, 800_000), ("referral_k", 0.15, 0.40), ("show_uplift", 0.0, 0.15),
    ("crew_show", 0.70, 0.90), ("knee_mult", 1.0, 2.5),
])
def test_monotone_up(key, lo, hi):
    assert run_plan({key: lo})["headline"]["base"] < run_plan({key: hi})["headline"]["base"]


@pytest.mark.parametrize("key,lo,hi", [("city_cost_index", 1.0, 1.4), ("marginal_cost_mult", 1.3, 2.6)])
def test_monotone_down(key, lo, hi):
    assert run_plan({key: lo})["headline"]["base"] > run_plan({key: hi})["headline"]["base"]


def test_budget_never_exceeded_and_cut_order():
    r = run_plan({"budget_inr": 400_000})
    for s in ("low", "base", "stretch"):
        assert r["scenarios"][s]["totals"]["spend_inr"] <= 400_000 + 1
    cuts = r["scenarios"]["base"]["spend_cuts_inr"]
    assert cuts["C02"] == 55_000 and cuts["C03"] == 20_000      # paid social and creators go first
    assert "C04" not in cuts                                     # crew passes are protected
    assert r["warnings"]


def test_venue_cap_binds():
    r = run_plan({"venue_concurrent": 2000})
    h = r["headline"]
    assert h["venue_limit"] == int(int(2000 * 1.3) * 2 / 1.3537)
    assert h["base"] == h["venue_limit"] < h["base_uncapped"]
    assert h["base_capacity_bound"]
    assert any("venue limit" in w for w in r["warnings"])
    # more budget cannot push attendance past the venue
    big = run_plan({"budget_inr": 1_500_000})
    assert big["headline"]["stretch"] == big["headline"]["venue_limit"] == 7682
    assert big["headline"]["stretch_uncapped"] > 7682


def test_band_contains_base_and_idea_toggles():
    r = run_plan({"referral_k": 0.5})
    h = r["headline"]
    assert h["low"] <= h["base"] <= h["stretch"]
    off = run_plan({"ideas": {"I1": False}})
    assert off["headline"]["base"] < 4378
    assert "I1" not in {x["idea"] for x in off["prioritization"]["ideas"]}
    assert off["prioritization"]["ideas_off"][0]["incremental_visitors_if_on"] > 0
    assert run_plan({"ideas_off": ["I1"]})["headline"] == off["headline"]


def test_bad_params_rejected_and_clamped():
    with pytest.raises(PlanParamError):
        run_plan({"budget": 1})
    with pytest.raises(PlanParamError):
        run_plan({"referral_k": "lots"})
    r = run_plan({"referral_k": 5})
    assert r["params"]["referral_k"] == param_spec()["referral_k"]["max"]
    assert any("clamped" in w for w in r["warnings"])


def test_scenario_delta_what_if():
    d = scenario_delta({"referral_k": 0.15})
    assert d["verified_attendees"]["base"]["plan"] == 4378
    assert d["verified_attendees"]["base"]["delta"] == run_plan({"referral_k": 0.15})["headline"]["base"] - 4378 < 0
    assert d["top_changes_base"][0]["channel"].startswith("Referral")
    assert scenario_delta(None)["verified_attendees"]["base"]["delta"] == 0


def test_plan_api():
    from app.main import app

    c = TestClient(app)
    d = c.get("/api/plan/defaults").json()
    assert d["plan"]["headline"]["base"] == 4378 and "budget_inr" in d["spec"]
    r = c.post("/api/plan/run", json={"params": {"budget_inr": 400000}})
    assert r.status_code == 200 and r.json()["headline"]["base"] < 4378
    assert c.post("/api/plan/run", json={"params": {"nope": 1}}).status_code == 400
    assert c.post("/api/plan/run", json={}).json()["headline"]["base"] == 4378


def test_day_visits_per_unique_counts_external_attendees_only():
    """Venue limit divides day-visits by unique EXTERNAL attendees, so the per-day counts must exclude the
    40 internal/staff/test admissions (day 1: 1,430 external, not 1,470)."""
    import json
    from pathlib import Path
    b = json.loads((Path(__file__).resolve().parents[1] / "strategy" / "out" / "benchmarks.json").read_text(encoding="utf-8"))
    days = b["checkin_ops"]["unique_visitors_by_day"]
    assert days == {"2025-04-12": 1430, "2025-04-13": 1345}
    m = json.loads((Path(__file__).resolve().parents[1] / "strategy" / "out" / "model.json").read_text(encoding="utf-8"))
    assert m["assumptions"]["day_visits_per_unique"] == round(sum(days.values()) / b["totals"]["verified_external_visitors"], 4)
