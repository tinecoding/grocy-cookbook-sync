"""Liest Nextcloud-Cookbook-Rezepte (je Rezept ein Ordner mit recipe.json) per WebDAV."""
from __future__ import annotations

import json
import posixpath
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlparse

import requests

DAV_NS = "{DAV:}"
OC_NS = "{http://owncloud.org/ns}"
PROPFIND_BODY = (
    '<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
    "<d:prop><d:resourcetype/><oc:fileid/></d:prop></d:propfind>"
)


@dataclass
class Recipe:
    folder: str          # Ordnername im Rezeptordner, dient als stabile Kennung
    data: dict
    cookbook_id: str = ""  # Nextcloud-Datei-ID des Rezeptordners = Rezept-ID in Cookbook

    @property
    def name(self) -> str:
        return self.data.get("name") or self.folder

    @property
    def ingredients(self) -> list[str]:
        return [x for x in (self.data.get("recipeIngredient") or []) if isinstance(x, str) and x.strip()]

    @property
    def modified(self) -> str:
        return str(self.data.get("dateModified") or "")

    @property
    def servings(self) -> int:
        try:
            return max(1, int(str(self.data.get("recipeYield") or 1).split()[0]))
        except ValueError:
            return 1

    @property
    def url(self) -> str:
        u = str(self.data.get("url") or "").strip()
        # nur Web-Links: ein "javascript:"-Link liefe über Ingress in der Adresse von Home Assistant
        return u if u.lower().startswith(("http://", "https://")) else ""


class CookbookWebDAV:
    def __init__(self, nextcloud_url: str, user: str, app_password: str, recipe_path: str, timeout: int = 20,
                 verify=True, dav_user: str = ""):
        self.root = (
            nextcloud_url.rstrip("/")
            + "/remote.php/dav/files/" + quote(dav_user or user) + "/"
            + quote(recipe_path.strip("/")) + "/"
        )
        self.s = requests.Session()
        self.s.auth = (user, app_password)
        self.s.verify = verify
        self.nc_url = nextcloud_url.rstrip("/")
        self.timeout = timeout
        self.file_ids: dict[str, str] = {}

    def list_folders(self) -> list[str]:
        r = self.s.request("PROPFIND", self.root, headers={"Depth": "1", "Content-Type": "application/xml"},
                           data=PROPFIND_BODY, timeout=self.timeout)
        if r.status_code == 404:
            raise RuntimeError(
                f"Rezeptordner nicht gefunden: {self.root}\n"
                "Prüfen: (1) NC_RECIPE_PATH genau wie in Cookbook > Einstellungen, "
                "(2) Nextcloud-Benutzer-ID: in der Dateien-App unten links 'Dateieinstellungen' > WebDAV-Adresse; "
                "der Teil nach /files/ gehört in NC_DAV_USER, falls er von NC_USER abweicht.")
        r.raise_for_status()
        tree = ET.fromstring(r.content)
        root_path = unquote(urlparse(self.root).path).rstrip("/")
        out = []
        for resp in tree.findall(f"{DAV_NS}response"):
            href = unquote(resp.findtext(f"{DAV_NS}href") or "")
            path = urlparse(href).path.rstrip("/")
            is_dir = resp.find(f".//{DAV_NS}resourcetype/{DAV_NS}collection") is not None
            if is_dir and path != root_path:
                name = posixpath.basename(path)
                out.append(name)
                fid = resp.findtext(f".//{OC_NS}fileid")
                if fid:
                    self.file_ids[name] = fid.strip()
        return sorted(out)

    def get_recipe(self, folder: str) -> Recipe | None:
        r = self.s.get(self.root + quote(folder) + "/recipe.json", timeout=self.timeout)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return Recipe(folder=folder, data=json.loads(r.content.decode("utf-8")),
                      cookbook_id=self.file_ids.get(folder, ""))

    def get_recipe_json(self, folder: str) -> tuple[dict, str]:
        """recipe.json unverändert lesen, mit ETag für das spätere Zurückschreiben."""
        r = self.s.get(self.root + quote(folder) + "/recipe.json", timeout=self.timeout)
        r.raise_for_status()
        # Nextcloud hängt beim gzip-komprimierten GET "-gzip" an das ETag an; If-Match braucht das
        # echte ETag der Datei, das zusätzlich als OC-ETag mitkommt (im Test mit Nextcloud 31 so gesehen).
        etag = r.headers.get("OC-ETag") or r.headers.get("ETag", "").replace("-gzip", "")
        return json.loads(r.content.decode("utf-8")), etag

    def put_recipe_json(self, folder: str, data: dict, etag: str = ""):
        """recipe.json zurückschreiben. Mit If-Match: lehnt Nextcloud ab (412), wenn die Datei
        inzwischen woanders geändert wurde."""
        headers = {"Content-Type": "application/json"}
        if etag:
            headers["If-Match"] = etag
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        r = self.s.put(self.root + quote(folder) + "/recipe.json", data=body, headers=headers, timeout=self.timeout)
        if r.status_code == 412:
            raise RuntimeError(f"{folder}: recipe.json wurde gerade geändert, beim nächsten Lauf erneut")
        r.raise_for_status()

    def reindex(self):
        """Cookbook-Datenbank sofort neu einlesen (POST /api/v1/reindex, ConfigImplementation::reindex).
        Ohne diesen Aufruf übernimmt Cookbook Änderungen an Dateien erst nach seinem Aktualisierungsintervall."""
        r = self.s.post(self.nc_url + "/index.php/apps/cookbook/api/v1/reindex",
                        headers={"Accept": "application/json", "OCS-APIRequest": "true"}, timeout=60)
        r.raise_for_status()

    def all_recipes(self) -> list[Recipe]:
        from concurrent.futures import ThreadPoolExecutor
        # parallel: je Rezept ein GET, nacheinander dauerte das bei 30 Rezepten über 6 s
        with ThreadPoolExecutor(max_workers=8) as pool:
            return [rec for rec in pool.map(self.get_recipe, self.list_folders()) if rec]


