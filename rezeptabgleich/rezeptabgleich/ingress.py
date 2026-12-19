"""Betrieb hinter Home-Assistant-Ingress.

Laut HA-Doku (contributors.home-assistant.io/apps/guides/ingress/):
- Ingress-Anfragen kommen nur von 172.30.32.2, alles andere ablehnen.
- Der Pfad, unter dem die App erscheint, steht ab HA 2026.12 in X-Forwarded-Prefix,
  davor (und bis 2027.12 zusätzlich, mit gleichem Wert) in X-Ingress-Path.
  Vor 2026.12 reicht HA ein vom Browser gesendetes X-Forwarded-Prefix ungeprüft durch,
  deshalb hat X-Ingress-Path Vorrang, solange HA es noch setzt.
- HA übernimmt die Anmeldung, die App fragt kein Passwort ab.
"""
from __future__ import annotations

INGRESS_CLIENT = "172.30.32.2"


class IngressPrefix:
    """WSGI-Middleware: setzt SCRIPT_NAME aus dem Ingress-Header, nur auf dem Ingress-Port."""

    def __init__(self, app, ingress_port: int):
        self.app = app
        self.port = str(ingress_port)

    def __call__(self, environ, start_response):
        if environ.get("SERVER_PORT") == self.port:
            prefix = environ.get("HTTP_X_INGRESS_PATH") or environ.get("HTTP_X_FORWARDED_PREFIX") or ""
            prefix = prefix.rstrip("/")
            if prefix.startswith("/") and "\n" not in prefix:
                environ["SCRIPT_NAME"] = prefix
        return self.app(environ, start_response)
