"""Zentraler Orchestrator: Ablauf, Parallelität, Wiederaufnahme, Korrekturrunden.

    THANOS plan ─► ANALYST 1..n (parallel) ─► VERIFIER ─► ┌ EDITOR ─► VERIFIER ─► THANOS Abschluss ┐
                                                          └──────── max. 3 Korrekturrunden ◄───────┘
"""
from __future__ import annotations

import fcntl
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import export, factcheck
from .agents import build_prompt
from .config import Config
from .documents import guess_role, read_document
from .protocol import NOT_GIVEN, SCHEMAS, Handover, ProtocolError, validate
from .providers import Cancelled, CloudBlocked, ProviderError, Router
from .providers.base import Request
from .store import Store

MAX_CORRECTIONS = 3
MAX_ATTEMPTS = 2
MAX_SUBTASKS = 4
FINAL = ("fertig", "pruefung_noetig")
# Vom Orchestrator gesetzt, nicht vom Modell: Ein echtes Modell erfand hier „wurde weitergeleitet“.
NEXT_ACTION = {"ANALYST": "ANALYST bearbeitet die Teilaufgaben.", "VERIFIER": "VERIFIER prüft dieses Ergebnis.",
               "EDITOR": "EDITOR setzt um und korrigiert Befunde.", "THANOS": "THANOS führt die Abschlussprüfung durch.",
               "Benutzer": "Benutzer prüft das Ergebnis fachlich."}


class RunBusy(RuntimeError):
    pass


class StepFailed(Exception):
    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


