"""Zuordnung von Werten zu Datum und Uhrzeit, Widersprüche zwischen Quellen (reine Regeln)."""
import pytest

from aether.assignment import check_assignment, conflicts, daypart_warnings

BERICHT = """Pflegebericht, Zeitraum 12.11.2026 bis 14.11.2026
12.11.2026, 07:30 Uhr, Frühdienst
Temperatur 36,6 °C, Blutdruck 128/76 mmHg.
13.11.2026, 07:30 Uhr, Frühdienst
Temperatur 36,8 °C, Blutdruck 132/80 mmHg.
13.11.2026, 15:00 Uhr, Spätdienst
Temperatur 39,3 °C. Anordnung: Paracetamol 500 mg bei Temperatur über 38,5 °C. Verabreicht um 15:20 Uhr.
13.11.2026, 22:30 Uhr, Nachtdienst
Temperatur 37,8 °C.
"""
TABELLE = "Datum Uhrzeit Temp RR\n12.11.2026 07:30 36,6 °C 128/76 mmHg\n13.11.2026 07:30 36,8 °C 132/80 mmHg\n13.11.2026 15:00 39,3 °C 140/85 mmHg"
TAG = "Datum: 12.05.2026\n08:00 Uhr: Temperatur 37,2 °C\n18:00 Uhr: Temperatur 38,9 °C\n"


@pytest.mark.parametrize("source,text,wrong", [
    (BERICHT, "Am 13.11.2026 um 15:00 Uhr betrug die Temperatur 39,3 °C.", 0),
    (BERICHT, "Am 13.11.2026 um 15:00 Uhr betrug die Temperatur 37,8 °C.", 1),       # falsche Uhrzeit
    (BERICHT, "Am 12.11.2026 wurden 39,3 °C gemessen.", 1),                          # falscher Tag
    (BERICHT, "Am 13.11. wurden 39,3 °C gemessen.", 0),
    (BERICHT, "Am 13.11.2026 klagte sie über Frösteln. Um 22:30 Uhr waren es 39,3 °C.", 1),   # Datum aus dem Satz davor
    (BERICHT, "Am 13.11.2026 um 15:20 Uhr Paracetamol wegen 39,3 °C gegeben.", 0),
    (BERICHT, "Am 12.11.2026 galt: Paracetamol bei Temperatur über 38,5 °C.", 0),    # Bedingung, kein Messwert
    (BERICHT, "Am 13.11.2026 stieg die Temperatur von 36,8 °C um 07:30 Uhr auf 39,3 °C um 15:00 Uhr.", 0),
    (BERICHT, "Die Temperatur schwankte zwischen 36,6 °C und 39,3 °C.", 0),
    (BERICHT, "Am 13.11.2026 waren es 41,0 °C.", 0),                                  # meldet der allgemeine Abgleich
    (BERICHT, "Blutdruck am 12.11.2026: 132/80 mmHg.", 1),
    (TABELLE, "Am 12.11.2026 um 07:30 Uhr 36,6 °C.", 0),
    (TABELLE, "Am 13.11.2026 um 07:30 Uhr 39,3 °C.", 1),
    (TAG, "Um 08:00 Uhr lag die Temperatur bei 38,9 °C.", 1),
    (TAG, "Um 18:00 Uhr lag die Temperatur bei 38,9 °C.", 0),
    ("Temperatur 39,3 °C", "Am 01.01.2026 waren es 39,3 °C.", 0)])
def test_assignment(source, text, wrong):
    found = check_assignment(text, [("D1", source)])
    assert len(found) == wrong, found


def test_finding_names_the_right_value():
    [f] = check_assignment("Am 13.11.2026 um 15:00 Uhr betrug die Temperatur 37,8 °C.", [("D1", BERICHT)])
    assert "sondern bei: 13.11.26, 22:30 Uhr" in f["begruendung"] and f["quelle"] == "39,3 °C"


def test_source_agrees_with_itself():
    assert check_assignment(BERICHT, [("D1", BERICHT)]) == [] and check_assignment(TABELLE, [("D1", TABELLE)]) == []


def test_conflicting_sources():
    kurve = "13.11.2026 15:00 38,9 °C\n13.11.2026 22:30 37,8 °C"
    [f] = conflicts([("D1", BERICHT), ("D2", kurve)])
    assert "D1 nennt 39,3 °C, D2 nennt 38,9 °C" in f["begruendung"]
    assert conflicts([("D1", BERICHT), ("D2", TABELLE.replace("140/85 mmHg", ""))]) == []
    assert conflicts([("D1", BERICHT)]) == []


def test_dayparts():
    assert daypart_warnings("Am Abend um 15:00 Uhr waren es 39,3 °C.")
    assert not daypart_warnings("Am Abend um 22:30 Uhr waren es 37,8 °C. Nachts um 02:00 Uhr schlief sie. Morgens um 7 Uhr wach.")