class CookbookImportError(RuntimeError):
    pass


def import_url(cb: "CookbookWebDAV", url: str, timeout: int = 60) -> dict:
    """Rezept über Cookbooks eigene Import-Schnittstelle anlegen (POST /api/v1/import, Feld "url").

    Cookbook antwortet bei Erfolg mit dem Rezept als JSON, mit 409 wenn es das Rezept schon gibt
    und mit 400, wenn die Seite nicht gelesen werden konnte (lib/Controller/Implementation/RecipeImplementation.php).
    Die veröffentlichten Versionen (bis v0.11.12) schicken die Fehlermeldung bei 400 als reinen JSON-String,
    die Entwicklungsfassung (master) als {"msg": ...}; beides wird hier verstanden.
    """
    r = cb.s.post(cb.nc_url + "/index.php/apps/cookbook/api/v1/import", json={"url": url},
                  headers={"Accept": "application/json", "OCS-APIRequest": "true"}, timeout=timeout)
    try:
        body = r.json()
    except ValueError:
        body = None
    if r.status_code >= 400:
        if isinstance(body, dict):
            msg = body.get("msg") or ""
        elif isinstance(body, str):
            msg = body
        else:
            msg = ""
        msg = (msg or r.text or "").strip()[:300] or "keine Begründung von Cookbook"
        if r.status_code == 409:
            raise CookbookImportError(f"Dieses Rezept gibt es in Cookbook schon ({msg}).")
        raise CookbookImportError(f"Cookbook konnte das Rezept von {url} nicht übernehmen "
                                  f"(HTTP {r.status_code}): {msg}")
    return body if isinstance(body, dict) else {}



# --- Rezept selbst von der Originalseite holen --------------------------------------------------
# Hintergrund: Beim Cookbook-Import lädt der Nextcloud-Server die Seite selbst; manche Seiten lehnen das ab
# (z. B. foodista.com mit HTTP 429). Die App liest deshalb die Originalseite selbst, nimmt das dort
# eingebettete schema.org-Rezept (JSON-LD, dieselbe Quelle, die Cookbook beim Import auswertet) und legt
# es über POST /api/v1/recipes an (RecipeImplementation::create -> RecipeService::addRecipe; Antwort:
# ID des neuen Rezeptordners, 409 bei gleichem Namen, 422 ohne Namen).
# Inhalte von Spoonacular selbst werden NICHT gespeichert: deren Nutzungsbedingungen erlauben dauerhaft
# nur ID, Titel und Bild-URL (spoonacular.com/food-api/terms).

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                  "Version/18.0 Safari/605.1.15",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
}


