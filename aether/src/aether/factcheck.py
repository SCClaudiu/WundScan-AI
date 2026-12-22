"""Regelbasierter Faktenabgleich – unabhängig vom Sprachmodell.

Vergleicht Messwerte, Dosierungen, Einnahmehäufigkeiten, Uhrzeiten, Datumsangaben und Arzneimittelnennungen eines
Textes mit den Quellen. Das ist ein Sicherheitsnetz, keine vollständige fachliche Prüfung:
 * Ein Wert gilt als belegt, sobald er IRGENDWO in den Quellen steht. Vertauschte
   Zuordnungen (z. B. Morgen-/Abendwert) prüft `assignment`, soweit die Quelle datierte Einträge hat.
 * Arzneimittel werden nur über die Liste und Wortendungen unten erkannt.
"""
from __future__ import annotations

import re
from decimal import Decimal

from .protocol import NOT_GIVEN

DRUG_NAMES = """paracetamol ibuprofen diclofenac metamizol novalgin acetylsalicylsäure aspirin
morphin fentanyl hydromorphon oxycodon tramadol tilidin piritramid heparin enoxaparin
marcumar phenprocoumon warfarin apixaban rivaroxaban dabigatran edoxaban clopidogrel insulin
metformin furosemid torasemid spironolacton hydrochlorothiazid digoxin digitoxin amiodaron
prednisolon dexamethason cortison hydrocortison salbutamol lorazepam diazepam midazolam
haloperidol quetiapin risperidon melperon pipamperon cotrimoxazol metronidazol vancomycin
gentamicin meropenem imipenem cefuroxim ceftriaxon cefazolin tazobactam octenidin levothyroxin
kaliumchlorid ondansetron metoclopramid parecoxib naproxen""".split()
DRUG_CLASSES = {
    "antibiotikum": r"antibio(?:se|tik\w*)", "opioid": r"opioid\w*|opiat\w*",
    "analgetikum": r"analgetik\w*|schmerzmittel\w*", "antikoagulans": r"antikoagul\w*",
    "diuretikum": r"diuretik\w*", "sedativum": r"sedativ\w*", "antihypertensivum": r"antihypertensiv\w*",
}
_SUFFIX = r"[a-zäöü]{3,}(?:cillin|mycin|floxacin|cyclin|prazol|sartan|statin|dipin)"
_PRIL = r"(?:rami|enala|lisino|capto|perindo|benaze|fosino|quina)pril"
_OLOL = r"[a-zäöü]{3,}olol"
DRUG_RE = re.compile(rf"\b(?:(?P<name>{'|'.join(DRUG_NAMES)}|{_SUFFIX}|{_PRIL}|{_OLOL})|"
                     + "|".join(f"(?P<{k}>{v})" for k, v in DRUG_CLASSES.items()) + r")\b", re.I)
# Zusammensetzungen wie "Antibiotika-Gabe" oder "Paracetamolgabe" ebenfalls erkennen.
DRUG_COMPOUND_RE = re.compile(rf"\b({'|'.join(DRUG_NAMES)})(?=[a-zäöüß])", re.I)

NEGATION = re.compile(r"\b(?:kein\w*|nicht|ohne|nie|weder|abgesetzt|verneint|allergi\w*|unverträglich\w*)\b", re.I)

