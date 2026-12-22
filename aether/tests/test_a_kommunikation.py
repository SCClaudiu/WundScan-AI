"""Test A – Kommunikation (simulierte Agentenantworten, echter Orchestrator)."""
import threading

import pytest
from conftest import Scripted, example_run, handovers

from aether.agents import build_prompt
from aether.orchestrator import MAX_CORRECTIONS
from aether.protocol import HANDOVER_FIELDS


def test_all_four_agents_share_ids(make):
    orch = make()
    rid = example_run(orch)
    assert orch.execute(rid) == "fertig"
    hs = handovers(orch, rid)
    assert {h["agent_id"] for h in hs} == {"THANOS", "ANALYST", "VERIFIER", "EDITOR"}
    assert len({(h["task_id"], h["run_id"]) for h in hs}) == 1
    assert all(tuple(h) == HANDOVER_FIELDS for h in hs)
    order = [s["checkpoint"] for s in orch.store.steps(rid)]
    assert order == ["thanos.plan", "analyst.analyse.1", "analyst.analyse.2", "verifier.pruefung", "editor.umsetzung.0",
                     "verifier.ergebnis.0", "thanos.abschluss.0"]


def test_independent_tasks_run_in_parallel(make):
    barrier = threading.Barrier(2, timeout=5)

    def meet(req, base):
        if req.kind == "analyse":
            barrier.wait()      # klappt nur, wenn beide gleichzeitig laufen
        return base
    orch = make(simulated=Scripted(meet))
    assert orch.execute(example_run(orch)) == "fertig"


def test_loop_is_limited_to_three_corrections(make):
    def bad_editor(req, base):
        if req.kind == "umsetzung":
            base["ergebnis"] = "Temperatur 38,3 °C"
        return base
    sim = Scripted(bad_editor)
    orch = make(simulated=sim)
    rid = example_run(orch)
    assert orch.execute(rid) == "pruefung_noetig"
    assert sum(r.kind == "umsetzung" for r in sim.requests) == 1 + MAX_CORRECTIONS == 4
    assert "Das Modell hätte freigegeben" in (orch.result_dir(rid) / "pruefbericht.md").read_text()
    assert "Freigabe: **nein" in (orch.result_dir(rid) / "pruefbericht.md").read_text()


def test_correction_round_fixes_result(make):
    calls = []

    def editor(req, base):
        if req.kind == "umsetzung":
            calls.append(req.user)
            if len(calls) == 1:
                base["ergebnis"] = "Paracetamol, Temperatur 38,3 °C"
        return base
    orch = make(simulated=Scripted(editor))
    rid = example_run(orch)
    assert orch.execute(rid) == "fertig"
    assert len(calls) == 2 and "steht in keiner Quelle" in calls[1]
    assert "NICHT freigegeben" in calls[1] and "Zusätzlich wurde ein Antibiotikum" not in calls[1]


def test_context_is_separated():
    with pytest.raises(PermissionError):
        build_prompt("ANALYST", "analyse", {"auftrag": "x", "befunde": ["y"]})
    with pytest.raises(PermissionError):
        build_prompt("VERIFIER", "pruefung_ergebnis", {"auftrag": "x", "vorheriges_ergebnis": "y"})


def test_plan_cannot_lose_or_invent_documents(make):
    def plan(req, base):
        if req.kind == "plan":
            base["teilaufgaben"] = [{"titel": "a", "auftrag": "b", "dokumente": ["D1", "D99"]}]
        return base
    orch = make(simulated=Scripted(plan))
    rid = example_run(orch)
    orch.execute(rid)
    assert orch.store.payload(rid, "thanos.plan")["teilaufgaben"][0]["dokumente"] == ["D1", "D2"]


def test_invalid_answer_is_retried_then_reported(make):
    def broken(req, base):
        return {"summary": 1} if req.kind == "pruefung" else base
    orch = make(simulated=Scripted(broken))
    rid = example_run(orch)
    assert orch.execute(rid) == "fehler"
    step = orch.store.step(rid, "verifier.pruefung")
    assert (step["status"], step["attempts"]) == ("fehler", 2)
    assert orch.store.payload(rid, "analyst.analyse.1")


def test_run_without_documents(make):
    orch = make()
    assert orch.execute(orch.create("Schreibe eine Checkliste")) == "fertig"


def test_final_checks_do_not_see_the_faulty_draft(make):
    sim = Scripted()
    orch = make(simulated=sim)
    rid = example_run(orch)
    orch.execute(rid)
    late = sim.requests[-2:]
    assert [r.agent for r in late] == ["VERIFIER", "THANOS"]
    assert all("38,3" not in r.user and "39,3" in r.user for r in late)
    assert handovers(orch, rid)[-1]["next_action"] == "Benutzer prüft das Ergebnis fachlich."
