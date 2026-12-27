#!/bin/bash
# deploy.sh <ziel>, rollt den game-arbiter an einen seiner beiden Orte aus.
# Kanonisch ist dieses Gitea-Repo.
#
#   ./deploy.sh node18    Proxmox-Node .18: Arbiter + Bridge + Timer + MC-Proxyschicht/Compose (LXC 203)
#   ./deploy.sh gamehost   Spiele-VPS: Arbiter + Bridge + Timer, host-natives Profil, KEIN Minecraft
#
# Ohne Argument: node18 (das war jahrelang das einzige Ziel).
#
# Ausgefuehrt wird das Skript dort, wo die Schluessel liegen: node18 braucht ~/.ssh/id_node1
# (host oder Laptop), gamehost den SSH-Alias 'gamehost' (Laptop). Das Repo bleibt kanonisch
# auf host -- ausgerollt wird von Hand, nicht vom Host aus.
#
#   --timer   den 60-s-Tick gleich scharf stellen. OHNE dieses Flag wird der Timer NICHT
#             angefasst -- beim ersten Ausrollen auf einen Host, auf dem schon Spiele laufen,
#             will man erst 'arbiter.py --adopt --live' machen und einen Probe-Tick lesen.
set -euo pipefail
ZIEL="${1:-node18}"
[ "${ZIEL#-}" != "$ZIEL" ] && ZIEL=node18          # erstes Argument war ein Flag
TIMER_SCHARF=0
for a in "$@"; do [ "$a" = "--timer" ] && TIMER_SCHARF=1; done
HERE="$(cd "$(dirname "$0")" && pwd)"

case "$ZIEL" in
  node18)
    # Ziel ueberschreibbar (ARBITER_NODE18_SSH="ssh ... root@<node>"). Die Hostkey-Pruefung
    # bleibt an: der Node muss in known_hosts stehen, ein fremder Schluessel bricht ab.
    SSH="${ARBITER_NODE18_SSH:-ssh -i $HOME/.ssh/id_node1 -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes root@192.0.2.10}"
    REGISTRY="$HERE/arbiter/games.json"; PROFIL=""; BRIDGE_ENV="" ;;
  gamehost)
    SSH="ssh gamehost"
    REGISTRY="$HERE/arbiter/games.gamehost.json"
    PROFIL="$HERE/arbiter/arbiter.gamehost.json"
    BRIDGE_ENV="$HERE/arbiter/wake-bridge.gamehost.env" ;;
  *) echo "unbekanntes Ziel '$ZIEL' (node18 | gamehost)"; exit 2 ;;
esac
echo "== Ziel: $ZIEL =="

echo "== 1. Arbiter =="
$SSH "mkdir -p /opt/game-arbiter"
$SSH "cat > /opt/game-arbiter/arbiter.py"       < "$HERE/arbiter/arbiter.py"
$SSH "cat > /opt/game-arbiter/arbiter-tests.sh" < "$HERE/tests/arbiter-tests.sh"
$SSH "mkdir -p /opt/game-arbiter/tests"
$SSH "cat > /opt/game-arbiter/tests/test_timers.py"     < "$HERE/tests/test_timers.py"
$SSH "cat > /opt/game-arbiter/tests/test_snap_guards.py" < "$HERE/tests/test_snap_guards.py"
$SSH "cat > /opt/game-arbiter/tests/test_update.py"      < "$HERE/tests/test_update.py"
$SSH "cat > /opt/game-arbiter/tests/test_sicherung_metrik.py" < "$HERE/tests/test_sicherung_metrik.py"
$SSH "cat > /opt/game-arbiter/tests/test_auslieferung.py" < "$HERE/tests/test_auslieferung.py"
$SSH "chmod +x /opt/game-arbiter/arbiter-tests.sh && python3 -m py_compile /opt/game-arbiter/arbiter.py && echo '  arbiter.py ok'"

