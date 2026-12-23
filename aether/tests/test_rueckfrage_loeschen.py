"""Rückfragen zum Ergebnis und vollständiges Löschen."""
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import Scripted, example_run

from aether.orchestrator import RunBusy, StepFailed

SECRET = "PRIVAT-TEST-4711"


def answer(text, quote="", doc="D1"):
    def override(r, b):
        return {"summary": "s", "antwort": text, "belege": [{"dokument": doc, "zitat": quote}] if quote else []} if r.kind == "antwort" else b
    return override


def finished(make, **kw):
    orch = make(**kw)
    rid = example_run(orch)
    assert orch.execute(rid) == "fertig"
    return orch, rid


def test_question_sees_result_and_history_but_changes_nothing(make):
    sim = Scripted(answer("Weil die Quelle 39,3 °C nennt."))
    orch, rid = finished(make, simulated=sim)
    files = {p: p.read_bytes() for p in orch.result_dir(rid).iterdir()}
    orch.ask(rid, "Warum wurde die Temperatur geändert?")
    orch.ask(rid, "Und das Antibiotikum?")
    last = sim.requests[-1]
    assert last.agent == "THANOS" and "FRAGE DES BENUTZERS:\nUnd das Antibiotikum?" in last.user
    assert "Warum wurde die Temperatur geändert?" in last.user and 'art="ergebnis"' in last.user and "38,3" in last.user
    assert orch.store.run(rid)["status"] == "fertig"
    assert files == {p: p.read_bytes() for p in orch.result_dir(rid).iterdir()}
    assert "Antibiotikum?" not in orch.config.dashboard_path.read_text()


def test_unsupported_answer_is_flagged(make):
    orch, rid = finished(make, simulated=Scripted(answer("Gemessen wurden 38,3 °C und 41,7 °C.", "frei erfunden")))
    p = orch.ask(rid, "Welche Werte?")
    text = orch.format_answer(p)
    assert len(p["warnungen"]) == 2
    assert any("38,3" in w and "nur im Entwurf" in w for w in p["warnungen"])
    assert any("41,7" in w and "nur im Entwurf" not in w for w in p["warnungen"])
    assert "Beleg nicht auffindbar" in text


def test_question_needs_finished_run_and_same_mode(make):
    orch = make()
    rid = example_run(orch)
    with pytest.raises(ValueError, match="Abschluss"):
        orch.ask(rid, "?")
    orch.execute(rid)
    with pytest.raises(ValueError, match="Modus TEST"):
        make(mode="LOCAL").ask(rid, "?")


def test_failed_question_leaves_run_intact(make):
    orch, rid = finished(make, simulated=Scripted(lambda r, b: {} if r.kind == "antwort" else b))
    before = orch.store.steps(rid)
    with pytest.raises(StepFailed):
        orch.ask(rid, "?")
    assert orch.store.steps(rid) == before and orch.store.run(rid)["status"] == "fertig"


def test_killed_question_is_cleaned_up(make, tmp_path):
    root, home = Path(__file__).parent.parent, tmp_path / "home"
    code = f"""
import os, signal, sys
sys.path[:0] = [{str(root / 'src')!r}, {str(root / 'tests')!r}]
from pathlib import Path
from conftest import example_run
from aether.config import Config
from aether.orchestrator import Orchestrator
orch = Orchestrator(Config.load(Path({str(home)!r}), mode="TEST"))
rid = example_run(orch)
orch.execute(rid)
orch.on_event = lambda e: os.kill(os.getpid(), signal.SIGKILL) if "rueckfrage" in e["checkpoint"] else None
orch.ask(rid, "Frage?")
"""
    assert subprocess.run([sys.executable, "-c", code], timeout=60).returncode == -signal.SIGKILL
    orch = make(home=home)
    [run] = orch.store.rows("SELECT * FROM runs")
    assert any("rueckfrage" in s["checkpoint"] for s in orch.store.steps(run["id"]))
    assert orch.recover() == []
    assert not any("rueckfrage" in s["checkpoint"] for s in orch.store.steps(run["id"]))