UNITS: dict[str, tuple[str, Decimal]] = {
    "°c": ("°C", Decimal(1)), "grad": ("°C", Decimal(1)), "mmhg": ("mmHg", Decimal(1)),
    "%": ("%", Decimal(1)), "kg": ("g", Decimal(1000)), "g": ("g", Decimal(1)),
    "mg": ("g", Decimal("0.001")), "µg": ("g", Decimal("0.000001")), "μg": ("g", Decimal("0.000001")),
    "mcg": ("g", Decimal("0.000001")), "ml": ("ml", Decimal(1)), "l": ("ml", Decimal(1000)),
    "cm": ("cm", Decimal(1)), "mm": ("cm", Decimal("0.1")), "ie": ("IE", Decimal(1)),
    "i.e.": ("IE", Decimal(1)), "mmol/l": ("mmol/l", Decimal(1)), "mg/dl": ("mg/dl", Decimal(1)),
    "/min": ("/min", Decimal(1)), "ml/h": ("ml/h", Decimal(1)), "l/min": ("l/min", Decimal(1)),
    "tropfen": ("Tropfen", Decimal(1)), "tabletten": ("Tabl.", Decimal(1)), "tablette": ("Tabl.", Decimal(1)),
}
_NUM = r"\d+(?:[.,]\d+)?"
_UNIT = "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True))
VALUE_RE = re.compile(rf"(?<![\d.,/])({_NUM}(?:/{_NUM})?)\s*(°\s*C|{_UNIT})(?![a-zäöüß/])", re.I)
TEMP_RE = re.compile(rf"\b(?:temperatur|temp\.?|fieber)\b[^\d\n]{{0,25}}({_NUM})(?![\d.,]*\s*(?:°|grad|uhr|mg|ml|:\d|%))", re.I)
TIME_RE = re.compile(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\s*uhr\b|\b([01]?\d|2[0-3])\s*uhr\b|\b([01]?\d|2[0-3]):([0-5]\d)\b", re.I)
DATE_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])\.\s?(0?[1-9]|1[0-2])\.((?:19|20)?\d{2})?(?!\d)")
FREQ_RE = re.compile(r"\b(\d{1,2}|ein|zwei|drei|vier|fünf|sechs)\s*(?:x|×|mal)\s*(täglich|tgl\.?|am tag|pro tag|wöchentlich|pro woche|in der woche)", re.I)
SCHEME_RE = re.compile(r"(?<![\d.\-–])(\d(?:[.,/]\d)?(?:\s?[-–]\s?\d(?:[.,/]\d)?){2,3})(?![\d\-–]|\.\d)")
_WORDS = {"ein": "1", "zwei": "2", "drei": "3", "vier": "4", "fünf": "5", "sechs": "6"}
SENTENCE_RE = re.compile(r"[^\n.!?;]+(?:[.](?=\d)[^\n.!?;]+|[.](?=\w\.)[^\n.!?;]*)*[.!?;]?")


MAX_LISTED, MAX_MISSING = 6, 8      # lange Quellen: Befunde lesbar halten


def _dec(num: str) -> Decimal:
    return Decimal(num.replace(",", "."))


def _distance(a: str, b: str) -> float:
    """Ähnlichste Quellenwerte zuerst nennen; Nichtzahlen (Uhrzeit, Schema) behalten die Reihenfolge der Quelle."""
    try:
        return abs(float(a.split("/")[0]) - float(b.split("/")[0]))
    except ValueError:
        return 0.0


def extract_values(text: str) -> dict[tuple[str, str], str]:
    """{(Kategorie, normalisierter Wert): Originalschreibweise}"""
    out: dict[tuple[str, str], str] = {}
    for m in VALUE_RE.finditer(text):
        unit, factor = UNITS[re.sub(r"\s", "", m[2].lower())]
        norm = "/".join(format((_dec(p) * factor).normalize(), "f") for p in m[1].split("/"))
        out.setdefault((unit, norm), m[0].strip())
    for m in TEMP_RE.finditer(text):
        if 30 <= _dec(m[1]) <= 45:
            out.setdefault(("°C", format(_dec(m[1]).normalize(), "f")), m[1])
    for m in TIME_RE.finditer(text):
        h, mi = (m[1], m[2]) if m[1] else (m[3], "00") if m[3] else (m[4], m[5])
        out.setdefault(("Uhrzeit", f"{int(h):02d}:{mi}"), m[0])
    for m in DATE_RE.finditer(text):
        year = (m[3] or "")[-2:]
        out.setdefault(("Datum", f"{int(m[1]):02d}.{int(m[2]):02d}.{year}"), m[0])
    for m in FREQ_RE.finditer(text):
        period = "Woche" if "woch" in m[2].lower() or "wöch" in m[2].lower() else "Tag"
        out.setdefault((f"Häufigkeit je {period}", _WORDS.get(m[1].lower(), m[1].lstrip("0"))), m[0])
    for m in SCHEME_RE.finditer(text):
        out.setdefault(("Einnahmeschema", re.sub(r"\s", "", m[1]).replace("–", "-").replace(",", ".")), m[0])
    return out


