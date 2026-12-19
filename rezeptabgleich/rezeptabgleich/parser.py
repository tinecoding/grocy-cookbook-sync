"""Zerlegt Zutatenzeilen aus Nextcloud-Cookbook (Chefkoch-Format) in Menge, Einheit, Name, Zusatz."""
from __future__ import annotations

import re
from dataclasses import dataclass

FRACTIONS = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125}

# Einheiten, wie sie in Chefkoch-Rezepten vorkommen (klein geschrieben).
UNITS = {
    "ml", "l", "liter", "cl", "dl", "g", "gr", "kg", "el", "tl", "prise", "prisen",
    "würfel", "bund", "dose", "dosen", "pck.", "pck", "päckchen", "packung", "becher",
    "zehe", "zehen", "scheibe", "scheiben", "stück", "stk", "stk.", "tasse", "tassen",
    "msp.", "msp", "glas", "gläser", "handvoll", "zweig", "zweige", "stange", "stangen",
    "tropfen", "schuss", "spritzer", "blatt", "blätter", "kopf", "knolle", "beutel", "flasche",
}

# Mengenangaben ohne Zahl.
VAGUE = ["etwas", "n. b.", "n.b.", "evtl.", "einige", "wenig", "reichlich", "nach belieben"]

PLURAL_MARKERS = re.compile(r"\((?:n|en|er|e|s|nen)\)")


@dataclass
class Ingredient:
    raw: str
    amount: float | None
    unit: str | None
    name: str
    note: str | None
    vague: bool = False

    @property
    def key(self) -> str:
        """Schlüssel, unter dem eine Zuordnung gemerkt wird."""
        return normalize(self.name)


def normalize(name: str) -> str:
    n = PLURAL_MARKERS.sub("", name).lower()
    n = re.sub(r"\s+", " ", n)
    return n.strip(" ,.;:")


def parse_ingredient(line: str) -> Ingredient:
    raw = line
    s = line.strip()
    amount: float | None = None
    unit: str | None = None
    vague = False

    low = s.lower()
    for v in VAGUE:
        if low.startswith(v + " ") or low == v:
            s = s[len(v):].strip()
            vague = True
            break

    m = re.match(r"^(\d+(?:[.,]\d+)?)?\s*(?:-\s*\d+(?:[.,]\d+)?)?\s*([½¼¾⅓⅔⅛])?\s*(.*)$", s)
    num, frac, rest = m.groups() if m else (None, None, s)
    if num or frac:
        amount = (float(num.replace(",", ".")) if num else 0.0) + (FRACTIONS[frac] if frac else 0.0)
        parts = rest.split(" ", 1)
        if parts and parts[0].lower() in UNITS:
            unit = parts[0]
            rest = parts[1] if len(parts) > 1 else ""
    else:
        rest = s

    note = None
    if "," in rest:
        rest, note = (x.strip() for x in rest.split(",", 1))
        note = note or None

    name = PLURAL_MARKERS.sub("", rest).strip()
    name = re.sub(r"\s+", " ", name)
    return Ingredient(raw=raw, amount=amount, unit=unit, name=name, note=note, vague=vague)
