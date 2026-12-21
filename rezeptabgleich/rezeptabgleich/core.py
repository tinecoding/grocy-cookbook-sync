"""Kernlogik: Rezeptzeilen auflösen, Grocy-Zutaten bauen, Rezepte übertragen."""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

from .cookbook import Recipe
from .grocy import GrocyClient
from .matcher import suggest
from .parser import UNITS, Ingredient, normalize, parse_ingredient
from .store import Store

MARKER = "Cookbook-Ordner:"


@dataclass
class Line:
    idx: int
    ing: Ingredient
    action: str | None = None        # product | ignore | always | None (offen)
    product_id: int | None = None
    suggestions: list = field(default_factory=list)
    overridden: bool = False

    @property
    def decided(self) -> bool:
        return self.action == "ignore" or (self.action in ("product", "always") and self.product_id is not None)


@dataclass
class GrocyData:
    products: dict[int, dict]
    units: dict[int, dict]
    locations: dict[int, dict]
    conversions: list[dict]

    @classmethod
    def load(cls, g: GrocyClient) -> "GrocyData":
        return cls(
            products={int(p["id"]): p for p in g.products()},
            units={int(u["id"]): u for u in g.quantity_units()},
            locations={int(x["id"]): x for x in g.locations()},
            conversions=g.conversions(),
        )

    def factor(self, product_id: int, from_qu: int, to_qu: int) -> float | None:
        # nur die je Produkt aufgelösten Umrechnungen: Grocy lehnt in recipes_pos jede andere qu_id ab
        for c in self.conversions:
            if (c.get("product_id") is not None and int(c["product_id"]) == product_id
                    and int(c["from_qu_id"]) == from_qu and int(c["to_qu_id"]) == to_qu):
                return float(c["factor"])
        return None


def resolve_lines(recipe: Recipe, store: Store, gd: GrocyData | None = None) -> list[Line]:
    overrides = store.overrides(recipe.folder)
    product_list = list(gd.products.values()) if gd else []
    lines = []
    for idx, raw in enumerate(recipe.ingredients):
        ing = parse_ingredient(raw)
        ov = overrides.get(idx)
        if ov is not None:
            ing.amount = ov["amount"]
            ing.unit = ov["unit"] or None
            ing.name = ov["name"] or ing.name
            ing.vague = ov["amount"] is None
        line = Line(idx=idx, ing=ing, overridden=ov is not None)
        m = store.get_mapping(ing.key)
        if m is not None:
            line.action = m["action"]
            line.product_id = m["product_id"]
            if gd and line.action in ("product", "always") and line.product_id not in gd.products:
                line.action, line.product_id = None, None   # Produkt in Grocy gelöscht
        if gd:
            line.suggestions = suggest(ing.name, product_list)
        lines.append(line)
    return lines


@dataclass
class Position:
    product_id: int
    amount: float
    qu_id: int
    only_check_single_unit_in_stock: int
    not_check_stock_fulfillment: int
    notes: list[str]


def build_positions(lines: list[Line], gd: GrocyData, unit_map: dict[str, int]) -> tuple[list[Position], list[str]]:
    """Grocy speichert recipes_pos.amount in der Bestandseinheit des Produkts; qu_id ist die Anzeigeeinheit.
    Ohne passende Umrechnung wird die Zutat nur auf "mindestens eine Einheit vorhanden" geprüft
    (only_check_single_unit_in_stock=1, dann erlaubt Grocy jede Einheit)."""
    warnings: list[str] = []
    merged: dict[tuple, Position] = {}
    for ln in lines:
        if ln.action not in ("product", "always") or ln.product_id is None:
            continue
        p = gd.products[ln.product_id]
        stock_qu = int(p["qu_id_stock"])
        always = 1 if ln.action == "always" else 0
        ing = ln.ing
        single = 0
        qu_id = stock_qu
        amount = 1.0

        if ing.amount is None or ing.vague:
            single = 1
        else:
            recipe_qu = stock_qu if not ing.unit else unit_map.get(ing.unit.lower())
            if recipe_qu is None:
                single = 1
                warnings.append(f"„{ing.raw}“: Einheit „{ing.unit}“ ist keiner Grocy-Einheit zugeordnet, "
                                f"es wird nur geprüft, ob {p['name']} vorhanden ist.")
            elif recipe_qu == stock_qu:
                amount = ing.amount
            else:
                f = gd.factor(ln.product_id, recipe_qu, stock_qu)
                if f is None:
                    # Grocy lehnt eine qu_id ohne Umrechnung zur Bestandseinheit ab, daher Bestandseinheit
                    single = 1
                    # zugeordnete Einheit kann in Grocy inzwischen gelöscht sein
                    unit_name = gd.units.get(recipe_qu, {}).get("name", f"Einheit {recipe_qu}")
                    warnings.append(f"„{ing.raw}“: keine Umrechnung von {unit_name} nach "
                                    f"{gd.units[stock_qu]['name']} für {p['name']}, es wird nur geprüft, ob es vorhanden ist. "
                                    f"Abhilfe: in Grocy beim Produkt eine Umrechnung anlegen.")
                else:
                    amount, qu_id = ing.amount * f, recipe_qu

        key = (ln.product_id, qu_id if single else stock_qu, single, always)
        if key in merged:
            pos = merged[key]
            if not single:
                pos.amount += amount
            pos.notes.append(ing.raw)
        else:
            merged[key] = Position(ln.product_id, amount, qu_id, single, always, [ing.raw])
    return list(merged.values()), warnings


