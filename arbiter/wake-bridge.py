#!/usr/bin/env python3
"""wake-bridge, schlanker HTTP-Trigger fuer den Game-Arbiter (Node .18).

Erlaubt Discord-Bot / tardis-Button / CLI, on-demand Games zu wecken/schlafen zu legen,
OHNE SSH-Node-Zugang zu verteilen. Der eigentliche privilegierte Vorgang (pct/qm) bleibt im
Arbiter; die Bridge ruft nur 'arbiter.py --live --wake/--sleep <game>'.

Sicherheit:
  * Gebunden an die LAN-IP (default 192.0.2.10), NICHT 0.0.0.0 -> netcup/public kommt nicht ran.
  * Bearer-Token (Datei /opt/game-arbiter/wake.token, chmod 600). Ohne gueltigen Token -> 401.
  * Nur bekannte Games (arbiter --list-games) sind weckbar; alles andere -> 400.
  * Kein Shell-Injection: game-Name gegen die Registry validiert, subprocess ohne shell.

Endpunkte:
  POST /wake/<game>[?world=<id>]  Bearer <token>  -> Game wecken; world = Welt-Auswahl (multi_world).
                                         rc=3 = abgelehnt (belegte/reservierte Rolle hat Vorrang
                                         oder kein Speicher). Das fruehere ?force=1 gibt es NICHT
                                         mehr: wer spielt, wird nicht verdraengt (2026-08-23).
  POST /sleep/<game>  Bearer <token>  -> Game schlafen legen (RAM frei)
  POST /restart/<game>[?world=<id>]  Bearer <token>  -> Neustart, optional mit Welt-Wechsel
  POST /reservieren/<game> | /freigeben/<game>  Bearer <token>  -> Schutz an/aus: kein Auto-Off,
                                         keine Verdraengung. rc=3 = Spiel laeuft gerade nicht.
  POST /lab/start[?wartung=1] | /lab/stop | /lab/wartung?an=0|1  Bearer <token>  -> Windows-AD-Lab
                                         (nur dort, wo es die Rolle gibt: Node .18). wartung=1 =
                                         reserviert starten (kein Auto-Off, keine Verdraengung).
  POST /worlds/<game>/create  Bearer <token>, JSON {"id","label","vorlage"}  -> Welt in der Registry
                                         anlegen (Dateien entstehen lazy beim ersten Start); vorlage
                                         = {feld: wert} aus world_vorlage der Registry, rc 3 wenn ungueltig
  POST /worlds/<game>/delete  Bearer <OWNER-token>, JSON {"id"}  -> Welt loeschen (Arbiter schuetzt
                                         aktive/letzte Welt, macht vorher einen Abschieds-Snapshot)
  POST /snapshot/<game>[?world=<id>]  Bearer <token>  -> Welt-Snapshot jetzt (manuell/, 3 je Welt und Tag)
  POST /restore/<game>   Bearer <token>, JSON {"file"}  -> Snapshot zurueckspielen (nur bei
                                         gestopptem Spiel, rc=4 sonst; prerestore-Sicherung vorher)
  POST /snapshots/<game>/delete  Bearer <OWNER-token>, JSON {"file"}  -> Snapshot-Datei loeschen
  POST /upload/<game>?world=<id>  Bearer <token>, Rumpf = Archiv (.tar.gz/.zip, Content-Length
                                         Pflicht, hoechstens UPLOAD_MAX_MB) -> Arbiter prueft und packt
                                         neu nach hochgeladen/; eingespielt wird danach ueber /restore.
                                         rc 8 = Archiv abgelehnt (Grund in "fehler"), 6 = Tageslimit
  POST /update/<game>  Bearer <OWNER-token>  -> 'spiel-aktualisieren <game> --live' im Hintergrund
                                         (eigene systemd-Unit, ueberlebt einen Bridge-Neustart).
                                         202 gestartet, 403 kein Owner, 409 kein automatischer Weg
                                         oder laeuft schon. Spieler, Wartung, Sicherung, Probestart
                                         regelt das Werkzeug selbst.
  POST /zurueck/<game> {"stand"} | /halt-loesen/<game> | /welt-hochziehen/<game> {"world"}
                                         Bearer <OWNER-token> -> spiel-aktualisieren im Hintergrund
                                         wie /update (dieselbe Unit, dasselbe Protokoll)
  POST /welt-stand/<game> {"world","stand"}  Bearer <OWNER-token> -> Welt auf einen aufgehobenen
                                         Stand festlegen, "leitstand" hebt auf (gilt ab Start)
  GET  /verlauf/<game>[?world=<id>]   -> Staende aus spielstand-verlauf (ein Stand je Autosave,
                                         neueste zuerst) plus Zustand des letzten Rollbacks
                                         (kein Token, read-only wie /snapshots)
  POST /verlauf/<game>/zurueck  Bearer <token>, JSON {"stand", "nur_charaktere"}  -> Rollback
                                         auf einen Verlauf-Stand im Hintergrund (eigene Unit je
                                         Spiel, --laufend: Ansage 60 s, Stopp, Einspielen, Start).
                                         202 gestartet, 409 Stand fehlt oder es laeuft schon ein
                                         Rollback/Update. Gleicher Weg wie der Chat-Befehl !reset.
  GET  /updates                       -> je Spiel: Weg, installiert, aktuell (game-version-watcher
                                         auf host, versionen.json), letzter Update-Lauf samt
                                         Logende (kein Token, read-only)
  GET  /status                        -> live status.json (kein Token noetig, read-only)
  GET  /worlds/<game>                 -> Welt-Registry eines Games (kein Token, read-only, live)
  GET  /snapshots/<game>              -> Snapshot-Liste (nightly+manual; kein Token, read-only)
  GET  /ready/<game>                  -> Readiness-Snapshot fuers Discord-Ladebalken-Polling
                                         (lxc_running/service_active/reachable/players; kein Token, read-only)

Env: WAKE_BIND (default 192.0.2.10), WAKE_PORT (default 8129), ARBITER (default /opt/game-arbiter/arbiter.py).
"""
import hmac, json, os, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