def _ld_json_blocks(html: str) -> list:
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.inside, self.buf, self.out = False, [], []

        def handle_starttag(self, tag, attrs):
            if tag == "script" and (dict(attrs).get("type") or "").lower().startswith("application/ld+json"):
                self.inside, self.buf = True, []

        def handle_data(self, data):
            if self.inside:
                self.buf.append(data)

        def handle_endtag(self, tag):
            if tag == "script" and self.inside:
                self.inside = False
                try:
                    self.out.append(json.loads("".join(self.buf)))
                except ValueError:
                    pass

    p = P()
    p.feed(html)
    return p.out


def _is_recipe(obj) -> bool:
    t = obj.get("@type") if isinstance(obj, dict) else None
    return t == "Recipe" or (isinstance(t, list) and "Recipe" in t)


def find_recipe(blocks) -> dict | None:
    stack = list(blocks)
    while stack:
        x = stack.pop(0)
        if isinstance(x, list):
            stack.extend(x)
        elif isinstance(x, dict):
            if _is_recipe(x):
                return x
            if "@graph" in x:
                stack.extend(x["@graph"] if isinstance(x["@graph"], list) else [x["@graph"]])
    return None


def recipe_from_page(url: str, session=None, timeout: int = 25) -> dict:
    s = session or requests.Session()
    try:
        r = s.get(url, headers=BROWSER_HEADERS, timeout=timeout)
    except requests.RequestException as e:
        raise CookbookImportError(f"Seite {url} nicht erreichbar: {e}") from e
    if r.status_code == 429:
        wait = r.headers.get("Retry-After")
        raise CookbookImportError(f"{urlparse(url).netloc} bremst gerade Abrufe (HTTP 429)"
                                  + (f", erneut in {wait} Sekunden versuchen." if wait else ", später erneut versuchen."))
    if r.status_code >= 400:
        raise CookbookImportError(f"{urlparse(url).netloc} lieferte HTTP {r.status_code}.")
    r.encoding = r.encoding or r.apparent_encoding
    rec = find_recipe(_ld_json_blocks(r.text))
    if not rec or not rec.get("name"):
        raise CookbookImportError(f"Auf {urlparse(url).netloc} ist kein maschinenlesbares Rezept (schema.org) eingebettet.")
    rec = {k: v for k, v in rec.items() if not k.startswith("@") or k == "@type"}
    rec["@context"] = "http://schema.org"
    rec["@type"] = "Recipe"
    rec["url"] = url
    rec.pop("id", None)
    return rec


def create_recipe(cb: "CookbookWebDAV", data: dict, timeout: int = 60) -> str:
    r = cb.s.post(cb.nc_url + "/index.php/apps/cookbook/api/v1/recipes", json=data,
                  headers={"Accept": "application/json", "OCS-APIRequest": "true"}, timeout=timeout)
    try:
        body = r.json()
    except ValueError:
        body = None
    if r.status_code >= 400:
        msg = body.get("msg") if isinstance(body, dict) else (body if isinstance(body, str) else r.text[:200])
        if r.status_code == 409:
            raise CookbookImportError(f"„{data.get('name')}“ gibt es in Cookbook schon.")
        raise CookbookImportError(f"Cookbook hat das Rezept nicht angelegt (HTTP {r.status_code}): {msg}")
    return str(body)


def import_recipe(cb: "CookbookWebDAV", url: str, session=None) -> dict:
    """Erst selbst von der Originalseite holen und anlegen; geht das nicht, Cookbooks eigenen Import versuchen."""
    try:
        data = recipe_from_page(url, session=session)
    except CookbookImportError as own:
        try:
            return import_url(cb, url)
        except CookbookImportError as theirs:
            raise CookbookImportError(f"{own} Cookbooks eigener Import ging auch nicht: {theirs}") from theirs
    new_id = create_recipe(cb, data)
    return {"name": data.get("name"), "id": new_id}
