"""Dokumente nur lesend einlesen. Originaldateien werden nie verändert."""
from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from xml.etree import ElementTree

TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css", ".sql",
                 ".toml", ".yaml", ".yml", ".xml", ".log"}
SUFFIXES = TEXT_SUFFIXES | {".docx", ".pdf"}
MAX_BYTES = 50 * 1024 * 1024
MAX_XML = 100 * 1024 * 1024
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocumentError(ValueError):
    pass


def guess_role(name: str) -> str:
    low = name.lower()
    return "entwurf" if any(k in low for k in ("entwurf", "draft", "zusammenfassung")) else "quelle"


def _docx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo("word/document.xml")
        if info.file_size > MAX_XML:
            raise DocumentError("DOCX-Inhalt ist ungewöhnlich groß und wird nicht geladen.")
        data = zf.read(info)
    if b"<!DOCTYPE" in data[:2048]:
        raise DocumentError("DOCX enthält eine unzulässige DTD.")
    lines = []
    for para in ElementTree.fromstring(data).iter(f"{_W}p"):
        parts = []
        for node in para.iter():
            if node.tag == f"{_W}t":
                parts.append(node.text or "")
            elif node.tag in (f"{_W}tab", f"{_W}br"):
                parts.append(" ")
        lines.append("".join(parts))
    return "\n".join(lines)


def _pdf(path: Path) -> str:
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted:
        raise DocumentError("PDF ist verschlüsselt.")
    pages = [p.extract_text() or "" for p in reader.pages]
    if empty := [i + 1 for i, t in enumerate(pages) if not t.strip()]:
        raise DocumentError(f"PDF-Seiten ohne lesbaren Text (vermutlich Scan): {empty}. "
                            "Texterkennung (OCR) ist noch nicht enthalten.")
    return "\n".join(pages)


def read_document(path: Path) -> tuple[str, str]:
    """Liefert (Text, SHA-256 der Originaldatei)."""
    path = Path(path)
    if not path.is_file():
        raise DocumentError("Datei nicht gefunden.")
    if path.stat().st_size > MAX_BYTES:
        raise DocumentError("Datei ist größer als 50 MB.")
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise DocumentError(f"Dateityp {suffix or '(ohne Endung)'} wird nicht unterstützt.")
    raw = path.read_bytes()
    try:
        if suffix == ".docx":
            text = _docx(path)
        elif suffix == ".pdf":
            text = _pdf(path)
        else:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp1252")
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError(f"Datei konnte nicht gelesen werden ({type(exc).__name__}).") from None
    if not text.strip():
        raise DocumentError("Dokument enthält keinen lesbaren Text.")
    return text, hashlib.sha256(raw).hexdigest()
