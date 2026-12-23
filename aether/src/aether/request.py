"""Zählbare Vorgaben aus dem Auftrag („in höchstens drei Sätzen“). Modelle halten sie oft nicht ein und bemerken es nicht."""
from __future__ import annotations

import re

NUMBERS = {w: i for i, w in enumerate("einem zwei drei vier fünf sechs sieben acht neun zehn".split(), 1)} | {"einen": 1, "ein": 1}
LIMIT_RE = re.compile(r"\b(?:höchstens|maximal|max\.?|nicht mehr als|bis zu|in|auf)\s+(\d+|" + "|".join(NUMBERS) + r")\s+(?:\w+e[nr]?\s+)?"
                      r"(satz|sätzen?|wort|wörtern?|zeilen?|stichpunkten?|zeichen)\b", re.I)
# Punkte, die keinen Satz beenden. Im Zweifel wird zu wenig gezählt, damit nichts Richtiges beanstandet wird.
NO_END = re.compile(r"\b(?:z\.\s?B|d\.\s?h|u\.\s?a|ca|Dr|bzw|Nr|Std|tgl|max|ggf|inkl|evtl|St)\.|\b\d{1,2}\.(?:\d{1,2}\.)?(?!\d)")


def _lines(text: str) -> list[str]:
    return [z.strip() for z in text.splitlines() if z.strip() and not z.lstrip().startswith("#") and re.search(r"\w", z)]


def _count(text: str, unit: str) -> int:
    lines = _lines(text)
    if unit.startswith(("satz", "sätz")):
        return sum(max(1, len(re.findall(r"[.!?](?=\s|$)", NO_END.sub(" ", z)))) for z in lines)
    if unit.startswith(("wort", "wört")):
        return sum(len(re.findall(r"\w[\w.,:/°-]*", z)) for z in lines)
    if unit.startswith("zeichen"):
        return len("\n".join(lines))
    if unit.startswith("stichpunkt"):
        return sum(bool(re.match(r"[-*•]|\d+[.)]\s", z)) for z in lines)
    return len(lines)


def unmet(request: str, text: str) -> list[str]:
    """Verletzte Längenvorgaben; Überschriften zählen nicht mit."""
    out = []
    for number, unit in LIMIT_RE.findall(request):
        limit, have = int(number) if number.isdigit() else NUMBERS[number.lower()], _count(text, unit.lower())
        if have > limit:
            out.append(f"Der Auftrag erlaubt höchstens {limit} {unit}, das Ergebnis hat {have}.")
    return out