def secret_project(orch, tmp_path, marker):
    doc = tmp_path / f"{marker}.txt"
    doc.write_text(f"Kennung {marker}\nTemperatur 39,3 °C\n" * 200)
    pid = orch.store.create_project(f"Projekt {marker}")
    rid = orch.create(f"Prüfe {marker}", [orch.add_file(pid, doc, "quelle")], pid)
    orch.execute(rid)
    orch.ask(rid, f"Was ist {marker}?")
    orch.store.add_message("Du", "THANOS", marker, project_id=pid)
    return pid, rid, doc


def traces(home, marker):
    return [p.name for p in home.rglob("*") if p.is_file() and marker.encode() in p.read_bytes()]


def test_delete_removes_every_trace_on_disk(make, tmp_path):
    orch, home = make(), tmp_path / "home"
    keep, keep_run, _ = secret_project(orch, tmp_path, "BLEIBT-0815")
    pid, rid, doc = secret_project(orch, tmp_path, SECRET)
    original = doc.read_bytes()
    assert traces(home, SECRET) and orch.config.dashboard_path.exists()
    orch.delete_project(pid)
    assert traces(home, SECRET) == []            # Rohbytes von Datenbank, WAL und Ergebnisordner
    assert rid.encode() not in b"".join(p.read_bytes() for p in home.rglob("*") if p.is_file())
    assert not orch.result_dir(rid).exists() and not orch.config.dashboard_path.exists()
    assert doc.read_bytes() == original
    assert orch.store.payload(keep_run, "thanos.plan") and (orch.result_dir(keep_run) / "ergebnis.md").exists()
    assert orch.store.rows("PRAGMA foreign_key_check") == []
    assert json.dumps(orch.store.rows("SELECT id FROM projects")) == json.dumps([{"id": keep}])


def test_delete_is_refused_while_running(make):
    orch, rid = finished(make)
    pid = orch.store.run(rid)["project_id"]
    with orch._exclusive(), pytest.raises(RunBusy):
        orch.delete_project(pid)
    assert orch.store.run_documents(rid)


def test_cli_question_and_delete(make, tmp_path):
    orch, rid = finished(make)
    pid = orch.store.run(rid)["project_id"]
    env = os.environ | {"PYTHONPATH": str(Path(__file__).parent.parent / "src")}

    def cli(*args):
        return subprocess.run([sys.executable, "-m", "aether", "--modus", "TEST", "--home", str(tmp_path / "home"), *args],
                              capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
    assert "[SIMULIERT]" in cli("frage", "Warum?").stdout
    assert pid in cli("projekte").stdout
    assert cli("loeschen", pid).returncode == 1 and pid in cli("projekte").stdout       # ohne Bestätigung passiert nichts
    assert cli("loeschen", pid, "--ja").returncode == 0 and pid not in cli("projekte").stdout


def test_revise_result_in_a_fully_checked_new_run(make):
    from conftest import Scripted
    sim = Scripted()
    orch = make(simulated=sim)
    rid = example_run(orch)
    with pytest.raises(ValueError):
        orch.revise(rid, "kürzer")
    orch.execute(rid)
    before = (orch.result_dir(rid) / "ergebnis.md").read_bytes()
    new = orch.revise(rid, "Kürze die Zusammenfassung.")
    docs = orch.store.run_documents(new)
    assert [(d["role"], d["name"].startswith("Ergebnis_")) for d in docs] == [("quelle", False), ("entwurf", True)]
    assert "38,3" not in docs[1]["text"] and not docs[1]["cloud_ok"]
    assert orch.execute(new) == "fertig" and new != rid
    assert {s["agent_id"] for s in orch.store.steps(new)} == {"THANOS", "ANALYST", "VERIFIER", "EDITOR"}
    assert (orch.result_dir(rid) / "ergebnis.md").read_bytes() == before


def test_revised_draft_is_cloud_locked_unless_all_sources_are_free(make):
    orch = make()
    rid = example_run(orch, cloud_ok=True)
    orch.execute(rid)
    assert all(d["cloud_ok"] for d in orch.store.run_documents(orch.revise(rid, "x")))
    orch.store.set_document_cloud(orch.store.run_documents(rid)[0]["id"], False)
    assert not orch.store.run_documents(orch.revise(rid, "x"))[1]["cloud_ok"]