def extract_drugs(text: str) -> dict[str, dict[bool, str]]:
    """{Arzneimittel: {verneint?: Satz}}"""
    out: dict[str, dict[bool, str]] = {}
    for sent in SENTENCE_RE.findall(text):
        negated = bool(NEGATION.search(sent))
        for m in DRUG_RE.finditer(sent):
            key = m["name"].lower() if m["name"] else m.lastgroup
            out.setdefault(key, {}).setdefault(negated, sent.strip())
        for m in DRUG_COMPOUND_RE.finditer(sent):
            out.setdefault(m[1].lower(), {}).setdefault(negated, sent.strip())
    return out


def _finding(kind: str, severity: str, where: str, source: str, why: str, fix: str) -> dict:
    return {"art": kind, "schwere": severity, "stelle": where, "quelle": source,
            "begruendung": why, "vorschlag": fix, "herkunft": "regel", "beleg_geprueft": True}


def compare(text: str, sources: str) -> list[dict]:
    """Vergleicht text (Entwurf oder Ergebnis) mit den zusammengefügten Quellen."""
    found: list[dict] = []
    have, want = extract_values(text), extract_values(sources)
    for (unit, norm), raw in have.items():
        if (unit, norm) in want:
            continue
        if unit == "Datum" and any(u == "Datum" and n[:6] == norm[:6] and "" in (n[6:], norm[6:]) for u, n in want):
            continue
        alternatives = [r for u, n, r in sorted(((u, n, r) for (u, n), r in want.items() if u == unit and (u, n) not in have),
                                                key=lambda x: _distance(x[1], norm))]
        if len(alternatives) > MAX_LISTED:
            alternatives = [*alternatives[:MAX_LISTED], f"und {len(alternatives) - MAX_LISTED} weitere"]
        if alternatives:
            found.append(_finding("abweichung", "hoch", raw, "; ".join(alternatives),
                                  f"Der Wert „{raw}“ steht in keiner Quelle. Quelle nennt: {'; '.join(alternatives)}.",
                                  f"„{raw}“ anhand der Quelle korrigieren ({'; '.join(alternatives)})."))
        else:
            found.append(_finding("unbelegt", "hoch", raw, NOT_GIVEN,
                                  f"Der Wert „{raw}“ ist in den Quellen nicht angegeben.", f"„{raw}“ entfernen oder belegen."))
    drugs, src_drugs = extract_drugs(text), extract_drugs(sources)
    for name, uses in drugs.items():
        label = name.capitalize()
        if name not in src_drugs:
            if False in uses:
                found.append(_finding("unbelegt", "hoch", uses[False], NOT_GIVEN,
                                      f"{label} ist in den Quellen nicht angegeben.", f"{label} entfernen oder belegen."))
        elif False in uses and False not in src_drugs[name]:
            found.append(_finding("abweichung", "hoch", uses[False], src_drugs[name][True],
                                  f"{label} wird in der Quelle nur verneint erwähnt.", "Aussage an die Quelle angleichen."))
        elif True in uses and True not in src_drugs[name] and False not in uses:
            found.append(_finding("abweichung", "hoch", uses[True], src_drugs[name][False],
                                  f"{label} wird im Text verneint, in der Quelle aber nicht.", "Aussage an die Quelle angleichen."))
    for name, uses in src_drugs.items():
        if name not in drugs and False in uses:
            found.append(_finding("fehlend", "hoch", NOT_GIVEN, uses[False],
                                  f"{name.capitalize()} steht in der Quelle, fehlt aber im Text.", "Angabe ergänzen."))
    missing = [raw for key, raw in want.items() if key not in have and not any(raw in f["quelle"] for f in found)]
    for raw in missing[:MAX_MISSING]:
        found.append(_finding("fehlend", "niedrig", NOT_GIVEN, raw,
                              f"Die Angabe „{raw}“ aus der Quelle fehlt im Text.", "Prüfen, ob die Angabe nötig ist."))
    if len(missing) > MAX_MISSING:
        found.append(_finding("fehlend", "niedrig", NOT_GIVEN, missing[MAX_MISSING],
                              f"{len(missing) - MAX_MISSING} weitere Angaben aus der Quelle fehlen im Text.", "Prüfen, ob sie nötig sind."))
    return found


