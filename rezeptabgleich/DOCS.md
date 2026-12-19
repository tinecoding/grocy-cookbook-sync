# Rezept-Abgleich als Home-Assistant-App

Die Oberfläche erscheint als **Rezepte** in der Seitenleiste, auch in der HA-App auf dem iPhone und unterwegs.
Die Anmeldung übernimmt Home Assistant (Ingress), ein eigenes Passwort gibt es dafür nicht.
Auch Nicht-Admin-Benutzer sehen den Eintrag (`panel_admin: false`).

## Optionen

| Option | Bedeutung |
|---|---|
| nextcloud_url | Adresse der Nextcloud im Heimnetz, z. B. `https://nextcloudpi.local` |
| nextcloud_user / nextcloud_app_password | Login und App-Passwort (Nextcloud → Einstellungen → Sicherheit) |
| nextcloud_dav_user | nur falls die Benutzer-ID vom Login abweicht (Dateien → Dateieinstellungen → WebDAV, Teil nach `/files/`) |
| recipe_path | Rezeptordner wie in Cookbook → Einstellungen |
| nextcloud_public_url | optional: Nextcloud-Adresse für Links unterwegs (Tunnel) |
| nextcloud_verify_tls | aus, wenn die Nextcloud ein selbstsigniertes Zertifikat hat |
| grocy_url / grocy_api_key | Grocy über den Add-on-Port im Heimnetz, eigener API-Schlüssel |
| default_location_id | Grocy-Lagerort, der bei neuen Produkten vorausgewählt ist |
| sync_time | Uhrzeit des täglichen automatischen Abgleichs, z. B. `03:30` |
| api_user / api_password | Zugang für den HA-Sensor „Jetzt kochbar“ |
| spoonacular_api_key | optional: schaltet „Rezepte finden“ frei |
| online_translation | an: Produktnamen, die weder die eingebaute Liste noch Open Food Facts kennt, werden bei MyMemory übersetzt (dabei geht der Produktname an den Dienst). Aus: nur Liste und Open Food Facts |
| cookbook_keyword | Stichwort, das kochbare Rezepte in Cookbook bekommen (Standard `kochbar`); leer lassen schaltet es ab |
| keyword_interval | alle wie viele Minuten das Stichwort abgeglichen wird (Standard 30, 0 = nur beim nächtlichen Abgleich) |
| translation_email | optional: E-Mail für MyMemory, hebt das Tageslimit von 5000 auf 50000 Zeichen |

### Englische Namen für die Rezeptsuche

Die Vorschläge kommen in dieser Reihenfolge: eingebaute Liste, Zutatenliste von Open Food Facts
(einmal geladen und 30 Tage im Konfigurationsordner als `off-ingredients.txt` gespeichert, danach lokal durchsucht),
dann die Online-Übersetzung. Ein Vorschlag wird erst gemerkt, wenn du mit ihm suchst; ändern kannst du ihn jederzeit.

Änderungen an den Optionen gelten nach einem Neustart der App.

## Rezept aus der Suche übernehmen

„In Cookbook übernehmen“ holt das Rezept von der Originalseite, die Spoonacular als Quelle nennt: Die App lädt die
Seite selbst, liest das dort eingebettete schema.org-Rezept und legt es über die Cookbook-API an (Originaladresse
steht im Rezept). Klappt das nicht, versucht sie Cookbooks eigenen Import. Rezepttexte von Spoonacular selbst werden
nicht gespeichert, das erlauben deren Nutzungsbedingungen nicht. Bremst eine Seite Abrufe (HTTP 429), später erneut versuchen.

## Kochbar

Unter **Kochbar** stehen die nach Grocy übertragenen Rezepte, die mit dem aktuellen Bestand gehen, dazu
„Fehlt 1–2“ mit den fehlenden Zutaten und Mengen. Ein Tipp auf den Namen öffnet das Rezept in Cookbook.

In Cookbook bekommen dieselben Rezepte das Stichwort `kochbar`, und es verschwindet wieder, sobald etwas fehlt.
Filtern: in der Cookbook-Rezeptliste über den Filter nach Stichwörtern. Andere Stichwörter bleiben unverändert,
das Änderungsdatum des Rezepts auch (sonst würde der Abgleich das Rezept als „geändert“ sehen).
Die App schreibt dazu die `recipe.json` per WebDAV und lässt Cookbook danach neu einlesen.
Für die geteilte Rezeptsammlung gilt das Stichwort für alle, die den Ordner nutzen.

## Einkauf nachtragen

Unter **Einkauf** stehen alle Bestandseinträge eines Tages (Standard heute, Pfeile oder Schnellwahl für andere Tage)
mit Preis, MHD und Lagerort zum direkten Bearbeiten. Der Preis lässt sich als Gesamtpreis der Zeile (wie auf dem
Kassenbon) oder je Einheit eingeben; Grocy speichert ihn je Bestandseinheit, die App rechnet um. Gespeichert werden
nur geänderte Zeilen, alle übrigen Angaben des Eintrags (Menge, Markt, Notiz, geöffnet, Kaufdatum) bleiben erhalten.
Es erscheint nur, was noch auf Lager ist.

## Daten

Die Datenbank mit den gemerkten Zuordnungen liegt im Konfigurationsordner der App
(Samba-Freigabe `app_configs`, Unterordner der App) als `rezeptabgleich.sqlite` und ist Teil der HA-Backups.
Wer vorher schon am PC zugeordnet hat: App stoppen, die `test.sqlite` dort als `rezeptabgleich.sqlite` ablegen, App starten.
