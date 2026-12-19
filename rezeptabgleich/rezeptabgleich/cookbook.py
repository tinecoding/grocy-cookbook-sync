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
        return self.data.get("url") or ""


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
        out = []
        for f in self.list_folders():
            rec = self.get_recipe(f)
            if rec:
                out.append(rec)
        return out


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

