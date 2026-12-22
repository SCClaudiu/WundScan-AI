"""Einheitliches Übergabeformat und JSON-Schemas der vier Agenten."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

HANDOVER_FIELDS = ("task_id", "run_id", "agent_id", "status", "summary",
                   "evidence", "blockers", "next_action", "checkpoint")
STEP_STATES = ("ausstehend", "laeuft", "fertig", "fehler", "blockiert")
NOT_GIVEN = "nicht angegeben"


class ProtocolError(ValueError):
    """Antwort oder Übergabe entspricht nicht dem vereinbarten Format."""


@dataclass
class Handover:
    task_id: str
    run_id: str
    agent_id: str
    status: str
    summary: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    next_action: str = ""
    checkpoint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Handover":
        if set(data) != set(HANDOVER_FIELDS):
            raise ProtocolError(f"Übergabefelder stimmen nicht: {sorted(set(data) ^ set(HANDOVER_FIELDS))}")
        for name in HANDOVER_FIELDS:
            want = list if name in ("evidence", "blockers") else str
            if not isinstance(data[name], want):
                raise ProtocolError(f"Feld {name} hat den falschen Typ")
        if data["status"] not in STEP_STATES:
            raise ProtocolError("Unbekannter Status in der Übergabe")
        return cls(**data)


# --- Schemas ---------------------------------------------------------------
# Alle Felder sind Pflicht und additionalProperties ist aus: So akzeptieren Ollama,
# OpenAI (strict) und Anthropic dasselbe Schema.

def _obj(**props: Any) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _arr(items: dict) -> dict:
    return {"type": "array", "items": items}


S = {"type": "string"}
B = {"type": "boolean"}


def _enum(*values: str) -> dict:
    return {"type": "string", "enum": list(values)}


FINDING = _obj(art=_enum("abweichung", "unbelegt", "fehlend", "logikfehler", "risiko"),
               schwere=_enum("hoch", "mittel", "niedrig"),
               stelle=S, quelle=S, begruendung=S, vorschlag=S)

SCHEMAS: dict[str, dict] = {
    "plan": _obj(
        summary=S,
        art=_enum("dokumentpruefung", "analyse", "dokument_erstellen", "code_erstellen"),
        teilaufgaben=_arr(_obj(titel=S, auftrag=S, dokumente=_arr(S))),
        pruefkriterien=_arr(S), offene_fragen=_arr(S)),
    "analyse": _obj(
        summary=S,
        erkenntnisse=_arr(_obj(aussage=S, dokument=S, zitat=S)),
        widersprueche=_arr(S), offene_fragen=_arr(S), loesungsansatz=S),
    "pruefung": _obj(summary=S, befunde=_arr(FINDING), nicht_angegeben=_arr(S)),
    "umsetzung": _obj(
        summary=S, ergebnis=S, aenderungen=_arr(_obj(vorher=S, nachher=S, grund=S)),
        offene_punkte=_arr(S)),
    "abschluss": _obj(        # Mängel vor der Entscheidung: Das Modell schreibt die Felder in dieser Reihenfolge.
        summary=S, maengel=_arr(_obj(mangel=S, stelle=S, quelle=S)), freigabe=B, abschlussbericht=S),
    "antwort": _obj(summary=S, antwort=S, belege=_arr(_obj(dokument=S, zitat=S))),
}


def validate(value: Any, schema: dict, path: str = "$") -> None:
    """Prüft die hier verwendete Schema-Teilmenge streng. Modellausgaben sind nie vertrauenswürdig."""
    kind = schema["type"]
    expected = {"object": dict, "array": list, "string": str, "boolean": bool}[kind]
    if not isinstance(value, expected):
        raise ProtocolError(f"{path}: {kind} erwartet")
    if kind == "object":
        if missing := set(schema["required"]) - set(value):
            raise ProtocolError(f"{path}: Pflichtfelder fehlen: {sorted(missing)}")
        if set(value) - set(schema["properties"]):
            raise ProtocolError(f"{path}: unerwartete Felder")
        for key, sub in schema["properties"].items():
            validate(value[key], sub, f"{path}.{key}")
    elif kind == "array":
        for i, item in enumerate(value):
            validate(item, schema["items"], f"{path}[{i}]")
    elif "enum" in schema and value not in schema["enum"]:
        raise ProtocolError(f"{path}: unzulässiger Wert")
