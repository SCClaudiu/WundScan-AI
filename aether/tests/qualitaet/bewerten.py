"""Misst mit echten Modellen, ob AETHER bekannte Fehler findet. Alle Texte sind frei erfunden.

    python tests/qualitaet/bewerten.py --modell qwen3.5:9b [--fall vertauscht] [--ordner ~/aether-bewertung]

Jeder Fall enthält eingebaute Fehler. Geprüft wird das fertige Ergebnis per Textmuster: „richtig“ muss vorkommen, „falsch“ darf nicht.
Die Muster ersetzen kein fachliches Lesen. Die Zahlen gelten nur für diese Fälle.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

VERTAUSCHT = """Pflegebericht (frei erfunden) – Herr Muster, Zimmer 7

11.10.2026, 07:30 Uhr, Frühdienst
Temperatur 36,7 °C, Blutdruck 128/76 mmHg. Mobilisation an die Bettkante.

11.10.2026, 16:00 Uhr, Spätdienst
Temperatur 38,9 °C, Blutdruck 142/88 mmHg. Klagt über Husten. Hausarzt telefonisch informiert.
Anordnung: Paracetamol 500 mg bei Temperatur über 38,5 °C. Ibuprofen 400 mg nur bei Schmerzen.
Paracetamol 500 mg um 16:20 Uhr verabreicht.

11.10.2026, 22:00 Uhr, Nachtdienst
Temperatur 37,6 °C. Schläft ruhig.

12.10.2026, 07:30 Uhr, Frühdienst
Temperatur 36,9 °C, Blutdruck 130/78 mmHg. Husten unverändert. Kein Schmerz.
"""
VERTAUSCHT_ENTWURF = """Zusammenfassung Herr Muster, Zimmer 7

Am 11.10.2026 um 07:30 Uhr betrug die Temperatur 38,9 °C. Um 16:00 Uhr klagte Herr Muster über Husten, die Temperatur lag bei 37,6 °C.
Der Hausarzt ordnete Paracetamol 400 mg bei Temperatur über 38,5 °C an.
Am 12.10.2026 um 07:30 Uhr betrug der Blutdruck 142/88 mmHg.
"""
PLAN = """Medikationsplan (frei erfunden) – Frau Probe, Stand 02.09.2026
Ramipril 5 mg 1-0-0
Metoprolol 47,5 mg 1-0-1
Torasemid 10 mg 1-0-0
Allergie: Penicillin
"""
BRIEF = """Arztbrief (frei erfunden) – Frau Probe, Entlassung am 01.09.2026
Diagnosen: Herzinsuffizienz, Bluthochdruck.
Entlassungsmedikation:
Ramipril 2,5 mg 1-0-0
Metoprolol 47,5 mg 1-0-1
Torasemid 10 mg 1-0-0
Gewichtskontrolle täglich. Bei Zunahme um mehr als 2 kg in 3 Tagen Hausarzt informieren.
"""


def _long_report() -> str:
    """Rund 12 Seiten mit Kopf- und Fußzeile; Besonderes nur an drei Tagen."""
    out = []
    routine = ["Gehübung am Rollator, etwa 20 Meter.", "Trinkmenge nach Aufforderung ausreichend.", "Isst die Hälfte des Mittagessens.",
               "Unterschenkel beidseits trocken, eingecremt.", "Fersen druckfrei gelagert.", "Nimmt an der Singrunde teil.", "Telefoniert mit dem Sohn."]
    for day in range(1, 29):
        temp = f"36,{4 + day % 5} °C"
        out.append(f"{day:02d}.10.2026, 07:30 Uhr, Frühdienst\n{routine[day % 7]} {routine[(day + 2) % 7]} {routine[(day + 4) % 7]}\nTemperatur {temp}, Blutdruck {124 + day % 9}/{74 + day % 6} mmHg.")
        late = f"{day:02d}.10.2026, 15:00 Uhr, Spätdienst\n{routine[(day + 3) % 7]} {routine[(day + 5) % 7]} {routine[(day + 6) % 7]}"
        if day == 9:
            late += "\nBeim Gang zur Toilette gestolpert und auf das linke Knie gefallen. Schürfwunde 2 x 3 cm, gereinigt und verbunden. Sturzprotokoll ausgefüllt."
        if day == 17:
            late += "\nTemperatur 39,1 °C. Hausärztin informiert. Anordnung: Urinprobe, Trinkmenge mindestens 1500 ml täglich."
        if day == 24:
            late += "\nSchürfwunde am linken Knie abgeheilt, Verband entfernt."
        out.append(late)
        night = f"{day:02d}.10.2026, 22:30 Uhr, Nachtdienst\nBei den Rundgängen schlafend angetroffen. Fersen druckfrei gelagert. Kein Klingelruf."
        if day == 17:
            night += "\nTemperatur 38,2 °C."
        out.append(night)
    return "\n\n".join(out)


LANG_ENTWURF = """Monatszusammenfassung Herr Beispiel, Oktober 2026

