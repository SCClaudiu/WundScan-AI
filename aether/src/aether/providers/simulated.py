"""Simulator für den gekennzeichneten TEST-Modus. Hier rechnet KEIN Sprachmodell."""
from __future__ import annotations

import re
import time

from ..protocol import NOT_GIVEN
from .base import Cancelled, Completion, Request

_DOC = re.compile(r"<dokument-(\w+) id=\"(\w+)\" rolle=\"(\w+)\"[^>]*>\n(.*?)\n</dokument-\1>", re.S)


class SimulatedProvider:
    def __init__(self, delay_s: float = 0.0):
        self.delay_s = delay_s

    def complete(self, model: str, request: Request) -> Completion:
        import json
        end = time.monotonic() + self.delay_s
        while time.monotonic() < end:
            if request.cancelled():
                raise Cancelled
            time.sleep(0.02)
        docs = [(m[2], m[3], m[4]) for m in _DOC.finditer(request.user)]
        return Completion(json.dumps(self.answer(request, docs), ensure_ascii=False), "simulator", "simuliert")

    def answer(self, request: Request, docs: list[tuple[str, str, str]]) -> dict:
        sources = [d for d in docs if d[1] == "quelle"]
        if request.kind == "plan":
            ids = [d[0] for d in docs]
            return {"summary": "[SIMULIERT] Auftrag in Teilaufgaben zerlegt.", "art": "dokumentpruefung" if docs else "analyse",
                    "teilaufgaben": [{"titel": f"Analyse {i}", "auftrag": "Inhalte erfassen", "dokumente": [i]} for i in ids]
                    or [{"titel": "Analyse", "auftrag": "Auftrag analysieren", "dokumente": []}],
                    "pruefkriterien": ["Alle Angaben sind belegt"], "offene_fragen": []}
        if request.kind == "analyse":
            facts = []
            for did, _, text in docs:
                line = next((ln for ln in text.splitlines() if ln.strip()), "")
                facts.append({"aussage": "[SIMULIERT] Erste Zeile", "dokument": did, "zitat": line})
            return {"summary": "[SIMULIERT] Dokumente erfasst.", "erkenntnisse": facts, "widersprueche": [],
                    "offene_fragen": [], "loesungsansatz": "Abgleich"}
        if request.kind == "pruefung":
            return {"summary": "[SIMULIERT] Keine Modellprüfung; nur der Regelabgleich ist echt.", "befunde": [],
                    "nicht_angegeben": [NOT_GIVEN]}
        if request.kind == "umsetzung":
            text = "\n\n".join(d[2] for d in sources) or "[SIMULIERT] Kein Dokument."
            if "Führe den Änderungswunsch" in request.user:
                text = "[SIMULIERT] Überarbeitete Fassung\n\n" + text
            return {"summary": "[SIMULIERT] Quelltext übernommen.", "ergebnis": text,
                    "aenderungen": [], "offene_punkte": []}
        if request.kind == "antwort":
            return {"summary": "[SIMULIERT] Rückfrage beantwortet.", "antwort": "[SIMULIERT] Hier würde THANOS antworten.",
                    "belege": [{"dokument": d[0], "zitat": next(ln for ln in d[2].splitlines() if ln.strip())} for d in docs[:1]]}
        return {"summary": "[SIMULIERT] Abschlussprüfung.", "freigabe": True, "maengel": [],
                "abschlussbericht": "[SIMULIERT] Testlauf beendet."}
