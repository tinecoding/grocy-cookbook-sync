"""Web-Oberfläche für den Rezept-Abgleich Cookbook -> Grocy."""
from __future__ import annotations

import hmac
import time
from collections import Counter

from flask import Flask, Response, abort, flash, redirect, render_template, request, url_for

from .config import Config
from .cookbook import CookbookWebDAV, Recipe
from .core import MARKER, GrocyData, create_product, handover, resolve_lines, status, transfer
from .grocy import GrocyClient, GrocyError
from .ingress import INGRESS_CLIENT, IngressPrefix
from .rezeptsuche import Spoonacular, SpoonacularError, pantry, spoonacular_page, suggest_compound
from .uebersetzung import Translator
from .parser import normalize, parse_ingredient
from .store import Store


def create_app(cfg: Config | None = None, cookbook=None, grocy=None, store=None, spoon=None,
               translator=None) -> Flask:
    cfg = cfg or Config.from_env()
    app = Flask(__name__)
    app.secret_key = cfg.secret_key
    # Eigener Cookie-Name: unter Ingress teilt sich die App die Domain mit Home Assistant
    app.config["SESSION_COOKIE_NAME"] = "rezeptabgleich_session"
    if cfg.ingress_port:
        app.wsgi_app = IngressPrefix(app.wsgi_app, cfg.ingress_port)
    cookbook = cookbook or CookbookWebDAV(cfg.nc_url, cfg.nc_user, cfg.nc_app_password, cfg.nc_recipe_path,
                                  verify=cfg.nc_verify, dav_user=cfg.nc_dav_user)
    grocy = grocy or GrocyClient(cfg.grocy_url, cfg.grocy_api_key, cfg.grocy_extra_headers)
    store = store or Store(cfg.db_path)
    cache: dict = {"t": 0.0, "recipes": []}
    if spoon is None and cfg.spoonacular_api_key:
        spoon = Spoonacular(cfg.spoonacular_api_key)
    app.jinja_env.globals["search_enabled"] = spoon is not None
    if translator is None and spoon is not None:
        import os
        translator = Translator(os.path.dirname(os.path.abspath(cfg.db_path)),
                                online=cfg.online_translation, email=cfg.translation_email)

    def recipes(force: bool = False) -> list[Recipe]:
        if force or time.time() - cache["t"] > 60:
            cache["recipes"] = cookbook.all_recipes()
            cache["t"] = time.time()
        return cache["recipes"]

    def find(folder: str) -> Recipe:
        for r in recipes():
            if r.folder == folder:
                return r
        r = cookbook.get_recipe(folder)
        if r is None:
            abort(404)
        return r

    @app.before_request
    def basic_auth():
        if cfg.ingress_port:
            if request.environ.get("SERVER_PORT") == str(cfg.ingress_port):
                # Oberfläche über HA-Ingress: HA hat angemeldet, nur der Ingress-Proxy darf rein
                if request.remote_addr != INGRESS_CLIENT:
                    return Response("Nur über Home Assistant erreichbar", 403)
                return None
            # zweiter Port (internes HA-Netz): nur die Schnittstelle für den HA-Sensor
            if not request.path.startswith("/api/"):
                return Response("Die Oberfläche gibt es nur über Home Assistant", 404)
        if not cfg.ui_user:
            return None
        a = request.authorization
        if a and hmac.compare_digest(a.username or "", cfg.ui_user) and hmac.compare_digest(a.password or "", cfg.ui_password):
            return None
        return Response("Anmeldung erforderlich", 401, {"WWW-Authenticate": 'Basic realm="Rezeptabgleich"'})

    @app.errorhandler(GrocyError)
    def grocy_error(e):
        return render_template("error.html", message=str(e)), 502

    @app.get("/")
    def index():
        force = request.args.get("neu") == "1"
        rows = []
        for r in recipes(force):
            lines = resolve_lines(r, store)
            rows.append({"recipe": r, "status": status(r, lines, store),
                         "open": sum(1 for ln in lines if not ln.decided), "total": len(lines)})
        order = {"geändert": 0, "bereit": 1, "übertragen": 3}
        rows.sort(key=lambda x: (order.get(x["status"], 2), x["recipe"].name.lower()))
        return render_template("index.html", rows=rows)

    @app.get("/rezept/<path:folder>")
    def recipe_view(folder):
        r = find(folder)
        gd = GrocyData.load(grocy)
        lines = resolve_lines(r, store, gd)
        units_in_recipe = sorted({ln.ing.unit.lower() for ln in lines if ln.ing.unit})
        products = sorted(gd.products.values(), key=lambda p: p["name"].lower())
        units = sorted(gd.units.values(), key=lambda u: u["name"].lower())
        locations = sorted(gd.locations.values(), key=lambda x: x["name"].lower())
        stock = {int(s["product_id"]): float(s.get("amount_aggregated") or s["amount"]) for s in grocy.stock()}  # nur Produkte mit Bestand; aggregated zählt Unterprodukte zum Elternprodukt
        for ln in lines:
            ln.stock = stock.get(ln.product_id, 0.0) if ln.product_id in gd.products else None
            ln.suggestion_ids = {int(p["id"]) for p, _ in ln.suggestions}
            top = ln.suggestions[0] if ln.suggestions else None
            if ln.product_id:
                ln.preselect = ln.product_id
            elif not ln.action and top and top[1] >= 0.85:
                ln.preselect = int(top[0]["id"])
            else:
                ln.preselect = None
        return render_template("recipe.html", recipe=r, lines=lines, gd=gd, products=products,
                               units=units, locations=locations,
                               unit_map=store.unit_map(), units_in_recipe=units_in_recipe,
                               status=status(r, lines, store), default_location=cfg.default_location_id)

    @app.post("/rezept/<path:folder>")
    def recipe_save(folder):
        r = find(folder)
        gd = GrocyData.load(grocy)
        f = request.form
        for u in f.getlist("unit_names"):
            v = f.get(f"unit__{u}")
            if v:
                store.set_unit(u, int(v))
        lines = resolve_lines(r, store, gd)
        for ln in lines:
            i = ln.idx
            # Korrektur der Zerlegung
            amount_s = (f.get(f"amount_{i}") or "").strip().replace(",", ".")
            unit_s = (f.get(f"unit_{i}") or "").strip()
            name_s = (f.get(f"name_{i}") or "").strip()
            if f.get(f"reset_{i}") == "1":
                store.clear_override(r.folder, i)
                key = parse_ingredient(r.ingredients[i]).name
            elif f.get(f"edited_{i}") == "1":
                try:
                    amount = float(amount_s) if amount_s else None
                except ValueError:
                    amount = None
                store.set_override(r.folder, i, amount, unit_s or None, name_s or None)
                key = (name_s or ln.ing.name)
            else:
                key = ln.ing.name
            key = normalize(key)
            choice = f.get(f"choice_{i}", "")
            if choice.startswith("p:"):
                action = "always" if f.get(f"always_{i}") == "1" else "product"
                store.set_mapping(key, action, int(choice[2:]))
            elif choice == "ignore":
                store.set_mapping(key, "ignore", None)
            elif choice == "new":
                new_name = (f.get(f"new_name_{i}") or name_s or ln.ing.name).strip()
                qu = int(f.get(f"new_qu_{i}") or 0)
                loc = int(f.get(f"new_loc_{i}") or 0)
                if new_name and qu and loc:
                    pid = create_product(grocy, new_name, qu, loc)
                    store.set_mapping(key, "product", pid)
                else:
                    flash(f"„{ln.ing.raw}“: Für ein neues Produkt bitte Name, Einheit und Lagerort angeben.")
            elif choice == "reset":
                store.clear_mapping(key)
        if f.get("do_transfer") == "1":
            gd = GrocyData.load(grocy)
            lines = resolve_lines(r, store, gd)
            try:
                rid, warns = transfer(r, lines, grocy, gd, store)
                flash(f"Nach Grocy übertragen (Rezept {rid}).")
                for w in warns:
                    flash(w)
            except ValueError as e:
                flash(str(e))
        else:
            flash("Gespeichert.")
        return redirect(url_for("recipe_view", folder=folder))

    @app.post("/alle-uebertragen")
    def transfer_all():
        gd = GrocyData.load(grocy)
        n = 0
        for r in recipes():
            lines = resolve_lines(r, store, gd)
            if status(r, lines, store) in ("bereit", "geändert"):
                transfer(r, lines, grocy, gd, store)
                n += 1
        flash(f"{n} Rezept(e) übertragen.")
        return redirect(url_for("index"))

    @app.route("/suche", methods=["GET", "POST"])
    def search():
        if spoon is None:
            return render_template("error.html", message="Für die Rezeptsuche fehlt der Spoonacular-API-Schlüssel."), 404
        names = store.english_names()
        translate = (lambda ns: translator.suggest_many(ns, fallback=suggest_compound)) if translator else None
        items = pantry(grocy.stock(), names, translate)
        results, error, selected = [], None, None
        if request.method == "POST":
            f = request.form
            selected = {int(x) for x in f.getlist("use")}
            for it in items:
                if it["product_id"] not in selected:
                    continue                      # nur ausgewählte Zutaten übernehmen und merken
                en = (f.get(f"en_{it['product_id']}") or "").strip()
                if en and en != names.get(it["product_id"]):
                    store.set_english_name(it["product_id"], en)
                    it["en_saved"], it["en_source"] = True, ""
                it["name_en"] = en
            ingredients = [it["name_en"] for it in items if it["product_id"] in selected and it["name_en"]]
            if not ingredients:
                error = "Bitte mindestens eine Zutat mit englischem Namen hinzufügen."
            else:
                try:
                    results = spoon.find_by_ingredients(ingredients)
                except (SpoonacularError, OSError) as e:
                    error = str(e)
            for r in results:
                r["page"] = spoonacular_page(r)
        import datetime as dt
        soon_date = (dt.date.today() + dt.timedelta(days=3)).isoformat()
        return render_template("search.html", items=items, results=results, error=error, selected=selected,
                               soon_date=soon_date,
                               translate_note=translator.last_error if translator else "")

    @app.post("/suche/import/<int:recipe_id>")
    def search_import(recipe_id):
        from . import cookbook as cbmod
        from .cookbook import CookbookImportError
        if spoon is None:
            abort(404)
        try:
            info = spoon.information(recipe_id)
            url = info.get("sourceUrl") or info.get("spoonacularSourceUrl")
            if not url:
                raise CookbookImportError("Spoonacular nennt für dieses Rezept keine Quelle.")
            rec = cbmod.import_recipe(cookbook, url)
            flash(f"„{rec.get('name') or info.get('title')}“ ist in Cookbook angelegt und steht unten zum Abgleich bereit.")
            cache["t"] = 0.0
            return redirect(url_for("index"))
        except (SpoonacularError, CookbookImportError, OSError) as e:
            flash(str(e))
            return redirect(url_for("search"))
        except Exception as e:                # nichts soll hier als Serverfehler 500 enden
            app.logger.exception("Übernahme von Spoonacular-Rezept %s fehlgeschlagen", recipe_id)
            flash(f"Übernahme fehlgeschlagen: {e}")
            return redirect(url_for("search"))

    @app.route("/einkauf", methods=["GET", "POST"])
    def purchases():
        import datetime as dt
        from . import einkauf
        today = dt.date.today()
        day = request.values.get("tag") or today.isoformat()
        try:
            dt.date.fromisoformat(day)
        except ValueError:
            day = today.isoformat()
        mode = request.values.get("preis") or request.cookies.get("ra_preis") or "gesamt"
        mode = mode if mode in ("gesamt", "einheit") else "gesamt"
        if request.method == "POST":
            n, errors = einkauf.save_changes(grocy, request.form, mode)
            for e in errors:
                flash(e)
            flash(f"{n} Eintrag/Einträge gespeichert." if n else "Nichts geändert.")
            resp = redirect(url_for("purchases", tag=day, preis=mode))
            resp.set_cookie("ra_preis", mode, max_age=365 * 24 * 3600, samesite="Lax")
            return resp
        rows = einkauf.day_entries(grocy, day)
        locations = sorted(grocy.locations(), key=lambda x: str(x.get("name", "")).lower())
        d = dt.date.fromisoformat(day)
        return render_template("einkauf.html", rows=rows, day=day, mode=mode, locations=locations,
                               prev_day=(d - dt.timedelta(days=1)).isoformat(),
                               next_day=(d + dt.timedelta(days=1)).isoformat(),
                               recent=einkauf.recent_days(grocy, today), today=today.isoformat(),
                               fmt_price=einkauf.fmt_price,
                               sum_total=sum(r["total"] for r in rows if r["total"] is not None))

    @app.get("/kochbar")
    def cookable_view():
        from .kochbar import overview
        rows = overview(grocy, store, recipes(), cfg.nc_public_url or cfg.nc_url)
        show = request.args.get("zeige", "kochbar")
        if show == "kochbar":
            shown = [r for r in rows if r["cookable"]]
        elif show == "fast":
            shown = [r for r in rows if not r["cookable"] and r["missing"] <= 2]
        else:
            shown, show = rows, "alle"
        return render_template("kochbar.html", rows=shown, show=show, keyword=cfg.cookbook_keyword,
                               counts={"kochbar": sum(r["cookable"] for r in rows),
                                       "fast": sum(1 for r in rows if not r["cookable"] and r["missing"] <= 2),
                                       "alle": len(rows)})

    @app.post("/kochbar/stichwort")
    def cookable_keywords():
        from .kochbar import refresh
        if not cfg.cookbook_keyword:
            abort(404)
        lines = refresh(cookbook, grocy, store, cfg.cookbook_keyword, recipes(force=True))
        for ln in lines[:15]:
            flash(ln)
        if len(lines) > 15:
            flash(f"… und {len(lines) - 15} weitere")
        if not lines:
            flash(f"Stichwort „{cfg.cookbook_keyword}“ ist in Cookbook schon aktuell.")
        return redirect(url_for("cookable_view"))

    @app.get("/grocy-rezepte")
    def grocy_recipes():
        rs = [r for r in grocy.list("recipes") if r.get("type", "normal") == "normal"]
        npos = Counter(int(p["recipe_id"]) for p in grocy.list("recipes_pos"))
        names = Counter(r["name"] for r in rs)
        known = {int(t["grocy_recipe_id"]) for t in store.transfers().values()}
        rows = [{"id": int(r["id"]), "name": r["name"], "positions": npos[int(r["id"])],
                 "duplicate": names[r["name"]] > 1, "known": int(r["id"]) in known,
                 "from_cookbook": MARKER in (r.get("description") or "")}
                for r in rs]
        rows.sort(key=lambda x: (not x["duplicate"], x["name"].lower(), -x["id"]))
        return render_template("grocy_recipes.html", rows=rows)

    @app.post("/grocy-rezepte/<int:recipe_id>/loeschen")
    def grocy_recipe_delete(recipe_id):
        # Zutaten zuerst, wie beim Übertragen, damit keine verwaisten recipes_pos bleiben
        for rp in grocy.list("recipes_pos", [f"recipe_id={recipe_id}"]):
            grocy.delete("recipes_pos", int(rp["id"]))
        grocy.delete("recipes", recipe_id)
        store.forget_grocy_recipe(recipe_id)
        flash(f"Grocy-Rezept {recipe_id} gelöscht.")
        return redirect(url_for("grocy_recipes"))

    @app.post("/grocy-rezepte/<int:recipe_id>/nach-cookbook")
    def grocy_recipe_handover(recipe_id):
        from .cookbook import CookbookImportError
        found = grocy.list("recipes", [f"id={recipe_id}"])
        if not found:
            abort(404)
        if MARKER in (found[0].get("description") or ""):
            flash("Dieses Rezept kommt schon aus Cookbook.")
            return redirect(url_for("grocy_recipes"))
        try:
            folder, hints = handover(found[0], grocy, GrocyData.load(grocy), cookbook, store)
        except (CookbookImportError, OSError) as e:
            flash(str(e))
            return redirect(url_for("grocy_recipes"))
        cache["t"] = 0.0
        flash(f"„{found[0]['name']}“ ist jetzt in Cookbook ({folder}). Änderungen ab jetzt bitte dort.")
        for h in hints:
            flash(h)
        return redirect(url_for("grocy_recipes"))

    @app.get("/bestand")
    def stock_lookup():
        code = (request.args.get("code") or "").strip()
        item, locations, error = None, [], None
        if code:
            try:
                item = grocy.product_by_barcode(code)
                if item:
                    locations = grocy.product_locations(int(item["product"]["id"]))
            except GrocyError as e:
                if "HTTP 400" not in str(e):     # Grocy meldet einen unbekannten Barcode mit HTTP 400
                    error = str(e)
            if not item and not error:
                error = f"Kein Produkt mit Barcode {code} gefunden."
        return render_template("bestand.html", code=code, item=item, locations=locations, error=error)

    @app.get("/api/kochbar")
    def cookable():
        """Für Home Assistant: welche übertragenen Rezepte sind mit dem aktuellen Bestand kochbar?"""
        by_id = {int(t["grocy_recipe_id"]): folder for folder, t in store.transfers().items()}
        names = {r.folder: r for r in recipes()}
        cookable, almost = [], []
        for f in grocy.recipes_fulfillment():
            rid = int(f["recipe_id"])
            if rid not in by_id:
                continue                      # z. B. Grocy-interne Essensplan-Rezepte
            rec = names.get(by_id[rid])
            cb_url = ""
            if rec and rec.cookbook_id:
                cb_url = f"{(cfg.nc_public_url or cfg.nc_url).rstrip('/')}/apps/cookbook/#/recipe/{rec.cookbook_id}"
            entry = {"name": rec.name if rec else by_id[rid], "grocy_id": rid,
                     "url": cb_url or (rec.url if rec else ""), "cookbook_url": cb_url,
                     "original_url": rec.url if rec else "",
                     "missing": int(f.get("missing_products_count") or 0)}
            if _truthy(f.get("need_fulfilled")):
                cookable.append(entry)
            elif entry["missing"] == 1:
                almost.append(entry)
        cookable.sort(key=lambda x: x["name"].lower())
        almost.sort(key=lambda x: x["name"].lower())
        return {"count": len(cookable), "cookable": cookable, "almost": almost}

    return app


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true")


def main():
    import logging
    from waitress import serve
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config.from_env()
    app = create_app(cfg)
    if cfg.sync_time:
        from . import scheduler
        from .cli import sync_lines
        scheduler.start(cfg.sync_time, lambda: sync_lines(cfg))
    if cfg.cookbook_keyword and cfg.keyword_interval > 0:
        from . import scheduler
        from .cli import keyword_lines
        scheduler.every(cfg.keyword_interval, lambda: keyword_lines(cfg), name="stichwort")
    if cfg.ingress_port:
        serve(app, listen=f"{cfg.host}:{cfg.ingress_port} {cfg.host}:{cfg.port}")
    else:
        serve(app, host=cfg.host, port=cfg.port)


if __name__ == "__main__":
    main()
