"""Schlanker Client für die Grocy-REST-API (geprüft gegen grocy.openapi.json, Grocy 4.x)."""
from __future__ import annotations

from urllib.parse import quote

import requests


class GrocyError(RuntimeError):
    pass


class GrocyClient:
    def __init__(self, base_url: str, api_key: str, extra_headers: dict | None = None, timeout: int = 20):
        self.base = base_url.rstrip("/") + "/api"
        self.s = requests.Session()
        self.s.headers.update({"GROCY-API-KEY": api_key, "Accept": "application/json"})
        if extra_headers:
            self.s.headers.update(extra_headers)
        self.timeout = timeout

    def _req(self, method: str, path: str, **kw):
        r = self.s.request(method, self.base + path, timeout=self.timeout, **kw)
        if r.status_code >= 400:
            raise GrocyError(f"{method} {path}: HTTP {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    # generische Objekte
    def list(self, entity: str, query: list[str] | None = None):
        params = [("query[]", q) for q in (query or [])]
        return self._req("GET", f"/objects/{entity}", params=params)

    def create(self, entity: str, data: dict) -> int:
        return int(self._req("POST", f"/objects/{entity}", json=data)["created_object_id"])

    def update(self, entity: str, obj_id: int, data: dict):
        self._req("PUT", f"/objects/{entity}/{obj_id}", json=data)

    def delete(self, entity: str, obj_id: int):
        self._req("DELETE", f"/objects/{entity}/{obj_id}")

    # Komfort
    def products(self):
        return self.list("products")

    def quantity_units(self):
        return self.list("quantity_units")

    def locations(self):
        return self.list("locations")

    def conversions(self):
        return self.list("quantity_unit_conversions_resolved")

    def recipes_fulfillment(self):
        return self._req("GET", "/recipes/fulfillment")

    def stock(self):
        """Aktueller Bestand: product_id, amount, best_before_date, product{...} (GET /stock)."""
        return self._req("GET", "/stock")

    def stock_entry(self, entry_id: int) -> dict:
        """Einzelner Bestandseintrag (GET /stock/entry/{entryId})."""
        return self._req("GET", f"/stock/entry/{int(entry_id)}")

    def edit_stock_entry(self, entry_id: int, data: dict):
        """PUT /stock/entry/{entryId}. Achtung: Grocy setzt jedes weggelassene Feld zurück
        (StockApiController::EditStockEntry), daher immer den vollständigen Eintrag schicken."""
        return self._req("PUT", f"/stock/entry/{int(entry_id)}", json=data)

    def product_by_barcode(self, barcode: str) -> dict:
        """Produktdetails samt Bestand (GET /stock/products/by-barcode/{barcode}); unbekannt: HTTP 400."""
        return self._req("GET", f"/stock/products/by-barcode/{quote(barcode, safe='')}")

    def product_locations(self, product_id: int) -> list:
        """Bestand je Lagerort (GET /stock/products/{productId}/locations)."""
        return self._req("GET", f"/stock/products/{int(product_id)}/locations")

    def system_info(self):
        return self._req("GET", "/system/info")
