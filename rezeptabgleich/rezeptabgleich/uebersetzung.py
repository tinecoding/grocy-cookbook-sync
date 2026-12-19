"""Englische Namen für Produkte vorschlagen (für die Spoonacular-Suche).

Zwei Quellen, beide ohne Schlüssel und kostenlos:

1. Zutaten-Taxonomie von Open Food Facts: eine Textdatei im GitHub-Repository
   openfoodfacts/openfoodfacts-server (taxonomies/food/ingredients.txt), Blöcke mit Zeilen
   "de: name, synonym, ..." und "en: name, ...". Die Datei wird einmal geladen (rund 3 MB),
   30 Tage zwischengespeichert und dann lokal durchsucht; es gehen also keine Produktnamen hinaus.
   Lizenz der Daten: Open Database License (ODbL), Quellenangabe auf der Suchseite.
2. Nur für Namen, die die Taxonomie nicht kennt: MyMemory (Translated srl),
   GET https://api.mymemory.translated.net/get?q=...&langpair=de|en. Ohne Anmeldung 5000 Zeichen
   am Tag, mit E-Mail im Parameter "de" 50000 (mymemory.translated.net/doc/usagelimits.php).
   Dabei wird der Produktname an den Dienst geschickt. Abschaltbar über die Option online_translation.

Antwortformat MyMemory: {"responseData": {"translatedText": ...}, "responseStatus": 200,
"quotaFinished": false, ...}.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

log = logging.getLogger(__name__)

TAXONOMY_URL = ("https://raw.githubusercontent.com/openfoodfacts/openfoodfacts-server/"
                "main/taxonomies/food/ingredients.txt")
MYMEMORY_URL = "https://api.mymemory.translated.net/get"
TAXONOMY_MAX_AGE = 30 * 24 * 3600
_LINE = re.compile(r"^(de|en):\s*(.+)$")


def parse_taxonomy(lines) -> dict[str, str]:
    """Deutsche Namen und Synonyme (klein geschrieben) -> erster englischer Name des Blocks."""
    out: dict[str, str] = {}
    block: list[str] = []

    def flush():
        en, de = None, []
        for ln in block:
            m = _LINE.match(ln)
            if not m:
                continue
            names = [x.strip() for x in m.group(2).split(",") if x.strip()]
            if m.group(1) == "en" and en is None and names:
                en = names[0]
            elif m.group(1) == "de":
                de = names
        if en:
            for d in de:
                out.setdefault(d.lower(), en.lower())

    for raw in lines:
        ln = raw.rstrip("\n")
        if not ln.strip():
            flush()
            block = []
        elif not ln.startswith("#"):
            block.append(ln)
    flush()
    return out


def lookup(table: dict[str, str], name: str, compound: bool = True) -> str:
    """Name in der Tabelle suchen: ganz, ohne hintere Wörter, einzelne Wörter, dann (compound) als Wortende."""
    n = " ".join(name.lower().replace(",", " ").split())
    if not n:
        return ""
    words = n.split()
    for k in range(len(words), 0, -1):          # "Weizenmehl Type 550" -> "weizenmehl type" -> "weizenmehl"
        hit = table.get(" ".join(words[:k]))
        if hit:
            return hit
    for w in words:
        if w in table:
            return table[w]
    if not compound:
        return ""
    best = ""
    for w in words:                              # Komposita: "Rinderhackfleisch" endet auf "hackfleisch"
        for i in range(1, len(w) - 4):
            tail = w[i:]
            if tail in table and len(tail) > len(best):
                best = tail
    return table.get(best, "")


class Translator:
    def __init__(self, cache_dir: str, online: bool = True, email: str = "", session=None, timeout: int = 8):
        self.cache_file = os.path.join(cache_dir, "off-ingredients.txt")
        self.online_enabled = online
        self.email = email
        self.s = session or requests.Session()
        self.timeout = timeout
        self._table: dict[str, str] | None = None
        self._online_cache: dict[str, str] = {}
        self._quota_until = 0.0
        self._lock = threading.Lock()
        self.last_error = ""
        self._table_error = ""

    # --- Open Food Facts ---------------------------------------------------------------
    def table(self) -> dict[str, str]:
        with self._lock:
            if self._table is None:
                self._table = self._load_table()
            return self._table

    def _load_table(self) -> dict[str, str]:
        fresh = os.path.exists(self.cache_file) and time.time() - os.path.getmtime(self.cache_file) < TAXONOMY_MAX_AGE
        if not fresh:
            try:
                r = self.s.get(TAXONOMY_URL, timeout=60)
                r.raise_for_status()
                tmp = self.cache_file + ".neu"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(r.text)
                os.replace(tmp, self.cache_file)
            except (OSError, requests.RequestException) as e:
                self._table_error = f"Open-Food-Facts-Liste nicht geladen: {e}"
                log.warning(self._table_error)
        if not os.path.exists(self.cache_file):
            return {}
        with open(self.cache_file, encoding="utf-8") as fh:
            return parse_taxonomy(fh)

    # --- MyMemory -----------------------------------------------------------------------
    def online(self, name: str) -> str:
        key = name.strip().lower()
        if not self.online_enabled or not key:
            return ""
        if key in self._online_cache:
            return self._online_cache[key]
        if time.time() < self._quota_until:
            return ""
        params = {"q": name.strip()[:200], "langpair": "de|en"}
        if self.email:
            params["de"] = self.email
        try:
            r = self.s.get(MYMEMORY_URL, params=params, timeout=self.timeout)
            data = r.json()
        except (OSError, ValueError, requests.RequestException) as e:
            self.last_error = f"Online-Übersetzung nicht erreichbar: {e}"
            return ""
        if not isinstance(data, dict):
            return ""
        if data.get("quotaFinished"):
            self._quota_until = time.time() + 3600
            self.last_error = "Tageskontingent der Online-Übersetzung (MyMemory) ist aufgebraucht."
            return ""
        if str(data.get("responseStatus")) != "200":
            self.last_error = f"Online-Übersetzung: {data.get('responseDetails') or data.get('responseStatus')}"
            return ""
        text = str((data.get("responseData") or {}).get("translatedText") or "").strip()
        if not text or text.lower() == key:     # unübersetzt zurückgegeben
            text = ""
        text = text.lower()
        self._online_cache[key] = text
        return text

    # --- Gesamtvorschlag ------------------------------------------------------------------
    def suggest_many(self, names: list[str], fallback=None) -> dict[str, tuple[str, str]]:
        """name -> (englischer Vorschlag, Quelle).

        Reihenfolge: Open Food Facts genau (ganzer Name oder Wort), fallback (z. B. eingebaute Liste als
        Wortende, Quelle "Liste"), Open Food Facts als Wortende, Online-Übersetzung (Quelle "online").
        """
        out: dict[str, tuple[str, str]] = {}
        table = self.table()
        self.last_error = self._table_error
        rest = []
        for n in names:
            hit = lookup(table, n, compound=False)
            if hit:
                out[n] = (hit, "Open Food Facts")
            elif fallback and fallback(n):
                out[n] = (fallback(n), "Liste")
            elif lookup(table, n):
                out[n] = (lookup(table, n), "Open Food Facts")
            else:
                rest.append(n)
        if rest and self.online_enabled:
            with ThreadPoolExecutor(max_workers=4) as ex:
                for n, en in zip(rest, ex.map(self.online, rest)):
                    if en:
                        out[n] = (en, "online")
        return out