_META_HEADING = re.compile(r"^[ \t]*(?:#{1,6}[ \t]*|\*\*)(?:vorgenommene |durchgeführte )?(?:änderung(?:en|sprotokoll|shinweise)?|korrektur(?:en|hinweise|protokoll)?|"
                           r"prüf(?:kommentare?|hinweise?|vermerke?))\b[^\n]*$", re.I | re.M)


def split_change_notes(text: str, sources: str) -> tuple[str, str]:
    """Trennt einen angehängten Abschnitt „Änderungen“ ab – nur wenn er selbst unbelegte Angaben enthält.

    Echte Modelle hängen trotz Verbot solche Abschnitte an, in denen die Falschangaben weiterleben.
    """
    for m in _META_HEADING.finditer(text):
        body, notes = text[:m.start()].rstrip(), text[m.start():]
        later_heading = re.search(r"^[ \t]*#{1,6}[ \t]", notes[len(m[0]):], re.M)
        wrong = any(f["schwere"] == "hoch" and f["art"] in ("unbelegt", "abweichung") for f in compare(notes, sources))
        if body and not later_heading and wrong:
            return re.sub(r"\n[ \t]*(?:-{3,}|\*{3,})$", "", body).rstrip(), notes.strip()
    return text, ""


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[„“”\"'»«*]", "", text)).strip().casefold()


_COMMON = set("""frau herr herrn patient patientin bewohner bewohnerin abend morgen mittag nacht nachmittag vormittag uhr datum tag tage woche monat
frage antwort dokument dokumente quelle quellen bericht entwurf ergebnis zusammenfassung befund befunde fehler unterschied unterschiede temperatur
wert werte zeitpunkt grund beginn ende verlauf angabe angaben information informationen name anzahl liste""".split())


def unknown_terms(question: str, sources: str) -> list[str]:
    """Hauptwörter einer Ja/Nein-Frage, die in keiner Quelle vorkommen (auch nicht als Teil eines Wortes)."""
    if not re.match(r"\s*(?:wurde|wurden|war|waren|ist|sind|hat|haben|hatte|bekam|erhielt|gab|gibt|kam|musste|nimmt|nahm|litt|leidet|besteht|bestand)\b",
                    question, re.I):
        return []
    known, out = _norm(sources), []
    for m in re.finditer(r"(?<=\s)[A-ZÄÖÜ][a-zäöüß]{4,}", question):
        stem = re.sub(r"(?:en|er|es|e|s|n)$", "", m[0].lower())
        if m[0].lower() not in _COMMON and stem not in known:
            out.append(m[0])
    return list(dict.fromkeys(out))


def same_text(a: str, b: str) -> bool:
    return _norm(a).strip(" .…") == _norm(b).strip(" .…")


def quote_exists(quote: str, text: str) -> bool:
    """Prüft, ob ein vom Modell geliefertes Zitat wirklich im Text steht."""
    q = _norm(quote).strip(" .…")
    if len(q) >= 3 and q in _norm(text):
        return True
    # Zitat mit Auslassung („A … B“): alle Teile in Reihenfolge, im selben Absatz und nah beieinander. Sonst ließe sich ein Datum mit
    # einem Ereignis aus einem anderen Eintrag „belegen“.
    parts = [p.strip(" .") for p in re.split(r"\[?\s*(?:\.{3}|…)\s*\]?", q)]
    if len(parts) < 2 or any(len(p) < 3 for p in parts):
        return False
    pattern = ".{0,400}?".join(re.escape(p) for p in parts)
    return any(re.search(pattern, _norm(block)) for block in re.split(r"\n\s*\n|\n(?=\s*\d{1,2}\.\s?\d{1,2}\.)", text))