class Orchestrator:
    def __init__(self, config: Config, store: Store | None = None, router: Router | None = None,
                 on_event: Callable[[dict], None] = lambda e: None):
        self.config = config
        self.store = store or Store(config.db_path)
        self.router = router or Router(config)
        self.on_event = on_event
        self._stop = threading.Event()
        self._go = threading.Event()
        self._go.set()
        self._export_lock = threading.Lock()

    # --- Bedienung ---------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()
        self._go.set()

    def pause(self) -> None:
        """Hält vor dem nächsten Schritt an; laufende Modellaufrufe werden zu Ende geführt."""
        self._go.clear()

    def unpause(self) -> None:
        self._go.set()

    def add_file(self, project_id: str, path: Path, role: str | None = None, cloud_ok: bool = False) -> str:
        text, sha = read_document(path)
        return self.store.add_document(project_id, Path(path).resolve(), text, sha, role or guess_role(Path(path).name), cloud_ok)

    def create(self, request: str, document_ids: list[str] = (), project_id: str | None = None) -> str:
        if not request.strip():
            raise ValueError("Der Auftrag ist leer.")
        project_id = project_id or self.store.create_project("Projekt")
        run_id = self.store.create_run(project_id, request.strip(), self.config.mode, list(document_ids))
        self._plan_step(run_id, "thanos.plan", "THANOS", "Auftrag planen")
        self._changed(run_id)
        return run_id

    def recover(self) -> list[dict]:
        """Markiert nach einem Absturz verwaiste Läufe und liefert alle fortsetzbaren."""
        try:
            with self._exclusive():
                for r in self.store.rows("SELECT id FROM runs WHERE status IN ('laeuft','pausiert')"):
                    self.store.set_run_status(r["id"], "unterbrochen")
        except RunBusy:
            pass
        return self.store.rows("SELECT * FROM runs WHERE status NOT IN ('fertig','pruefung_noetig') ORDER BY created_at DESC, rowid DESC")

    # --- Ausführung --------------------------------------------------------
    def _exclusive(self):
        return _FileLock(self.config.home / "aether.lock")

    def execute(self, run_id: str) -> str:
        """Startet oder setzt fort. Liefert den Endstatus."""
        run = self.store.run(run_id)
        if run["mode"] != self.config.mode:
            raise ValueError(f"Der Lauf wurde im Modus {run['mode']} angelegt und wird nur dort fortgesetzt.")
        if run["status"] in FINAL:
            return run["status"]
        with self._exclusive():
            self._stop.clear()
            self._go.set()
            self.store.reset_unfinished(run_id)
            self._set_status(run_id, "laeuft")
            try:
                status = self._flow(run)
            except Cancelled:
                status = "gestoppt"
            except StepFailed as exc:
                status = exc.status
            except Exception as exc:
                self.store.add_error(run_id, "", "THANOS", "intern", type(exc).__name__)
                self._set_status(run_id, "fehler")
                raise
            self._set_status(run_id, status)
            return status

    def _flow(self, run: dict) -> str:
        rid = run["id"]
        docs = self.store.run_documents(rid)
        labels = {d["label"]: d for d in docs}
        sources = "\n".join(d["text"] for d in docs if d["role"] == "quelle")
        drafts = [d for d in docs if d["role"] == "entwurf"]
        # Endprüfungen sehen den fehlerhaften Entwurf nicht, sonst verwechseln Modelle ihn mit dem Ergebnis.
        reference = [d for d in docs if d["role"] == "quelle"] or docs
        base = {"auftrag": run["request"]}

        plan = self._step(rid, "thanos.plan", "THANOS", "Auftrag planen", "plan", "plan", base | {"dokumente": docs}, docs,
                          "ANALYST", finish=lambda p: self._finish_plan(p, labels))
        jobs = []
        for i, sub in enumerate(plan["teilaufgaben"], 1):
            cp = f"analyst.analyse.{i}"
            self._plan_step(rid, cp, "ANALYST", sub["titel"])
            own = [labels[x] for x in sub["dokumente"]]
            jobs.append((cp, sub, own))
        self._plan_step(rid, "verifier.pruefung", "VERIFIER", "Quellen und Entwurf prüfen")
        for cp, agent, title in self._round_steps(0):
            self._plan_step(rid, cp, agent, title)
        self._changed(rid)

        def analyse(job):
            cp, sub, own = job
            return self._step(rid, cp, "ANALYST", sub["titel"], "analyse", "analyse",
                              base | {"teilaufgabe": {k: sub[k] for k in ("titel", "auftrag")}, "dokumente": own}, docs, "VERIFIER",
                              finish=lambda p: self._finish_analysis(p, labels))
        analyses = self._parallel(analyse, jobs)
        shared = [{k: a[k] for k in ("erkenntnisse", "widersprueche", "offene_fragen", "loesungsansatz")} for a in analyses]

        def finish_check(p):
            rules = [f | {"dokument": d["label"]} for d in drafts for f in factcheck.compare(d["text"], sources)] if sources else []
            everything = "\n".join(d["text"] for d in docs) + "\n" + json.dumps(shared, ensure_ascii=False)
            p["befunde"] = rules + self._check_findings(p["befunde"], everything, sources)
            return p
        check = self._step(rid, "verifier.pruefung", "VERIFIER", "Quellen und Entwurf prüfen", "pruefung", "pruefung_entwurf",
                           base | {"dokumente": docs, "analysen": shared}, docs, "EDITOR", finish=finish_check)
        # Unwichtige „fehlend“-Hinweise nicht an EDITOR geben, sie verleiten zu Ballast.
        todo = [f for f in check["befunde"] if f["schwere"] != "niedrig" and f["beleg_geprueft"]]

        previous: dict | None = None
        for no in range(MAX_CORRECTIONS + 1):
            e_cp, v_cp, t_cp = (s[0] for s in self._round_steps(no))
            for cp, agent, title in self._round_steps(no):
                self._plan_step(rid, cp, agent, title)
            if previous:
                # Eigene Anweisung und ohne Entwurf: Sonst schrieb ein echtes Modell sein Ergebnis dreimal unverändert ab.
                data = base | {"dokumente": reference, "befunde": todo, "vorheriges_ergebnis": previous["ergebnis"]}
            else:
                data = base | {"dokumente": docs, "analysen": shared, "befunde": todo}
            result = self._step(rid, e_cp, "EDITOR", "Ergebnis erstellen" if no == 0 else f"Korrektur {no}", "umsetzung",
                                "korrektur" if previous else "umsetzung", data, docs, "VERIFIER", finish=lambda p: self._finish_edit(p, sources))

            def finish_result(p, text=result["ergebnis"]):
                rules = factcheck.compare(text, sources) if sources else []
                p["befunde"] = rules + self._check_findings(p["befunde"], text, sources)
                return p
            verdict = self._step(rid, v_cp, "VERIFIER", "Ergebnis prüfen", "pruefung", "pruefung_ergebnis",
                                 base | {"dokumente": reference, "ergebnis": result["ergebnis"]}, docs, "THANOS", finish=finish_result)
            open_findings = [f for f in verdict["befunde"] if f["schwere"] == "hoch" and f["beleg_geprueft"]]

            def finish_audit(p, blocking=open_findings):
                p["modell_freigabe"] = p["freigabe"]
                p["freigabe"] = p["freigabe"] and not blocking     # Regelbefunde kann kein Modell überstimmen
                p["offene_befunde"] = len(blocking)
                if p["freigabe"]:
                    p["maengel"] = []
                return p
            audit = self._step(rid, t_cp, "THANOS", "Abschlussprüfung (Auditor)", "abschluss", "abschluss",
                               base | {"dokumente": reference, "pruefkriterien": plan["pruefkriterien"], "ergebnis": result["ergebnis"],
                                       "befunde": open_findings}, docs,
                               lambda p, last=no == MAX_CORRECTIONS: "Benutzer" if p["freigabe"] or last else "EDITOR", finish=finish_audit)
            if audit["freigabe"]:
                self._decide_once(rid, f"Abschluss Runde {no}", "Freigabe")
                self._write_results(rid)
                return "fertig"
            self._decide_once(rid, f"Abschluss Runde {no}", "Keine Freigabe")
            previous = result
            todo = open_findings + [{"begruendung": m, "herkunft": "abschlusspruefung"} for m in audit["maengel"]]
        self._write_results(rid)
        return "pruefung_noetig"

    @staticmethod
    def _round_steps(no: int) -> list[tuple[str, str, str]]:
        return [(f"editor.umsetzung.{no}", "EDITOR", "Ergebnis erstellen" if no == 0 else f"Korrektur {no}"),
                (f"verifier.ergebnis.{no}", "VERIFIER", "Ergebnis prüfen"),
                (f"thanos.abschluss.{no}", "THANOS", "Abschlussprüfung (Auditor)")]

    def _parallel(self, func, jobs: list) -> list:
        with ThreadPoolExecutor(self.config.max_parallel, thread_name_prefix="agent") as pool:
            futures = [pool.submit(func, j) for j in jobs]
            # Erst alle beenden lassen: Erfolgreiche Teilergebnisse bleiben als Checkpoint erhalten.
            errors = [e for f in futures if (e := f.exception())]
        if errors:
            raise next((e for e in errors if not isinstance(e, Cancelled)), errors[0])
        return [f.result() for f in futures]

    # --- Einzelschritt -----------------------------------------------------
    def _step(self, rid: str, cp: str, agent: str, title: str, kind: str, instruction: str, data: dict, docs: list[dict],
              recipient: str | Callable[[dict], str], finish: Callable[[dict], dict]) -> dict:
        if (saved := self.store.payload(rid, cp)) is not None:
            self._emit(rid, "uebersprungen", agent, cp)
            return saved
        self._plan_step(rid, cp, agent, title)
        self._gate(rid)
        run = self.store.run(rid)
        system, user = build_prompt(agent, instruction, data)
        error: ProviderError | None = None
        for attempt in range(MAX_ATTEMPTS):
            try:
                label = self.router.label(agent)
                self.store.start_step(rid, cp, label, label.startswith("simuliert"))
                self._changed(rid, agent, cp)
                began = time.monotonic()
                answer = self.router.complete(
                    Request(agent, kind, system, user, SCHEMAS[kind], self._stop.is_set,
                            lambda n: self._emit(rid, "fortschritt", agent, cp, tokens=n), attempt),
                    docs, lambda: self.store.cost(rid),
                    lambda c: self.store.add_usage(rid, cp, c.model, c.kind, c.tokens_in, c.tokens_out, c.cost_usd, time.monotonic() - began),
                    lambda text: self.store.add_decision(rid, "Benutzer", cp, text))
                try:
                    payload = json.loads(answer.text)
                    validate(payload, SCHEMAS[kind])
                    payload = finish(payload)
                except (json.JSONDecodeError, ProtocolError) as exc:
                    detail = str(exc) if isinstance(exc, ProtocolError) else "Antwort ist kein gültiges JSON."
                    raise ProviderError("antwort_ungueltig", detail, True) from None
                to = recipient(payload) if callable(recipient) else recipient
                handover = Handover(run["task_id"], rid, agent, "fertig", payload["summary"], self._evidence(kind, payload),
                                    self._blockers(kind, payload), NEXT_ACTION[to], cp)
                self.store.finish_step(handover, payload, to)
                self._changed(rid, agent, cp)
                return payload
            except Cancelled:
                self.store.reset_step(rid, cp)
                raise
            except ProviderError as exc:
                error = exc
                self.store.add_error(rid, cp, agent, exc.code, exc.detail)
                if not exc.retryable or self._stop.is_set():
                    break
        status = "blockiert" if isinstance(error, CloudBlocked) else "fehler"
        self.store.fail_step(Handover(run["task_id"], rid, agent, status, "Schritt nicht abgeschlossen.", [], [error.detail],
                                      "Ursache beheben und Lauf fortsetzen.", cp))
        self._changed(rid, agent, cp)
        raise StepFailed(status)

    def _gate(self, rid: str) -> None:
        if not self._go.is_set() and not self._stop.is_set():
            self._set_status(rid, "pausiert")
            self._go.wait()
            if not self._stop.is_set():
                self._set_status(rid, "laeuft")
        if self._stop.is_set():
            raise Cancelled

    # --- Nachbearbeitung der Modellantworten (deterministisch) -------------
    @staticmethod
    def _finish_plan(p: dict, labels: dict) -> dict:
        subs = p["teilaufgaben"][:MAX_SUBTASKS] or [{"titel": "Analyse", "auftrag": "Auftrag analysieren", "dokumente": []}]
        for s in subs:
            s["dokumente"] = [x for x in dict.fromkeys(s["dokumente"]) if x in labels]
        used = {x for s in subs for x in s["dokumente"]}
        subs[-1]["dokumente"] += [x for x in labels if x not in used]    # kein Dokument darf untergehen
        if len(subs) > 1 and labels:
            subs = [s for s in subs if s["dokumente"]]
        p["teilaufgaben"] = subs
        return p

    @staticmethod
    def _finish_analysis(p: dict, labels: dict) -> dict:
        for e in p["erkenntnisse"]:
            doc = labels.get(e["dokument"])
            e["beleg_geprueft"] = bool(doc and factcheck.quote_exists(e["zitat"], doc["text"]))
        return p

    @staticmethod
    def _finish_edit(p: dict, sources: str) -> dict:
        p["abgetrennt"] = ""
        if sources:
            p["ergebnis"], p["abgetrennt"] = factcheck.split_change_notes(p["ergebnis"], sources)
        if not p["ergebnis"].strip():
            raise ProtocolError("$.ergebnis: leer")
        return p

    @staticmethod
    def _check_findings(findings: list[dict], text: str, sources: str) -> list[dict]:
        """Modellbefunde zählen nur, wenn ihre Zitate wirklich existieren."""
        out = []
        for f in findings:
            if f["stelle"].strip() == f["quelle"].strip():
                continue
            missing = f["quelle"].strip(" .").lower() in ("", NOT_GIVEN)
            source_ok = factcheck.quote_exists(f["quelle"], sources) if sources else missing
            place_ok = factcheck.quote_exists(f["stelle"], text)
            ok = (place_ok and (missing or source_ok)) or (f["art"] == "fehlend" and source_ok and not missing)
            out.append(f | {"herkunft": "modell", "beleg_geprueft": bool(ok)})
        return out

    @staticmethod
    def _evidence(kind: str, p: dict) -> list[dict]:
        if kind == "analyse":
            return [{"dokument": e["dokument"], "zitat": e["zitat"], "geprueft": e["beleg_geprueft"]} for e in p["erkenntnisse"]]
        if kind == "pruefung":
            return [{k: f.get(k) for k in ("art", "schwere", "stelle", "quelle", "herkunft", "beleg_geprueft")} for f in p["befunde"]]
        if kind == "umsetzung":
            return list(p["aenderungen"])
        if kind == "plan":
            return [{"teilaufgabe": s["titel"], "dokumente": s["dokumente"]} for s in p["teilaufgaben"]]
        return [{"freigabe": p["freigabe"], "offene_befunde": p["offene_befunde"]}]

    @staticmethod
    def _blockers(kind: str, p: dict) -> list[str]:
        if kind == "pruefung":
            return [f["begruendung"] for f in p["befunde"] if f["schwere"] == "hoch" and f["beleg_geprueft"]]
        if kind == "abschluss":
            return [] if p["freigabe"] else (p["maengel"] or ["Offene Prüfbefunde"])
        return list({"analyse": p.get("offene_fragen"), "umsetzung": p.get("offene_punkte"), "plan": p.get("offene_fragen")}[kind] or [])

    # --- Ergebnis ----------------------------------------------------------
    def best_round(self, rid: str) -> int | None:
        """Freigegebene Runde, sonst die mit den wenigsten offenen Befunden (bei Gleichstand die neueste)."""
        rounds = []
        for no in range(MAX_CORRECTIONS + 1):
            if audit := self.store.payload(rid, f"thanos.abschluss.{no}"):
                rounds.append((not audit["freigabe"], audit["offene_befunde"], -no))
        return -min(rounds)[2] if rounds else None

    def result_dir(self, rid: str) -> Path:
        return self.config.home / "ergebnisse" / rid

    def _write_results(self, rid: str) -> None:
        no = self.best_round(rid)
        result = self.store.payload(rid, f"editor.umsetzung.{no}")
        audit = self.store.payload(rid, f"thanos.abschluss.{no}")
        check = self.store.payload(rid, "verifier.pruefung")
        verdict = self.store.payload(rid, f"verifier.ergebnis.{no}")
        run, usage = self.store.run(rid), self.store.rows("SELECT * FROM usage WHERE run_id=?", (rid,))
        lines = ["# AETHER-Prüfbericht", ""]
        if run["mode"] == "TEST":
            lines += ["> **SIMULIERTER TESTLAUF** – es wurde kein Sprachmodell verwendet.", ""]
        lines += [f"- Aufgabe: `{run['task_id']}`", f"- Lauf: `{rid}`", f"- Modus: {run['mode']}",
                  f"- Freigabe: {'ja' if audit['freigabe'] else '**nein – bitte selbst prüfen**'}", f"- Korrekturrunden: {no}", "",
                  "## Abschlussbericht (THANOS)", "", audit["abschlussbericht"], ""]
        if audit["modell_freigabe"] and not audit["freigabe"]:
            lines += ["> **Achtung:** Das Modell hätte freigegeben, die Befundprüfung hat das verhindert. Der Text oben ist insoweit falsch.", ""]

        def findings(title: str, items: list[dict]) -> None:
            lines.extend([f"## {title}", ""])
            if not items:
                lines.append("Keine Befunde.")
            for f in items:
                tag = {"regel": "Regelabgleich", "modell": "Modell"}[f["herkunft"]] + ("" if f["beleg_geprueft"] else ", **Zitat nicht auffindbar**")
                lines.append(f"- **{f['art']} / {f['schwere']}** ({tag}): {f['begruendung']}\n  - Stelle: {f['stelle']}\n  - Quelle: {f['quelle']}")
            lines.append("")
        findings("Befunde im Ausgangsmaterial", check["befunde"])
        lines += ["## Vorgenommene Änderungen (Angaben des EDITORS)", ""]
        lines += [f"- „{a['vorher']}“ → „{a['nachher']}“: {a['grund']}" for a in result["aenderungen"]] or ["Keine angegeben."]
        if result["abgetrennt"]:
            lines += ["", "Automatisch aus dem Ergebnis abgetrennt, weil der Abschnitt unbelegte Angaben enthielt:", "",
                      *(f"> {ln}" for ln in result["abgetrennt"].splitlines())]
        lines.append("")
        findings("Verbleibende Befunde im Ergebnis", verdict["befunde"])
        lines += ["## Modellaufrufe", ""] + [f"- {u['checkpoint']}: {u['model']} ({u['kind']}), {u['tokens_in']}+{u['tokens_out']} Tokens, "
                                             f"{u['seconds']:.1f} s, {u['cost_usd']:.4f} USD" for u in usage]
        lines += ["", "_Automatisch erstellt. Pflegerische und medizinische Inhalte müssen vor Verwendung fachlich geprüft werden._", ""]
        out = self.result_dir(rid)
        export.write_atomic(out / "ergebnis.md", result["ergebnis"] + "\n")
        export.write_atomic(out / "pruefbericht.md", "\n".join(lines))
        handovers = [json.loads(s["handover"]) for s in self.store.steps(rid) if s["handover"]]
        export.write_atomic(out / "uebergaben.json", json.dumps(handovers, ensure_ascii=False, indent=2))

    # --- Status ------------------------------------------------------------
    def _decide_once(self, rid: str, topic: str, decision: str) -> None:
        if not self.store.one("SELECT 1 FROM decisions WHERE run_id=? AND topic=?", (rid, topic)):
            self.store.add_decision(rid, "THANOS", topic, decision)

    def _plan_step(self, rid: str, cp: str, agent: str, title: str) -> None:
        self.store.ensure_step(rid, cp, agent, title)

    def _set_status(self, rid: str, status: str) -> None:
        self.store.set_run_status(rid, status)
        self._changed(rid)

    def _changed(self, rid: str, agent: str = "", cp: str = "") -> None:
        with self._export_lock:
            export.export(self.store, rid, self.config.dashboard_path)
        self._emit(rid, "status", agent, cp)

    def _emit(self, rid: str, kind: str, agent: str, cp: str, **extra) -> None:
        self.on_event({"run_id": rid, "art": kind, "agent": agent, "checkpoint": cp} | extra)


class _FileLock:
    """Pro Datenordner läuft höchstens ein Auftrag. Das Betriebssystem löst die Sperre auch nach einem Absturz."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        self.fh = open(self.path, "a")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            raise RunBusy("In diesem Datenordner läuft bereits ein Auftrag.") from None
        return self

    def __exit__(self, *exc):
        self.fh.close()