WORLD_ID_RE = re.compile(r"^[a-z0-9-]{3,24}$")
# Snapshot-Dateien wie von --list-snapshots geliefert (relativ zu /var/backups/game-saves);
# strengere Pruefung (Existenz, Game-Zuordnung) macht der Arbiter selbst.
SNAP_FILE_RE = re.compile(r"^[a-z0-9][A-Za-z0-9._/-]{0,120}\.tar\.gz$")
# Hochgeladene Archive: root-eigener Eingang, nach jedem Aufruf wieder leer. Die Grenze hier
# ist die groesste je Spiel (Zomboid 2048 MB); die Grenze je Spiel setzt der Arbiter.
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/var/lib/game-arbiter/hochladen-eingang")
UPLOAD_MAX_MB = int(os.environ.get("UPLOAD_MAX_MB", "2048"))

BIND    = os.environ.get("WAKE_BIND", "192.0.2.10")
PORT    = int(os.environ.get("WAKE_PORT", "8129"))
ARBITER = os.environ.get("ARBITER", "/opt/game-arbiter/arbiter.py")
BASE    = os.path.dirname(ARBITER)
TOKEN_FILE  = BASE + "/wake.token"
OWNER_TOKEN_FILE = BASE + "/wake.owner.token"
WER_RE = re.compile(r"^[A-Za-z0-9_.:@-]{1,40}$")
STATUS_FILE = BASE + "/status.json"
UPDATE_TOOL = os.environ.get("UPDATE_TOOL", "/usr/local/sbin/spiel-aktualisieren")
UPDATE_DIR = os.environ.get("UPDATE_STATE_DIR", "/var/lib/spiel-update")
VERSIONEN_FILE = os.environ.get("VERSIONEN_FILE", BASE + "/versionen.json")
# Nur fuer die Tests: ohne systemd-run starten. Live laeuft das Update in einer eigenen
# Unit, sonst wuerde ein Neustart der Bridge (KillMode=control-group) es mitten im
# Entpacken abschiessen.
UPDATE_OHNE_SYSTEMD = os.environ.get("UPDATE_OHNE_SYSTEMD") == "1"
# Ein Lauf ohne Abschlussdatei gilt nach dieser Zeit als abgebrochen (Wirt neu gestartet).
UPDATE_MAX_S = 6 * 3600
VERLAUF_BIN = os.environ.get("VERLAUF_BIN", "/usr/local/sbin/spielstand-verlauf")
ROLLBACK_DIR = os.environ.get("ROLLBACK_STATE_DIR", "/var/lib/spielstand-rollback")
VERLAUF_ID_RE = re.compile(r"^[0-9a-f]{8,64}$")
# Ein Rollback: 60 s Ansage, Stopp, zwei Sicherheitsstaende, Einspielen, Start (Zomboid ~7 GB).
ROLLBACK_MAX_S = 2 * 3600
_update_sperre = threading.Lock()
_UPDATE_SKRIPT = ('d="$1"; g="$2"; t="$3"; shift 3; "$t" "$g" "$@" --live > "$d/$g.log" 2>&1; '
                  'echo $? > "$d/$g.rc"')
