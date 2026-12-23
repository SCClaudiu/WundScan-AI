"""Zentraler Orchestrator: Ablauf, Parallelität, Wiederaufnahme, Korrekturrunden.

    THANOS plan ─► ANALYST 1..n (parallel) ─► VERIFIER ─► ┌ EDITOR ─► VERIFIER ─► THANOS Abschluss ┐
                                                          └──────── max. 3 Korrekturrunden ◄───────┘
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import assignment, context, export, factcheck
from .config import Config
from .documents import guess_role, read_document
from .protocol import NOT_GIVEN, SCHEMAS, Handover, ProtocolError, validate
from .providers import Cancelled, CloudBlocked, ProviderError, Router
from .providers.base import Request
from .request import unmet
from .store import Store

MAX_CORRECTIONS = 3
MAX_ATTEMPTS = 2
MAX_SUBTASKS = 4
SHORT_DOCS = 6000       # Zeichen; darunter lohnt es nicht, dieselben Dokumente mehrfach zu lesen
FINAL = ("fertig", "pruefung_noetig")
DERIVED = "aether-ergebnis:"      # Kennzeichen im Dokumentpfad: von AETHER erzeugt, keine Datei des Benutzers
# Vom Orchestrator gesetzt, nicht vom Modell: Ein echtes Modell erfand hier „wurde weitergeleitet“.
NEXT_ACTION = {"ANALYST": "ANALYST bearbeitet die Teilaufgaben.", "VERIFIER": "VERIFIER prüft dieses Ergebnis.",
               "EDITOR": "EDITOR setzt um und korrigiert Befunde.", "THANOS": "THANOS führt die Abschlussprüfung durch.",
               "Benutzer": "Benutzer prüft das Ergebnis fachlich."}


# Echte Modelle melden „Mängel“ wie „… ist korrekt, doch …“. „nicht korrekt“ und „der korrekte Wert ist …“ sind nicht gemeint.
SELF_REFUTING = re.compile(r"\b(?:ist|sind|wurden?|entspricht|stimmt|stimmen)\b(?:(?!\bnicht\b|\bkein)[^.;]){0,40}\b(?:korrekt|richtig|zutreffend|überein)\b", re.I)


class RunBusy(RuntimeError):
    pass


class Improve(ProtocolError):
    """Verwertbare, aber fehlerhafte Antwort: Der Agent bekommt den Grund genannt und versucht es noch einmal.

    Gelingt das nicht, gilt die Antwort trotzdem; die normale Prüfung fängt den Fehler dann ab."""

    def __init__(self, reason: str, payload: dict):
        super().__init__(reason)
        self.payload = payload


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

    def revise(self, run_id: str, request: str) -> str:
        """Neuer Auftrag, der das fertige Ergebnis als Entwurf überarbeitet. Es gilt dieselbe volle Prüfung gegen die Quellen."""
        run = self.store.run(run_id)
        if run["status"] not in FINAL:
            raise ValueError("Überarbeiten ist erst nach Abschluss des Auftrags möglich.")
        if not request.strip():
            raise ValueError("Der Auftrag ist leer.")
        docs = self.store.run_documents(run_id)
        text = self.store.payload(run_id, f"editor.umsetzung.{self.best_round(run_id)}")["ergebnis"]
        # Das Ergebnis enthält Inhalte aus allen Dokumenten und ist für die Cloud nur frei, wenn es alle waren.
        cloud_ok = bool(docs) and all(d["cloud_ok"] for d in docs)
        draft = self.store.add_document(run["project_id"], Path(DERIVED + run_id) / f"Ergebnis_{run_id[-6:]}.md", text,
                                        hashlib.sha256(text.encode()).hexdigest(), "entwurf", cloud_ok)
        return self.create(request, [d["id"] for d in docs if d["role"] == "quelle"] + [draft], run["project_id"])

    def recover(self) -> list[dict]:
        """Markiert nach einem Absturz verwaiste Läufe und liefert alle fortsetzbaren."""
        try:
            with self._exclusive():
                for r in self.store.rows("SELECT id FROM runs WHERE status IN ('laeuft','pausiert')"):
                    self.store.set_run_status(r["id"], "unterbrochen")
                # Eine abgebrochene Rückfrage wird einfach neu gestellt; der fertige Lauf bleibt fertig.
                for s in self.store.rows("SELECT run_id, checkpoint FROM steps WHERE checkpoint LIKE 'thanos.rueckfrage.%' AND status<>'fertig'"):
                    self.store.drop_step(s["run_id"], s["checkpoint"])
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

    def ask(self, run_id: str, question: str) -> dict | None:
        """Rückfrage zu einem abgeschlossenen Lauf. Ändert weder Ergebnis noch Laufstatus. None = gestoppt."""
        run, question = self.store.run(run_id), question.strip()
        if not question:
            raise ValueError("Die Frage ist leer.")
        if run["status"] not in FINAL:
            raise ValueError("Rückfragen sind erst nach Abschluss des Auftrags möglich.")
        if run["mode"] != self.config.mode:
            raise ValueError(f"Dieser Auftrag gehört zum Modus {run['mode']}. Bitte zuerst dorthin wechseln.")
        docs = self.store.run_documents(run_id)
        labels = {d["label"]: d for d in docs}
        sources = "\n".join(d["text"] for d in docs if d["role"] == "quelle")
        everything = "\n".join(d["text"] for d in docs)
        no = self.best_round(run_id)
        result = self.store.payload(run_id, f"editor.umsetzung.{no}")["ergebnis"]
        findings = [{k: f[k] for k in ("art", "schwere", "stelle", "quelle", "begruendung")} | {"betrifft": where}
                    for where, cp in (("Ausgangsmaterial", "verifier.pruefung"), ("Ergebnis", f"verifier.ergebnis.{no}"))
                    for f in self.store.payload(run_id, cp)["befunde"] if f["beleg_geprueft"] and f["schwere"] != "niedrig"]
        earlier = [json.loads(s["payload"]) for s in self.store.steps(run_id)
                   if s["checkpoint"].startswith("thanos.rueckfrage.") and s["status"] == "fertig"]
        history = [{"frage": p["frage"], "antwort": p["antwort"]} for p in earlier[-3:]]

        pairs = [(d["label"], d["text"]) for d in docs if d["role"] == "quelle"]
        open_conflicts = assignment.conflicts(pairs)
        def finish(p: dict) -> dict:
            p["frage"] = question
            for b in p["belege"]:
                b["rolle"] = labels[b["dokument"]]["role"] if b["dokument"] in labels else "unbekannt"
                b["beleg_geprueft"] = b["dokument"] in labels and factcheck.quote_exists(b["zitat"], labels[b["dokument"]]["text"])
            def wrong(reference):
                return [f["begruendung"] for f in factcheck.compare(p["antwort"], reference)
                        if f["schwere"] == "hoch" and f["art"] in ("unbelegt", "abweichung")]
            unknown = wrong(everything) if sources else []
            p["warnungen"] = [w + ("" if w in unknown else " Die Angabe kommt nur im Entwurf vor.") for w in (wrong(sources) if sources else [])]
            p["warnungen"] += [f["begruendung"] for f in assignment.check_assignment(p["antwort"], pairs) + assignment.check_doses(p["antwort"], pairs)
                               + assignment.one_sided(p["antwort"], pairs, open_conflicts)]
            p["warnungen"] += assignment.daypart_warnings(p["antwort"])
            if sources and NOT_GIVEN not in p["antwort"].lower():
                p["warnungen"] += [f"„{w}“ kommt in keiner Quelle vor. Die Quellen belegen dazu weder Ja noch Nein."
                                   for w in factcheck.unknown_terms(question, sources)]
            missing = [f"Das Zitat „{b['zitat'][:80]}“ steht so nicht in {b['dokument']}." for b in p["belege"] if not b["beleg_geprueft"]]
            if reasons := p["warnungen"] + missing:
                raise Improve(" ".join(reasons), p)
            return p
        cp = f"thanos.rueckfrage.{len(earlier) + 1}"
        with self._exclusive():
            self._stop.clear()
            self._go.set()
            self.store.drop_step(run_id, cp)
            try:
                return self._step(run_id, cp, "THANOS", "Rückfrage beantworten", "antwort", "antwort",
                                  {"auftrag": run["request"], "dokumente": docs, "ergebnis": result, "befunde": findings, "verlauf": history,
                                   "frage": question}, docs, "Benutzer", finish=finish, query=f"{question}\n{question}\n{result[:2000]}")
            except Cancelled:
                return None
            finally:
                if self.store.payload(run_id, cp) is None:
                    self.store.drop_step(run_id, cp)     # Fehlerursache bleibt in der Fehlertabelle
                self._changed(run_id)

    @staticmethod
    def format_answer(p: dict) -> str:
        lines = [p["antwort"], *(f"⚠ Achtung: {w}" for w in p["warnungen"])]
        lines += [f"Beleg {b['dokument']} ({b['rolle'].capitalize()}): „{b['zitat']}“" if b["beleg_geprueft"] else
                  f"⚠ Beleg nicht auffindbar ({b['dokument']}): „{b['zitat']}“" for b in p["belege"]]
        if p["auszug"]:
            lines.append("Hinweis: Das Modell sah von langen Dokumenten nur Auszüge.")
        return "\n".join(lines)

    def delete_project(self, project_id: str) -> None:
        """Löscht Texte, Läufe, Chat und Ergebnisdateien. Die eingelesenen Originaldateien bleiben unberührt."""
        if not self.store.one("SELECT 1 FROM projects WHERE id=?", (project_id,)):
            raise ValueError("Projekt nicht gefunden.")
        with self._exclusive():
            runs = [r["id"] for r in self.store.rows("SELECT id FROM runs WHERE project_id=?", (project_id,))]
            # Dateien zuerst: Nach einem Abbruch ist das Projekt noch sichtbar und kann erneut gelöscht werden.
            for rid in runs:
                if self.result_dir(rid).exists():
                    shutil.rmtree(self.result_dir(rid))
            try:
                if json.loads(self.config.dashboard_path.read_text(encoding="utf-8"))["run"]["run_id"] in runs:
                    self.config.dashboard_path.unlink()
            except (OSError, ValueError, KeyError, TypeError):
                pass
            self.store.delete_project(project_id)

    def _flow(self, run: dict) -> str:
        rid = run["id"]
        docs = self.store.run_documents(rid)
        labels = {d["label"]: d for d in docs}
        sources = "\n".join(d["text"] for d in docs if d["role"] == "quelle")
        drafts = [d for d in docs if d["role"] == "entwurf"]
        # Endprüfungen sehen den fehlerhaften Entwurf nicht, sonst verwechseln Modelle ihn mit dem Ergebnis.
        reference = [d for d in docs if d["role"] == "quelle"] or docs
        pairs = [(d["label"], d["text"]) for d in docs if d["role"] == "quelle"]
        open_conflicts = assignment.conflicts(pairs)

        def rules(text: str) -> list[dict]:
            if not sources:
                return []
            return factcheck.compare(text, sources) + assignment.check_assignment(text, pairs) + assignment.check_doses(text, pairs)
        base = {"auftrag": run["request"]}
        scope = ["Umfang und Aufbau des Entwurfs sind gewollt: Fehlende Routineangaben, die schon im Entwurf fehlten, sind kein Mangel."]

        plan = self._step(rid, "thanos.plan", "THANOS", "Auftrag planen", "plan", "plan", base | {"dokumente": docs}, docs,
                          "ANALYST", finish=lambda p: self._finish_plan(p, labels, run["request"]), query=run["request"])
        jobs = []
        # Die Abschnittsgrenzen stehen im Plan-Checkpoint: Ein geändertes num_ctx verschiebt sie bei der Wiederaufnahme nicht.
        for i, sub in enumerate(plan.get("abschnitte") or plan["teilaufgaben"], 1):
            if "start" in sub:
                d, nr = labels[sub["dokument"]], f"{sub['nr']} von {sub['von']}"
                own = [d | {"text": d["text"][sub["start"]:sub["ende"]], "abschnitt": nr}]
                sub = sub | {"titel": f"{sub['titel']} {sub['dokument']}, Abschnitt {nr}"}
            else:
                own = [labels[x] for x in sub["dokumente"]]
            cp = f"analyst.analyse.{i}"
            self._plan_step(rid, cp, "ANALYST", sub["titel"])
            jobs.append((cp, sub, own))
        self._plan_step(rid, "verifier.pruefung", "VERIFIER", "Quellen und Entwurf prüfen")
        for cp, agent, title in self._round_steps(0):
            self._plan_step(rid, cp, agent, title)
        self._changed(rid)

        def analyse(job):
            cp, sub, own = job
            return self._step(rid, cp, "ANALYST", sub["titel"], "analyse", "analyse_abschnitt" if "start" in sub else "analyse",
                              base | {"teilaufgabe": {k: sub[k] for k in ("titel", "auftrag")}, "dokumente": own}, docs, "VERIFIER",
                              finish=lambda p: self._finish_analysis(p, labels))
        analyses = self._parallel(analyse, jobs)
        shared = [{k: a[k] for k in ("erkenntnisse", "widersprueche", "offene_fragen", "loesungsansatz")} for a in analyses]
        # Suchbegriffe für Auszüge aus langen Quellen
        quotes = [e["zitat"] for a in analyses for e in a["erkenntnisse"] if e["beleg_geprueft"]]
        if plan.get("abschnitte"):
            # Echte Modelle schließen trotz Verbot aus einem Abschnitt auf das Ganze („kein Sturz dokumentiert“). Weitergereicht werden
            # deshalb keine Aussagen; die belegten Zitate bestimmen nur, welche Originalstellen die anderen Agenten sehen.
            shared = []
        topic = "\n".join([run["request"], *(d["text"] for d in drafts)])

        def finish_check(p):
            by_rule = open_conflicts + [f | {"dokument": d["label"]} for d in drafts for f in rules(d["text"])]
            everything = "\n".join(d["text"] for d in docs) + "\n" + json.dumps(shared, ensure_ascii=False)
            p["befunde"] = by_rule + self._check_findings(p["befunde"], everything, sources, p["auszug"])
            return p
        check = self._step(rid, "verifier.pruefung", "VERIFIER", "Quellen und Entwurf prüfen", "pruefung", "pruefung_entwurf",
                           base | {"dokumente": docs, "analysen": shared}, docs, "EDITOR", finish=finish_check, query=topic if drafts else "\n".join([topic, *quotes]), quotes=quotes)
        # Unwichtige „fehlend“-Hinweise nicht an EDITOR geben, sie verleiten zu Ballast.
        todo = self._work_list(check["befunde"], "\n".join(d["text"] for d in drafts))

        revised = next((d["text"] for d in drafts if d["path"].startswith(DERIVED)), None)

        def wishes(text: str) -> list[dict]:
            """Prüft, ob der Auftrag selbst erfüllt ist, soweit das ohne Modell geht."""
            missed = unmet(run["request"], text)
            if revised is not None and " ".join(text.split()) == " ".join(revised.split()):
                missed.append("Der Änderungswunsch wurde nicht ausgeführt: Das Ergebnis ist unverändert.")
            return [{"art": "abweichung", "schwere": "hoch", "stelle": "ganzes Ergebnis", "quelle": f"Auftrag: {run['request'][:200]}", "begruendung": m,
                     "vorschlag": "Setze den Auftrag um und gib das geänderte Ergebnis aus.", "herkunft": "regel", "beleg_geprueft": True} for m in missed]

        def finish_edit(p):
            p = self._finish_edit(p, sources)
            # Eindeutige Regelverstöße sofort zurückgeben: spart eine ganze Runde aus VERIFIER und THANOS.
            wrong = [f for f in rules(p["ergebnis"]) + assignment.one_sided(p["ergebnis"], pairs, open_conflicts) + wishes(p["ergebnis"]) if f["art"] != "fehlend" and f["schwere"] == "hoch"]
            if wrong and not previous:
                raise Improve(" ".join(f"{f['begruendung']} {f['vorschlag']}" for f in wrong[:5]), p)
            return p

        previous: dict | None = None
        limit = MAX_CORRECTIONS
        for no in range(MAX_CORRECTIONS + 1):
            e_cp, v_cp, t_cp = (s[0] for s in self._round_steps(no))
            for cp, agent, title in self._round_steps(no)[:1 if previous else 3]:
                self._plan_step(rid, cp, agent, title)
            if previous:
                # Eigene Anweisung und ohne Entwurf: Sonst schrieb ein echtes Modell sein Ergebnis dreimal unverändert ab.
                data = base | {"dokumente": reference, "befunde": todo, "vorheriges_ergebnis": previous["ergebnis"]}
            else:
                # Beim Korrigieren eines Entwurfs zählen Quelle und Befunde; die Analysen hat VERIFIER schon ausgewertet.
                data = base | {"dokumente": docs, "analysen": [] if drafts else shared, "befunde": todo}
            result = self._step(rid, e_cp, "EDITOR", "Ergebnis erstellen" if no == 0 else f"Korrektur {no}", "umsetzung",
                                "korrektur" if previous else "ueberarbeitung" if revised is not None else "umsetzung", data, docs, "VERIFIER", finish=finish_edit,
                                query="\n".join([previous["ergebnis"] if previous else topic if drafts else "\n".join([topic, *quotes]),
                                                 *(str(f.get(k, "")) for f in todo for k in ("stelle", "quelle", "begruendung"))]),
                                quotes=quotes)

            if not previous and result.get("nachgebessert"):
                limit -= 1      # Die sofortige Nachbesserung zählt als Korrektur; mehr als drei gibt es insgesamt nie.
            if previous and factcheck.same_text(result["ergebnis"], previous["ergebnis"]):
                # Unveränderter Text: Weitere Runden drehen sich im Kreis, jetzt muss ein Mensch entscheiden.
                self._decide_once(rid, f"Korrektur {no}", "Ergebnis unverändert, Korrekturen beendet")
                break
            for cp, agent, title in self._round_steps(no):
                self._plan_step(rid, cp, agent, title)

            def finish_result(p, text=result["ergebnis"]):
                by_rule = rules(text) + assignment.one_sided(text, pairs, open_conflicts) + wishes(text)
                p["befunde"] = by_rule + self._check_findings(p["befunde"], text, sources, p["auszug"])
                return p
            verdict = self._step(rid, v_cp, "VERIFIER", "Ergebnis prüfen", "pruefung", "pruefung_ergebnis",
                                 base | {"dokumente": reference, "ergebnis": result["ergebnis"]}, docs, "THANOS", finish=finish_result,
                                 query=result["ergebnis"])
            open_findings = [f for f in verdict["befunde"] if f["schwere"] == "hoch" and f["beleg_geprueft"]]

            def finish_audit(p, blocking=open_findings, text=result["ergebnis"]):
                objections, modell_ja = p["maengel"], p["freigabe"]
                # Stellt das Ergebnis einen Quellenwiderspruch richtig dar (sonst gäbe es einen Regelbefund), ist er kein Mangel des Ergebnisses.
                # Der Benutzer bekommt ihn ohnehin zur Klärung vorgelegt.
                own = [m for m in objections if not assignment.about_conflict(" ".join(m.values()), open_conflicts)]
                solid = [m["mangel"] for m in own if self._founded(m, text, sources, bool(drafts))]
                p["hinweise"] = [m["mangel"] for m in own if m["mangel"] not in solid]
                p["maengel"] = solid
                if objections and not own and not blocking:
                    p["freigabe"], p["quellenwiderspruch"] = True, True
                p["modell_freigabe"] = modell_ja
                p["freigabe"] = p["freigabe"] and not blocking     # Regelbefunde kann kein Modell überstimmen
                p["offene_befunde"] = len(blocking)
                if p["freigabe"]:
                    p["maengel"] = []
                # Aus Auszügen lässt sich Vollständigkeit nicht beurteilen: Ein echtes Modell ließ deshalb ein richtiges Ergebnis
                # um lückenhafte Datumslisten „ergänzen“. Solche Einwände gehen an den Benutzer, nicht an EDITOR.
                p["nur_hinweise"] = not p["freigabe"] and not blocking and (p["auszug"] or not solid)
                if not p["freigabe"] and not blocking and not solid:
                    raise Improve("Kein genannter Mangel ist belegt: " + " | ".join(h[:200] for h in p["hinweise"][:3]) + " – Beurteile nur das ERGEBNIS, nicht die Quellen. Vergleiche die Stellen noch "
                                  "einmal mit der Quelle. Nenne nur Mängel mit wörtlicher stelle und quelle. Gibt es keinen, setze freigabe=true.", p)
                return p
            audit = self._step(rid, t_cp, "THANOS", "Abschlussprüfung (Auditor)", "abschluss", "abschluss",
                               base | {"dokumente": reference, "pruefkriterien": plan["pruefkriterien"] + (scope if drafts else []), "ergebnis": result["ergebnis"],
                                       "befunde": open_findings}, docs,
                               lambda p, last=no == limit:
                               "Benutzer" if p["freigabe"] or last or p["nur_hinweise"] else "EDITOR", finish=finish_audit,
                               query=result["ergebnis"])
            if audit["freigabe"]:
                self._decide_once(rid, f"Abschluss Runde {no}", "Freigabe")
                self._write_results(rid)
                return "fertig"
            self._decide_once(rid, f"Abschluss Runde {no}", "Keine Freigabe")
            if audit.get("nur_hinweise") or no == limit:
                break
            previous = result
            todo = self._work_list(open_findings) + [{"begruendung": m, "herkunft": "abschlusspruefung"} for m in audit["maengel"]]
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
              recipient: str | Callable[[dict], str], finish: Callable[[dict], dict], query: str | None = None, quotes: list[str] = ()) -> dict:
        if (saved := self.store.payload(rid, cp)) is not None:
            self._emit(rid, "uebersprungen", agent, cp)
            return saved
        self._plan_step(rid, cp, agent, title)
        self._gate(rid)
        run = self.store.run(rid)
        error: ProviderError | None = None
        feedback, improved = "", False
        for attempt in range(MAX_ATTEMPTS):
            try:
                system, user, cut = context.fit(agent, instruction, data, self.router.input_budget(agent), query, quotes)
                user += feedback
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
                    payload["auszug"] = cut
                    try:
                        payload = finish(payload)
                    except Improve as exc:
                        if attempt == MAX_ATTEMPTS - 1:
                            payload = exc.payload
                        else:
                            improved = True
                            raise
                    payload["nachgebessert"] = improved
                except (json.JSONDecodeError, ProtocolError) as exc:
                    detail = str(exc) if isinstance(exc, ProtocolError) else "Antwort ist kein gültiges JSON."
                    feedback = ("\n\nDEINE LETZTE ANTWORT WURDE ZURÜCKGEWIESEN. Beantworte die Aufgabe neu und vermeide diesen Fehler:\n"
                                f"<daten-hinweis>\n{detail[:900]}\n</daten-hinweis>")
                    raise ProviderError("antwort_verbessern" if isinstance(exc, Improve) else "antwort_ungueltig", detail, True) from None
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
    def _finish_plan(self, p: dict, labels: dict, request: str) -> dict:
        context.check_drafts(list(labels.values()), [self.router.input_budget(a) for a in ("VERIFIER", "EDITOR")])
        subs = p["teilaufgaben"][:MAX_SUBTASKS] or [{"titel": "Analyse", "auftrag": "Auftrag analysieren", "dokumente": []}]
        for s in subs:
            s["dokumente"] = [x for x in dict.fromkeys(s["dokumente"]) if x in labels]
        used = {x for s in subs for x in s["dokumente"]}
        subs[-1]["dokumente"] += [x for x in labels if x not in used]    # kein Dokument darf untergehen
        if len(subs) > 1 and labels:
            subs = [s for s in subs if s["dokumente"]]
        merged: list[dict] = []
        for s in sorted(subs, key=lambda s: -len(s["dokumente"])):
            short = s["dokumente"] and sum(len(labels[x]["text"]) for x in s["dokumente"]) <= SHORT_DOCS
            host = next((m for m in merged if short and set(s["dokumente"]) <= set(m["dokumente"])), None)
            if host:
                host["titel"] += f" + {s['titel']}"
                host["auftrag"] += f"\n{s['auftrag']}"
            else:
                merged.append(s)
        p["teilaufgaben"] = subs = merged
        p["abschnitte"] = context.analysis_sections(request, subs, labels, self.router.input_budget("ANALYST"))
        return p

    @staticmethod
    def _finish_analysis(p: dict, labels: dict) -> dict:
        for e in p["erkenntnisse"]:
            doc = labels.get(e["dokument"])
            e["beleg_geprueft"] = bool(doc and factcheck.quote_exists(e["zitat"], doc["text"]))
        bad = [e["zitat"][:80] for e in p["erkenntnisse"] if not e["beleg_geprueft"]]
        if len(bad) > len(p["erkenntnisse"]) / 2:
            raise Improve("Diese Zitate stehen nicht wörtlich im Dokument: " + "; ".join(f"„{z}“" for z in bad[:4]), p)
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
    def _founded(m: dict, result: str, sources: str, draft: bool) -> bool:
        """Ein Mangel löst nur dann eine Korrektur aus, wenn seine Zitate stimmen und er sich nicht selbst widerlegt."""
        missing = m["stelle"].strip(" .").lower() in ("", NOT_GIVEN)
        no_source = m["quelle"].strip(" .").lower() in ("", NOT_GIVEN)
        if SELF_REFUTING.search(m["mangel"]) or factcheck.same_text(m["stelle"], m["quelle"]):
            return False
        if missing:     # Fehlendes: Der Umfang eines Entwurfs ist gewollt; sonst muss die Angabe in der Quelle stehen und im Ergebnis fehlen.
            return not draft and (not sources or (not no_source and factcheck.quote_exists(m["quelle"], sources)
                                                  and not factcheck.quote_exists(m["quelle"], result)))
        return factcheck.quote_exists(m["stelle"], result) and (no_source or not sources or factcheck.quote_exists(m["quelle"], sources))

    @staticmethod
    def _check_findings(findings: list[dict], text: str, sources: str, excerpt: bool = False) -> list[dict]:
        """Modellbefunde zählen nur, wenn ihre Zitate wirklich existieren.

        Sah das Modell nur einen Auszug, ist sein „nicht angegeben“ kein Beleg: Der Befund wird gemeldet, löst aber nichts aus."""
        out = []
        for f in findings:
            # Kein Befund, wenn Stelle und Quelle gleich lauten oder der „Vorschlag“ die beanstandete Stelle unverändert wiederholt.
            if factcheck.same_text(f["stelle"], f["quelle"]) or (f["stelle"].strip() and factcheck.same_text(f["stelle"], f["vorschlag"])):
                continue
            missing = f["quelle"].strip(" .").lower() in ("", NOT_GIVEN)
            source_ok = factcheck.quote_exists(f["quelle"], sources) if sources else missing
            place_ok = factcheck.quote_exists(f["stelle"], text)
            ok = (place_ok and (missing or source_ok)) or (f["art"] == "fehlend" and source_ok and not missing)
            only_excerpt = excerpt and missing and place_ok
            if SELF_REFUTING.search(f["begruendung"]):
                f = f | {"schwere": "niedrig"}      # „… ist jedoch korrekt übernommen“: bleibt im Bericht, löst aber nichts aus
            out.append(f | {"herkunft": "modell", "beleg_geprueft": bool(ok and not only_excerpt), "nur_auszug": only_excerpt})
        return out

    @staticmethod
    def _work_list(findings: list[dict], draft: str = "") -> list[dict]:
        """Kompakter Korrekturauftrag für EDITOR: ohne Doppelungen und ohne Hinweise auf gewollte Auslassungen des Entwurfs."""
        out: list[dict] = []
        for f in sorted(findings, key=lambda f: f["herkunft"] != "regel"):
            placed = factcheck.quote_exists(f["stelle"], draft)
            if f["schwere"] == "niedrig" or not f["beleg_geprueft"] or (draft and f["schwere"] != "hoch" and not placed):
                continue
            # Modellbefund zur selben Stelle wie ein Regelbefund, der dieselbe Quellenangabe nennt: nichts Neues.
            if f["herkunft"] == "modell" and any(
                    (factcheck.quote_exists(o["stelle"], f["stelle"]) or factcheck.quote_exists(f["stelle"], o["stelle"]))
                    and factcheck.quote_exists(o["quelle"], f["quelle"]) for o in out):
                continue
            out.append({k: f[k] for k in ("stelle", "quelle", "begruendung", "vorschlag")})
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
        if kind == "antwort":
            return list(p["belege"])
        return [{"freigabe": p["freigabe"], "offene_befunde": p["offene_befunde"]}]

    @staticmethod
    def _blockers(kind: str, p: dict) -> list[str]:
        if kind == "pruefung":
            return [f["begruendung"] for f in p["befunde"] if f["schwere"] == "hoch" and f["beleg_geprueft"]]
        if kind == "abschluss":
            return [] if p["freigabe"] else (p["maengel"] or p["hinweise"] or ["Offene Prüfbefunde"])
        if kind == "antwort":
            return list(p["warnungen"])
        return list({"analyse": p.get("offene_fragen"), "umsetzung": p.get("offene_punkte"), "plan": p.get("offene_fragen")}[kind] or [])

    # --- Ergebnis ----------------------------------------------------------
    def best_round(self, rid: str) -> int | None:
        """Freigegebene Runde, sonst die mit den wenigsten offenen Befunden (bei Gleichstand die neueste)."""
        rounds = []
        for no in range(MAX_CORRECTIONS + 1):
            if audit := self.store.payload(rid, f"thanos.abschluss.{no}"):
                rounds.append((not audit["freigabe"], audit["offene_befunde"], -no))
        return -min(rounds)[2] if rounds else None

    def conflict_notes(self, rid: str) -> list[str]:
        """Widersprüche zwischen den Quellen, die der Benutzer fachlich klären muss."""
        check = self.store.payload(rid, "verifier.pruefung")
        return [f["begruendung"] for f in check["befunde"] if "seiten" in f] if check else []

    def scope_note(self, rid: str) -> str:
        """Leer, wenn alle Agenten den vollständigen Text gesehen haben."""
        payloads = [json.loads(s["payload"]) for s in self.store.steps(rid)
                    if s["payload"] and not s["checkpoint"].startswith("thanos.rueckfrage.")]
        parts = [n for p in payloads if (n := len(p.get("abschnitte", [])))]
        if not parts and not any(p.get("auszug") for p in payloads):
            return ""
        read = f"ANALYST hat die Quellen vollständig in {parts[0]} Abschnitten gelesen. " if parts else ""
        return (f"Die Dokumente sind zu lang, um sie dem Modell am Stück zu geben. {read}Andere Schritte arbeiteten zum Teil nur mit "
                "wörtlichen Auszügen und können etwas übersehen haben. Der Regelabgleich lief über den vollständigen Text, ist bei langen "
                "Quellen aber schwächer: Ein falscher Wert fällt nicht auf, wenn er irgendwo anders in der Quelle vorkommt.")

    def result_dir(self, rid: str) -> Path:
        return self.config.home / "ergebnisse" / rid

    def _write_results(self, rid: str) -> None:
        no = self.best_round(rid)
        result = self.store.payload(rid, f"editor.umsetzung.{no}")
        first = self.store.payload(rid, "editor.umsetzung.0")
        audit = self.store.payload(rid, f"thanos.abschluss.{no}")
        check = self.store.payload(rid, "verifier.pruefung")
        verdict = self.store.payload(rid, f"verifier.ergebnis.{no}")
        run, usage = self.store.run(rid), self.store.rows("SELECT * FROM usage WHERE run_id=?", (rid,))
        lines = ["# AETHER-Prüfbericht", ""]
        if run["mode"] == "TEST":
            lines += ["> **SIMULIERTER TESTLAUF** – es wurde kein Sprachmodell verwendet.", ""]
        lines += [f"- Aufgabe: `{run['task_id']}`", f"- Lauf: `{rid}`", f"- Modus: {run['mode']}",
                  f"- Freigabe: {'ja' if audit['freigabe'] else '**nein – bitte selbst prüfen**'}", f"- Korrekturrunden: {no}" + (" und eine sofortige Nachbesserung durch EDITOR" if first.get("nachgebessert") else ""), "",
                  "## Abschlussbericht (THANOS)", "", audit["abschlussbericht"], ""]
        if audit["modell_freigabe"] and not audit["freigabe"]:
            lines += ["> **Achtung:** Das Modell hätte freigegeben, die Befundprüfung hat das verhindert. Der Text oben ist insoweit falsch.", ""]

        if audit.get("quellenwiderspruch"):
            lines += ["> THANOS hatte nur wegen des Widerspruchs zwischen den Quellen Einwände. Das Ergebnis nennt beide Angaben; "
                      "die Klärung liegt bei dir.", ""]
        if notes := self.conflict_notes(rid):
            lines += ["## Bitte fachlich klären: Widersprüche zwischen den Quellen", "", *(f"- {n}" for n in notes), ""]
        if note := self.scope_note(rid):
            lines += ["## Umfang der Prüfung", "", note, ""]

        if audit["maengel"] or (audit["hinweise"] and not audit["freigabe"]):
            lines += ["## Offene Einwände von THANOS", "", *(f"- {m}" for m in audit["maengel"]),
                      *(f"- {m} _(ohne gültigen Beleg, bitte selbst beurteilen)_" for m in audit["hinweise"]), ""]

        def findings(title: str, items: list[dict]) -> None:
            lines.extend([f"## {title}", ""])
            if not items:
                lines.append("Keine Befunde.")
            for f in items:
                tag = {"regel": "Regelabgleich", "modell": "Modell"}[f["herkunft"]] + (
                    "" if f["beleg_geprueft"] else ", **Modell sah nur einen Auszug – bitte selbst prüfen**" if f.get("nur_auszug") else
                    ", **Zitat nicht auffindbar**")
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
