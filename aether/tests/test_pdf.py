"""PDF-Einlesen mit selbst erzeugter Datei und Zusammenfügen der Seiten."""
import importlib.util
from pathlib import Path

from aether.assignment import entries
from aether.documents import _join_pages, read_document
from aether.factcheck import quote_exists

spec = importlib.util.spec_from_file_location("bewerten", Path(__file__).parent / "qualitaet" / "bewerten.py")
bewerten = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bewerten)


def test_multi_page_pdf_is_read_like_the_original(tmp_path):
    report = bewerten._long_report()
    bewerten.write_pdf(tmp_path / "a.pdf", report)
    text, _ = read_document(tmp_path / "a.pdf")
    assert text.count("Ausdruck") == 1 and "Seite" not in text and "\t" not in text
    assert len(entries("D1", text)) == 1 + len(entries("D1", report)) == 85      # Kopfzeile mit Druckdatum plus alle Einträge
    missing = [ln for ln in report.splitlines() if ln.strip() and not quote_exists(ln, text)]
    assert missing == []


def test_page_joining_keeps_content():
    assert _join_pages(["a\n1", "b\n2"]) == "a\n1\nb\n2"
    assert _join_pages(["Kopf\nText eins\nSeite 1", "Kopf\nText zwei\nSeite 2", "Kopf\nText drei\nSeite 3"]) == "Kopf\nText eins\nText zwei\nText drei"
    assert _join_pages(["Kranken-\nhaus, Haut-\nund Wundpﬂege"]) == "Krankenhaus, Haut-\nund Wundpflege"
    assert _join_pages(["gleich", "gleich", "gleich"]) == "gleich\ngleich\ngleich"
