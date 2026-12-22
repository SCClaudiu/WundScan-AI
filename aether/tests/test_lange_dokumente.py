"""Lange Dokumente (simulierte Antworten, echter Orchestrator)."""
import random

import pytest
from conftest import EXAMPLES, Scripted

from aether import context
from aether.providers.base import estimate_tokens

DRAFT = (EXAMPLES / "entwurf.txt").read_text()
SOURCE = (EXAMPLES / "quelle.txt").read_text()
FILLER = "\n\n".join(f"Eintrag {i}: Bewohnerin nimmt am Angebot teil, isst gut und wirkt ausgeglichen. Keine Besonderheiten im Dienst." for i in range(700))


def long_run(orch, tmp_path, source=None, draft=DRAFT):
    pid = orch.store.create_project("Lang")
    (tmp_path / "akte.txt").write_text(source or FILLER + "\n\n" + SOURCE + "\n\n" + FILLER)
    ids = [orch.add_file(pid, tmp_path / "akte.txt", "quelle")]
    if draft:
        (tmp_path / "e.txt").write_text(draft)
        ids.append(orch.add_file(pid, tmp_path / "e.txt", "entwurf"))
    return orch.create("Prüfe den Entwurf gegen die Quelle.", ids, pid)


@pytest.mark.parametrize("seed", range(20))
def test_split_loses_nothing(seed):
    rnd = random.Random(seed)
    text = "".join(rnd.choice(["Wort ", "x" * 40, "\n", "\n\n", "Satz. ", "39,3 °C "]) for _ in range(rnd.randint(0, 400)))
    size = rnd.choice([10, 50, 500])
    parts = context.split(text, size)
    assert "".join(text[a:b] for a, b in parts) == text
    assert all(b - a <= size for a, b in parts)


def test_long_source_runs_and_nothing_is_too_long(make, tmp_path):
    sim = Scripted(lambda r, b: b | {"ergebnis": SOURCE} if r.kind == "umsetzung" else b)
    orch = make(simulated=sim)
    rid = long_run(orch, tmp_path)
    assert orch.execute(rid) == "fertig"
    budget = orch.router.input_budget("ANALYST")
    assert all(estimate_tokens(r.system + r.user) <= budget for r in sim.requests)
    # ANALYST hat jeden Eintrag gesehen
    seen = "".join(r.user for r in sim.requests if r.kind == "analyse")
    assert all(f"Eintrag {i}:" in seen for i in range(700)) and "39,3" in seen
    # Der Regelabgleich fand trotz Länge genau die zwei bekannten Fehler
    high = [f for f in orch.store.payload(rid, "verifier.pruefung")["befunde"] if f["schwere"] == "hoch"]
    assert any("38,3" in f["begruendung"] for f in high) and any("ntibioti" in f["begruendung"] for f in high)
    # Die entscheidende Stelle steht im Auszug, obwohl sie mitten im Dokument liegt
    for r in sim.requests:
        if r.kind != "plan":
            continue
        assert 'auszug="ja"' in r.user
    for r in (r for r in sim.requests if r.kind in ("pruefung", "umsetzung", "abschluss")):
        assert "39,3" in r.user and "[… Auslassung …]" in r.user and "HINWEIS" in r.user
    assert "nur mit wörtlichen Auszügen" in (orch.result_dir(rid) / "pruefbericht.md").read_text()


def test_section_gaps_are_not_passed_on(make, tmp_path):
    def model(r, b):
        if r.kind == "analyse":
            b["erkenntnisse"].append({"aussage": "Kein Sturz dokumentiert", "dokument": "D1", "zitat": "nicht angegeben"})
        return b
    sim = Scripted(model)
    orch = make(simulated=sim)
    orch.execute(long_run(orch, tmp_path))
    assert not any("Kein Sturz" in r.user for r in sim.requests)
    analyses = [r.user for r in sim.requests if r.kind == "analyse"]
    assert all("NUR EINEN ABSCHNITT" in u and 'rolle="entwurf"' not in u for u in analyses)


def test_short_documents_are_unchanged(make):
    from conftest import example_run
    sim = Scripted()
    orch = make(simulated=sim)
    rid = example_run(orch)
    orch.execute(rid)
    assert not any("auszug=" in r.user or "abschnitt=" in r.user for r in sim.requests)
    assert orch.scope_note(rid) == ""


