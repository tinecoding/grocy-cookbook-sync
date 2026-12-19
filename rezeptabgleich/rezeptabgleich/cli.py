"""Kommandozeile: `python -m rezeptabgleich sync` (nächtlicher Lauf) und `check` (Verbindungstest)."""
from __future__ import annotations

import sys

from .config import Config
from .cookbook import CookbookWebDAV
from .core import auto_sync
from .grocy import GrocyClient
from .store import Store


def clients(cfg: Config):
    cb = CookbookWebDAV(cfg.nc_url, cfg.nc_user, cfg.nc_app_password, cfg.nc_recipe_path,
                        verify=cfg.nc_verify, dav_user=cfg.nc_dav_user)
    return cb, GrocyClient(cfg.grocy_url, cfg.grocy_api_key, cfg.grocy_extra_headers)


def sync_lines(cfg: Config, cb=None, g=None) -> list[str]:
    if cb is None or g is None:
        cb, g = clients(cfg)
    recipes = cb.all_recipes()
    store = Store(cfg.db_path)
    lines = auto_sync(recipes, g, store)
    if cfg.cookbook_keyword:
        lines += keyword_lines(cfg, cb, g, store, recipes)
    return lines


def keyword_lines(cfg: Config, cb=None, g=None, store=None, recipes=None) -> list[str]:
    from .kochbar import refresh
    if cb is None or g is None:
        cb, g = clients(cfg)
    return refresh(cb, g, store or Store(cfg.db_path), cfg.cookbook_keyword, recipes)


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    cmd = argv[0] if argv else "help"
    if cmd == "web":
        from .app import main as web_main
        web_main()
        return 0
    if cmd == "ha":
        from .ha_app import main as ha_main
        ha_main()
        return 0
    cfg = Config.from_env()
    cb = CookbookWebDAV(cfg.nc_url, cfg.nc_user, cfg.nc_app_password, cfg.nc_recipe_path,
                                  verify=cfg.nc_verify, dav_user=cfg.nc_dav_user)
    g = GrocyClient(cfg.grocy_url, cfg.grocy_api_key, cfg.grocy_extra_headers)
    if cmd == "check":
        info = g.system_info()
        print("Grocy OK:", info.get("grocy_version", {}).get("Version", info))
        try:
            folders = cb.list_folders()
        except RuntimeError as e:
            print("Cookbook FEHLER:", e)
            return 2
        print(f"Cookbook OK: {len(folders)} Rezeptordner gefunden")
        return 0
    if cmd == "stichwort":
        for line in keyword_lines(cfg, cb, g) if cfg.cookbook_keyword else ["RA_COOKBOOK_KEYWORD ist leer, nichts zu tun"]:
            print(line)
        return 0
    if cmd == "sync":
        for line in sync_lines(cfg, cb, g):
            print(line)
        return 0
    print("Verwendung: python -m rezeptabgleich [web|sync|stichwort|check|ha]")
    return 1


if __name__ == "__main__":
    sys.exit(main())
