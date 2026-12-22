"""SQLite-Gedächtnis: Projekte, Aufgaben, Ergebnisse, Fehler, Entscheidungen, Checkpoints."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .protocol import Handover

SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents(
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
  path TEXT NOT NULL, sha256 TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN('quelle','entwurf')),
  cloud_ok INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, task_id TEXT NOT NULL UNIQUE, project_id TEXT NOT NULL REFERENCES projects(id),
  request TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_documents(run_id TEXT NOT NULL REFERENCES runs(id), document_id TEXT NOT NULL REFERENCES documents(id),
  label TEXT NOT NULL, PRIMARY KEY(run_id, document_id));
CREATE TABLE IF NOT EXISTS steps(
  run_id TEXT NOT NULL REFERENCES runs(id), checkpoint TEXT NOT NULL, agent_id TEXT NOT NULL, title TEXT NOT NULL,
  status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, model TEXT, simulated INTEGER NOT NULL DEFAULT 0,
  payload TEXT, handover TEXT, started_at TEXT, finished_at TEXT, seq INTEGER NOT NULL,
  PRIMARY KEY(run_id, checkpoint));
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, run_id TEXT, project_id TEXT, sender TEXT NOT NULL,
  recipient TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS errors(id INTEGER PRIMARY KEY, run_id TEXT, checkpoint TEXT, agent_id TEXT,
  code TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, decided_by TEXT NOT NULL,
  topic TEXT NOT NULL, decision TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, checkpoint TEXT NOT NULL, model TEXT NOT NULL,
  kind TEXT NOT NULL, tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL, cost_usd REAL NOT NULL,
  seconds REAL NOT NULL, created_at TEXT NOT NULL);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class Store:
    """Eine Verbindung, durch ein Lock geschützt. Jede öffentliche Schreibmethode ist atomar."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA secure_delete=ON")      # Gelöschtes wird in der Datei mit Nullen überschrieben
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError("Die Datenbank stammt von einer neueren AETHER-Version.")
        self._db.executescript(SCHEMA)
        self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _write(self, *statements: tuple[str, tuple]) -> None:
        with self._lock, self._db:
            for sql, args in statements:
                self._db.execute(sql, args)

    def rows(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        found = self.rows(sql, args)
        return found[0] if found else None

    # Projekte, Dokumente, Läufe
    def create_project(self, name: str) -> str:
        pid = new_id("proj")
        self._write(("INSERT INTO projects VALUES(?,?,?)", (pid, name, now())))
        return pid

    def add_document(self, project_id: str, path: Path, text: str, sha: str, role: str, cloud_ok: bool = False) -> str:
        did = new_id("dok")
        self._write(("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?,?)",
                     (did, project_id, Path(path).name, str(path), sha, role, int(cloud_ok), text, now())))
        return did

    def set_document_cloud(self, document_id: str, ok: bool) -> None:
        self._write(("UPDATE documents SET cloud_ok=? WHERE id=?", (int(ok), document_id)))

    def create_run(self, project_id: str, request: str, mode: str, document_ids: list[str]) -> str:
        rid, ts = new_id("run"), now()
        statements = [("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                       (rid, new_id("task"), project_id, request, mode, "ausstehend", ts, ts))]
        statements += [("INSERT INTO run_documents VALUES(?,?,?)", (rid, d, f"D{i}"))
                       for i, d in enumerate(document_ids, 1)]
        self._write(*statements)
        return rid

    def run(self, run_id: str) -> dict[str, Any]:
        row = self.one("SELECT * FROM runs WHERE id=?", (run_id,))
        if row is None:
            raise KeyError(f"Lauf {run_id} nicht gefunden")
        return row

    def run_documents(self, run_id: str) -> list[dict[str, Any]]:
        return self.rows("SELECT d.*, rd.label FROM run_documents rd JOIN documents d ON d.id=rd.document_id "
                         "WHERE rd.run_id=? ORDER BY rd.rowid", (run_id,))

    def set_run_status(self, run_id: str, status: str) -> None:
        self._write(("UPDATE runs SET status=?, updated_at=? WHERE id=?", (status, now(), run_id)))

    def delete_project(self, project_id: str) -> None:
        """Löscht das Projekt mit allen Inhalten in einer Transaktion und leert danach das WAL-Protokoll."""
        runs = "(SELECT id FROM runs WHERE project_id=?)"
        self._write(*[(f"DELETE FROM {t} WHERE run_id IN {runs}", (project_id,))
                      for t in ("usage", "errors", "decisions", "messages", "steps", "run_documents")],
                    *[(f"DELETE FROM {t} WHERE project_id=?", (project_id,)) for t in ("messages", "runs", "documents")],
                    ("DELETE FROM projects WHERE id=?", (project_id,)))
        with self._lock:
            busy = self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        if busy:
            raise RuntimeError("Projekt gelöscht, aber Reste stehen noch im Datenbankprotokoll. Bitte andere AETHER-Fenster schließen "
                               "und AETHER neu starten.")

    # Schritte / Checkpoints
    def steps(self, run_id: str) -> list[dict[str, Any]]:
        return self.rows("SELECT * FROM steps WHERE run_id=? ORDER BY seq", (run_id,))

    def step(self, run_id: str, checkpoint: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM steps WHERE run_id=? AND checkpoint=?", (run_id, checkpoint))

    def ensure_step(self, run_id: str, checkpoint: str, agent: str, title: str) -> None:
        self._write(("INSERT OR IGNORE INTO steps(run_id,checkpoint,agent_id,title,status,seq) VALUES(?,?,?,?,'ausstehend',"
                     "(SELECT COALESCE(MAX(seq),0)+1 FROM steps WHERE run_id=?))", (run_id, checkpoint, agent, title, run_id)))

    def start_step(self, run_id: str, checkpoint: str, model: str, simulated: bool) -> None:
        self._write(("UPDATE steps SET status='laeuft', attempts=attempts+1, model=?, simulated=?, started_at=?, "
                     "finished_at=NULL WHERE run_id=? AND checkpoint=?", (model, int(simulated), now(), run_id, checkpoint)))

    def finish_step(self, handover: Handover, payload: dict, recipient: str) -> None:
        """Ergebnis, Übergabe und Nachricht in EINER Transaktion: Das ist der Wiederaufnahmepunkt."""
        Handover.from_dict(handover.to_dict())
        body, ts = json.dumps(handover.to_dict(), ensure_ascii=False), now()
        self._write(
            ("UPDATE steps SET status=?, payload=?, handover=?, finished_at=? WHERE run_id=? AND checkpoint=?",
             (handover.status, json.dumps(payload, ensure_ascii=False), body, ts, handover.run_id, handover.checkpoint)),
            ("INSERT INTO messages(run_id,sender,recipient,body,created_at) VALUES(?,?,?,?,?)",
             (handover.run_id, handover.agent_id, recipient, body, ts)),
            ("UPDATE runs SET updated_at=? WHERE id=?", (ts, handover.run_id)))

    def fail_step(self, handover: Handover) -> None:
        self._write(("UPDATE steps SET status=?, handover=?, finished_at=? WHERE run_id=? AND checkpoint=?",
                     (handover.status, json.dumps(handover.to_dict(), ensure_ascii=False), now(),
                      handover.run_id, handover.checkpoint)))

    def reset_step(self, run_id: str, checkpoint: str) -> None:
        self._write(("UPDATE steps SET status='ausstehend', finished_at=NULL WHERE run_id=? AND checkpoint=?",
                     (run_id, checkpoint)))

    def drop_step(self, run_id: str, checkpoint: str) -> None:
        self._write(("DELETE FROM steps WHERE run_id=? AND checkpoint=?", (run_id, checkpoint)))

    def reset_unfinished(self, run_id: str) -> None:
        """Nach Abbruch: Alles, was nicht fertig ist, wird erneut eingeplant. Fertiges bleibt."""
        self._write(("UPDATE steps SET status='ausstehend' WHERE run_id=? AND status<>'fertig'", (run_id,)))

    def payload(self, run_id: str, checkpoint: str) -> dict | None:
        step = self.step(run_id, checkpoint)
        return json.loads(step["payload"]) if step and step["status"] == "fertig" else None

    # Protokolle
    def add_message(self, sender: str, recipient: str, body: str, run_id: str | None = None,
                    project_id: str | None = None) -> None:
        self._write(("INSERT INTO messages(run_id,project_id,sender,recipient,body,created_at) VALUES(?,?,?,?,?,?)",
                     (run_id, project_id, sender, recipient, body, now())))

    def add_error(self, run_id: str, checkpoint: str, agent: str, code: str, detail: str) -> None:
        self._write(("INSERT INTO errors(run_id,checkpoint,agent_id,code,detail,created_at) VALUES(?,?,?,?,?,?)",
                     (run_id, checkpoint, agent, code, detail, now())))

    def add_decision(self, run_id: str, by: str, topic: str, decision: str) -> None:
        self._write(("INSERT INTO decisions(run_id,decided_by,topic,decision,created_at) VALUES(?,?,?,?,?)",
                     (run_id, by, topic, decision, now())))

    def add_usage(self, run_id: str, checkpoint: str, model: str, kind: str, tokens_in: int, tokens_out: int,
                  cost: float, seconds: float) -> None:
        self._write(("INSERT INTO usage(run_id,checkpoint,model,kind,tokens_in,tokens_out,cost_usd,seconds,created_at) "
                     "VALUES(?,?,?,?,?,?,?,?,?)",
                     (run_id, checkpoint, model, kind, tokens_in, tokens_out, cost, seconds, now())))

    def cost(self, run_id: str) -> float:
        return self.one("SELECT COALESCE(SUM(cost_usd),0) c FROM usage WHERE run_id=?", (run_id,))["c"]