# Was ueber denselben Hintergrundweg laufen darf (eine Unit je Spiel, ein Protokoll):
# Einspielen, Zuruecknehmen, Halt loesen, festgelegte Welt hochziehen.
STAND_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
# Ein Start kann zuerst einen Programmstand einspielen (Stand je Welt, Zomboid ~7 GB).
# subprocess.run bricht bei Ablauf den Arbiter ab, mitten im Kopieren: deshalb lang.
START_TIMEOUT_S = 1900


def _json_datei(pfad):
    try:
        with open(pfad) as f: return json.load(f)
    except Exception: return None


def update_wege():
    """[{name, weg, automatisch, installiert, hinweis}] aus 'spiel-aktualisieren --nur-pruefen
    --json'. Dieselbe Auswahl, die das Werkzeug selbst trifft: eine zweite Liste hier wuerde
    einen Knopf anbieten, den das Werkzeug dann ablehnt."""
    try:
        out = subprocess.check_output([UPDATE_TOOL, "--nur-pruefen", "--json"], timeout=20, text=True)
        return json.loads(out)
    except Exception:
        return []


def update_lauf(game):
    """Zustand des letzten Laufs: laeuft, start, wer, rc, ende, log (Ende)."""
    return _hintergrund_lauf(UPDATE_DIR, game, "spiel-update-", UPDATE_MAX_S)


def rollback_lauf(game):
    """Zustand des letzten Rollbacks aus dem Dashboard, Form wie update_lauf."""
    return _hintergrund_lauf(ROLLBACK_DIR, game, "spielstand-rollback-", ROLLBACK_MAX_S)


def _hintergrund_lauf(verz, game, unit, max_s):
    start = _json_datei(os.path.join(verz, game + ".start"))
    if not start:
        return None
    rc_pfad = os.path.join(verz, game + ".rc")
    rc, ende = None, None
    try:
        with open(rc_pfad) as f: rc = int(f.read().strip() or "1")
        ende = os.path.getmtime(rc_pfad)
    except (OSError, ValueError):
        pass
    laeuft = rc is None and time.time() - float(start.get("start") or 0) < max_s
    if laeuft and not UPDATE_OHNE_SYSTEMD:
        laeuft = subprocess.call(["systemctl", "is-active", "--quiet", unit + game]) == 0
    try:
        with open(os.path.join(verz, game + ".log"), errors="replace") as f:
            log = f.read().splitlines()[-14:]
    except OSError:
        log = []
    erg = {"laeuft": laeuft, "start": start.get("start"), "wer": start.get("wer"),
           "rc": rc, "ende": ende, "abgebrochen": rc is None and not laeuft, "log": log}
    for k in ("stand", "nur_charaktere"):
        if k in start:
            erg[k] = start[k]
    return erg


def updates_uebersicht():
    versionen = _json_datei(VERSIONEN_FILE) or {}
    gemessen = versionen.get("spiele") or {}
    spiele = []
    for w in update_wege():
        v = gemessen.get(w["name"]) or {}
        installiert = w.get("installiert") or v.get("installiert")
        aktuell = v.get("aktuell")
        if not installiert or not aktuell:
            hinterher = v.get("hinterher")
        elif installiert == v.get("installiert"):
            hinterher = v.get("hinterher")
        else:
            hinterher = False if installiert == aktuell else None
        spiele.append(dict(w, installiert=installiert, aktuell=aktuell, hinterher=hinterher,
                           mods_hinterher=v.get("mods_hinterher") or [],
                           update=update_lauf(w["name"])))
    return {"gemessen": versionen.get("stand"), "spiele": spiele}


