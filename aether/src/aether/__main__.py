"""Kommandozeile:  aether [gui|run|resume|frage|status|projekte|loeschen|check]"""
from __future__ import annotations

import argparse
import signal
import sys
from pathlib import Path

from .config import MODES, Config
from .documents import DocumentError
from .orchestrator import FINAL, Orchestrator, RunBusy, StepFailed
from .providers import ProviderError, Router


def _ask(agent: str, model: str, text: str, cost: float) -> bool:
    if not sys.stdin.isatty():
        return False
    print(f"\n--- CLOUD-FREIGABE: {agent} → {model} (höchstens {cost:.3f} USD) ---\n{text}\n--- ENDE DER ÜBERTRAGUNG ---")
    return input("Genau diesen Text übertragen? Tippe JA: ").strip() == "JA"


def _printer(orch: Orchestrator):
    last: dict[str, str] = {}

    def show(event: dict) -> None:
        if event["art"] == "uebersprungen":
            print(f"  ↷ {event['agent']:<9} {event['checkpoint']} (bereits fertig, übernommen)", flush=True)
        elif event["art"] == "status" and event["checkpoint"]:
            step = orch.store.step(event["run_id"], event["checkpoint"])
            if last.get(event["checkpoint"]) != step["status"]:
                last[event["checkpoint"]] = step["status"]
                print(f"  • {step['agent_id']:<9} {step['checkpoint']:<22} {step['status']}  [{step['model']}]", flush=True)
    return show