PLAN_A = "Paracetamol 500 mg oral, maximal 3 x täglich.\nIbuprofen 400 mg 1-0-1\nRamipril 5 mg 1-0-0"
PLAN_B = "Medikationsplan\nParacetamol 1 g oral\nRamipril 5 mg 1-0-1."


def test_dose_belongs_to_its_drug():
    from aether.assignment import check_doses
    found = check_doses("Paracetamol 400 mg gegeben. Ibuprofen 400 mg 1-0-0. Ramipril 5 mg.", [("D1", PLAN_A)])
    assert [f["stelle"] for f in found] == ["400 mg", "1-0-0"]
    assert check_doses(PLAN_A, [("D1", PLAN_A)]) == []


def test_result_must_name_both_sides_of_a_conflict():
    from aether.assignment import one_sided
    pairs = [("D1", PLAN_A), ("D2", PLAN_B)]
    found = conflicts(pairs)
    assert [f["begruendung"].split(":")[0] for f in found] == ["Die Quellen widersprechen sich bei Paracetamol", "Die Quellen widersprechen sich bei Ramipril"]
    assert len(one_sided("Paracetamol 500 mg", pairs, found)) == 1
    assert one_sided("Paracetamol: D1 nennt 500 mg, D2 nennt 1 g.", pairs, found) == []


def conflict_run(orch, tmp_path):
    pid = orch.store.create_project("W")
    ids = []
    for name, text in (("a.txt", PLAN_A), ("b.txt", PLAN_B)):
        (tmp_path / name).write_text(text)
        ids.append(orch.add_file(pid, tmp_path / name, "quelle"))
    return orch.create("Fasse die Medikation zusammen.", ids, pid)


def test_conflict_reaches_editor_and_blocks_a_one_sided_result(make, tmp_path):
    from conftest import Scripted
    sim = Scripted(lambda r, b: b | {"ergebnis": "Paracetamol 500 mg, Ramipril 1-0-0, Ibuprofen 400 mg"} if r.kind == "umsetzung" else b)
    orch = make(simulated=sim)
    rid = conflict_run(orch, tmp_path)
    assert orch.execute(rid) == "pruefung_noetig"
    first = next(r for r in sim.requests if r.kind == "umsetzung")
    assert "D1 nennt 500 mg, D2 nennt 1 g" in first.user
    good = make(home=tmp_path / "h2")       # der Simulator übernimmt beide Quellen vollständig
    rid = conflict_run(good, tmp_path)
    assert good.execute(rid) == "fertig"
    assert "Die Quellen widersprechen sich bei Paracetamol" in (good.result_dir(rid) / "pruefbericht.md").read_text()


def test_question_is_corrected_once_with_the_reason(make):
    from conftest import Scripted, example_run
    asked = []

    def model(r, b):
        if r.kind != "antwort":
            return b
        asked.append(r.user)
        bad = {"antwort": "Nein, sie war nicht im Krankenhaus. Die Temperatur war 38,3 °C.", "belege": []}
        good = {"antwort": "In den Quellen nicht angegeben.", "belege": []}
        return b | (bad if len(asked) == 1 else good)
    orch = make(simulated=Scripted(model))
    rid = example_run(orch)
    orch.execute(rid)
    p = orch.ask(rid, "War Frau Muster im Krankenhaus?")
    assert len(asked) == 2 and "ZURÜCKGEWIESEN" in asked[1] and "„Krankenhaus“ kommt in keiner Quelle vor" in asked[1]
    assert p["antwort"] == "In den Quellen nicht angegeben." and p["warnungen"] == [] and p["nachgebessert"]


def test_uncorrected_answer_is_shown_with_a_warning(make):
    from conftest import Scripted, example_run
    orch = make(simulated=Scripted(lambda r, b: b | {"antwort": "Ja, ins Krankenhaus.", "belege": []} if r.kind == "antwort" else b))
    rid = example_run(orch)
    orch.execute(rid)
    assert "Achtung: „Krankenhaus“ kommt in keiner Quelle vor" in orch.format_answer(orch.ask(rid, "War Frau Muster im Krankenhaus?"))


def test_prompt_frame_is_stable_for_the_same_documents_only():
    from aether.agents import build_prompt
    def head(text, question):
        return build_prompt("THANOS", "antwort", {"auftrag": "x", "dokumente": [{"label": "D1", "name": "a", "role": "quelle", "text": text}], "frage": question})[1][:60]
    assert head("abc", "eins") == head("abc", "zwei") != head("abd", "eins")


