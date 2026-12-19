#!/command/with-contenv bashio
# Optionen liest die App selbst aus /data/options.json
bashio::log.info "Starte Rezept-Abgleich"
cd /opt/rezeptabgleich
exec python3 -m rezeptabgleich ha