# Update-Werkzeug: liegt beim Arbiter, weil es ihn fuer jeden Schritt benutzt (Wartung,
# Snapshot, Start, Stopp). Der Aufruf soll kurz sein, deshalb zusaetzlich ein Name in
# /usr/local/sbin: 'ssh gamehost spiel-aktualisieren valheim --live'.
$SSH "cat > /opt/game-arbiter/spiel-aktualisieren.py" < "$HERE/arbiter/spiel-aktualisieren.py"
$SSH "chmod +x /opt/game-arbiter/spiel-aktualisieren.py && ln -sf /opt/game-arbiter/spiel-aktualisieren.py /usr/local/sbin/spiel-aktualisieren && python3 -m py_compile /opt/game-arbiter/spiel-aktualisieren.py && echo '  spiel-aktualisieren ok'"

echo "== 1a. Registry ($(basename "$REGISTRY")) =="
if $SSH "test -f /opt/game-arbiter/games.json" 2>/dev/null; then
  if $SSH "cat /opt/game-arbiter/games.json" < /dev/null | diff -q - "$REGISTRY" >/dev/null 2>&1; then
    echo "  Registry identisch -- nichts zu tun"
  elif [ "${FORCE_REGISTRY:-0}" = "1" ]; then
    $SSH "cat > /opt/game-arbiter/games.json" < "$REGISTRY"
    echo "  Registry ueberschrieben (FORCE_REGISTRY=1)"
  else
    echo "  !! Die Live-Registry weicht vom Repo ab. Sie wurde NICHT angefasst."
    echo "     Unterschiede ansehen:  $SSH 'cat /opt/game-arbiter/games.json' | diff - $REGISTRY"
    echo "     Absicht?  Live-Stand ins Repo holen -- oder mit FORCE_REGISTRY=1 ueberschreiben."
  fi
else
  $SSH "cat > /opt/game-arbiter/games.json" < "$REGISTRY"
  echo "  Registry neu angelegt"
fi
[ -n "$PROFIL" ] && { $SSH "cat > /opt/game-arbiter/arbiter.json" < "$PROFIL"; echo "  Host-Profil gesetzt (roles: kein Minecraft, kein Lab)"; }

echo "== 1b. wake-bridge (HTTP-Trigger + /ready-Readiness fuer den Discord-Ladebalken) =="
$SSH "cat > /opt/game-arbiter/wake-bridge.py"           < "$HERE/arbiter/wake-bridge.py"
$SSH "cat > /etc/systemd/system/wake-bridge.service"    < "$HERE/arbiter/wake-bridge.service"
[ -n "$BRIDGE_ENV" ] && $SSH "cat > /etc/default/wake-bridge" < "$BRIDGE_ENV"
$SSH "python3 -m py_compile /opt/game-arbiter/wake-bridge.py && echo '  wake-bridge.py ok'"
$SSH "test -s /opt/game-arbiter/wake.token || { openssl rand -hex 32 > /opt/game-arbiter/wake.token; chmod 600 /opt/game-arbiter/wake.token; echo '  wake.token neu erzeugt'; }"
$SSH "systemctl daemon-reload && systemctl enable wake-bridge.service >/dev/null 2>&1 && systemctl restart wake-bridge.service && echo '  wake-bridge.service enabled + (re)started'"

echo "== 1c. Arbiter-Tick (Timer alle 60s: Idle-Stop + Selbstheilung) =="
$SSH "cat > /etc/systemd/system/game-arbiter.service" < "$HERE/arbiter/game-arbiter.service"
$SSH "cat > /etc/systemd/system/game-arbiter.timer"   < "$HERE/arbiter/game-arbiter.timer"
$SSH "systemctl daemon-reload"
if [ "$TIMER_SCHARF" = "1" ]; then
  $SSH "systemctl enable --now game-arbiter.timer >/dev/null 2>&1 && echo '  game-arbiter.timer enabled + gestartet'"
else
  $SSH "systemctl is-enabled game-arbiter.timer 2>/dev/null | grep -q enabled && echo '  Timer war schon scharf, bleibt es' || echo '  Timer NICHT scharf gestellt (--timer, wenn gewollt)'"
fi

