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
            base["ergebnis"] = f"Fassung {len(sim.requests)}: Temperatur 38,3 °C"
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
            if len(calls) <= 2:
                base["ergebnis"] = "Paracetamol, Temperatur 38,3 °C"
        return base
    orch = make(simulated=Scripted(editor))
    rid = example_run(orch)
    assert orch.execute(rid) == "fertig"
    assert len(calls) == 3 and "steht in keiner Quelle" in calls[1] and "ZURÜCKGEWIESEN" in calls[1]     # sofortige Nachbesserung
    assert "NICHT freigegeben" in calls[2] and "Zusätzlich wurde ein Antibiotikum" not in calls[2]     # Korrekturrunde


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


def test_unchanged_correction_stops_the_loop(make):
    sim = Scripted(lambda r, b: b | {"ergebnis": "Temperatur 38,3 °C"} if r.kind == "umsetzung" else b)
    orch = make(simulated=sim)
    rid = example_run(orch)
    assert orch.execute(rid) == "pruefung_noetig"
    assert sum(r.kind == "umsetzung" for r in sim.requests) == 3
    assert all(s["status"] == "fertig" for s in orch.store.steps(rid))
    assert "38,3" in (orch.result_dir(rid) / "ergebnis.md").read_text()


def test_finding_without_a_change_is_ignored(make):
    line = "Gabe von Paracetamol 500 mg um 08:15 Uhr dokumentiert."

    def model(r, b):
        if r.kind == "pruefung":
            b["befunde"] = [{"art": "logikfehler", "schwere": "hoch", "stelle": line, "quelle": "Paracetamol 500 mg", "begruendung": "x",
                             "vorschlag": line}]
        return b
    orch = make(simulated=Scripted(model))
    rid = example_run(orch)
    assert orch.execute(rid) == "fertig"
    assert not orch.store.step(rid, "editor.umsetzung.1")


def test_tasks_on_the_same_short_documents_are_merged(make):
    def planner(r, b):
        if r.kind == "plan":
            b["teilaufgaben"] = [{"titel": t, "auftrag": f"{t} prüfen", "dokumente": ["D1"] if t == "Werte" else ["D1", "D2"]} for t in ("Werte", "Arzneien", "Zeiten")]
        return b
    sim = Scripted(planner)
    orch = make(simulated=sim)
    rid = example_run(orch)
    assert orch.execute(rid) == "fertig"
    analyses = [r.user for r in sim.requests if r.kind == "analyse"]
    assert len(analyses) == 1 and all(f"{t} prüfen" in analyses[0] for t in ("Werte", "Arzneien", "Zeiten"))


def test_editor_gets_a_compact_work_list():
    from aether.orchestrator import Orchestrator
    def f(**kw):
        return {"art": "abweichung", "schwere": "hoch", "stelle": "", "quelle": "", "begruendung": "b", "vorschlag": "v", "herkunft": "modell",
                "beleg_geprueft": True} | kw
    draft = "Am 11.10. betrug die Temperatur 38,9 °C. Husten."
    todo = Orchestrator._work_list([
        f(stelle="Temperatur 38,9 °C", quelle="Temperatur 36,7 °C, Blutdruck 128/76 mmHg."),                       # doppelt zur Regel
        f(stelle="Am 11.10. betrug die Temperatur 38,9 °C.", quelle="36,7 °C", herkunft="regel"),
        f(stelle="Husten", quelle="kein Husten"), f(stelle="Es fehlt der Blutdruck", quelle="128/76", schwere="mittel"),
        f(stelle="x", quelle="y", beleg_geprueft=False), f(stelle="nicht angegeben", quelle="Marcumar", schwere="hoch", herkunft="regel")], draft)
    assert [t["stelle"] for t in todo] == ["Am 11.10. betrug die Temperatur 38,9 °C.", "nicht angegeben", "Husten"]
    assert set(todo[0]) == {"stelle", "quelle", "begruendung", "vorschlag"}


def test_intermediate_results_never_block_the_editor():
    from aether import context
    docs = [{"label": "D1", "name": "a", "role": "quelle", "text": "Temperatur 36,7 °C. " * 60}]
    finding = {"stelle": "s" * 200, "quelle": "q" * 200, "begruendung": "b" * 300, "vorschlag": "v" * 200}
    analyses = [{"erkenntnisse": [{"aussage": "a" * 200, "dokument": "D1", "zitat": "z" * 100, "beleg_geprueft": True}] * 20, "widersprueche": []}]
    _, user, cut = context.fit("EDITOR", "umsetzung", {"auftrag": "x", "dokumente": docs, "analysen": analyses, "befunde": [finding] * 30}, 4096, "Temperatur")
    assert cut and 5 <= user.count("s" * 200) < 30 and "Temperatur 36,7" in user


def audit_with(text, stelle, quelle, seen=None):
    def model(r, b):
        if r.kind == "abschluss":
            if seen is not None:
                seen.append(r.user)
            return b | {"freigabe": False, "maengel": [{"mangel": text, "stelle": stelle, "quelle": quelle}]}
        return b
    return Scripted(model)


def test_unfounded_objection_is_returned_once_and_then_goes_to_the_user(make):
    seen = []
    sim = audit_with("Die Dosierung ist korrekt, doch die Korrektur fehlt.", "Paracetamol 500 mg", "Paracetamol 500 mg", seen)
    orch = make(simulated=sim)
    rid = example_run(orch)
    assert orch.execute(rid) == "pruefung_noetig"
    assert len(seen) == 2 and "Kein genannter Mangel ist belegt" in seen[1]
    assert sum(r.kind == "umsetzung" for r in sim.requests) == 1        # EDITOR wird nicht mit Scheinmängeln beschäftigt
    assert "ohne gültigen Beleg" in (orch.result_dir(rid) / "pruefbericht.md").read_text()


def test_founded_objection_still_triggers_corrections(make):
    sim = audit_with("Die Messart gehört nicht hinein.", "Ohrmessung", "Ohrmessung")
    orch = make(simulated=sim)
    assert orch.execute(example_run(orch)) == "pruefung_noetig"
    assert sum(r.kind == "umsetzung" for r in sim.requests) == 1       # gleiche Stelle und Quelle: kein Unterschied
    sim = audit_with("Angabe ist unklar.", "müde, trinkt wenig", "klagt über Gliederschmerzen")
    orch = make(simulated=sim, home=orch.config.home.parent / "h2")
    orch.execute(example_run(orch))
    assert sum(r.kind == "umsetzung" for r in sim.requests) == 2


def test_self_refuting_reasons():
    from aether.orchestrator import SELF_REFUTING
    for s in ("Die Dosierung ist korrekt, doch …", "Die Angabe ist jedoch korrekt übernommen.", "Der Wert stimmt mit der Quelle überein."):
        assert SELF_REFUTING.search(s), s
    for s in ("Der Wert ist nicht korrekt.", "Der korrekte Wert für 07:30 Uhr ist 36,7 °C.", "Das Knie ist falsch angegeben.", "Der Wert stimmt nicht mit der Quelle überein."):
        assert not SELF_REFUTING.search(s), s
