"""Test B – Fehlererkennung durch den Regelabgleich (ohne Sprachmodell)."""
import pytest
from conftest import EXAMPLES, example_run

from aether.factcheck import compare, extract_drugs, extract_values, quote_exists, split_change_notes
from aether.orchestrator import Orchestrator

SOURCE = (EXAMPLES / "quelle.txt").read_text()
DRAFT = (EXAMPLES / "entwurf.txt").read_text()


def high(text, source=SOURCE):
    return [f for f in compare(text, source) if f["schwere"] == "hoch"]


def test_example_errors_are_found_exactly():
    found = high(DRAFT)
    assert [(f["art"], f["stelle"]) for f in found] == [
        ("abweichung", "38,3 °C"), ("unbelegt", "Zusätzlich wurde ein Antibiotikum angeordnet.")]
    assert found[0]["quelle"] == "39,3 °C" and found[1]["quelle"] == "nicht angegeben"


def test_findings_reach_report_and_editor(make):
    orch = make()
    rid = example_run(orch)
    orch.execute(rid)
    report = (orch.result_dir(rid) / "pruefbericht.md").read_text()
    assert "38,3 °C" in report and "Antibiotikum" in report and "SIMULIERTER" in report


@pytest.mark.parametrize("text", ["Temperatur 39.3 °C", "39,3°C", "Temperatur: 39,30 Grad"])
def test_equivalent_spelling_is_no_error(text):
    assert not [f for f in high(text + " Paracetamol")]


@pytest.mark.parametrize("draft,source,count", [
    ("Gabe 0,5 g Paracetamol", "Gabe 500 mg Paracetamol", 0),
    ("Gabe 5 g Paracetamol", "Gabe 500 mg Paracetamol", 1),
    ("RR 120/80 mmHg", "RR 180/80 mmHg", 1),
    ("Amoxicillin angeordnet", "keine Anordnungen", 1),
    ("Antibiotika angeordnet", "Antibiotika wurden nicht angeordnet", 1),
    ("Keine Antibiotika angeordnet", "Antibiotika angeordnet", 1),
    ("Keine Antibiotika angeordnet", "Paracetamol", 1),      # nur: Paracetamol fehlt
    ("Paracetamolgabe erfolgt", "Paracetamol gegeben", 0),
    ("Im April geplant", "nichts", 0),
    ("Temperatur 38,3", "Temperatur 39,3", 1),
    ("maximal 4 x täglich", "maximal 3 x täglich", 1),
    ("dreimal täglich", "3x tgl.", 0),
    ("Schema 1-1-1", "Schema 1-0-1", 1),
    ("Schema 1 – 0 – 1", "Schema 1-0-1", 0),
])
def test_rules(draft, source, count):
    assert len(high(draft, source)) == count


def test_extraction_basics():
    assert ("Uhrzeit", "08:00") in extract_values("um 8 Uhr")
    assert ("Datum", "12.05.26") in extract_values("am 12.05.2026")
    assert set(extract_drugs("Ramipril und Metoprolol")) == {"ramipril", "metoprolol"}


def test_model_findings_need_real_quotes():
    base = {"art": "abweichung", "schwere": "hoch", "begruendung": "", "vorschlag": ""}
    good = base | {"stelle": "38,3 °C", "quelle": "39,3 °C"}
    invented = base | {"stelle": "41 °C", "quelle": "39,3 °C"}
    same = base | {"stelle": "Zimmer 4", "quelle": "Zimmer 4"}
    # So gemeldet von qwen3.5:9b: falsche Art, aber richtige Stelle
    mislabeled = base | {"art": "fehlend", "stelle": "Zusätzlich wurde ein Antibiotikum angeordnet.", "quelle": "nicht angegeben"}
    out = Orchestrator._check_findings([good, invented, same, mislabeled], DRAFT, SOURCE)
    assert [f["beleg_geprueft"] for f in out] == [True, False, True]
    assert quote_exists("„Zimmer  4“", SOURCE) and not quote_exists("Zimmer 5", SOURCE)


# Wörtlich so von qwen3.5:9b angehängt
NOTES = [
    "### Änderungen\n\n| Bereich | Vorher |\n| :--- | :--- |\n| Körpertemperatur | 38,3 °C |",
    "### Änderungen\n- Entfernung der unbelegten Angabe zur Anordnung eines Antibiotikums, da dies der Originalquelle widerspricht."]


@pytest.mark.parametrize("notes", NOTES)
def test_change_notes_with_false_values_are_split_off(notes):
    assert split_change_notes(f"# Bericht\n\n39,3 °C\n\n---\n\n{notes}", SOURCE) == ("# Bericht\n\n39,3 °C", notes)


@pytest.mark.parametrize("text", [
    "# Bericht\n\n## Änderungen\nParacetamol 500 mg bleibt bestehen.",         # belegt: bleibt
    "# Bericht\n\n## Änderungen\n38,3 °C\n\n## Verlauf\nmüde",               # mitten im Text: bleibt und wird beanstandet
    "## Änderungen\n38,3 °C",                                                 # sonst bliebe nichts übrig
    "# Bericht\nTemperatur 38,3 °C"])
def test_nothing_else_is_removed(text):
    assert split_change_notes(text, SOURCE) == (text, "")


def test_split_notes_are_disclosed(make):
    from conftest import Scripted

    def editor(req, base):
        if req.kind == "umsetzung":
            base["ergebnis"] += "\n\n" + NOTES[1]
        return base
    orch = make(simulated=Scripted(editor))
    rid = example_run(orch)
    assert orch.execute(rid) == "fertig"
    assert "Antibiotik" not in (orch.result_dir(rid) / "ergebnis.md").read_text()
    assert "Automatisch aus dem Ergebnis abgetrennt" in (orch.result_dir(rid) / "pruefbericht.md").read_text()


def test_quote_with_gap_must_stay_within_one_entry():
    from aether.factcheck import quote_exists
    text = "16.11.2026, Nachtdienst\nSchläft ruhig.\n\n17.11.2026, Frühdienst\nIsst gut.\nAuf das Gesäß gerutscht."
    assert quote_exists("17.11.2026, Frühdienst ... Auf das Gesäß gerutscht.", text)
    assert quote_exists("17.11.2026 […] Gesäß gerutscht", text)
    assert not quote_exists("16.11.2026, Nachtdienst ... Auf das Gesäß gerutscht.", text)
    assert not quote_exists("Auf das Gesäß ... 17.11.2026", text)
    assert not quote_exists("...", text)