if [ "$ZIEL" = "gamehost" ]; then
  echo "== 1e. Nachtkette (Welt-Sicherung + Auslieferung + die zwei Deckungspruefungen) =="
  $SSH "cat > /usr/local/sbin/welten-schnappschuss.sh" < "$HERE/arbiter/welten-schnappschuss.sh"
  $SSH "chmod 755 /usr/local/sbin/welten-schnappschuss.sh && bash -n /usr/local/sbin/welten-schnappschuss.sh && echo '  welten-schnappschuss.sh ok'"
  for u in welten-schnappschuss.service welten-schnappschuss.timer \
           welten-deckung.service welten-deckung.timer \
           auslieferung-deckung.service auslieferung-deckung.timer; do
    [ -f "$HERE/arbiter/$u" ] && $SSH "cat > /etc/systemd/system/$u" < "$HERE/arbiter/$u"
  done
  $SSH "systemctl daemon-reload && echo '  Units geschrieben (daemon-reload)'"
  # Die Timer werden hier NICHT scharf gestellt -- dieselbe Zurueckhaltung wie beim
  # Arbiter-Tick. Scharf macht sie der Aufruf mit --timer.
  if [ "$TIMER_SCHARF" = "1" ]; then
    $SSH "systemctl enable --now welten-schnappschuss.timer welten-deckung.timer auslieferung-deckung.timer >/dev/null 2>&1 && echo '  Nacht-Timer enabled + gestartet'"
  else
    $SSH "for t in welten-schnappschuss welten-deckung auslieferung-deckung; do \
            systemctl is-enabled \$t.timer >/dev/null 2>&1 && echo \"  \$t.timer war scharf, bleibt es\" || echo \"  \$t.timer NICHT scharf (--timer, wenn gewollt)\"; done"
  fi

  echo "== 1f. Spielstand-Verlauf (Stand je Autosave, Timer 5 min, lokales restic-Repo, seit 2026-11-11) =="
  # Das Repo (/var/backups/spielstand-verlauf) und sein Passwort (/etc/spielstand-verlauf)
  # legt der erste Lauf mit --live selbst an. Die Registry-Bloecke 'verlauf' schalten ein
  # Spiel ein; ohne sie tut das Werkzeug nichts.
  $SSH "cat > /opt/game-arbiter/spielstand-verlauf.py" < "$HERE/arbiter/spielstand-verlauf.py"
  $SSH "chmod 755 /opt/game-arbiter/spielstand-verlauf.py && ln -sf /opt/game-arbiter/spielstand-verlauf.py /usr/local/sbin/spielstand-verlauf && python3 -m py_compile /opt/game-arbiter/spielstand-verlauf.py && echo '  spielstand-verlauf ok'"
  for u in spielstand-verlauf.service spielstand-verlauf.timer \
           spielstand-verlauf-pflege.service spielstand-verlauf-pflege.timer \
           spielstand-verlauf-probe.service spielstand-verlauf-probe.timer; do
    $SSH "cat > /etc/systemd/system/$u" < "$HERE/arbiter/$u"
  done
  $SSH "systemctl daemon-reload"
  if [ "$TIMER_SCHARF" = "1" ]; then
    $SSH "systemctl enable --now spielstand-verlauf.timer spielstand-verlauf-pflege.timer spielstand-verlauf-probe.timer >/dev/null 2>&1 && echo '  Verlauf-Timer enabled + gestartet'"
  else
    $SSH "for t in spielstand-verlauf spielstand-verlauf-pflege spielstand-verlauf-probe; do \
            systemctl is-enabled \$t.timer >/dev/null 2>&1 && echo \"  \$t.timer war scharf, bleibt es\" || echo \"  \$t.timer NICHT scharf (--timer, wenn gewollt)\"; done"
  fi

  echo "== 1f2. Naechtliche Beitrittsprobe (seit 2026-12-25) =="
  # Weckt nachts jedes Spiel einzeln und prueft den echten Server. Ohne --timer bleibt der
  # Timer, wie er ist; ein erster Lauf von Hand: 'python3 /opt/game-arbiter/beitrittsprobe.py'
  # (ohne --live nur ansehen).
  $SSH "cat > /opt/game-arbiter/beitrittsprobe.py" < "$HERE/arbiter/beitrittsprobe.py"
  $SSH "chmod 755 /opt/game-arbiter/beitrittsprobe.py && python3 -m py_compile /opt/game-arbiter/beitrittsprobe.py && mkdir -p /var/lib/game-arbiter && echo '  beitrittsprobe ok'"
  for u in beitrittsprobe.service beitrittsprobe.timer; do
    $SSH "cat > /etc/systemd/system/$u" < "$HERE/arbiter/$u"
  done
  $SSH "systemctl daemon-reload"
  if [ "$TIMER_SCHARF" = "1" ]; then
    $SSH "systemctl enable --now beitrittsprobe.timer >/dev/null 2>&1 && echo '  beitrittsprobe.timer enabled + gestartet'"
  else
    $SSH "systemctl is-enabled beitrittsprobe.timer >/dev/null 2>&1 && echo '  beitrittsprobe.timer war scharf, bleibt es' || echo '  beitrittsprobe.timer NICHT scharf (--timer, wenn gewollt)'"
  fi

  echo "== 1g. Rollback per Chat (!reset, seit 2026-12-08) =="
  # Berechtigte (Namen + SteamIDs) liegen NUR auf dem Wirt in /etc/spielstand-verlauf/chat-reset.json,
  # Vorlage arbiter/chat-reset.beispiel.json. Ohne die Datei laeuft der Dienst, ignoriert aber alles.
  $SSH "cat > /opt/game-arbiter/spielstand-chat-reset.py" < "$HERE/arbiter/spielstand-chat-reset.py"
  $SSH "chmod 755 /opt/game-arbiter/spielstand-chat-reset.py && python3 -m py_compile /opt/game-arbiter/spielstand-chat-reset.py && echo '  spielstand-chat-reset ok'"
  $SSH "cat > /etc/systemd/system/spielstand-chat-reset.service" < "$HERE/arbiter/spielstand-chat-reset.service"
  $SSH "systemctl daemon-reload && systemctl enable spielstand-chat-reset.service >/dev/null 2>&1; \
        if pgrep -f '[s]pielstand-verlauf.*--zurueckspielen' >/dev/null; then \
          echo '  WARNUNG: ein Rollback laeuft, spielstand-chat-reset.service NICHT neu gestartet (spaeter: systemctl restart spielstand-chat-reset)'; \
        else systemctl restart spielstand-chat-reset.service && echo '  spielstand-chat-reset.service laeuft'; fi"
  $SSH "test -f /etc/spielstand-verlauf/chat-reset.json && echo '  Berechtigte vorhanden' || echo '  WARNUNG: /etc/spielstand-verlauf/chat-reset.json fehlt, niemand darf !reset (Vorlage arbiter/chat-reset.beispiel.json)'"

  echo
  echo "== fertig ($ZIEL). Bevor der Timer scharf geht: =="
  echo "   ssh gamehost 'python3 /opt/game-arbiter/arbiter.py --adopt --live'   # Laufendes uebernehmen"
  echo "   ssh gamehost 'python3 /opt/game-arbiter/arbiter.py'                  # Probe-Tick (dry) lesen"
  echo "   ./deploy.sh gamehost --timer                                         # dann erst scharf"
  exit 0
