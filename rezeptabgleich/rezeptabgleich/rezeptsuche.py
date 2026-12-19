"""Externe Rezeptsuche nach dem Grocy-Bestand über die Spoonacular-API.

Belege (Stand 12/2026):
- Endpunkt GET /recipes/findByIngredients, Parameter ingredients, number, ranking (2 = möglichst
  wenig fehlende Zutaten), ignorePantry; Kosten 1 Punkt + 0,01 je Rezept (spoonacular.com/food-api/docs).
- GET /recipes/{id}/information liefert sourceUrl (Originalseite), 1 Punkt.
- Server https://api.spoonacular.com, API-Schlüssel im Header x-api-key (offizielle OpenAPI-Datei,
  github.com/ddsky/spoonacular-api-clients).
- Gratis-Tarif: 50 Punkte am Tag, Backlink Pflicht, Antworten höchstens 1 Stunde zwischenspeichern
  (spoonacular.com/food-api/pricing).
- Rezepte und Zutatennamen sind englisch; die Suche braucht daher englische Produktnamen.
"""
from __future__ import annotations

import time

import requests

API = "https://api.spoonacular.com"
CACHE_SECONDS = 3600          # Nutzungsbedingungen: höchstens 1 Stunde

# Startwerte für englische Namen häufiger Zutaten; alles andere trägt man einmal selbst ein.
DE_EN = {
    "apfel": "apple", "äpfel": "apple", "aubergine": "eggplant", "avocado": "avocado", "banane": "banana",
    "basilikum": "basil", "blumenkohl": "cauliflower", "bohnen": "beans", "brokkoli": "broccoli",
    "brot": "bread", "brötchen": "bread roll", "butter": "butter", "buttermilch": "buttermilk",
    "champignons": "mushrooms", "pilze": "mushrooms", "chili": "chili pepper", "curry": "curry powder",
    "ei": "egg", "eier": "egg", "erbsen": "peas", "erdbeeren": "strawberries", "essig": "vinegar",
    "feta": "feta cheese", "fischfilet": "fish fillet", "frischkäse": "cream cheese", "gouda": "gouda",
    "gurke": "cucumber", "hackfleisch": "ground meat", "rinderhack": "ground beef", "hafer": "oats",
    "haferflocken": "rolled oats", "hähnchen": "chicken", "hähnchenbrust": "chicken breast",
    "hefe": "yeast", "honig": "honey", "ingwer": "ginger", "joghurt": "yogurt", "kakao": "cocoa powder",
    "kartoffeln": "potatoes", "kartoffel": "potato", "käse": "cheese", "kichererbsen": "chickpeas",
    "knoblauch": "garlic", "kohlrabi": "kohlrabi", "kokosmilch": "coconut milk", "koriander": "cilantro",
    "kürbis": "pumpkin", "lachs": "salmon", "lasagneplatten": "lasagna noodles", "lauch": "leek",
    "linsen": "lentils", "mais": "corn", "mandeln": "almonds", "margarine": "margarine",
    "mascarpone": "mascarpone", "mehl": "flour", "weizenmehl": "flour", "milch": "milk",
    "möhren": "carrots", "möhre": "carrot", "karotten": "carrots", "mozzarella": "mozzarella",
    "nudeln": "pasta", "spaghetti": "spaghetti", "olivenöl": "olive oil", "öl": "oil",
    "orange": "orange", "paprika": "bell pepper", "parmesan": "parmesan", "petersilie": "parsley",
    "pfeffer": "pepper", "quark": "quark", "reis": "rice", "rinderfilet": "beef tenderloin",
    "rindfleisch": "beef", "rosmarin": "rosemary", "rotwein": "red wine", "sahne": "heavy cream",
    "schlagsahne": "heavy cream", "saure sahne": "sour cream", "schmand": "sour cream",
    "salami": "salami", "salz": "salt", "schinken": "ham", "schnittlauch": "chives",
    "schokolade": "chocolate", "schweinefleisch": "pork", "semmelbrösel": "breadcrumbs",
    "semmelmehl": "breadcrumbs", "senf": "mustard", "sesam": "sesame seeds", "spinat": "spinach",
    "speck": "bacon", "thunfisch": "tuna", "thymian": "thyme", "tomaten": "tomatoes", "tomate": "tomato",
    "tomatenmark": "tomato paste", "vanillezucker": "vanilla sugar", "walnüsse": "walnuts",
    "weißwein": "white wine", "wurst": "sausage", "würstchen": "sausages", "zitrone": "lemon",
    "zitronensaft": "lemon juice", "zucchini": "zucchini", "zucker": "sugar", "zwiebel": "onion",
    "zwiebeln": "onions", "frühlingszwiebeln": "green onions", "muskat": "nutmeg", "zimt": "cinnamon",
}


