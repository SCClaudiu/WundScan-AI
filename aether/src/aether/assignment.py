"""Regelabgleich der Zuordnung: Gehört ein Wert wirklich zu dem Zeitpunkt oder Arzneimittel, dem der Text ihn zuschreibt?

Voraussetzung für den Zeitabgleich sind Quellen mit Einträgen, deren Zeile mit einem Datum oder einer Uhrzeit beginnt (Pflegebericht, Tabelle).
Ohne solche Einträge entfällt er. Es meldet nur eindeutige Fälle und rät nicht.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .factcheck import DATE_RE, DRUG_CLASSES, NOT_GIVEN, SENTENCE_RE, TIME_RE, _finding, extract_drugs, extract_values

DOSE_UNITS = ("g", "Häufigkeit je Tag", "Einnahmeschema")
VITAL = {"°C", "mmHg", "/min", "%", "mmol/l", "mg/dl"}
_LEAD = r"^[ \t]*(?:[-*•|#]+[ \t]*)?(?:\*\*)?(?:(?:datum|am|vom)\b:?[ \t]*)?(?:(?:mo|di|mi|do|fr|sa|so)[a-zäöü]*\.?,?[ \t]+)?"
DATE_LINE = re.compile(_LEAD + r"(?=" + DATE_RE.pattern + ")", re.I)
TIME_LINE = re.compile(_LEAD + r"(?=" + TIME_RE.pattern + ")", re.I)
# „bei Temperatur über 38,5 °C“ ist eine Bedingung und kein Messwert.
LIMIT = re.compile(r"\b(?:über|unter|ab|bis|höchstens|mindestens|maximal|max\.?|min\.?|zwischen|größer|kleiner|grenzwert\w*|ziel\w*|falls|wenn|steigt|[<>≥≤])\s*"
                   r"(?:(?:auf|von|als|temperatur|temp\.?|fieber|bei)\s*)*$", re.I)
DAYPARTS = (("abend", 17, 24), ("nachmittag", 12, 18), ("vormittag", 6, 12), ("mittag", 11, 15), ("früh", 4, 12), ("morgens", 4, 12), ("nacht", 20, 31))


@dataclass
class Entry:
    doc: str
    date: str = ""
    text: str = ""
    times: set[str] = field(default_factory=set)
    values: dict[tuple[str, str], str] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return ", ".join(x for x in (self.date.rstrip("."), " / ".join(f"{t} Uhr" for t in sorted(self.times)[:2])) if x)


def _dates(text: str) -> list[str]:
    return [f"{int(m[1]):02d}.{int(m[2]):02d}.{(m[3] or '')[-2:]}" for m in DATE_RE.finditer(text)]


def _times(text: str) -> set[str]:
    return {n for u, n in extract_values(text) if u == "Uhrzeit"}


def _same_day(a: str, b: str) -> bool:
    return a[:6] == b[:6] and (a[6:] == b[6:] or not a[6:] or not b[6:])


def _is_limit(text: str, raw: str) -> bool:
    return all(LIMIT.search(text[max(0, m.start() - 40):m.start()]) for m in re.finditer(re.escape(raw), text))


def _measured(text: str) -> dict[tuple[str, str], str]:
    """Messwerte ohne Grenzwerte und Bedingungen."""
    return {key: raw for key, raw in extract_values(text).items() if key[0] in VITAL and not _is_limit(text, raw)}


def entries(doc: str, text: str) -> list[Entry]:
    found: list[Entry] = []
    date = ""
    for line in text.splitlines():
        if DATE_LINE.match(line):
            date = _dates(line)[0]
            found.append(Entry(doc, date))
        elif date and TIME_LINE.match(line):
            found.append(Entry(doc, date))
        if found:
            found[-1].text += line + "\n"
    for e in found:
        e.times, e.values = _times(e.text), _measured(e.text)
    return found


def _collect(sources: list[tuple[str, str]]) -> list[Entry]:
    return [e for name, text in sources for e in entries(name, text)]


def check_assignment(text: str, sources: list[tuple[str, str]]) -> list[dict]:
    """Messwerte, die es in der Quelle gibt, die der Text aber dem falschen Datum oder der falschen Uhrzeit zuordnet."""
    known = _collect(sources)
    if len({e.date for e in known}) + len({t for e in known for t in e.times}) < 3:
        return []
    out, seen = [], set()
    for block in re.split(r"\n", text):
        context: list[str] = []
        for sentence in SENTENCE_RE.findall(block):
            dates = _dates(sentence) or context
            context = dates[-1:]
            values, times = _measured(sentence), _times(sentence)
            if not values or len(times) > 1 or len(dates) > 1:
                continue    # mehrere Zeitpunkte in einem Satz: Zuordnung nicht eindeutig
            pool = [e for e in known if not dates or _same_day(e.date, dates[0])]
            if not pool or not (dates or times):
                continue
            for key, raw in values.items():
                places = [e for e in known if key in e.values]
                fits = [e for e in pool if key in e.values and (not times or times & e.times)]
                if not places or fits or (key, tuple(dates), tuple(times)) in seen:
                    continue    # unbekannte Werte meldet der allgemeine Abgleich
                seen.add((key, tuple(dates), tuple(times)))
                when = ", ".join(x for x in (dates[0].rstrip(".") if dates else "", f"{min(times)} Uhr" if times else "") if x)
                there = [r for e in pool if not times or times & e.times for (u, _), r in e.values.items() if u == key[0]]
                where = "; ".join(dict.fromkeys(e.label for e in places[:3]))
                why = f"„{raw}“ steht in der Quelle nicht bei {when}, sondern bei: {where}."
                if there:
                    why += f" Für {when} nennt die Quelle: {'; '.join(dict.fromkeys(there[:4]))}."
                quote = "; ".join(dict.fromkeys(there[:4])) or NOT_GIVEN
                out.append(_finding("abweichung", "hoch", sentence.strip(), quote, why, "Wert und Zeitpunkt nach der Quelle richtigstellen."))
    return out


def conflicts(sources: list[tuple[str, str]]) -> list[dict]:
    """Verschiedene Quellen nennen für denselben Zeitpunkt verschiedene Messwerte. Welche stimmt, kann nur ein Mensch klären."""
    known, out, seen = _collect(sources), [], set()
    for i, a in enumerate(known):
        for b in known[i + 1:]:
            if a.doc == b.doc or not _same_day(a.date, b.date) or not a.times & b.times:
                continue
            for unit in sorted({u for u, _ in a.values} & {u for u, _ in b.values}):
                left, right = ({k: r for k, r in e.values.items() if k[0] == unit} for e in (a, b))
                key = (unit, a.date, a.doc, b.doc, min(a.times & b.times))
                if set(left) & set(right) or key in seen:
                    continue
                seen.add(key)
                l_raw, r_raw = "; ".join(left.values()), "; ".join(right.values())
                f = _finding("widerspruch", "hoch", l_raw, r_raw,
                             f"Die Quellen widersprechen sich bei {a.date.rstrip('.')}, {min(a.times & b.times)} Uhr: {a.doc} nennt {l_raw}, {b.doc} nennt {r_raw}.",
                             "Beide Angaben mit Dokument nennen und fachlich klären; keine auswählen.")
                out.append(f | {"seiten": [[list(k) for k in side] for side in (left, right)], "datum": a.date, "zeiten": sorted(a.times & b.times)})
    return out + _dose_conflicts(sources)


def one_sided(text: str, sources: list[tuple[str, str]], found: list[dict]) -> list[dict]:
    """Nennt der Text bei einem Widerspruch der Quellen nur eine Seite, verschweigt er ihn."""
    have, known, out = set(extract_values(text)), _collect(sources), []
    for f in found:
        if "seiten" not in f:
            continue
        # Werte, die auch an anderer Stelle vorkommen, sagen nichts über diesen Widerspruch aus.
        elsewhere = {k for e in known if not (_same_day(e.date, f["datum"]) and e.times & set(f["zeiten"])) for k in e.values} if f["datum"] else set()
        left, right = ({tuple(k) for k in side} - elsewhere for side in f["seiten"])
        if left and right and bool(have & left) != bool(have & right):
            named, other = (f["stelle"], f["quelle"]) if have & left else (f["quelle"], f["stelle"])
            out.append(_finding("widerspruch", "hoch", named, other, f"Das Ergebnis nennt nur eine Seite. {f['begruendung']}", f["vorschlag"]))
    found = [f for f in found if "seiten" in f]
    return out or decided(text, found) or one_sided_lists(text, found)


DECIDED = re.compile(r"\bals (?:\w+ )?(?:aktuell|gültig|richtig|korrekt|maßgeblich|verbindlich)\w*(?: \w+)? (?:akzeptiert|angenommen|übernommen|gewertet|betrachtet|angesehen|verwendet|festgelegt)"
                     r"|\b(?:gilt|gelten) (?:als |daher |somit |weiterhin )?(?:aktuell|gültig|richtig|korrekt|maßgeblich|verbindlich)|\b(?:ist|sind) (?:daher |somit |also )?(?:maßgeblich|verbindlich|gültig)\b", re.I)
OPEN_QUESTION = re.compile(r"\b(?:ob|welche\w*|unklar|ungeklärt|nicht)\b", re.I)


def decided(text: str, found: list[dict]) -> list[dict]:
    """Der Text erklärt bei einem Quellenwiderspruch eine Seite für gültig. Das darf nur ein Mensch entscheiden."""
    out = []
    for line in text.splitlines():
        for sentence in SENTENCE_RE.findall(line):
            if not DECIDED.search(sentence) or OPEN_QUESTION.search(sentence):
                continue
            have = set(extract_values(sentence))
            for f in found:
                left, right = ({tuple(k) for k in side} for side in f["seiten"])
                if have & (left | right):
                    out.append(_finding("widerspruch", "hoch", sentence.strip(), f"{f['stelle']} / {f['quelle']}",
                                        f"Das Ergebnis entscheidet eigenmächtig. {f['begruendung']}",
                                        "Keine Seite für gültig erklären. Überall beide Angaben mit Dokument nennen, auch in Listen."))
                    break
    return out


LIST_LINE = re.compile(r"\s*(?:[-*•|]|\d+[.)])\s*\S")
FLAGGED = re.compile(r"widerspr|unklar|klär|diskrepan|abweich|strittig|siehe", re.I)


def one_sided_lists(text: str, found: list[dict]) -> list[dict]:
    """Eine Medikationsliste mit nur einer Seite wird leicht so übernommen, auch wenn der Widerspruch weiter unten steht."""
    out = []
    for f in found:
        if not f.get("arznei"):
            continue
        lines = [z for z in text.splitlines() if LIST_LINE.match(z) and f["arznei"] in extract_drugs(z)]
        have = {k for z in lines for k in extract_values(z)}
        left, right = ({tuple(k) for k in side} for side in f["seiten"])
        if bool(have & left) != bool(have & right) and not any(FLAGGED.search(z) for z in lines):
            out.append(_finding("widerspruch", "hoch", next(z for z in lines if set(extract_values(z)) & (left | right)).strip(), f"{f['stelle']} / {f['quelle']}",
                                f"Die Liste nennt nur eine Seite. {f['begruendung']}", "In der Liste beide Angaben mit Dokument nennen und als ungeklärt kennzeichnen."))
    return out


def about_conflict(objection: str, found: list[dict]) -> bool:
    """Betrifft ein Einwand nur einen bekannten Widerspruch der Quellen? Dann nennt er dessen Werte und keine anderen derselben Art."""
    values = set(extract_values(objection))
    for f in found:
        sides = {tuple(k) for side in f["seiten"] for k in side}
        same_kind = {k for k in values if k[0] in {u for u, _ in sides}}
        if same_kind and same_kind <= sides and (not f.get("arznei") or f["arznei"] in extract_drugs(objection)):
            return True
    return False


def _doses(text: str) -> dict[str, dict[tuple[str, str], str]]:
    """{Arzneimittel: Dosis- und Häufigkeitsangaben}, nur aus Sätzen mit genau einem Arzneimittel."""
    out: dict[str, dict[tuple[str, str], str]] = {}
    for line in text.splitlines():
        for sentence in SENTENCE_RE.findall(line):
            drugs = [d for d in extract_drugs(sentence) if d not in DRUG_CLASSES]
            if len(drugs) == 1:
                # „maximal 3 g am Tag“ ist eine Tagesgrenze und keine Einzeldosis.
                values = {k: r for k, r in extract_values(sentence).items() if k[0] in DOSE_UNITS and (k[0] != "g" or not _is_limit(sentence, r))}
                out.setdefault(drugs[0], {}).update({k: r for k, r in values.items() if k not in out.get(drugs[0], {})})
    return out


def _by_unit(values: dict[tuple[str, str], str], unit: str) -> dict[tuple[str, str], str]:
    return {k: r for k, r in values.items() if k[0] == unit}


def check_doses(text: str, sources: list[tuple[str, str]]) -> list[dict]:
    """Dosis steht zwar in der Quelle, dort aber bei einem anderen Arzneimittel."""
    known: dict[str, dict[tuple[str, str], str]] = {}
    for _, source in sources:
        for drug, values in _doses(source).items():
            known.setdefault(drug, {}).update(values)
    everywhere, out = {k for _, s in sources for k in extract_values(s)}, []
    for drug, values in _doses(text).items():
        for key, raw in values.items():
            right = _by_unit(known.get(drug, {}), key[0])
            if key in everywhere and right and key not in right:
                wanted = "; ".join(right.values())
                out.append(_finding("abweichung", "hoch", raw, wanted, f"„{raw}“ gehört in der Quelle nicht zu {drug.capitalize()}. Dort steht: {wanted}.",
                                    f"Angabe zu {drug.capitalize()} nach der Quelle richtigstellen."))
    return out


def _dose_conflicts(sources: list[tuple[str, str]]) -> list[dict]:
    per_doc, out = [(name, _doses(text)) for name, text in sources], []
    for i, (a, left) in enumerate(per_doc):
        for b, right in per_doc[i + 1:]:
            for drug in sorted(set(left) & set(right)):
                for unit in DOSE_UNITS:
                    x, y = _by_unit(left[drug], unit), _by_unit(right[drug], unit)
                    if x and y and not set(x) & set(y):
                        l_raw, r_raw = "; ".join(x.values()), "; ".join(y.values())
                        f = _finding("widerspruch", "hoch", l_raw, r_raw, f"Die Quellen widersprechen sich bei {drug.capitalize()}: {a} nennt {l_raw}, {b} nennt {r_raw}.",
                                     "Beide Angaben mit Dokument nennen und ärztlich klären lassen; keine auswählen.")
                        out.append(f | {"seiten": [[list(k) for k in x], [list(k) for k in y]], "datum": "", "zeiten": [], "arznei": drug})
    return out


def daypart_warnings(text: str) -> list[str]:
    """„Abend … um 15:00 Uhr“: Tageszeit und Uhrzeit passen nicht zusammen."""
    out = []
    for sentence in SENTENCE_RE.findall(text):
        times = _times(sentence)
        parts = [(n, a, b) for n, a, b in DAYPARTS if re.search(rf"\b{n}", sentence, re.I)]
        if len(times) == 1 and len(parts) == 1:
            (name, a, b), hour = parts[0], int(min(times)[:2])
            if not (a <= hour < b or a <= hour + 24 < b):
                out.append(f"„{name.capitalize()}“ und {min(times)} Uhr passen nicht zusammen. Bitte die Einträge dieses Tages prüfen.")
    return out