def recipe_description(recipe: Recipe) -> str:
    steps = recipe.data.get("recipeInstructions") or []
    if isinstance(steps, str):
        steps = [steps]
    # Cookbook speichert Schritte als Text oder als schema.org-HowToStep mit "text"
    steps = [s.get("text", "") if isinstance(s, dict) else str(s) for s in steps]
    parts = [f"<p>{html.escape(s.strip()).replace(chr(10), '<br>')}</p>" for s in steps if s.strip()]
    if recipe.url:
        u = html.escape(recipe.url, quote=True)
        parts.append(f'<p>Original: <a href="{u}">{u}</a></p>')
    parts.append(f"<p>{MARKER} {html.escape(recipe.folder)}</p>")
    return "".join(parts)


def transfer(recipe: Recipe, lines: list[Line], g: GrocyClient, gd: GrocyData, store: Store) -> tuple[int, list[str]]:
    if not all(ln.decided for ln in lines):
        raise ValueError("Es sind noch nicht alle Zutaten zugeordnet.")
    positions, warnings = build_positions(lines, gd, store.unit_map())
    data = {
        "name": recipe.name,
        "description": recipe_description(recipe),
        "base_servings": recipe.servings,
        "desired_servings": recipe.servings,
    }
    t = store.transfer(recipe.folder)
    recipe_id = None
    if t is not None and g.list("recipes", [f"id={t['grocy_recipe_id']}"]):
        recipe_id = int(t["grocy_recipe_id"])
    if recipe_id is None:
        # Rezept, das eine andere Instanz oder ein abgebrochener Lauf schon angelegt hat, am Ordnervermerk erkennen
        tag = f"<p>{MARKER} {html.escape(recipe.folder)}</p>"
        found = [int(r["id"]) for r in g.list("recipes") if tag in (r.get("description") or "")]
        recipe_id = max(found) if found else None
    if recipe_id is None:
        recipe_id = g.create("recipes", data)
    else:
        g.update("recipes", recipe_id, data)
        for rp in g.list("recipes_pos", [f"recipe_id={recipe_id}"]):
            g.delete("recipes_pos", int(rp["id"]))
    for pos in positions:
        g.create("recipes_pos", {
            "recipe_id": recipe_id,
            "product_id": pos.product_id,
            "amount": round(pos.amount, 4),
            "qu_id": pos.qu_id,
            "only_check_single_unit_in_stock": pos.only_check_single_unit_in_stock,
            "not_check_stock_fulfillment": pos.not_check_stock_fulfillment,
            "note": "; ".join(pos.notes)[:250],
        })
    store.set_transfer(recipe.folder, recipe_id, recipe.modified)
    return recipe_id, warnings


def grocy_lines(recipe_id: int, g: GrocyClient, gd: GrocyData, unit_map: dict[str, int]) -> list[tuple[str, str, int]]:
    """Zutaten eines Grocy-Rezepts als Cookbook-Zeilen: (Zeile, Aktion, Produkt-ID).
    Die Einheit wird als Kürzel geschrieben, das der Parser erkennt und das auf dieselbe Grocy-Einheit
    zeigt; so ergibt die Zeile beim nächsten Übertragen wieder dieselbe Position."""
    def abbrev(qu):
        return next((u for u in sorted(unit_map) if unit_map[u] == qu and u in UNITS), None)

    out = []
    for rp in g.list("recipes_pos", [f"recipe_id={recipe_id}"]):
        pid = int(rp["product_id"])
        p = gd.products.get(pid)
        if p is None:
            continue
        stock_qu = int(p["qu_id_stock"])
        name = p["name"]
        if int(rp.get("only_check_single_unit_in_stock") or 0):
            line = name
        else:
            amount, qu = float(rp["amount"]), int(rp.get("qu_id") or stock_qu)
            f = 1.0 if qu == stock_qu else gd.factor(pid, qu, stock_qu)
            if f is None or (qu != stock_qu and abbrev(qu) is None):
                qu, f = stock_qu, 1.0          # Anzeigeeinheit nicht abbildbar: Menge in der Bestandseinheit
            unit = abbrev(qu)
            line = f"{amount / f:g}".replace(".", ",") + f" {unit + ' ' if unit else ''}{name}"
        if rp.get("note"):
            line += f", {rp['note']}"
        out.append((line, "always" if int(rp.get("not_check_stock_fulfillment") or 0) else "product", pid))
    return out