def update_starten(game, wer, argumente=()):
    """(http_code, antwort). Startet das Werkzeug abgekoppelt von der Bridge.
    argumente: leer = einspielen, sonst z.B. ("--zurueck", "<stand>")."""
    with _update_sperre:
        weg = next((w for w in update_wege() if w["name"] == game), None)
        if not weg or not weg.get("automatisch"):
            return 409, {"error": "kein automatischer Update-Weg",
                         "hinweis": (weg or {}).get("hinweis", "")}
        if argumente[:1] == ("--zurueck",) and argumente[1] not in {
                x.get("stand") for x in weg.get("staende") or []}:
            return 409, {"error": "Stand liegt nicht vor"}
        lauf = update_lauf(game)
        if lauf and lauf["laeuft"]:
            return 409, {"error": "laeuft bereits", "seit": lauf["start"]}
        rb = rollback_lauf(game)
        if rb and rb["laeuft"]:
            return 409, {"error": "laeuft bereits", "seit": rb["start"], "was": "rollback"}
        os.makedirs(UPDATE_DIR, exist_ok=True)
        try: os.unlink(os.path.join(UPDATE_DIR, game + ".rc"))
        except OSError: pass
        with open(os.path.join(UPDATE_DIR, game + ".start"), "w") as f:
            json.dump({"start": time.time(), "wer": wer}, f)
        befehl = ["bash", "-c", _UPDATE_SKRIPT, "_", UPDATE_DIR, game, UPDATE_TOOL, *argumente]
        if UPDATE_OHNE_SYSTEMD:
            subprocess.Popen(befehl, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            r = subprocess.run(["systemd-run", "--unit", "spiel-update-" + game, "--collect",
                                "--quiet", "--description", "Spiel-Update " + game, *befehl],
                               capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                return 500, {"error": "systemd-run: " + (r.stderr or r.stdout).strip()[-200:]}
        return 202, {"gestartet": game}

_ROLLBACK_SKRIPT = 'd="$1"; g="$2"; shift 2; "$@" > "$d/$g.log" 2>&1; echo $? > "$d/$g.rc"'


def verlauf_liste(game, welt=None):
    """Staende als dict {spiel, staende[neueste zuerst], hinweis}. Wirft bei Fehler."""
    cmd = [VERLAUF_BIN, "--liste", game] + (["--welt", welt] if welt else [])
    out = subprocess.check_output(cmd, timeout=120, text=True)
    return json.loads(out)


def rollback_starten(game, stand, nur_charaktere, wer):
    """(http_code, antwort). Startet spielstand-verlauf --zurueckspielen abgekoppelt.

    --laufend: ein laufender Server wird angesagt (60 s, 10 s), gestoppt und danach wieder
    gestartet, wie beim Chat-Befehl !reset. Ein Stand einer anderen als der aktiven Welt
    lehnt das Werkzeug bei laufendem Server selbst ab (rc 4)."""
    with _update_sperre:
        try:
            liste = verlauf_liste(game).get("staende") or []
        except Exception as e:
            return 502, {"error": "Verlauf nicht lesbar: %s" % str(e)[-160:]}
        treffer = next((x for x in liste if x.get("id") == stand
                        or str(x.get("voll") or "").startswith(stand)), None)
        if not treffer:
            return 409, {"error": "Stand liegt nicht vor"}
        for lauf in (rollback_lauf(game), update_lauf(game)):
            if lauf and lauf["laeuft"]:
                return 409, {"error": "laeuft bereits", "seit": lauf["start"]}
        os.makedirs(ROLLBACK_DIR, exist_ok=True)
        try: os.unlink(os.path.join(ROLLBACK_DIR, game + ".rc"))
        except OSError: pass
        with open(os.path.join(ROLLBACK_DIR, game + ".start"), "w") as f:
            json.dump({"start": time.time(), "wer": wer, "stand": treffer.get("id"),
                       "welt": treffer.get("welt"), "zeit": treffer.get("zeit"),
                       "nur_charaktere": bool(nur_charaktere)}, f)
        argumente = [VERLAUF_BIN, "--zurueckspielen", game, treffer["id"], "--laufend", "--live"]
        if nur_charaktere:
            argumente.append("--nur-charaktere")
        befehl = ["bash", "-c", _ROLLBACK_SKRIPT, "_", ROLLBACK_DIR, game, *argumente]
        if UPDATE_OHNE_SYSTEMD:
            subprocess.Popen(befehl, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            r = subprocess.run(["systemd-run", "--unit", "spielstand-rollback-" + game, "--collect",
                                "--quiet", "--description", "Spielstand-Rollback " + game, *befehl],
                               capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                return 500, {"error": "systemd-run: " + (r.stderr or r.stdout).strip()[-200:]}
        return 202, {"gestartet": game, "stand": treffer["id"]}


def load_token(pfad=None):
    try:
        with open(pfad or TOKEN_FILE) as f: return f.read().strip()
    except Exception: return None

def known_games():
    try:
        out = subprocess.check_output([sys.executable, ARBITER, "--list-games"], timeout=10, text=True)
        return [g["name"] for g in json.loads(out)]
    except Exception: return []

class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        try:
            self.send_response(code); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass   # Client weg (z.B. terraria-greeter, den der ausgeloeste Wake selbst stoppte) -> Antwort verpufft, ok
    def log_message(self, *a): pass   # kein Request-Spam ins journal
    def _rolle(self):
        """'owner', 'admin' oder None, je nach vorgelegtem Token."""
        h = self.headers.get("Authorization", "")
        owner_tok = load_token(OWNER_TOKEN_FILE)
        if owner_tok and hmac.compare_digest(h, "Bearer " + owner_tok):
            return "owner"
        tok = load_token()
        if tok and hmac.compare_digest(h, "Bearer " + tok):
            return "admin"
        return None
    def _authed(self):
        return self._rolle() is not None
    def _wer(self):
        """Wer die Aktion ausloest (X-Wer vom Dashboard), fuer audit.log und created_by.
        Nur Zeichen aus WER_RE, alles andere faellt auf 'bridge' zurueck."""
        w = (self.headers.get("X-Wer") or "").strip()
        return w if WER_RE.match(w) else "bridge"
    def _owner_flags(self):
        return ["--owner"] if self._rolle() == "owner" else []
    def do_GET(self):
        if self.path == "/updates":
            return self._send(200, updates_uebersicht())
        if self.path == "/status":
            try:
                with open(STATUS_FILE) as f: self._send(200, json.load(f))
            except Exception: self._send(200, {"status": "unknown"})
        elif self.path.startswith("/worlds/"):
            # Welt-Registry EINES Games (token-frei, read-only wie /status; live via
            # --list-worlds, damit frisch angelegte Welten sofort sichtbar sind).
            game = self.path[len("/worlds/"):].strip("/")
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            try:
                out = subprocess.check_output([sys.executable, ARBITER, "--list-worlds", game], timeout=10, text=True)
                self._send(200, json.loads(out))
            except Exception as e:
                self._send(200, {"game": game, "error": str(e)})
        elif self.path.startswith("/snapshots/"):
            # Snapshot-Liste EINES Games (token-frei, read-only wie /status/worlds).
            game = self.path[len("/snapshots/"):].strip("/")
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            try:
                out = subprocess.check_output([sys.executable, ARBITER, "--list-snapshots", game], timeout=15, text=True)
                self._send(200, json.loads(out))
            except Exception as e:
                self._send(200, {"game": game, "error": str(e), "snapshots": []})
        elif self.path.startswith("/verlauf/"):
            # Verlauf-Staende EINES Games (token-frei, read-only wie /snapshots).
            parsed = urlparse(self.path)
            game = parsed.path[len("/verlauf/"):].strip("/")
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            welt = parse_qs(parsed.query).get("world", [""])[0]
            if welt and not WORLD_ID_RE.match(welt):
                return self._send(400, {"error": "invalid world id"})
            try:
                daten = verlauf_liste(game, welt or None)
            except Exception as e:
                daten = {"spiel": game, "staende": [], "error": str(e)[-200:]}
            daten["rollback"] = rollback_lauf(game)
            self._send(200, daten)
        elif self.path.startswith("/ready/"):
            # Readiness-Probe EINES Games fuer den Discord-Ladebalken (token-frei, read-only wie
            # /status). Ruft 'arbiter.py --probe <game>' (rein lesend, VOR flock) -> Start-Phasen
            # lxc_running/service_active/reachable + Spielerzahl. Nur bekannte Games (kein Injection).
            game = self.path[len("/ready/"):].strip("/")
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            try:
                out = subprocess.check_output([sys.executable, ARBITER, "--probe", game], timeout=25, text=True)
                self._send(200, json.loads(out))
            except Exception as e:
                self._send(200, {"game": game, "reachable": False, "error": str(e)})
        else:
            self._send(404, {"error": "not found"})
    def _run(self, label, *flags, timeout=180):
        try:
            r = subprocess.run([sys.executable, ARBITER, "--live", *flags],
                               capture_output=True, text=True, timeout=timeout)
            self._send(200, {"action": label, "rc": r.returncode, "log": (r.stdout or "").splitlines()[-6:]})
        except subprocess.TimeoutExpired:
            self._send(504, {"error": "arbiter timeout", "action": label})
    def _json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return None
    def _upload(self, game, world):
        """Rumpf in eine root-eigene Datei unter UPLOAD_DIR schreiben, dann den Arbiter
        pruefen lassen. Die Bridge selbst prueft nur Groesse und Laenge; was im Archiv
        steht, entscheidet allein cmd_upload_import (eine Stelle, mit Tests)."""
        import tempfile
        try:
            laenge = int(self.headers.get("Content-Length") or "-1")
        except ValueError:
            laenge = -1
        if laenge <= 0:
            return self._send(411, {"error": "Content-Length fehlt"})
        if laenge > UPLOAD_MAX_MB * 1024 * 1024:
            return self._send(413, {"error": "zu gross", "max_mb": UPLOAD_MAX_MB})
        os.makedirs(UPLOAD_DIR, mode=0o700, exist_ok=True)
        fd, pfad = tempfile.mkstemp(dir=UPLOAD_DIR, prefix="eingang-")
        try:
            rest = laenge
            with os.fdopen(fd, "wb") as f:
                while rest > 0:
                    stueck = self.rfile.read(min(rest, 1024 * 1024))
                    if not stueck:
                        return self._send(400, {"error": "Rumpf kuerzer als Content-Length"})
                    f.write(stueck); rest -= len(stueck)
            extra = ["--world", world] if world else []
            r = subprocess.run([sys.executable, ARBITER, "--live", "--upload-import", game, pfad,
                                *extra, "--wer", self._wer(), *self._owner_flags()],
                               capture_output=True, text=True, timeout=900)
            zeilen = (r.stdout or "").strip().splitlines()
            try:
                ergebnis = json.loads(zeilen[-1]) if zeilen else {}
            except ValueError:
                ergebnis = {}
            return self._send(200, dict(ergebnis, action="upload/" + game, rc=r.returncode,
                                        log=zeilen[-6:-1]))
        except subprocess.TimeoutExpired:
            return self._send(504, {"error": "arbiter timeout", "action": "upload/" + game})
        finally:
            try:
                os.remove(pfad)
            except OSError:
                pass

    def do_POST(self):
        parsed = urlparse(self.path)
        parts  = parsed.path.strip("/").split("/")
        if not self._authed():
            return self._send(401, {"error": "invalid or missing bearer token"})
        if len(parts) == 2 and parts[0] == "upload":
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            world = parse_qs(parsed.query).get("world", [""])[0]
            if world and not WORLD_ID_RE.match(world):
                return self._send(400, {"error": "invalid world id"})
            return self._upload(game, world)
        # Minecraft (on-demand-Rolle wie jedes Game): /mc/start | /mc/stop = --start-mc/--stop-mc
        # (= --wake/--sleep minecraft). Alternativ auch generisch via /wake/minecraft (minecraft ist
        # in --list-games). rc==3 = Konflikt (belegte Rolle hat Vorrang) -> Bot zeigt Erzwingen-Button.
        if len(parts) == 2 and parts[0] == "mc" and parts[1] in ("start", "stop"):
            return self._run("mc/" + parts[1], "--start-mc" if parts[1] == "start" else "--stop-mc")
        if len(parts) == 2 and parts[0] == "lab":
            if parts[1] == "start":
                wartung = parse_qs(parsed.query).get("wartung", ["0"])[0].lower() in ("1", "true", "yes")
                extra = ["--reserve"] if wartung else []
                return self._run("lab/start", "--start-lab", *extra, timeout=300)
            if parts[1] == "stop":
                return self._run("lab/stop", "--stop-lab", timeout=300)
            if parts[1] == "wartung":
                an = parse_qs(parsed.query).get("an", ["1"])[0].lower() in ("1", "true", "yes")
                # --reserve-lab schuetzt das Lab (kein Auto-Off, keine Verdraengung),
                # --release gibt es wieder frei. Beide starten und stoppen NICHTS.
                return self._run("lab/wartung", "--reserve-lab" if an else "--release")
        # Welt anlegen: /worlds/<game>/create, Body JSON {"id": "...", "label": "..."}
        if len(parts) == 3 and parts[0] == "worlds" and parts[2] == "create":
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            body = self._json_body()
            if body is None:
                return self._send(400, {"error": "invalid json body"})
            wid = str(body.get("id") or "").strip()
            if not WORLD_ID_RE.match(wid):
                return self._send(400, {"error": "invalid world id (a-z0-9-, 3-24)"})
            label = str(body.get("label") or "").strip()[:40]
            extra = ["--world-label", label] if label else []
            # Vorlage (Seed, Groesse, Schwierigkeit): welche Felder und Werte gelten, prueft
            # allein der Arbiter gegen die Registry. Hier nur Form und Groesse.
            vorlage = body.get("vorlage")
            if vorlage:
                if not isinstance(vorlage, dict) or len(vorlage) > 8:
                    return self._send(400, {"error": "invalid vorlage"})
                roh = json.dumps(vorlage, ensure_ascii=False)
                if len(roh) > 600:
                    return self._send(400, {"error": "invalid vorlage"})
                extra += ["--vorlage", roh]
            extra += ["--wer", self._wer()] + self._owner_flags()
            return self._run("worlds/%s/create" % game, "--create-world", game, wid, *extra)
        # Welt loeschen: /worlds/<game>/delete, Body JSON {"id"}, Arbiter schuetzt aktive/letzte
        # Welt (rc=4) und legt vorher einen 'deleted-'-Abschieds-Snapshot an.
        if len(parts) == 3 and parts[0] == "worlds" and parts[2] == "delete":
            if self._rolle() != "owner":
                return self._send(403, {"error": "Welten loescht nur der Owner"})
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            body = self._json_body()
            wid = str((body or {}).get("id") or "").strip()
            if not WORLD_ID_RE.match(wid):
                return self._send(400, {"error": "invalid world id (a-z0-9-, 3-24)"})
            return self._run("worlds/%s/delete" % game, "--delete-world", game, wid, "--owner",
                             "--wer", self._wer(), timeout=300)
        # Rollback auf einen Verlauf-Stand: /verlauf/<game>/zurueck {"stand", "nur_charaktere"}.
        # Admin-Token reicht wie bei /restore: vorher legt das Werkzeug zwei Sicherheitsstaende
        # an (Topf vor-einspielen + art=vor-rollback), der Schritt ist also umkehrbar.
        if len(parts) == 3 and parts[0] == "verlauf" and parts[2] == "zurueck":
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            body = self._json_body() or {}
            stand = str(body.get("stand") or "").strip()
            if not VERLAUF_ID_RE.match(stand):
                return self._send(400, {"error": "invalid stand"})
            code, antwort = rollback_starten(game, stand, body.get("nur_charaktere") is True,
                                             self._wer())
            return self._send(code, antwort)
        # Snapshot jetzt: /snapshot/<game>[?world=<id>] -> manuell/<game>/<welt>-<ts>.tar.gz
        if len(parts) == 2 and parts[0] == "snapshot":
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            world = parse_qs(parsed.query).get("world", [""])[0]
            extra = []
            if world:
                if not WORLD_ID_RE.match(world):
                    return self._send(400, {"error": "invalid world id (a-z0-9-, 3-24)"})
                extra = ["--world", world]
            extra += ["--wer", self._wer()] + self._owner_flags()
            return self._run("snapshot/" + game, "--snapshot", game, *extra, timeout=600)
        # Restore: /restore/<game>, Body JSON {"file"}, nur bei gestopptem Spiel (rc=4 sonst).
        if len(parts) == 2 and parts[0] == "restore":
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            body = self._json_body()
            fn = str((body or {}).get("file") or "").strip()
            if ".." in fn or not SNAP_FILE_RE.match(fn):
                return self._send(400, {"error": "invalid snapshot file"})
            # ?laufend=1: auch bei laufendem Server, mit Ansage im Spiel (60 s + 10 s).
            laufend = parse_qs(parsed.query).get("laufend", ["0"])[0] in ("1", "true", "yes")
            extra = ["--laufend"] if laufend else []
            return self._run("restore/" + game, "--restore", game, fn, "--wer", self._wer(), *extra,
                             timeout=600)
        # Snapshot loeschen: /snapshots/<game>/delete, Body JSON {"file"}
        if len(parts) == 3 and parts[0] == "snapshots" and parts[2] == "delete":
            if self._rolle() != "owner":
                return self._send(403, {"error": "Sicherungen loescht nur der Owner"})
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            body = self._json_body()
            fn = str((body or {}).get("file") or "").strip()
            if ".." in fn or not SNAP_FILE_RE.match(fn):
                return self._send(400, {"error": "invalid snapshot file"})
            return self._run("snapshots/%s/delete" % game, "--delete-snapshot", game, fn, "--owner",
                             "--wer", self._wer())
        # Games: /wake/<game>[?world=..] | /sleep/<game> | /restart/<game>[?world=..]
        if len(parts) == 2 and parts[0] in ("wake", "sleep", "restart"):
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            flag  = {"wake": "--wake", "sleep": "--sleep", "restart": "--restart-game"}[parts[0]]
            extra = []
            world = parse_qs(parsed.query).get("world", [""])[0]
            if world and parts[0] in ("wake", "restart"):
                if not WORLD_ID_RE.match(world):
                    return self._send(400, {"error": "invalid world id (a-z0-9-, 3-24)"})
                extra += ["--world", world]
            return self._run(parts[0] + "/" + game, flag, game, *extra,
                             timeout=START_TIMEOUT_S if parts[0] != "sleep" else 180)
        if len(parts) == 2 and parts[0] in ("zurueck", "halt-loesen", "welt-stand", "welt-hochziehen"):
            if self._rolle() != "owner":
                return self._send(403, {"error": "Programmstaende aendert nur der Owner"})
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            body = self._json_body() or {}
            stand = str(body.get("stand") or "").strip()
            welt = str(body.get("world") or "").strip()
            if parts[0] in ("welt-stand", "welt-hochziehen") and not WORLD_ID_RE.match(welt):
                return self._send(400, {"error": "invalid world id (a-z0-9-, 3-24)"})
            if parts[0] in ("zurueck", "welt-stand") and not STAND_RE.match(stand):
                return self._send(400, {"error": "invalid stand"})
            if parts[0] == "welt-stand":
                return self._run("welt-stand/" + game, "--welt-stand", game, welt, stand,
                                 "--wer", self._wer())
            argumente = {"zurueck": ("--zurueck", stand), "halt-loesen": ("--freigeben",),
                         "welt-hochziehen": ("--welt-hochziehen", welt)}[parts[0]]
            code, antwort = update_starten(game, self._wer(), argumente)
            return self._send(code, antwort)
        if len(parts) == 2 and parts[0] == "update":
            if self._rolle() != "owner":
                return self._send(403, {"error": "Updates startet nur der Owner"})
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            code, antwort = update_starten(game, self._wer())
            return self._send(code, antwort)
        # Reservierung an/aus: /reservieren/<game> | /freigeben/<game>. Ein reserviertes Spiel
        # geht nicht von selbst aus und wird nicht verdraengt, im Windows-Lab heisst dasselbe
        # 'Wartungsmodus'. rc=3 = das Spiel wird gerade gar nicht verwaltet (laeuft nicht).
        if len(parts) == 2 and parts[0] in ("reservieren", "freigeben"):
            game = parts[1]
            if game not in known_games():
                return self._send(400, {"error": "unknown game", "known": known_games()})
            flag = "--reservieren" if parts[0] == "reservieren" else "--freigeben"
            return self._run(parts[0] + "/" + game, flag, game)
        return self._send(404, {"error": "use /wake/<game>, /sleep/<game>, /restart/<game>, "
                                         "/reservieren/<game>, /freigeben/<game>, "
                                         "/worlds/<game>/create, /mc/start, /mc/stop"})

def main():
    if not load_token():
        print("WARN: kein %s -> alle wake/sleep-Requests werden 401 abgelehnt (Token anlegen!)" % TOKEN_FILE, file=sys.stderr)
    srv = ThreadingHTTPServer((BIND, PORT), H)
    print("wake-bridge: http://%s:%d  (games: %s)" % (BIND, PORT, known_games()), flush=True)
    srv.serve_forever()

if __name__ == "__main__":
    main()
