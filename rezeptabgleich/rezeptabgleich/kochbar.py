"""Was ist mit dem aktuellen Grocy-Bestand kochbar? Ansicht in der App und Stichwort in Cookbook.

Belege:
- Grocy (4.7.1, im Test gegen echtes Grocy geprüft): GET /recipes/fulfillment liefert je Rezept need_fulfilled
  und missing_products_count; GET /objects/recipes_pos_resolved?query[]=need_fulfilled=0 die fehlenden
  Zutaten mit product_name, missing_amount und qu_id.
- Cookbook (v0.11.12 und master, lib/Service/DbCacheService.php): Stichwörter stehen in recipe.json unter
  "keywords" (Text mit Kommas oder Liste). Beim Einlesen gleicht updateKeywords() die Stichwörter ALLER
  Rezeptdateien mit der Datenbank ab, unabhängig von dateModified. Daher schreibt das Werkzeug recipe.json
  per WebDAV und lässt dateModified unverändert, so gilt das Rezept auch hier nicht als „geändert“.
  Die Cookbook-API (PUT /api/v1/recipes/{id}) würde dateModified auf jetzt setzen (RecipeService::addRecipe).
  Danach POST /api/v1/reindex, damit Cookbook es sofort übernimmt.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true")


def _num(v) -> str:
    try:
        return f"{float(v):g}".replace(".", ",")
    except (TypeError, ValueError):
        return str(v)


def overview(grocy, store, recipes, base_url: str = "") -> list[dict]:
    """Alle nach Grocy übertragenen Rezepte mit Kochbar-Status und fehlenden Zutaten."""
    by_id = {int(t["grocy_recipe_id"]): folder for folder, t in store.transfers().items()}
    recs = {r.folder: r for r in recipes}
    units = {int(u["id"]): u.get("name", "") for u in grocy.quantity_units()}
    stock_qu = {int(p["id"]): int(p["qu_id_stock"]) for p in grocy.products()}
    missing: dict[int, list[str]] = {}
    for p in grocy.list("recipes_pos_resolved"):   # Grocy-Filter need_fulfilled=0 liefert bei dieser View nichts
        rid = int(p["recipe_id"])
        if rid in by_id and not _truthy(p.get("need_fulfilled")):
            name = p.get("product_name") or f"Produkt {p.get('product_id')}"
            amt = p.get("missing_amount")
            unit = units.get(stock_qu.get(int(p.get("product_id") or 0), 0), "")  # missing_amount ist in der Bestandseinheit
            missing.setdefault(rid, []).append(f"{name} ({_num(amt)} {unit})".replace(" )", ")") if amt else name)
    out = []
    for f in grocy.recipes_fulfillment():
        rid = int(f["recipe_id"])
        folder = by_id.get(rid)
        if folder is None:
            continue                          # z. B. Grocy-interne Essensplan-Rezepte
        rec = recs.get(folder)
        cb_url = f"{base_url.rstrip('/')}/apps/cookbook/#/recipe/{rec.cookbook_id}" if rec and rec.cookbook_id and base_url else ""
        out.append({"folder": folder, "name": rec.name if rec else folder, "grocy_id": rid,
                    "cookable": _truthy(f.get("need_fulfilled")),
                    "missing": int(f.get("missing_products_count") or 0),
                    "missing_names": sorted(missing.get(rid, []), key=str.lower),
                    "cookbook_url": cb_url, "original_url": rec.url if rec else "",
                    "due_score": int(float(f.get("due_score") or 0))})
    out.sort(key=lambda x: (not x["cookable"], x["missing"], -x["due_score"], x["name"].lower()))
    return out


def split_keywords(value) -> list[str]:
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    return [x.strip() for x in str(value or "").split(",") if x.strip()]


def with_keyword(value, keyword: str, present: bool):
    """Stichwort setzen/entfernen, alle anderen unverändert; Form (Text oder Liste) bleibt erhalten.
    Gibt None zurück, wenn nichts zu ändern ist."""
    kws = split_keywords(value)
    has = any(k.lower() == keyword.lower() for k in kws)
    if has == present:
        return None
    kws = kws + [keyword] if present else [k for k in kws if k.lower() != keyword.lower()]
    return kws if isinstance(value, list) else ",".join(kws)


def sync_keywords(cookbook, cookable_folders: set[str], keyword: str, recipes) -> list[str]:
    """Stichwort in Cookbook an den Kochbar-Status angleichen. Nur geänderte Rezepte werden geschrieben."""
    log_lines, changed = [], 0
    for rec in recipes:
        want = rec.folder in cookable_folders
        if with_keyword(rec.data.get("keywords"), keyword, want) is None:
            continue                          # schneller Vorabcheck mit der schon gelesenen Fassung
        try:
            data, etag = cookbook.get_recipe_json(rec.folder)
            new = with_keyword(data.get("keywords"), keyword, want)
            if new is None:
                continue
            data["keywords"] = new
            cookbook.put_recipe_json(rec.folder, data, etag)
            rec.data["keywords"] = new
            changed += 1
            log_lines.append(f"{rec.name}: Stichwort „{keyword}“ {'gesetzt' if want else 'entfernt'}")
        except Exception as e:                # noqa: BLE001 - ein Rezept soll die anderen nicht aufhalten
            log_lines.append(f"{rec.name}: Stichwort nicht geändert ({e})")
    if changed:
        try:
            cookbook.reindex()
        except Exception as e:                # noqa: BLE001
            log_lines.append(f"Cookbook neu einlesen fehlgeschlagen ({e}); Cookbook übernimmt es beim nächsten eigenen Abgleich")
    return log_lines


def refresh(cookbook, grocy, store, keyword: str, recipes=None) -> list[str]:
    recipes = recipes if recipes is not None else cookbook.all_recipes()
    ov = overview(grocy, store, recipes)
    return sync_keywords(cookbook, {x["folder"] for x in ov if x["cookable"]}, keyword, recipes)
