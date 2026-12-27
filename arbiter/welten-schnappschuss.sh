#!/bin/bash
set -euo pipefail
ARB=/opt/game-arbiter/arbiter.py
ZIEL=/opt/game-dashboard/worlds
LOG=$ZIEL/.sync.log
TEXTFILE=/var/lib/prometheus/node-exporter
PROM_SICHERUNG=$TEXTFILE/spiele-sicherung.prom
PROM_AUSLIEFERN=$TEXTFILE/spiele-ausliefern.prom

mkdir -p "$ZIEL"

python3 "$ARB" --live --snapshot-all || echo "$(date -Is) snapshot-all meldete Fehler -- Ausliefern laeuft trotzdem"

# rc>0 heisst: mindestens eine Welt wurde zurueckgehalten. Kein Abbruch -- die uebrigen
# sind davon unberuehrt, und die Meldezeile unten nennt die Zahl.
python3 "$ARB" --live --ausliefern || true

n=$(find "$ZIEL" -name "*.tar.gz" | wc -l)

abgelehnt=$(awk '/^spiele_sicherung_abgelehnt_gesamt /{print $2}' "$PROM_SICHERUNG" 2>/dev/null || true)
nicht_geliefert=$(awk '/^spiele_auslieferung_fehler_gesamt /{print $2}' "$PROM_AUSLIEFERN" 2>/dev/null || true)

# Fehlt eine der Metriken, wird NICHT "ok" gemeldet: eine nicht angekommene Messung ist
# kein Beleg fuer einen guten Zustand.
if [ -z "$abgelehnt" ] || [ -z "$nicht_geliefert" ]; then
  echo "$(date -Is) welten-schnappschuss UNKLAR: $n Archive, aber eine Metrik fehlt (Sicherung='${abgelehnt:-fehlt}', Auslieferung='${nicht_geliefert:-fehlt}')" | tee -a "$LOG"
elif [ "$abgelehnt" = "0" ] && [ "$nicht_geliefert" = "0" ]; then
  echo "$(date -Is) welten-schnappschuss ok: $n Archive, alle Staende uebernommen und bereinigt ausgeliefert" | tee -a "$LOG"
else
  echo "$(date -Is) welten-schnappschuss ACHTUNG: $n Archive, $abgelehnt Stand/Staende NICHT uebernommen (alter bleibt liegen und veraltet), $nicht_geliefert nicht ausgeliefert (Archiv zurueckgehalten) -- journalctl -u welten-schnappschuss" | tee -a "$LOG"
fi

# Schritt 3: die Gegenrichtung zum Scrubber. Er sucht nach WERTEN, die er selbst entfernt
# hat; diese Pruefung sucht nach SCHLUESSELNAMEN und findet damit das Zugangsdatum, das
# keine Regel kennt -- eine neue Datei aus einem Spiel-Update, ein ausgefuelltes
# DiscordToken, die Konfiguration eines Mods. rc 1 ist ein Fund, kein Laufzeitfehler.
python3 "$ARB" --pruefen-auslieferung >/dev/null || \
  echo "$(date -Is) welten-schnappschuss ACHTUNG: in einem ausgelieferten Archiv steht noch ein Zugangsdatum -- 'python3 $ARB --pruefen-auslieferung' nennt Datei und Zeile" | tee -a "$LOG"
