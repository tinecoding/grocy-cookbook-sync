"""Einkauf eines Tages: Preis, MHD und Lagerort der Bestandseinträge schnell nachtragen.

Belege (Grocy 4.7.1 / 4.8.0, Quelltext und grocy.openapi.json):
- Einträge eines Tages: GET /objects/stock?query[]=purchased_date=JJJJ-MM-TT (BaseApiController::FilterData).
  Die Tabelle stock enthält nur, was noch auf Lager ist; Verbrauchtes lässt sich ohnehin nicht mehr ändern.
- Ändern: PUT /stock/entry/{id}. StockApiController::EditStockEntry übernimmt amount, open, purchased_date
  und note so, wie sie kommen, und setzt best_before_date, price, location_id und shopping_location_id auf
  NULL, wenn sie fehlen. Deshalb wird vor dem Speichern der aktuelle Eintrag gelesen und vollständig
  zurückgeschickt, nur mit den geänderten Feldern ersetzt.
- price ist der Preis je Bestandseinheit; die Seite rechnet bei Bedarf aus dem Gesamtpreis um.
- Nach dem Ändern fasst Grocy gleichartige Einträge zusammen (CompactStockEntries); IDs können sich ändern,
  daher wird die Liste nach dem Speichern neu geladen.
"""
from __future__ import annotations

import datetime as dt

NEVER = "2999-12-31"


def parse_price(text: str):
    """'3,49' / '3.49' / '3,49 €' -> 3.49; leer -> None; Unsinn -> ValueError."""
    t = (text or "").replace("€", "").replace(" ", "").strip()
    if not t:
        return None
    if "," in t and "." in t:          # 1.234,56
        t = t.replace(".", "")
    t = t.replace(",", ".")
    v = float(t)
    if v < 0:
        raise ValueError("negativer Preis")
    return round(v, 4)


def fmt_price(v, digits: int = 2) -> str:
    """Komma-Format; mit digits=4 für Preise je Gramm/Milliliter, überflüssige Nullen nach 2 Stellen weg."""
    if v is None or v == "":
        return ""
    t = f"{float(v):.{digits}f}"
    if digits > 2:
        t = t.rstrip("0")
        if len(t.split(".")[1]) < 2:
            t = f"{float(t):.2f}"
    return t.replace(".", ",")


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def day_entries(grocy, day: str) -> list[dict]:
    products = {int(p["id"]): p for p in grocy.products()}
    units = {int(u["id"]): u for u in grocy.quantity_units()}
    out = []
    for e in grocy.list("stock", [f"purchased_date={day}"]):
        p = products.get(int(e["product_id"]), {})
        amount = _f(e.get("amount"))
        u = units.get(int(p.get("qu_id_stock") or 0), {})
        unit = (u.get("name_plural") if amount != 1 and u.get("name_plural") else u.get("name")) or ""
        price = None if e.get("price") in (None, "") else _f(e.get("price"))
        bbd = str(e.get("best_before_date") or "")
        out.append({
            "id": int(e["id"]), "product_id": int(e["product_id"]), "name": p.get("name") or f"Produkt {e['product_id']}",
            "amount": amount, "amount_text": f"{amount:g}".replace(".", ","), "unit": unit,
            "price": price, "total": None if price is None else round(price * amount, 2),
            "best_before": "" if bbd.startswith(NEVER) else bbd, "never": bbd.startswith(NEVER),
            "location_id": int(e.get("location_id") or 0),
        })
    out.sort(key=lambda r: (r["name"].lower(), r["id"]))
    return out


def recent_days(grocy, today: dt.date, days: int = 21) -> list[str]:
    since = (today - dt.timedelta(days=days)).isoformat()
    seen = {str(e.get("purchased_date"))[:10] for e in grocy.list("stock", [f"purchased_date>={since}"])}
    return sorted((d for d in seen if d and d != "None"), reverse=True)


def full_payload(entry: dict) -> dict:
    """Aktuellen Eintrag so aufbereiten, dass ein PUT nichts verändert."""
    data = {
        "amount": _f(entry.get("amount")),
        "open": str(entry.get("open") or "0") in ("1", "true", "True"),
        "purchased_date": entry.get("purchased_date"),
        "note": entry.get("note"),
    }
    if entry.get("best_before_date"):
        data["best_before_date"] = str(entry["best_before_date"])[:10]
    if entry.get("price") not in (None, ""):
        data["price"] = _f(entry["price"])
    for k in ("location_id", "shopping_location_id"):
        if entry.get(k) not in (None, ""):
            data[k] = int(entry[k])
    return data


def save_changes(grocy, form, price_mode: str = "gesamt") -> tuple[int, list[str]]:
    """Formularzeilen auswerten, nur geänderte Einträge an Grocy schicken. -> (Anzahl, Fehler)"""
    ids = [int(x) for x in form.getlist("entry")]
    saved, errors = 0, []
    for i in ids:
        name = form.get(f"name_{i}", str(i))
        try:
            changes = {}
            amount = _f(form.get(f"amount_{i}"), 1.0) or 1.0
            new_price = parse_price(form.get(f"price_{i}", ""))
            shown = parse_price(form.get(f"shown_price_{i}", ""))   # so stand der Preis auf der Seite
            if new_price is not None and new_price != shown:
                changes["price"] = round(new_price / amount, 6) if price_mode == "gesamt" else new_price
            bbd = (form.get(f"bbd_{i}") or "").strip()
            if bbd and bbd != form.get(f"orig_bbd_{i}", ""):
                dt.date.fromisoformat(bbd)
                changes["best_before_date"] = bbd
            loc = form.get(f"loc_{i}") or ""
            if loc and loc != form.get(f"orig_loc_{i}", ""):
                changes["location_id"] = int(loc)
            if not changes:
                continue
            data = full_payload(grocy.stock_entry(i))
            data.update(changes)
            grocy.edit_stock_entry(i, data)
            saved += 1
        except ValueError as e:
            errors.append(f"{name}: Eingabe nicht verstanden ({e})")
        except Exception as e:                    # GrocyError, Netzwerk
            errors.append(f"{name}: {e}")
    return saved, errors
