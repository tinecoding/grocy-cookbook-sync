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

Änderungen an den Optionen gelten nach einem Neustart der App.

## Daten

Die Datenbank mit den gemerkten Zuordnungen liegt im Konfigurationsordner der App
(Samba-Freigabe `app_configs`, Unterordner der App) als `rezeptabgleich.sqlite` und ist Teil der HA-Backups.
Wer vorher schon am PC zugeordnet hat: App stoppen, die `test.sqlite` dort als `rezeptabgleich.sqlite` ablegen, App starten.