def handover(grocy_recipe: dict, g: GrocyClient, gd: GrocyData, cookbook, store: Store) -> tuple[str, list[str]]:
    """Grocy-Rezept einmalig nach Cookbook übergeben; danach ist Cookbook die Quelle."""
    from .cookbook import create_recipe
    rid = int(grocy_recipe["id"])
    lines = grocy_lines(rid, g, gd, store.unit_map())
    desc = grocy_recipe.get("description") or ""
    text = html.unescape(re.sub(r"<[^>]+>", "\n", desc))
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    new_id = create_recipe(cookbook, {
        "name": grocy_recipe["name"],
        "recipeYield": int(grocy_recipe.get("base_servings") or 1),
        "recipeIngredient": [ln for ln, _, _ in lines],
        "recipeInstructions": [text] if text else [],
    })
    hints = []
    for ln, action, pid in lines:
        key = parse_ingredient(ln).key
        m = store.get_mapping(key)
        if m is None:
            store.set_mapping(key, action, pid)
        elif m["product_id"] != pid:
            hints.append(f"„{ln}“ ist schon einem anderen Grocy-Produkt zugeordnet, bitte im Rezept prüfen.")
    cookbook.list_folders()                       # füllt cookbook.file_ids
    folder = next((f for f, fid in cookbook.file_ids.items() if fid == new_id), None)
    rec = cookbook.get_recipe(folder) if folder else None
    if rec is None:
        hints.append("Das neue Cookbook-Rezept wurde nicht gefunden, die Verknüpfung fehlt.")
        return grocy_recipe["name"], hints
    store.set_transfer(rec.folder, rid, rec.modified)
    # Vermerk anhängen, damit auch eine andere Instanz das Rezept findet; der Text bleibt bis zum nächsten Übertragen
    g.update("recipes", rid, {"description": desc + f"<p>{MARKER} {html.escape(rec.folder)}</p>"})
    return rec.folder, hints


def status(recipe: Recipe, lines: list[Line], store: Store) -> str:
    open_count = sum(1 for ln in lines if not ln.decided)
    t = store.transfer(recipe.folder)
    if open_count:
        return f"{open_count} offen"
    if t is None:
        return "bereit"
    if (t["modified"] or "") != recipe.modified:
        return "geändert"
    return "übertragen"


def create_product(g: GrocyClient, name: str, qu_id: int, location_id: int) -> int:
    return g.create("products", {
        "name": name.strip(),
        "location_id": location_id,
        "qu_id_stock": qu_id,
        "qu_id_purchase": qu_id,
        "qu_id_consume": qu_id,
        "qu_id_price": qu_id,
    })


def auto_sync(recipes: list[Recipe], g: GrocyClient, store: Store) -> list[str]:
    """Nächtlicher Lauf: überträgt Rezepte, deren Zutaten alle bekannt sind und die neu oder geändert sind."""
    gd = GrocyData.load(g)
    log = []
    for rec in recipes:
        lines = resolve_lines(rec, store, None)
        st = status(rec, lines, store)
        if st in ("bereit", "geändert"):
            # Produkt-IDs gegen Grocy prüfen
            if any(ln.action in ("product", "always") and ln.product_id not in gd.products for ln in lines):
                log.append(f"{rec.name}: übersprungen, ein zugeordnetes Produkt fehlt in Grocy")
                continue
            try:
                rid, warns = transfer(rec, lines, g, gd, store)
            except Exception as e:            # noqa: BLE001 - ein Rezept soll die anderen nicht aufhalten
                log.append(f"{rec.name}: Fehler beim Übertragen ({e})")
                continue
            log.append(f"{rec.name}: übertragen (Grocy-Rezept {rid})" + (f", {len(warns)} Hinweise" if warns else ""))
        elif st.endswith("offen"):
            log.append(f"{rec.name}: {st}, wartet auf Abgleich")
    return log


__all__ = ["Line", "GrocyData", "resolve_lines", "build_positions", "transfer", "status",
           "create_product", "auto_sync", "normalize", "grocy_lines", "handover"]
