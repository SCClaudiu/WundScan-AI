"""ECHTE Modellaufrufe. Nur auf ausdrücklichen Wunsch:  AETHER_ECHT=1 pytest -m ollama -s"""
import os

import pytest
from conftest import example_run, handovers

pytestmark = [pytest.mark.ollama, pytest.mark.skipif(os.environ.get("AETHER_ECHT") != "1", reason="AETHER_ECHT=1 nicht gesetzt")]


def test_real_local_run(make, connections):
    orch = make(mode="LOCAL", num_ctx=8192)
    rid = example_run(orch)
    status = orch.execute(rid)
    print(status, orch.result_dir(rid))
    assert status in ("fertig", "pruefung_noetig")
    assert {c[0] for c in connections} == {"127.0.0.1"}
    assert {h["agent_id"] for h in handovers(orch, rid)} == {"THANOS", "ANALYST", "VERIFIER", "EDITOR"}
    assert {u["kind"] for u in orch.store.rows("SELECT kind FROM usage")} == {"lokal"}
    text = " ".join(b["begruendung"] for b in orch.store.payload(rid, "verifier.pruefung")["befunde"])
    assert "38,3" in text and "ntibioti" in text
    result = (orch.result_dir(rid) / "ergebnis.md").read_text()
    assert "39,3" in result
    if status == "fertig":
        assert "38,3" not in result and "ntibioti" not in result
