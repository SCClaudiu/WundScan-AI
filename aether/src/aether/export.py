"""Status-Export dashboard.json. Positivliste: nur Kennungen, Zustände, Zähler und Zeiten.

Auftragstext, Dokumentnamen, Titel, Zusammenfassungen und Fehlertexte werden NIE exportiert.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from . import __version__
from .config import AGENTS
from .store import Store, now


def snapshot(store: Store, run_id: str) -> dict:
    run, steps = store.run(run_id), store.steps(run_id)
    done = sum(s["status"] == "fertig" for s in steps)
    agents = []
    for agent in AGENTS:
        own = [s for s in steps if s["agent_id"] == agent]
        states = [s["status"] for s in own]
        status = next((x for x in ("laeuft", "blockiert", "fehler") if x in states),
                      "fertig" if own and all(x == "fertig" for x in states) else "ausstehend")
        agents.append({"agent_id": agent, "status": status, "steps_done": states.count("fertig"), "steps_total": len(own)})
    usage = store.one("SELECT COUNT(*) n, COALESCE(SUM(tokens_in),0) ti, COALESCE(SUM(tokens_out),0) t, "
                      "COALESCE(SUM(cost_usd),0) c FROM usage WHERE run_id=?", (run_id,))
    errors = store.rows("SELECT code, COUNT(*) n FROM errors WHERE run_id=? GROUP BY code", (run_id,))
    return {
        "schema_version": 1, "app": "AETHER", "app_version": __version__, "generated_at": now(),
        "run": {"run_id": run["id"], "task_id": run["task_id"], "mode": run["mode"], "status": run["status"],
                "simulated": run["mode"] == "TEST", "created_at": run["created_at"], "updated_at": run["updated_at"]},
        "progress": {"steps_done": done, "steps_known": len(steps),
                     "correction_rounds": max(0, sum(s["checkpoint"].startswith("editor.umsetzung.") for s in steps) - 1)},
        "agents": agents,
        "steps": [{"checkpoint": s["checkpoint"], "agent_id": s["agent_id"], "status": s["status"], "attempts": s["attempts"],
                   "started_at": s["started_at"], "finished_at": s["finished_at"]} for s in steps],
        "errors": {e["code"]: e["n"] for e in errors},
        "usage": {"model_calls": usage["n"], "tokens_in": usage["ti"], "tokens_out": usage["t"], "cost_usd": round(usage["c"], 4)},
    }


def write_atomic(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def export(store: Store, run_id: str, path: Path) -> None:
    write_atomic(path, json.dumps(snapshot(store, run_id), ensure_ascii=False, indent=2))