def test_auditor_cannot_reject_a_correctly_reported_conflict(make, tmp_path):
    from conftest import Scripted

    def model(r, b):
        if r.kind == "abschluss":
            return b | {"freigabe": False, "maengel": [
                {"mangel": "Ramipril-Dosierung unstimmig", "stelle": "Ramipril 5 mg 1-0-0", "quelle": "Ramipril 5 mg 1-0-1."},
                {"mangel": "Paracetamol 500 mg stimmt nicht mit 1 g überein", "stelle": "", "quelle": ""}]}
        return b
    orch = make(simulated=Scripted(model))
    rid = conflict_run(orch, tmp_path)
    assert orch.execute(rid) == "fertig"
    report = (orch.result_dir(rid) / "pruefbericht.md").read_text()
    assert "Bitte fachlich klären" in report and "nur wegen des Widerspruchs" in report


def test_other_objections_are_not_excused_by_a_conflict():
    from aether.assignment import about_conflict
    found = conflicts([("D1", PLAN_A), ("D2", PLAN_B)])
    assert about_conflict("Paracetamol 500 mg statt 1 g", found)
    assert not about_conflict("Ibuprofen 400 mg fehlt", found)
    assert not about_conflict("Paracetamol 500 mg und 750 mg genannt", found)
    assert not about_conflict("Die Allergie fehlt", found)


def test_daily_maximum_is_not_a_conflicting_dose():
    assert conflicts([("D1", "Paracetamol 500 mg bei Schmerzen"), ("D2", "Paracetamol maximal 3 g am Tag")]) == []
    assert len(conflicts([("D1", "Paracetamol 500 mg bei Schmerzen"), ("D2", "Paracetamol 1000 mg, maximal 3 g am Tag")])) == 1


def test_criticism_of_the_sources_is_sorted_out_step_by_step(make, tmp_path):
    from conftest import Scripted
    tries = []

    def model(r, b):
        if r.kind != "abschluss":
            return b
        tries.append(r.user)
        known = {"mangel": "Ramipril-Dosierung unstimmig", "stelle": "Ramipril 5 mg 1-0-0", "quelle": "Ramipril 5 mg 1-0-1."}
        other = {"mangel": "Im Arztbrief fehlt die Allergie", "stelle": "nicht angegeben", "quelle": "nicht angegeben"}
        return b | {"freigabe": False, "maengel": [known, other] if len(tries) == 1 else [known]}
    orch = make(simulated=Scripted(model))
    rid = conflict_run(orch, tmp_path)
    assert orch.execute(rid) == "fertig"
    assert len(tries) == 2 and "Im Arztbrief fehlt" in tries[1].split("ZURÜCKGEWIESEN")[1] and "Ramipril" not in tries[1].split("ZURÜCKGEWIESEN")[1]


def test_result_must_not_decide_a_conflict():
    from aether.assignment import decided
    found = conflicts([("D1", "Ramipril 5 mg 1-0-0"), ("D2", "Ramipril 2,5 mg 1-0-0")])
    # wörtlich aus einem echten Lauf mit einem kleinen Modell
    bad = ("Hinweis: Die Dosis von Ramipril wurde in beiden Dokumenten unterschiedlich angegeben (5 mg im Medikationsplan, 2,5 mg im Arztbrief). "
           "Die Angabe von 2,5 mg wird als aktuell akzeptiert, da der Arztbrief zeitlich vor dem Medikationsplan liegt.")
    assert len(decided(bad, found)) == 1
    assert len(decided("Ramipril 5 mg gilt als maßgeblich.", found)) == 1
    for good in ("Es ist unklar, ob 5 mg als aktuell angenommen werden kann.", "Ramipril: D1 nennt 5 mg, D2 nennt 2,5 mg. Bitte ärztlich klären.",
                 "Metoprolol 47,5 mg gilt als richtig.", "## Aktueller Medikationsplan: Ramipril 5 mg"):
        assert decided(good, found) == []


def test_list_must_show_both_sides_or_flag_the_conflict():
    pairs = [("D1", "Ramipril 5 mg 1-0-0"), ("D2", "Ramipril 2,5 mg 1-0-0")]
    found, note = conflicts(pairs), "\n\nDie Dosis unterscheidet sich (5 mg vs. 2,5 mg)."
    from aether.assignment import one_sided
    # gekürzt aus einem echten Lauf mit einem kleinen Modell
    assert "Liste nennt nur eine Seite" in one_sided("- Ramipril 2,5 mg 1-0-0\n- Metoprolol 47,5 mg" + note, pairs, found)[0]["begruendung"]
    for good in ("- Ramipril: D1 5 mg, D2 2,5 mg", "## Plan\n- Ramipril 5 mg\n## Brief\n- Ramipril 2,5 mg", "- Ramipril 5 mg (Widerspruch, siehe unten)",
                 "| Ramipril | 5 mg | 2,5 mg | klären |"):
        assert one_sided(good + note, pairs, found) == [], good
