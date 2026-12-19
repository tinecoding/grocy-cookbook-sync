"""Täglicher Abgleich im Webprozess, für den Betrieb als HA-App (dort gibt es kein systemd)."""
from __future__ import annotations

import datetime as dt
import logging
import threading
import time

log = logging.getLogger("rezeptabgleich.scheduler")


def next_run(now: dt.datetime, hhmm: str) -> dt.datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return t if t > now else t + dt.timedelta(days=1)


def start(hhmm: str, job) -> threading.Thread:
    next_run(dt.datetime.now(), hhmm)          # Format früh prüfen

    def loop():
        while True:
            target = next_run(dt.datetime.now(), hhmm)
            log.info("Nächster Abgleich: %s", target.strftime("%d.%m.%Y %H:%M"))
            while (rest := (target - dt.datetime.now()).total_seconds()) > 0:
                time.sleep(min(rest, 300))
            try:
                for line in job():
                    log.info("%s", line)
            except Exception:  # noqa: BLE001 - der Dienst soll weiterlaufen
                log.exception("Nächtlicher Abgleich fehlgeschlagen")

    th = threading.Thread(target=loop, name="nachtlauf", daemon=True)
    th.start()
    return th


def every(minutes: int, job, name: str = "intervall") -> threading.Thread:
    """job alle `minutes` Minuten ausführen (erster Lauf nach einer Minute)."""
    def loop():
        time.sleep(60)
        while True:
            try:
                for line in job():
                    log.info("%s", line)
            except Exception:  # noqa: BLE001
                log.exception("%s fehlgeschlagen", name)
            time.sleep(minutes * 60)

    th = threading.Thread(target=loop, name=name, daemon=True)
    th.start()
    return th