def test_sections_survive_changed_context_size(make, tmp_path):
    fail = [True]

    def short(r, b):        # der Simulator gibt sonst den ganzen Auszug als Ergebnis zurück
        return b | {"ergebnis": SOURCE} if r.kind == "umsetzung" else b

    def flaky(r, b):
        return {} if fail[0] and r.kind == "analyse" and "Eintrag 400:" in r.user else b
    orch = make(simulated=Scripted(flaky))
    rid = long_run(orch, tmp_path, draft=None)
    assert orch.execute(rid) == "fehler"
    plan = orch.store.payload(rid, "thanos.plan")["abschnitte"]
    fail[0] = False
    home = tmp_path / "home"
    orch.store.close()
    again = make(simulated=(sim := Scripted(short)), home=home, num_ctx=12000)
    assert again.execute(rid) in ("fertig", "pruefung_noetig"), again.store.rows("SELECT checkpoint, detail FROM errors")
    assert again.store.payload(rid, "thanos.plan")["abschnitte"] == plan
    assert 0 < sum(r.kind == "analyse" for r in sim.requests) < len(plan)


def test_missing_in_excerpt_is_no_proof(make, tmp_path):
    claim = "Bewohnerin nimmt am Angebot teil"

    def model(r, b):
        if r.kind == "umsetzung":
            return b | {"ergebnis": SOURCE + "\n" + claim}
        if r.kind == "pruefung":
            b["befunde"] = [{"art": "unbelegt", "schwere": "hoch", "stelle": claim, "quelle": "nicht angegeben", "begruendung": "x", "vorschlag": ""}]
        return b
    orch = make(simulated=Scripted(model))
    rid = long_run(orch, tmp_path, draft=DRAFT + "\n" + claim)
    assert orch.execute(rid) == "fertig"
    assert "Modell sah nur einen Auszug" in (orch.result_dir(rid) / "pruefbericht.md").read_text()


def test_too_long_draft_is_refused_early(make, tmp_path):
    sim = Scripted()
    orch = make(simulated=sim)
    rid = long_run(orch, tmp_path, draft=FILLER)
    assert orch.execute(rid) == "fehler"
    assert [r.kind for r in sim.requests] == ["plan"]
    assert orch.store.rows("SELECT code FROM errors") == [{"code": "entwurf_zu_lang"}]


def test_findings_stay_readable_for_long_sources():
    from aether.factcheck import compare
    found = compare("Temperatur 41,9 °C", "\n".join(f"Temperatur {36 + i / 100:.2f} °C".replace(".", ",") for i in range(300)))
    assert len(found) < 30 and all(len(f["begruendung"]) < 300 for f in found)


def test_excerpt_keeps_the_date_of_an_entry():
    entry = "13.11.2026, 15:00 Uhr, Spätdienst\n" + "Unauffälliger Verlauf ohne Besonderheiten. " * 9 + "Dann Sturz im Badezimmer."
    text = FILLER + "\n\n" + entry + "\n\n" + FILLER
    [d] = context._excerpts([{"text": text}], "Sturz Badezimmer", [], 3000)
    assert "Dann Sturz im Badezimmer." in d["text"] and "13.11.2026" in d["text"] and d["auszug"]


def test_cited_passage_is_preferred():
    text = FILLER + "\n\nXylophon spielt leise.\n\n" + FILLER
    [d] = context._excerpts([{"text": text}], "Bewohnerin Angebot", ["Xylophon spielt leise."], 2500)
    assert "Xylophon" in d["text"] and len(d["text"]) <= 2500


def test_closest_source_value_is_listed_first():
    from aether.factcheck import compare
    found = compare("Temperatur 38,3 °C", "\n".join(f"Temperatur {v} °C" for v in "36,4 36,5 36,6 36,7 36,8 36,9 37,0 39,3".split()))
    assert found[0]["quelle"].startswith("39,3 °C; 37,0 °C")


def test_completeness_objection_from_excerpts_goes_to_the_user(make, tmp_path):
    def model(r, b):
        if r.kind == "umsetzung":
            return b | {"ergebnis": SOURCE}
        return b | {"freigabe": False, "maengel": [{"mangel": "Singrunde fehlt", "stelle": "nicht angegeben", "quelle": ""}]} if r.kind == "abschluss" else b
    sim = Scripted(model)
    orch = make(simulated=sim)
    rid = long_run(orch, tmp_path)
    assert orch.execute(rid) == "pruefung_noetig"
    assert sum(r.kind == "umsetzung" for r in sim.requests) == 1
    assert "Singrunde fehlt" in (orch.result_dir(rid) / "pruefbericht.md").read_text()
