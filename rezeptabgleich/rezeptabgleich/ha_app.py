"""Start als Home-Assistant-App: Optionen aus /data/options.json in die Umgebung übernehmen.

Die Supervisor-Doku nennt /data/options.json als Quelle der App-Optionen; sie wird beim
Start geschrieben, Änderungen gelten also erst nach einem Neustart der App.
"""
from __future__ import annotations

import json
import os
import secrets

OPTIONS = os.environ.get("RA_HA_OPTIONS", "/data/options.json")
CONFIG_DIR = os.environ.get("RA_HA_CONFIG_DIR", "/config")   # map: app_config, per Samba sichtbar

# App-Option -> Umgebungsvariable der Konfiguration
MAPPING = {
    "nextcloud_url": "NC_URL",
    "nextcloud_user": "NC_USER",
    "nextcloud_dav_user": "NC_DAV_USER",
    "nextcloud_app_password": "NC_APP_PASSWORD",
    "recipe_path": "NC_RECIPE_PATH",
    "nextcloud_public_url": "NC_PUBLIC_URL",
    "grocy_url": "GROCY_URL",
    "grocy_api_key": "GROCY_API_KEY",
    "default_location_id": "RA_DEFAULT_LOCATION_ID",
    "sync_time": "RA_SYNC_TIME",
    "api_user": "RA_UI_USER",
    "api_password": "RA_UI_PASSWORD",
    "spoonacular_api_key": "SPOONACULAR_API_KEY",
    "translation_email": "RA_TRANSLATION_EMAIL",
    "keyword_interval": "RA_KEYWORD_INTERVAL",
}


def apply(options: dict, env=os.environ, config_dir: str = CONFIG_DIR):
    for key, var in MAPPING.items():
        v = options.get(key)
        if v is None or v == "":
            continue
        env[var] = str(v)
    env["NC_VERIFY"] = "true" if options.get("nextcloud_verify_tls", True) else "false"
    # leeres Stichwort heißt hier bewusst „aus“, daher nicht über MAPPING (das überspringt leere Werte)
    env["RA_COOKBOOK_KEYWORD"] = str(options.get("cookbook_keyword", "kochbar") or "")
    env["RA_ONLINE_TRANSLATION"] = "true" if options.get("online_translation", True) else "false"
    env["RA_HOST"] = "0.0.0.0"
    env["RA_PORT"] = "8088"
    env["RA_INGRESS_PORT"] = "8099"
    env["RA_DB"] = os.path.join(config_dir, "rezeptabgleich.sqlite")
    env["RA_ENV_FILE"] = os.path.join(config_dir, "nicht-verwendet.env")
    key_file = os.path.join(config_dir, ".secret_key")
    if not os.path.exists(key_file):
        os.makedirs(config_dir, exist_ok=True)
        with open(key_file, "w") as fh:
            fh.write(secrets.token_hex(32))
        os.chmod(key_file, 0o600)
    with open(key_file) as fh:
        env["RA_SECRET_KEY"] = fh.read().strip()


def main():
    with open(OPTIONS, encoding="utf-8") as fh:
        apply(json.load(fh))
    from .app import main as web_main
    web_main()
