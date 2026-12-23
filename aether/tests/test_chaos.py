"""Koordination unter Störungen: Der Simulator antwortet zufällig falsch, kaputt oder gar nicht."""
import json
import random

import pytest
from conftest import Scripted, example_run, handovers

from aether.orchestrator import FINAL, MAX_CORRECTIONS, StepFailed
from aether.providers import ProviderError
from aether.providers.base import Completion


class Chaos(Scripted):
    def __init__(self, seed: int):
        super().__init__()
        self.rng = random.Random(seed)

    def complete(self, model, request):
        roll = self.rng.random()
        if roll < 0.12:
            raise ProviderError("ollama_verbindung", "Verbindung unterbrochen.", True)
        if roll < 0.2:
            return Completion(self.rng.choice(["", "{", "[]", '{"summary": 1}', "null"]), "simulator", "simuliert")
        return super().complete(model, request)

    def answer(self, request, docs):
        p, roll = super().answer(request, docs), self.rng.random()
        if request.kind == "plan" and roll < 0.5:
            p["teilaufgaben"] = [{"titel": f"T{i}", "auftrag": "x", "dokumente": self.rng.choice([[], ["D1"], ["D2", "D2"], ["D9"], ["D1", "D2"]])} for i in range(self.rng.randrange(7))]
        elif request.kind == "analyse" and roll < 0.5:
            p["erkenntnisse"] = [{"aussage": "erfunden", "dokument": "D7", "zitat": "gibt es nicht"}] * 3
        elif request.kind == "pruefung" and roll < 0.5:
            p["befunde"] = [{"art": "unbelegt", "schwere": "hoch", "stelle": s, "quelle": q, "begruendung": "ist korrekt, aber falsch", "vorschlag": s}
                            for s, q in (("39,3 °C", "39,3 °C"), ("gibt es nicht", "auch nicht"), ("", ""))]
        elif request.kind == "umsetzung" and roll < 0.5:
            p["ergebnis"] = self.rng.choice(["Temperatur 38,3 °C, Antibiotikum begonnen.", "   ", "Paracetamol 500 mg", p["ergebnis"] + "\n## Änderungen\n38,3 °C"])
        elif request.kind == "abschluss" and roll < 0.6:
            p |= {"freigabe": self.rng.random() < 0.4, "maengel": [{"mangel": "m", "stelle": self.rng.choice(["", "39,3 °C", "erfunden"]), "quelle": ""}]}
        return p


@pytest.mark.parametrize("seed", range(40))
def test_every_run_ends_cleanly(make, seed):
    orch = make(simulated=Chaos(seed))
    rid = example_run(orch)
    for _ in range(40):
        done = {s["checkpoint"]: s["payload"] for s in orch.store.steps(rid) if s["status"] == "fertig"}
        status = orch.execute(rid)
        after = {s["checkpoint"]: s["payload"] for s in orch.store.steps(rid)}
        assert all(after[c] == p for c, p in done.items())      # fertige Schritte bleiben beim Fortsetzen unverändert
        assert status in (*FINAL, "fehler")
        if status in FINAL:
            break
    assert status in FINAL
    steps = [s["checkpoint"] for s in orch.store.steps(rid) if s["status"] == "fertig"]
    assert sum(c.startswith("editor.") for c in steps) <= 1 + MAX_CORRECTIONS
    result = (orch.result_dir(rid) / "ergebnis.md").read_text()
    assert result.strip()
    if status == "fertig":      # Freigabe nur ohne nachweisbar falsche Werte
        assert "38,3" not in result and "Antibiotikum begonnen" not in result
    assert all(set(h) == {"task_id", "run_id", "agent_id", "status", "summary", "evidence", "blockers", "next_action", "checkpoint"} for h in handovers(orch, rid))
    json.loads(orch.config.dashboard_path.read_text())
    try:
        orch.ask(rid, "Wurde sie ins Krankenhaus gebracht?")
    except StepFailed:
        pass
    assert orch.store.run(rid)["status"] == status