def _execute(orch: Orchestrator, run_id: str) -> int:
    signal.signal(signal.SIGINT, lambda *_: orch.stop())
    orch.on_event = _printer(orch)
    if orch.config.mode == "TEST":
        print("*** TEST-MODUS: Antworten sind SIMULIERT, es rechnet kein Sprachmodell. ***")
    status = orch.execute(run_id)
    print(f"\nStatus: {status}")
    for e in orch.store.rows("SELECT checkpoint, detail FROM errors WHERE run_id=? ORDER BY id DESC LIMIT 1", (run_id,)):
        if status not in FINAL and status != "gestoppt":
            print(f"Ursache ({e['checkpoint']}): {e['detail']}")
    if status in FINAL:
        for note in orch.conflict_notes(run_id):
            print(f"⚠ Bitte fachlich klären: {note}")
        if note := orch.scope_note(run_id):
            print(f"Hinweis: {note}")
        print(f"Ergebnis: {orch.result_dir(run_id)}")
    else:
        print(f"Fortsetzen mit: aether resume {run_id}")
    return 0 if status in FINAL else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aether", description="AETHER – lokales Vier-Agenten-System")
    parser.add_argument("--modus", type=str.upper, choices=MODES, help="überschreibt die Konfiguration")
    parser.add_argument("--home", type=Path, help="Datenordner")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="Desktop-Oberfläche (Standard)")
    p = sub.add_parser("run", help="Auftrag ausführen")
    p.add_argument("auftrag")
    p.add_argument("--quelle", type=Path, action="append", default=[])
    p.add_argument("--entwurf", type=Path, action="append", default=[])
    p.add_argument("--cloud-ok", action="store_true", help="gibt ALLE angegebenen Dokumente für HYBRID/CLOUD frei")
    p = sub.add_parser("resume", help="unterbrochenen Lauf fortsetzen (ohne Angabe: den neuesten)")
    p.add_argument("run_id", nargs="?")
    p = sub.add_parser("frage", help="Rückfrage zu einem abgeschlossenen Lauf (ohne --lauf: zum neuesten)")
    p.add_argument("frage")
    p.add_argument("--lauf")
    p = sub.add_parser("ueberarbeiten", help="fertiges Ergebnis in einem neuen, voll geprüften Lauf ändern (ohne --lauf: das neueste)")
    p.add_argument("auftrag")
    p.add_argument("--lauf")
    sub.add_parser("projekte", help="Projekte mit gespeicherten Dokumenten anzeigen")
    p = sub.add_parser("loeschen", help="Projekt mit allen gespeicherten Texten und Ergebnissen löschen")
    p.add_argument("projekt_id")
    p.add_argument("--ja", action="store_true", help="ohne Rückfrage löschen")
    sub.add_parser("status", help="Läufe anzeigen")
    sub.add_parser("check", help="Ollama, Modelle und Arbeitsspeicher prüfen")
    args = parser.parse_args(argv)

    try:
        config = Config.load(args.home, mode=args.modus)
        if args.cmd in (None, "gui"):
            try:
                from .gui.app import run_gui
            except ImportError as exc:
                print(f"Oberfläche nicht verfügbar ({exc.name} fehlt). Installieren: pip install 'aether[gui]'", file=sys.stderr)
                return 2
            return run_gui(config)
        orch = Orchestrator(config, router=Router(config, _ask))
        if args.cmd == "run":
            project = orch.store.create_project(args.auftrag[:60])
            ids = [orch.add_file(project, f, role, args.cloud_ok)
                   for role, files in (("quelle", args.quelle), ("entwurf", args.entwurf)) for f in files]
            run_id = orch.create(args.auftrag, ids, project)
            print(f"Lauf: {run_id}")
            return _execute(orch, run_id)
        if args.cmd == "resume":
            open_runs = [r for r in orch.recover() if r["mode"] == config.mode or args.run_id]
            run_id = args.run_id or (open_runs[0]["id"] if open_runs else None)
            if not run_id:
                print("Kein fortsetzbarer Lauf in diesem Modus.")
                return 0
            return _execute(orch, run_id)
        if args.cmd in ("frage", "ueberarbeiten"):
            last = orch.store.one("SELECT id FROM runs WHERE mode=? AND status IN ('fertig','pruefung_noetig') ORDER BY rowid DESC LIMIT 1",
                                  (config.mode,))
            run_id = args.lauf or (last["id"] if last else None)
            if not run_id:
                raise ValueError("Kein abgeschlossener Lauf in diesem Modus.")
            if args.cmd == "ueberarbeiten":
                run_id = orch.revise(run_id, args.auftrag)
                print(f"Lauf: {run_id}")
                return _execute(orch, run_id)
            signal.signal(signal.SIGINT, lambda *_: orch.stop())
            try:
                answer = orch.ask(run_id, args.frage)
            except StepFailed:
                error = orch.store.one("SELECT detail FROM errors WHERE run_id=? ORDER BY id DESC LIMIT 1", (run_id,))
                raise ValueError(error["detail"]) from None
            print(orch.format_answer(answer) if answer else "Gestoppt.")
            return 0 if answer else 1
        if args.cmd == "projekte":
            for r in orch.store.rows("SELECT p.*, (SELECT COUNT(*) FROM documents WHERE project_id=p.id) d, "
                                     "(SELECT COUNT(*) FROM runs WHERE project_id=p.id) r FROM projects p ORDER BY rowid DESC"):
                print(f"{r['id']}  {r['created_at'][:10]}  {r['d']} Dokumente, {r['r']} Läufe  {r['name']}")
            return 0
        if args.cmd == "loeschen":
            project = orch.store.one("SELECT name FROM projects WHERE id=?", (args.projekt_id,))
            if not project:
                raise ValueError("Projekt nicht gefunden.")
            if not args.ja and (not sys.stdin.isatty() or
                                input(f"„{project['name']}“ mit allen Texten und Ergebnissen endgültig löschen? Tippe JA: ").strip() != "JA"):
                print("Nicht gelöscht.")
                return 1
            orch.delete_project(args.projekt_id)
            print("Gelöscht. Deine Originaldateien sind unverändert. Sicherungen (z. B. Time Machine) können noch Kopien enthalten.")
            return 0
        if args.cmd == "status":
            orch.recover()
            for r in orch.store.rows("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 20"):
                steps = orch.store.steps(r["id"])
                print(f"{r['id']}  {r['mode']:<6} {r['status']:<16} {sum(s['status'] == 'fertig' for s in steps)}/{len(steps)}  {r['created_at']}")
            return 0
        from .resources import measure
        res = measure(orch.router)
        print(f"Arbeitsspeicher: {res['ram_gesamt_gb']:.1f} GB gesamt, {res['ram_verfuegbar_gb']:.1f} GB verfügbar")
        if orch.router.ollama:
            for m in orch.router.ollama.models():
                print(f"Modell: {m['name']:<28} {m['size'] / 1e9:5.1f} GB")
            print(f"Automatische Auswahl: {orch.router.ollama.resolve('auto')['name']}")
        return 0
    except (ProviderError, DocumentError, RunBusy, ValueError, KeyError) as exc:
        print(f"Fehler: {exc.args[0] if exc.args else exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