fi

MC_ROLLE=$($SSH "python3 -c \"
import json
try:
    print(json.load(open('/opt/game-arbiter/arbiter.json'))['roles'].get('minecraft', True))
except FileNotFoundError:
    print(True)      # ohne Profil gilt das alte .18-Verhalten: alle Rollen an
except Exception:
    print('unklar')
\"" 2>/dev/null || echo unklar)

if [ "$MC_ROLLE" = "unklar" ]; then
  echo "!! arbiter.json des Ziels nicht lesbar. Der Minecraft-Teil wird uebersprungen,"
  echo "   statt ihn auf gut Glueck auszurollen. Profil pruefen und erneut ausfuehren."
  exit 3
fi

if [ "$MC_ROLLE" != "True" ]; then
  echo "== Minecraft: dieser Host haelt die Rolle nicht (arbiter.json roles.minecraft=false) =="
  # Nicht nur ueberspringen, sondern einen Rest aus frueheren Laeufen auch abraeumen.
  # Ein stehengelassener Wecker ist teurer als ein fehlender: er sieht gesund aus.
  $SSH "systemctl list-unit-files mc-wake-on-join.service >/dev/null 2>&1 && \
        systemctl is-enabled mc-wake-on-join.service >/dev/null 2>&1 && \
        { systemctl disable --now mc-wake-on-join.service >/dev/null 2>&1; \
          echo '  alter mc-wake-on-join abgeschaltet (haelt hier nichts mehr)'; } || \
        echo '  kein mc-wake-on-join aktiv (richtig)'"
  echo
  echo "== fertig ($ZIEL, ohne Minecraft) =="
  exit 0
