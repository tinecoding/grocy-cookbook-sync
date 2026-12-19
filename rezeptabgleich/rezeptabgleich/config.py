"""Konfiguration über Umgebungsvariablen (oder eine .env-Datei, siehe README)."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field


def _load_env_file(path: str):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _verify(v: str):
    low = v.strip().lower()
    if low in ("true", "1", "yes", "ja", ""):
        return True
    if low in ("false", "0", "no", "nein"):
        return False
    return v.strip()


@dataclass
class Config:
    nc_url: str
    nc_user: str
    nc_app_password: str
    nc_recipe_path: str
    grocy_url: str
    grocy_api_key: str
    grocy_extra_headers: dict = field(default_factory=dict)
    db_path: str = "rezeptabgleich.sqlite"
    host: str = "0.0.0.0"
    port: int = 8088
    ui_user: str = ""
    ui_password: str = ""
    default_location_id: int = 0
    secret_key: str = ""
    nc_verify: object = True      # True, False oder Pfad zu einer CA-Datei
    nc_dav_user: str = ""         # Nextcloud-Benutzer-ID für den WebDAV-Pfad, falls anders als NC_USER
    nc_public_url: str = ""       # Adresse für Links zu Cookbook (z. B. über den Tunnel), sonst NC_URL
    ingress_port: int = 0         # >0: Betrieb als Home-Assistant-App, Oberfläche über Ingress auf diesem Port
    spoonacular_api_key: str = ""  # optional: externe Rezeptsuche
    sync_time: str = ""           # "HH:MM": nächtlichen Abgleich im Webprozess selbst starten (HA-App)
    online_translation: bool = True   # Produktnamen, die Open Food Facts nicht kennt, bei MyMemory übersetzen
    translation_email: str = ""
    cookbook_keyword: str = "kochbar"   # Stichwort für kochbare Rezepte in Cookbook, leer = aus
    keyword_interval: int = 30    # Minuten zwischen zwei Stichwort-Abgleichen im Webprozess, 0 = nur nachts   # optional: E-Mail für MyMemory (50000 statt 5000 Zeichen am Tag)

    @classmethod
    def from_env(cls) -> "Config":
        _load_env_file(os.environ.get("RA_ENV_FILE", ".env"))
        e = os.environ
        headers = {}
        if e.get("CF_ACCESS_CLIENT_ID"):
            headers["CF-Access-Client-Id"] = e["CF_ACCESS_CLIENT_ID"]
            headers["CF-Access-Client-Secret"] = e.get("CF_ACCESS_CLIENT_SECRET", "")
        return cls(
            nc_url=e["NC_URL"],
            nc_user=e["NC_USER"],
            nc_app_password=e["NC_APP_PASSWORD"],
            nc_recipe_path=e.get("NC_RECIPE_PATH", "Rezepte"),
            grocy_url=e["GROCY_URL"],
            grocy_api_key=e["GROCY_API_KEY"],
            grocy_extra_headers=headers,
            db_path=e.get("RA_DB", "rezeptabgleich.sqlite"),
            host=e.get("RA_HOST", "0.0.0.0"),
            port=int(e.get("RA_PORT", "8088")),
            ui_user=e.get("RA_UI_USER", ""),
            ui_password=e.get("RA_UI_PASSWORD", ""),
            default_location_id=int(e.get("RA_DEFAULT_LOCATION_ID", "0")),
            secret_key=e.get("RA_SECRET_KEY") or secrets.token_hex(16),
            nc_verify=_verify(e.get("NC_VERIFY", "true")),
            nc_public_url=e.get("NC_PUBLIC_URL", ""),
            nc_dav_user=e.get("NC_DAV_USER", ""),
            ingress_port=int(e.get("RA_INGRESS_PORT", "0") or 0),
            sync_time=e.get("RA_SYNC_TIME", ""),
            spoonacular_api_key=e.get("SPOONACULAR_API_KEY", ""),
            online_translation=_verify(e.get("RA_ONLINE_TRANSLATION", "true")) is True,
            translation_email=e.get("RA_TRANSLATION_EMAIL", ""),
            cookbook_keyword=e.get("RA_COOKBOOK_KEYWORD", "kochbar").strip(),
            keyword_interval=int(e.get("RA_KEYWORD_INTERVAL", "30") or 0),
        )
