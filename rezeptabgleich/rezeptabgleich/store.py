"""Lokale SQLite-Datenbank: gemerkte Zuordnungen, Korrekturen und Übertragungsstand."""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_en (
    product_id INTEGER PRIMARY KEY,      -- Grocy-Produkt
    name_en TEXT NOT NULL                -- englischer Name für die externe Rezeptsuche
);
CREATE TABLE IF NOT EXISTS ingredient_map (
    key TEXT PRIMARY KEY,            -- normalisierter Zutatenname
    action TEXT NOT NULL,            -- product | ignore | always
    product_id INTEGER
);
CREATE TABLE IF NOT EXISTS unit_map (
    unit TEXT PRIMARY KEY,           -- Einheit aus dem Rezept, klein geschrieben
    qu_id INTEGER NOT NULL           -- Grocy-Mengeneinheit
);
CREATE TABLE IF NOT EXISTS line_override (
    folder TEXT NOT NULL,
    idx INTEGER NOT NULL,
    amount REAL,
    unit TEXT,
    name TEXT,
    raw TEXT,                        -- Originalzeile, für die die Korrektur gilt
    PRIMARY KEY (folder, idx)
);
CREATE TABLE IF NOT EXISTS transfers (
    folder TEXT PRIMARY KEY,
    grocy_recipe_id INTEGER NOT NULL,
    modified TEXT,
    transferred_at TEXT
);
"""


class Store:
    def __init__(self, path: str):
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if "raw" not in {r["name"] for r in self.db.execute("PRAGMA table_info(line_override)")}:
            self.db.execute("ALTER TABLE line_override ADD COLUMN raw TEXT")
            self.db.commit()

    # Zuordnungen
    def get_mapping(self, key: str):
        return self.db.execute("SELECT * FROM ingredient_map WHERE key=?", (key,)).fetchone()

    def set_mapping(self, key: str, action: str, product_id: int | None = None):
        self.db.execute(
            "INSERT INTO ingredient_map(key, action, product_id) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET action=excluded.action, product_id=excluded.product_id",
            (key, action, product_id),
        )
        self.db.commit()

    def clear_mapping(self, key: str):
        self.db.execute("DELETE FROM ingredient_map WHERE key=?", (key,))
        self.db.commit()

    # Einheiten
    def unit_map(self) -> dict[str, int]:
        return {r["unit"]: r["qu_id"] for r in self.db.execute("SELECT * FROM unit_map")}

    def set_unit(self, unit: str, qu_id: int):
        self.db.execute(
            "INSERT INTO unit_map(unit, qu_id) VALUES(?,?) ON CONFLICT(unit) DO UPDATE SET qu_id=excluded.qu_id",
            (unit.lower(), qu_id),
        )
        self.db.commit()

    # Korrekturen je Rezeptzeile
    def overrides(self, folder: str) -> dict[int, sqlite3.Row]:
        return {r["idx"]: r for r in self.db.execute("SELECT * FROM line_override WHERE folder=?", (folder,))}

    def set_override(self, folder: str, idx: int, amount, unit, name, raw: str):
        self.db.execute(
            "INSERT INTO line_override(folder, idx, amount, unit, name, raw) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(folder, idx) DO UPDATE SET amount=excluded.amount, unit=excluded.unit, "
            "name=excluded.name, raw=excluded.raw",
            (folder, idx, amount, unit, name, raw),
        )
        self.db.commit()

    def set_override_raw(self, folder: str, idx: int, raw: str):
        self.db.execute("UPDATE line_override SET raw=? WHERE folder=? AND idx=?", (raw, folder, idx))
        self.db.commit()

    def clear_override(self, folder: str, idx: int):
        self.db.execute("DELETE FROM line_override WHERE folder=? AND idx=?", (folder, idx))
        self.db.commit()

    # Übertragungen
    def transfer(self, folder: str):
        return self.db.execute("SELECT * FROM transfers WHERE folder=?", (folder,)).fetchone()

    def set_transfer(self, folder: str, grocy_recipe_id: int, modified: str):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.db.execute(
            "INSERT INTO transfers(folder, grocy_recipe_id, modified, transferred_at) VALUES(?,?,?,?) "
            "ON CONFLICT(folder) DO UPDATE SET grocy_recipe_id=excluded.grocy_recipe_id, "
            "modified=excluded.modified, transferred_at=excluded.transferred_at",
            (folder, grocy_recipe_id, modified, now),
        )
        self.db.commit()

    def transfers(self) -> dict[str, sqlite3.Row]:
        return {r["folder"]: r for r in self.db.execute("SELECT * FROM transfers")}

    # Englische Namen für die externe Rezeptsuche
    def english_names(self) -> dict[int, str]:
        return {int(r[0]): r[1] for r in self.db.execute("SELECT product_id, name_en FROM product_en")}

    def set_english_name(self, product_id: int, name_en: str):
        name_en = name_en.strip()
        if name_en:
            self.db.execute("INSERT OR REPLACE INTO product_en(product_id, name_en) VALUES (?, ?)", (product_id, name_en))
        else:
            self.db.execute("DELETE FROM product_en WHERE product_id = ?", (product_id,))
        self.db.commit()