fi

echo "== 1d. Wake-on-Join-Daemon (start-on-join fuer MC: folgt Gate-Logs -> wake-bridge) =="
$SSH "cat > /opt/game-arbiter/mc-wake-on-join.py"          < "$HERE/arbiter/mc-wake-on-join.py"
$SSH "python3 -m py_compile /opt/game-arbiter/mc-wake-on-join.py && echo '  mc-wake-on-join.py ok'"
$SSH "cat > /etc/systemd/system/mc-wake-on-join.service" < "$HERE/arbiter/mc-wake-on-join.service"
$SSH "systemctl daemon-reload && systemctl enable mc-wake-on-join.service >/dev/null 2>&1 && systemctl restart mc-wake-on-join.service && echo '  mc-wake-on-join.service enabled + (re)started'"

echo "== 2. Proxyschicht + Paper-Compose (in LXC 203 unter /opt/mc) =="
CTID=203
# LXC 203 gibt es nicht mehr (Minecraft laeuft seit dem Umzug auf gamehost, Rezept
# docker/minecraft-server/gamehost). Ohne den Gast endet das Skript hier.
if ! $SSH "pct status $CTID" >/dev/null 2>&1; then
  echo "  LXC $CTID existiert nicht, Minecraft-Teil uebersprungen"
  echo "== fertig ($ZIEL, ohne Minecraft) =="
  exit 0
fi
$SSH "pct exec $CTID -- mkdir -p /opt/mc/data /opt/mc/velocity /opt/mc/nanolimbo"
# RCON-pw erhalten oder neu erzeugen, dann in die compose injizieren (Platzhalter -> echt)
$SSH "pct exec $CTID -- bash -c '
  test -f /opt/mc/.rcon || { printf \"RCONPW=%s\n\" \"\$(openssl rand -hex 12)\" > /opt/mc/.rcon; chmod 600 /opt/mc/.rcon; }
  . /opt/mc/.rcon'"
# NIE ueberschrieben, weil zur Laufzeit erzeugt und geteilt: forwarding.secret (Velocity<->Limbo<->Paper),
# gate/connect.json (Minekube-Token), .rcon, die Jars. Nur die Quell-Configs gehen aus dem Repo raus.
$SSH "cat > /tmp/velocity.toml" < "$HERE/mc-server/velocity/velocity.toml"
$SSH "pct push $CTID /tmp/velocity.toml /opt/mc/velocity/velocity.toml"
$SSH "cat > /tmp/nanolimbo-settings.yml" < "$HERE/mc-server/nanolimbo/settings.yml"
$SSH "pct push $CTID /tmp/nanolimbo-settings.yml /opt/mc/nanolimbo/settings.yml"
$SSH "cat > /tmp/mc-compose.yml" < "$HERE/mc-server/docker-compose.velocity.yml"
$SSH "pct push $CTID /tmp/mc-compose.yml /opt/mc/docker-compose.yml"
$SSH "pct exec $CTID -- bash -c '. /opt/mc/.rcon; sed -i \"s/__RCONPW__/\$RCONPW/\" /opt/mc/docker-compose.yml'"
echo "  Velocity+NanoLimbo-Config + compose deployt (RCON-pw injiziert; forwarding.secret/connect.json unangetastet)"
echo "  Wirksam wird die Proxyschicht erst beim naechsten Neustart:"
echo "    pct exec $CTID -- bash -c 'cd /opt/mc && docker compose up -d velocity nanolimbo'"

echo "== fertig. Start via Arbiter:  ssh …root@192.0.2.10  python3 /opt/game-arbiter/arbiter.py --live --start-mc =="
