"""Test C – Wiederaufnahme. Der Prozess wird wirklich mit SIGKILL beendet."""
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import EXAMPLES, Scripted, example_run

from aether.orchestrator import RunBusy

CHILD = """
import os, signal, sys
from pathlib import Path
sys.path[:0] = [{src!r}, {tests!r}]
from conftest import example_run
from aether.config import Config
from aether.orchestrator import Orchestrator
def kill(e):
    if e["art"] == "status" and e["checkpoint"] == {cp!r} and orch.store.step(e["run_id"], {cp!r})["status"] == "fertig":
        os.kill(os.getpid(), signal.SIGKILL)
orch = Orchestrator(Config.load(Path({home!r}), mode="TEST"), on_event=kill)
orch.execute(example_run(orch))
"""


@pytest.mark.parametrize("cp,done", [
    ("analyst.analyse.2", {"thanos.plan", "analyst.analyse.2"}),
    ("verifier.pruefung", {"thanos.plan", "analyst.analyse.1", "analyst.analyse.2", "verifier.pruefung"})])
def test_kill_and_resume(make, tmp_path, cp, done):
    root, home = Path(__file__).parent.parent, tmp_path / "home"
    code = CHILD.format(src=str(root / "src"), tests=str(root / "tests"), cp=cp, home=str(home))
    proc = subprocess.run([sys.executable, "-c", code], timeout=60)
    assert proc.returncode == -signal.SIGKILL

    sim = Scripted()
    orch = make(simulated=sim, home=home)
    [run] = orch.recover()
    assert run["status"] == "unterbrochen"
    rid = run["id"]
    before = {s["checkpoint"]: s for s in orch.store.steps(rid) if s["status"] == "fertig"}
    assert done <= set(before)
    assert orch.execute(rid) == "fertig"
    after = {s["checkpoint"]: s for s in orch.store.steps(rid)}
    assert all(after[c] == before[c] for c in before)        # unverändert, inkl. Versuchszähler und Zeit
    assert len(sim.requests) == 7 - len(before)              # nur Ausstehendes wurde gerechnet
    if cp == "verifier.pruefung":
        assert sim.requests[0].agent == "EDITOR"
    assert (orch.result_dir(rid) / "ergebnis.md").exists()


def test_failed_step_resumes(make, tmp_path):
    fail = [True]

    def flaky(req, base):
        return {} if req.kind == "umsetzung" and fail[0] else base
    sim = Scripted(flaky)
    orch = make(simulated=sim)
    rid = example_run(orch)
    assert orch.execute(rid) == "fehler"
    fail[0], n = False, len(sim.requests)
    assert orch.execute(rid) == "fertig"
    assert len(sim.requests) - n == 3


def test_finished_run_is_not_repeated(make):
    sim = Scripted()
    orch = make(simulated=sim)
    rid = example_run(orch)
    orch.execute(rid)
    n = len(sim.requests)
    assert orch.execute(rid) == "fertig" and len(sim.requests) == n


def wait_for(cond, timeout=10):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "Zeitüberschreitung"
        time.sleep(0.01)


def test_pause_stop_and_lock(make):
    orch = make(simulated=Scripted(delay_s=0.1))
    rid = example_run(orch)
    result = []
    t = threading.Thread(target=lambda: result.append(orch.execute(rid)))
    t.start()
    wait_for(lambda: orch.store.step(rid, "thanos.plan")["status"] == "laeuft")
    with pytest.raises(RunBusy):
        make().execute(rid)
    orch.pause()
    wait_for(lambda: orch.store.run(rid)["status"] == "pausiert")
    done = sum(s["status"] == "fertig" for s in orch.store.steps(rid))
    time.sleep(0.3)
    assert sum(s["status"] == "fertig" for s in orch.store.steps(rid)) == done
    orch.unpause()
    wait_for(lambda: orch.store.payload(rid, "analyst.analyse.1"))
    orch.stop()
    t.join(5)
    assert result == ["gestoppt"]
    assert orch.execute(rid) == "fertig"


def test_mode_is_kept_on_resume(make):
    rid = example_run(make())
    with pytest.raises(ValueError, match="Modus TEST"):
        make(mode="LOCAL").execute(rid)
