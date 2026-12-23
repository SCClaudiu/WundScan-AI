"""Erfüllt das Ergebnis zählbare Vorgaben und den Änderungswunsch?"""
import pytest
from conftest import Scripted, example_run

from aether.request import unmet

# Ergebnis eines echten Laufs: „in höchstens drei Sätzen“ verlangt, vier geliefert und trotzdem freigegeben
FOUR = """# ÜBERGABEBERICHT

Frau Muster, Zimmer 4, hatte am 12.05.2026 um 08:00 Uhr eine Körpertemperatur von 39,3 °C.
Sie ist müde, trinkt wenig und klagt über Gliederschmerzen.
Ärztlich angeordnet wurde Paracetamol 500 mg oral bei Fieber über 38,5 °C, maximal 3 x täglich.
Um 08:15 Uhr wurde Paracetamol 500 mg gegeben."""


@pytest.mark.parametrize("wish, text, broken", [
    ("Fasse das Ergebnis in höchstens drei Sätzen zusammen.", FOUR, True),
    ("Fasse in maximal 4 Sätzen zusammen.", FOUR, False),
    ("Bitte auf drei kurze Sätze kürzen.", FOUR, True),
    ("höchstens 10 Wörter", FOUR, True),
    ("maximal 3 Stichpunkte", "- a\n- b\n- c\n- d", True),
    ("maximal 3 Stichpunkte", "- a\n- b\n- c", False),
    ("höchstens zwei Sätze", "Am 24.10. war Dr. Beispiel da, z. B. zur Visite. Danach Ruhe.", False),
    ("mindestens fünf Sätze", "Einer.", False),
    ("Paracetamol maximal 3 x täglich prüfen", FOUR, False),
    ("Prüfe den Entwurf gegen die Quelle.", FOUR, False),
])
def test_length_limits(wish, text, broken):
    assert bool(unmet(wish, text)) == broken


def revise(make, texts):
    """Erster Lauf normal, danach liefert EDITOR der Reihe nach die angegebenen Texte."""
    queue, seen = [], []

    def model(r, b):
        if r.kind == "umsetzung" and queue:
            seen.append(r.user)
            return b | {"ergebnis": queue.pop(0) if len(queue) > 1 else queue[0]}
        return b
    orch = make(simulated=Scripted(model))
    rid = example_run(orch)
    assert orch.execute(rid) == "fertig"
    old = orch.store.payload(rid, "editor.umsetzung.0")["ergebnis"]
    queue += [old if t is None else t for t in texts]
    new = orch.revise(rid, "Fasse in höchstens zwei Sätzen zusammen.")
    return orch, new, orch.execute(new), seen


def test_unchanged_result_is_sent_back_and_then_accepted(make):
    orch, rid, status, seen = revise(make, [None, "Temperatur 39,3 °C. Paracetamol 500 mg gegeben."])
    assert status == "fertig" and len(seen) == 2
    assert "unverändert" in seen[1].split("ZURÜCKGEWIESEN")[1] and "höchstens zwei" in seen[1]


def test_ignored_wish_is_never_released(make):
    orch, rid, status, seen = revise(make, [None])
    assert status == "pruefung_noetig" and len(seen) <= 4
    assert "Änderungswunsch wurde nicht ausgeführt" in (orch.result_dir(rid) / "pruefbericht.md").read_text()
