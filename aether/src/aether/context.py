"""Lange Dokumente: lückenlos in Abschnitte teilen und passende Originalstellen auswählen.

Es wird nichts zusammengefasst oder umformuliert. Auszüge bestehen nur aus wörtlichen Passagen und sind im Prompt
als Auszug gekennzeichnet. Der Regelabgleich arbeitet unabhängig davon immer mit dem vollständigen Text.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter

from .agents import build_prompt
from .providers.base import ProviderError, estimate_tokens

CHARS_PER_TOKEN = 3          # passend zu estimate_tokens
SECTION_CHARS = 9000         # kürzere Abschnitte werden gründlicher gelesen, längere sparen Zeit
OVERLAP_CHARS = 300
PASSAGE_CHARS = 500
MAX_SECTIONS = 60
GAP = "\n[… Auslassung …]\n"
_TERM = re.compile(r"\d+(?:[.,:]\d+)*|[a-zäöüß]{4,}")


def split(text: str, size: int) -> list[tuple[int, int]]:
    """Teilt lückenlos in Stücke von höchstens size Zeichen, möglichst an Absatz-, Zeilen- oder Satzenden."""
    out, pos = [], 0
    while len(text) - pos > size:
        end = pos + size
        for mark in ("\n\n", "\n", ". ", " "):
            if (hit := text.rfind(mark, pos + size // 2, end)) >= 0:
                end = hit + len(mark)
                break
        out.append((pos, end))
        pos = end
    return out + [(pos, len(text))]


def _terms(text: str) -> set[str]:
    # Die ersten sieben Buchstaben genügen als einfache Grundform (Temperatur/Temperaturen).
    return {t[:7] for t in _TERM.findall(text.lower())}


def _excerpts(docs: list[dict], query: str, quotes: list[str], room: int) -> list[dict]:
    """Wählt die Passagen mit den seltensten gemeinsamen Begriffen; der Anfang jedes Dokuments ist immer dabei.

    Von ANALYST belegte Stellen erhalten einen Bonus, außer wenn das Zitat überall vorkommt (Routineeinträge)."""
    found = [(i, a, b, _terms(d["text"][a:b])) for i, d in enumerate(docs) for a, b in split(d["text"], PASSAGE_CHARS)]
    count = Counter(t for *_, terms in found for t in terms)
    wanted = _terms(query)

    spans = [(i, at, at + len(q)) for q in quotes if q.strip() for i, d in enumerate(docs)
             if 0 < d["text"].count(q) <= 3 for at in _positions(d["text"], q)]

    def score(p):
        cited = any(i == p[0] and a < p[2] and b > p[1] for i, a, b in spans)
        return sum(math.log(1 + len(found) / count[t]) for t in p[3] & wanted) + (math.log(1 + len(found)) if cited else 0)
    points = {p[:2]: score(p) for p in found}
    chosen = []
    for n in sorted(range(len(found)), key=lambda n: (found[n][1] != 0, -points[found[n][:2]], n)):
        p, group = found[n], [found[n]]
        # Beginnt die Passage mitten im Absatz, gehört die Stelle davor dazu (dort steht oft das Datum).
        if p[1] and not docs[p[0]]["text"][:p[1]].endswith("\n\n"):
            group.insert(0, found[n - 1])
        group = [g for g in group if g not in chosen]
        cost = sum(g[2] - g[1] + len(GAP) for g in group)
        if group and (p[1] == 0 or points[p[:2]]) and cost <= room:
            chosen += group
            room -= cost
    out = []
    for i, d in enumerate(docs):
        text, last = "", 0
        for _, a, b, _ in sorted(p for p in chosen if p[0] == i):
            text += (GAP if a != last else "") + d["text"][a:b]
            last = b
        cut = last != len(d["text"])
        out.append(d | {"text": text + (GAP if cut else ""), "auszug": cut or GAP in text})
    return out


def _positions(text: str, quote: str) -> list[int]:
    return [m.start() for m in re.finditer(re.escape(quote), text)]


def _trim_analyses(analyses: list[dict], query: str, room: int) -> list[dict]:
    """Behält belegte, zum Auftrag passende Erkenntnisse. Offene Fragen einzelner Abschnitte sind meist nur Abschnittsgrenzen."""
    wanted = _terms(query)
    items = [(-len(_terms(e["aussage"] + e["zitat"]) & wanted), i, j) for i, a in enumerate(analyses)
             for j, e in enumerate(a["erkenntnisse"]) if e["beleg_geprueft"]]
    keep = set()
    for _, i, j in sorted(items):
        cost = len(json.dumps(analyses[i]["erkenntnisse"][j], ensure_ascii=False)) + 40
        if cost <= room:
            keep.add((i, j))
            room -= cost
    out = []
    for i, a in enumerate(analyses):
        contradictions = [w for w in a["widersprueche"][:3] if len(w) < 400]
        found = [e for j, e in enumerate(a["erkenntnisse"]) if (i, j) in keep]
        if found or contradictions:
            out.append({"erkenntnisse": found, "widersprueche": contradictions})
    return out


def fit(agent: str, instruction: str, data: dict, budget: int | None, query: str | None,
        quotes: list[str] = ()) -> tuple[str, str, bool]:
    """Liefert (system, user, gekürzt?). query=None heißt: nichts kürzen, der Anbieter lehnt Überlänge selbst ab."""
    system, user = build_prompt(agent, instruction, data)
    if budget is None or query is None or estimate_tokens(system + user) <= budget:
        return system, user, False
    data, total = dict(data), budget * CHARS_PER_TOKEN
    if data.get("analysen"):
        data["analysen"] = _trim_analyses(data["analysen"], query, total // 4)
    docs = data.get("dokumente", [])
    # Der Entwurf ist Prüfgegenstand und bleibt vollständig; nur die Planung braucht ihn nicht ganz.
    whole = [d for d in docs if d["role"] == "entwurf"] if instruction not in ("plan", "antwort") else []
    cut = [d for d in docs if d not in whole] or docs
    empty = [d | {"text": "", "auszug": True} if d in cut else d for d in docs]
    need = (PASSAGE_CHARS + len(GAP)) * (len(cut) + 1)

    def left() -> int:
        return total - len("".join(build_prompt(agent, instruction, data | {"dokumente": empty}))) - 200
    room = left()
    if room < need and data.get("analysen"):
        data["analysen"] = []       # Hilfsmaterial; Dokumente und Befunde sind wichtiger
        room = left()
    while room < need and len(data.get("befunde") or []) > 5:
        data["befunde"] = data["befunde"][:-1]      # stehen nach Wichtigkeit; der Rest kommt über die Ergebnisprüfung zurück
        room = left()
    if not cut or room < need:
        raise ProviderError("kontext_zu_gross", "Auftrag, Entwurf und Zwischenergebnisse sind zusammen zu lang für das Modell. "
                                                "num_ctx erhöhen oder den Entwurf teilen.")
    if instruction in ("pruefung_ergebnis", "abschluss"):
        # Endprüfungen brauchen nur Stellen zum Ergebnis. Mit vielen Routineeinträgen übersah ein echtes Modell, was im Ergebnis stand.
        room = min(room, max(3000, 3 * len(data["ergebnis"])))
    short = iter(_excerpts(cut, query, quotes, room))
    system, user = build_prompt(agent, instruction, data | {"dokumente": [next(short) if d in cut else d for d in docs]})
    return system, user, True


def analysis_sections(request: str, tasks: list[dict], docs: dict[str, dict], budget: int | None) -> list[dict]:
    """Leere Liste, wenn jede Teilaufgabe am Stück passt. Sonst liest ANALYST jeden Quellenabschnitt genau einmal.

    Entwürfe bleiben dann außen vor: Ein echtes Modell „bestätigte“ sie, ohne die Quelle zu sehen. Sie prüft VERIFIER."""
    def size(text_docs, task):
        return len("".join(build_prompt("ANALYST", "analyse_abschnitt", {"auftrag": request, "teilaufgabe": task, "dokumente": text_docs})))
    if budget is None:
        return []
    total = budget * CHARS_PER_TOKEN
    if all(size([docs[x] for x in t["dokumente"]], {k: t[k] for k in ("titel", "auftrag")}) < total for t in tasks):
        return []
    task = {"titel": "Analyse", "auftrag": "Sammle alle Angaben zu diesen Themen: " + "; ".join(t["titel"] for t in tasks)[:800]}
    longest = max((d | {"text": ""} for d in docs.values()), key=lambda d: len(d["name"]))
    room = min(SECTION_CHARS, total - size([longest], task) - OVERLAP_CHARS - 200)
    if room < 1000:
        raise ProviderError("kontext_zu_gross", "Der Auftrag ist zu lang für das Modell. num_ctx erhöhen oder Auftrag kürzen.")
    out = []
    sources = {x: d for x, d in docs.items() if d["role"] == "quelle"} or docs
    for label, d in sources.items():
        parts = split(d["text"], room)
        out += [task | {"dokument": label, "start": max(0, a - OVERLAP_CHARS), "ende": b, "nr": n, "von": len(parts)}
                for n, (a, b) in enumerate(parts, 1)]
    if len(out) > MAX_SECTIONS:
        raise ProviderError("dokument_zu_lang", f"Die Dokumente ergeben {len(out)} Abschnitte, erlaubt sind {MAX_SECTIONS}. "
                                                "Bitte auf mehrere Aufträge verteilen.")
    return out


def check_drafts(docs: list[dict], budgets: list[int | None]) -> None:
    """Früh abbrechen, bevor viele Abschnitte gerechnet werden: EDITOR muss den Entwurf am Stück neu schreiben können."""
    limits = [b * CHARS_PER_TOKEN for b in budgets if b is not None]
    drafts = sum(len(d["text"]) for d in docs if d["role"] == "entwurf")
    if limits and sum(len(d["text"]) for d in docs) > min(limits) * 0.8 and drafts > min(limits) * 0.4:
        raise ProviderError("entwurf_zu_lang", f"Der Entwurf ist zu lang ({drafts} Zeichen, möglich sind hier etwa {int(min(limits) * 0.4)}). "
                                               "Quellen dürfen lang sein, der Entwurf muss am Stück bearbeitet werden. "
                                               "num_ctx erhöhen oder den Entwurf teilen.")