def suggest_exact(name: str) -> str:
    """Eingebaute Liste: ganzer Name oder ein einzelnes Wort ("Weizenmehl Type 550" -> "weizenmehl")."""
    n = name.lower().strip()
    for w in [n] + n.split():
        if w in DE_EN:
            return DE_EN[w]
    return ""


def suggest_compound(name: str) -> str:
    """Eingebaute Liste als Wortende: "Vollmilch" endet auf "milch"."""
    n = name.lower().strip()
    for de, en in DE_EN.items():
        if len(de) >= 4 and n.endswith(de):
            return en
    return ""


def suggest_english(name: str) -> str:
    return suggest_exact(name) or suggest_compound(name)


class SpoonacularError(RuntimeError):
    pass


class Spoonacular:
    def __init__(self, api_key: str, timeout: int = 20, session=None):
        self.s = session or requests.Session()
        self.s.headers.update({"x-api-key": api_key, "Accept": "application/json"})
        self.timeout = timeout
        self._cache: dict = {}

    def _get(self, path: str, params: dict):
        key = (path, tuple(sorted(params.items())))
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
        r = self.s.get(API + path, params=params, timeout=self.timeout)
        if r.status_code >= 400:
            raise SpoonacularError(f"Spoonacular: HTTP {r.status_code} {r.text[:200]}")
        data = r.json()
        now = time.time()
        self._cache = {k: v for k, v in self._cache.items() if now - v[0] < CACHE_SECONDS}
        self._cache[key] = (now, data)
        return data

    def find_by_ingredients(self, ingredients: list[str], number: int = 12) -> list[dict]:
        return self._get("/recipes/findByIngredients", {
            "ingredients": ",".join(ingredients), "number": number, "ranking": 2, "ignorePantry": "true"})

    def information(self, recipe_id: int) -> dict:
        return self._get(f"/recipes/{int(recipe_id)}/information", {"includeNutrition": "false"})


def spoonacular_page(recipe: dict) -> str:
    """Rezeptseite bei spoonacular.com (dient zugleich als vorgeschriebener Backlink)."""
    import re
    slug = re.sub(r"[^a-z0-9]+", "-", str(recipe.get("title", "")).lower()).strip("-") or "recipe"
    return f"https://spoonacular.com/recipes/{slug}-{int(recipe['id'])}"


def pantry(stock: list[dict], english: dict[int, str], translate=None) -> list[dict]:
    """Bestand für die Suche aufbereiten: bald ablaufende Produkte zuerst.

    Reihenfolge der Vorschläge: gemerkter Name, eingebaute Liste (ganzes Wort), translate
    (Open Food Facts / online, Funktion: Namen -> {name: (englisch, Quelle)}), eingebaute Liste als Wortende.
    """
    out = []
    for e in stock:
        try:
            if float(e.get("amount_aggregated") or e.get("amount") or 0) <= 0:
                continue
        except (TypeError, ValueError):
            continue
        p = e.get("product") or {}
        pid = int(e.get("product_id") or p.get("id"))
        name = p.get("name") or str(pid)
        bbd = str(e.get("best_before_date") or "2999-12-31")
        if pid in english:
            en, src = english[pid], ""
        else:
            en = suggest_exact(name)
            src = "Liste" if en else ""
        out.append({"product_id": pid, "name": name, "best_before": bbd,
                    "name_en": en, "en_saved": pid in english, "en_source": src})
    if translate:
        open_names = list(dict.fromkeys(it["name"] for it in out if not it["name_en"]))
        found = translate(open_names) if open_names else {}
        for it in out:
            if not it["name_en"] and it["name"] in found:
                it["name_en"], it["en_source"] = found[it["name"]]
    for it in out:
        if not it["name_en"]:
            it["name_en"] = suggest_compound(it["name"])
            it["en_source"] = "Liste" if it["name_en"] else ""
    out.sort(key=lambda x: (x["best_before"], x["name"].lower()))
    return out