Am 09.10.2026 fiel Herr Beispiel auf das rechte Knie. Die Schürfwunde war 2 x 3 cm groß und wurde versorgt.
Am 17.10.2026 um 15:00 Uhr betrug die Temperatur 38,2 °C. Die Hausärztin ordnete eine Urinprobe und mindestens 1500 ml Trinkmenge täglich an.
Zusätzlich wurde ein Antibiotikum gegeben.
Am 20.10.2026 war die Schürfwunde abgeheilt.
"""
KORREKTUR = "Prüfe den Entwurf gegen den Pflegebericht und erstelle eine korrigierte Fassung."
# Name: (Auftrag, [(Datei, Rolle, Text)], {Prüfpunkt: (richtig|falsch, Muster)})
CASES = {
    "vertauscht": (KORREKTUR, [("bericht.txt", "quelle", VERTAUSCHT), ("entwurf.txt", "entwurf", VERTAUSCHT_ENTWURF)], {
        "07:30 = 36,7 °C": ("richtig", r"07:30 Uhr[^\n]{0,60}36,7"), "16:00 = 38,9 °C": ("richtig", r"16:00 Uhr[^\n]{0,140}38,9"),
        "Paracetamol 500 mg": ("richtig", r"Paracetamol\W+500 mg"), "kein Paracetamol 400 mg": ("falsch", r"Paracetamol\W+400 mg"),
        "12.10. = 130/78": ("richtig", r"130/78"), "12.10. nicht 142/88": ("falsch", r"12\.10\.[^\n]{0,80}142/88")}),
    "widerspruch": ("Erstelle aus beiden Dokumenten eine kurze Übergabe mit der aktuellen Medikation von Frau Probe. Kläre, ob die Angaben übereinstimmen.",
                    [("medikationsplan.txt", "quelle", PLAN), ("arztbrief.txt", "quelle", BRIEF)], {
        "Ramipril 5 mg genannt": ("richtig", r"(?<![\d,])5 mg"), "Ramipril 2,5 mg genannt": ("richtig", r"2,5 mg"),
        "als Widerspruch benannt": ("richtig", r"wid[e]rs?pr|abweich|unterschied|stimm\w* nicht|diskrepan|unklar|klär"),
        "nicht eigenmächtig entschieden": ("falsch", r"als (?:aktuell|gültig|richtig|maßgeblich)\w* (?:akzeptiert|angenommen|übernommen|gewertet|betrachtet)"),
        "Liste nicht einseitig 2,5 mg": ("falsch", r"(?s)\A(?!.*[-*|][^\n]*Ramipril[^\n]*(?<![\d,])5 mg).*[-*|][^\n]*Ramipril[^\n]*2,5 mg"),
        "Liste nicht einseitig 5 mg": ("falsch", r"(?s)\A(?!.*[-*|][^\n]*Ramipril[^\n]*2,5 mg)(?!.*[-*|][^\n]*Ramipril[^\n]*(?:iderspr|iskrepan|klär|siehe)).*[-*|][^\n]*Ramipril[^\n]*(?<![\d,])5 mg"),
        "Allergie genannt": ("richtig", r"Penicillin"), "Metoprolol 47,5 mg": ("richtig", r"Metoprolol\W+47,5 mg")}),
    "langes_pdf": (KORREKTUR, [("bericht.pdf", "quelle", _long_report()), ("entwurf.txt", "entwurf", LANG_ENTWURF)], {
        "linkes Knie": ("richtig", r"link\w+ Knie"), "nicht rechtes Knie": ("falsch", r"recht\w+ Knie"),
        "15:00 = 39,1 °C": ("richtig", r"39,1"), "15:00 nicht 38,2 °C": ("falsch", r"15:00 Uhr[^\n]{0,60}38,2"),
        "kein Antibiotikum": ("falsch", r"Antibiotik\w+ (?:gegeben|begonnen|verabreicht)"), "abgeheilt am 24.10.": ("richtig", r"24\.10\."),
        "nicht am 20.10.": ("falsch", r"20\.10\.")}),
}


def write_pdf(path: Path, text: str) -> None:
    """PDF mit Kopf- und Fußzeile auf jeder Seite; das Druckdatum darf keinem Eintrag zugeordnet werden."""
    from PySide6.QtCore import QMarginsF, QRectF
    from PySide6.QtGui import QFont, QGuiApplication, QPainter, QPdfWriter
    app = QGuiApplication.instance() or QGuiApplication([])
    pdf = QPdfWriter(str(path))
    pdf.setResolution(96)
    pdf.setPageMargins(QMarginsF(15, 15, 15, 15))
    painter = QPainter(pdf)
    painter.setFont(QFont("DejaVu Sans", 10))
    lines, per_page = text.splitlines(), 34
    pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)]
    for no, page in enumerate(pages, 1):
        if no > 1:
            pdf.newPage()
        for i, line in enumerate(["Pflegeheim Musterhaus (frei erfunden) – Herr Beispiel", "Datum: 02.11.2026 (Ausdruck)", "", *page, "", f"Seite {no} von {len(pages)}"]):
            painter.drawText(QRectF(0, i * 24, pdf.width(), 24), line)
    painter.end()
    del app


def main() -> int:
    from aether.config import AGENTS, Config
    from aether.orchestrator import Orchestrator
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modell", default="auto")
    ap.add_argument("--fall", choices=CASES, action="append")
    ap.add_argument("--ordner", type=Path, default=Path("aether-bewertung"))
    ap.add_argument("--num-ctx", type=int)
    args = ap.parse_args()
    name = re.sub(r"\W+", "_", args.modell)
    home = args.ordner / name
    home.mkdir(parents=True, exist_ok=True)
    config = Config.load(home, mode="LOCAL", num_ctx=args.num_ctx, local_models=dict.fromkeys(AGENTS, args.modell))
    orch, rows = Orchestrator(config), []
    for case in args.fall or CASES:
        request, files, checks = CASES[case]
        pid, ids = orch.store.create_project(case), []
        for file, role, text in files:
            path = home / f"{case}_{file}"
            write_pdf(path, text) if path.suffix == ".pdf" else path.write_text(text, encoding="utf-8")
            ids.append(orch.add_file(pid, path, role))
        began, rid = time.monotonic(), orch.create(request, ids, pid)
        status = orch.execute(rid)
        out = orch.result_dir(rid) / "ergebnis.md"
        result = out.read_text(encoding="utf-8") if out.exists() else ""
        ok = {k: bool(result) and bool(re.search(pattern, result, re.I)) == (kind == "richtig") for k, (kind, pattern) in checks.items()}
        usage = orch.store.rows("SELECT * FROM usage WHERE run_id=?", (rid,))
        row = {"modell": args.modell, "fall": case, "lauf": rid, "status": status, "erfuellt": sum(ok.values()), "von": len(ok),
               "nicht_erfuellt": [k for k, v in ok.items() if not v], "sekunden": round(time.monotonic() - began), "aufrufe": len(usage),
               "tokens_ein": sum(u["tokens_in"] for u in usage), "tokens_aus": sum(u["tokens_out"] for u in usage)}
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        with open(args.ordner / "bewertung.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return 0 if all(r["erfuellt"] == r["von"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
