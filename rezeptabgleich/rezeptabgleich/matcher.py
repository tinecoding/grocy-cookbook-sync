"""Vorschläge für Grocy-Produkte nach Namensähnlichkeit."""
from __future__ import annotations

from difflib import SequenceMatcher

from .parser import normalize


def score(ingredient: str, product: str) -> float:
    a, b = normalize(ingredient), normalize(product)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    s = SequenceMatcher(None, a, b).ratio()
    a_words, b_words = set(a.split()), set(b.split())
    # "Weizenmehl Type 550" vs. "Mehl", "Hackfleisch" vs. "Hackfleisch gemischt"
    if a_words & b_words:
        s = max(s, 0.75)
    if b in a or a in b:
        s = max(s, 0.7 + 0.2 * min(len(a), len(b)) / max(len(a), len(b)))
    return s


def suggest(ingredient: str, products: list[dict], limit: int = 5, threshold: float = 0.45) -> list[tuple[dict, float]]:
    scored = [(p, score(ingredient, p["name"])) for p in products]
    scored = [x for x in scored if x[1] >= threshold]
    scored.sort(key=lambda x: (-x[1], x[0]["name"]))
    return scored[:limit]
