#!/usr/bin/env python3
"""spielstand-chat-reset: Rollback aus dem Spiel heraus, per Chat (seit 2026-12-08).

Anlass: am 2026-12-07 kostete ein Hand-Rollback zwei Spielern den Inventarstand eines Abends.
Wunsch: die Spieler setzen die Welt selbst zurueck, ohne jemanden zu fragen.

  Spieler schreibt im Chat     !reset
  Antwort im Chat              "Stand von 19:39 (vor 12 min). Alle 3 Verbundenen binnen 120 s: !reset ja"
  JEDER Verbundene schreibt    !reset ja   (der Ausloeser zaehlt mit seinem !reset schon als ja)
  dann                          spielstand-verlauf --zurueckspielen <spiel> <id> --laufend --starten --live
                                (Ansage 60 s und 10 s vorher, Stopp, zwei Sicherheitsstaende, Pruefung,
                                Dateien ersetzen, Neustart; Welt UND SSC-Charaktere aus EINEM Stand)

Welcher Stand: der juengste, der mindestens `mindestalter_s` (300) alt ist, ohne vor-rollback-Staende.
Mit dem 5-min-Takt des Verlaufs liegt er 5 bis 15 min zurueck. Gibt es in dieser Sitzung noch keinen,
ist es der Stand, mit dem sie begann (kalt nach der letzten, oder nach-rollback). Ein Serverneustart ist immer dabei,
Dateien lassen sich im laufenden Spiel nicht tauschen; die Spieler sind etwa zwei Minuten draussen.

Wer darf ausloesen: nur Namen aus `berechtigt` in /etc/spielstand-verlauf/chat-reset.json
(Entscheid 2026-12-08: die drei aktuellen Spieler, auf allen Instanzen). Bestaetigen (`!reset ja`)
darf jeder Verbundene, denn alle muessen es: die Zahl der Verbundenen kommt vom Arbiter (tcp-conn-Probe,
eine Verbindung je Spieler), und erst wenn so viele verschiedene Namen ja gesagt haben, geht es los. Auf Instanzen mit SSC wird zusaetzlich
die SteamID geprueft (Ordner SSC/<steamid>/<Name>.plr muss zu einer `steamids` passen): ein
Chat-Name ist frei waehlbar, der Ordner nicht. Auf 7777/7778 (Charaktere beim Spieler) traegt nur
der Name plus Bestaetigung plus Tageslimit; das steht so in der Doku.

Grenzen (Owner 2026-12-08, zweite Fassung): EIN Rollback je Spieler und Kalendertag, ueber alle
Instanzen. Ist ein zweiter noetig, muss ein anderer Spieler `!reset` schreiben und gibt damit sein
Tageslimit her. Waehrend ein Rollback laeuft, werden weitere Befehle fuer dieses Spiel abgewiesen.

Quelle ist das Journal der Spiel-Units (`journalctl -f -o json`): tModLoader schreibt jede
Chatzeile als `<Name> text` und jeden Beitritt als `<steamid> has joined.` auf stdout, Factorio
(seit 2026-12-22, `verlauf.chat: factorio`) als `<Datum> <Zeit> [CHAT] Name: text`. Factorio hat
keine serverseitigen Charaktere ausserhalb der Welt: dort tragen Name, Bestaetigung und Tageslimit.
Zomboid (seit 2026-12-26) laeuft in tmux: sein Chat kommt nicht aus dem Journal, sondern aus der
juengsten Datei zu `verlauf.chat_datei` (DateiFolger, ein Thread je Spiel).
Antworten gehen ueber arbiter.ankuendigen (Konsolen-Pipe `say`), deshalb nur ASCII ohne Umlaute.

Nur Spiele mit `verlauf`-Block in der Registry; die Unit laeuft als root auf gamehost.
Aufruf: spielstand-chat-reset [--einmal <json-zeile>]  (eine Journalzeile verarbeiten)
⚠️ --einmal ist KEINE harmlose Probe mehr: ist laut Probe nur einer verbunden (auch bei gestopptem
Server, dann 0 -> 1), startet ein !reset sofort den echten Rollback. Proben nur ueber tests/.
"""
import datetime, glob, json, os, re, subprocess, sys, threading, time

BASE = os.environ.get("ARBITER_BASE", "/opt/game-arbiter")
ARBITER_PY = os.environ.get("ARBITER_PY", BASE + "/arbiter.py")
VERLAUF = os.environ.get("VERLAUF_BIN", "/usr/local/sbin/spielstand-verlauf")
KONFIG = os.environ.get("CHAT_RESET_KONFIG", "/etc/spielstand-verlauf/chat-reset.json")
ZUSTAND = os.environ.get("CHAT_RESET_ZUSTAND", "/var/lib/spielstand-verlauf/chat-reset.json")
TEXTFILE = os.environ.get("VERLAUF_TEXTFILE", "/var/lib/prometheus/node-exporter")

CHAT_MUSTER = {
    "tmodloader": re.compile(r"^<([^>]{1,40})> (.*)$"),
    "factorio": re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \[CHAT\] ([^\s:<>]{1,40}): (.*)$"),
    "zomboid": re.compile(r"^\[[^\]]*\]\[info\] Got message:ChatMessage\{chat=[^,]*, "
                          r"author='([^']{1,40})', text='(.*)'\}\.?$"),
}
CHAT_RE = CHAT_MUSTER["tmodloader"]
JOIN_RE = re.compile(r"^(\d{17}) has (joined|left)\.?$")
BEFEHL_RE = re.compile(r"^!reset(?:\s+(ja|nein))?\s*$", re.I)

arb = None
KONF = {"berechtigt": [], "steamids": [], "spieler_limit": 1, "mindestalter_s": 300, "bestaetigung_s": 120}
offen = {}        # spiel -> {"name", "stand", "bis", "ja": set(namen), "noetig": verbundene}
laeuft = set()    # spiele mit laufendem Rollback
sperre = threading.Lock()


def log(msg):
    print("[chat-reset %s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def lade_arbiter(pfad=None):
    import importlib.util
    global arb
    spec = importlib.util.spec_from_file_location("arbiter_mod", pfad or ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    arb = m
    return m


def konfig_laden():
    try:
        with open(KONFIG) as fh:
            KONF.update(json.load(fh))
    except FileNotFoundError:
        log("keine Konfiguration %s: niemand ist berechtigt" % KONFIG)
    return KONF


def spiele_je_unit():
    """service-Name -> Spiel, nur Spiele mit verlauf-Block, deren Chat im Journal steht."""
    return {g["service"] + ".service": g for g in arb.GAMES
            if isinstance(g.get("verlauf"), dict) and g.get("service")
            and not g["verlauf"].get("chat_datei")}


def spiele_mit_datei():
    """Spiele, deren Chat in einer Logdatei steht (verlauf.chat_datei, Muster relativ zu
    save.parent). Zomboid laeuft in tmux, sein Chat landet nie im Journal."""
    return [g for g in arb.GAMES if isinstance(g.get("verlauf"), dict) and g["verlauf"].get("chat_datei")]


# --------------------------------------------------------------------------- Berechtigung

def steamids_zu_name(g, name):
    """Auf SSC-Instanzen: alle SteamIDs mit Ordner SSC/<steamid>/<Name>.plr."""
    cdir = g["verlauf"].get("charaktere")
    if not cdir:
        return []
    wurzel = os.path.join(g["save"]["parent"], cdir)
    try:
        return sorted(sid for sid in os.listdir(wurzel)
                      if os.path.isfile(os.path.join(wurzel, sid, name + ".plr")))
    except OSError:
        return []


def berechtigt(g, name):
    if name not in (KONF.get("berechtigt") or []):
        return False
    if g["verlauf"].get("charaktere") and KONF.get("steamids"):
        # ALLE Ordner mit diesem Namen muessen berechtigt sein. Vorher reichte irgendeiner:
        # der des echten Spielers existiert immer, und ein Fremder mit demselben
        # Charakternamen bestand die Pruefung.
        sids = steamids_zu_name(g, name)
        if not sids or any(sid not in KONF["steamids"] for sid in sids):
            log("[%s] %s: SSC-Ordner passt nicht zu den berechtigten SteamIDs (%s)" % (g["name"], name, sids))
            return False
    return True


# --------------------------------------------------------------------------- Tageslimit

def zustand_lesen():
    try:
        with open(ZUSTAND) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def zustand_schreiben(z):
    os.makedirs(os.path.dirname(ZUSTAND), exist_ok=True)
    tmp = ZUSTAND + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(z, fh)
    os.replace(tmp, ZUSTAND)


def heute_gezaehlt(name, jetzt=None):
    """Rollbacks, die <name> heute ausgeloest hat (ueber alle Spiele)."""
    tag = datetime.date.fromtimestamp(jetzt or time.time()).isoformat()
    return [t for t in zustand_lesen().get("spieler", {}).get(name, [])
            if datetime.date.fromtimestamp(t).isoformat() == tag]


def zaehlen(name, jetzt=None):
    z = zustand_lesen()
    sp = z.setdefault("spieler", {})
    sp.setdefault(name, []).append(jetzt or time.time())
    sp[name] = sp[name][-50:]
    zustand_schreiben(z)


def zurueckgeben(name, zeitpunkt):
    """Einen gezaehlten Rollback wieder austragen (gescheitert)."""
    z = zustand_lesen()
    liste = z.get("spieler", {}).get(name, [])
    if zeitpunkt in liste:
        liste.remove(zeitpunkt)
        zustand_schreiben(z)


def _label(wert):
    """Prometheus-Label: Backslash, Anfuehrungszeichen und Zeilenumbruch maskiert (Chat-Namen
    sind frei waehlbar, ein \" zerbrach sonst die ganze Datei)."""
    return str(wert).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def verbundene(g):
    """Zahl der Spieler im Spiel laut Arbiter-Probe; mindestens 1, denn einer hat gerade geschrieben.

    None, wenn die Probe scheitert (-1 oder Ausnahme). Vorher wurde daraus 1, und ein
    !reset lief bei drei Verbundenen ohne die Bestaetigung der anderen."""
    try:
        n = arb.game_players(g)
    except Exception:
        return None
    if n is None or int(n) < 0:
        return None
    return max(int(n), 1)


# --------------------------------------------------------------------------- Staende

def staende_liste(spiel, welt):
    cmd = [VERLAUF, "--liste", spiel] + (["--welt", welt] if welt else [])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise RuntimeError("--liste nach 120 s ohne Antwort")
    if r.returncode != 0:
        raise RuntimeError("--liste rc=%d %s" % (r.returncode, (r.stderr or r.stdout)[-200:]))
    try:
        return json.loads(r.stdout).get("staende", [])
    except ValueError:
        raise RuntimeError("--liste lieferte kein JSON: %r" % r.stdout[:120])


def stand_waehlen(staende, jetzt=None):
    """Juengster Stand, der mindestens mindestalter_s alt ist; vor-rollback zaehlt nicht.

    Staende aus einem verworfenen Zweig zaehlen auch nicht: liegt ein Stand zwischen dem
    Ziel eines Rollbacks und dessen vor-rollback-Stand, ist er die Zukunft, die der Rollback
    weggeworfen hat. Ein zweites !reset sprang sonst dorthin zurueck statt weiter zurueck.
    Das Ziel selbst ist der heutige Stand und zaehlt ebenfalls nicht."""
    jetzt = jetzt or time.time()
    zeit_je_id = {}
    for s in staende:
        for k in ("id", "voll"):
            if s.get(k):
                zeit_je_id[s[k][:8]] = _zeit(s["zeit"])
    verworfen = []
    for s in staende:
        if s.get("art") == "vor-rollback" and s.get("auf"):
            # aufzeit, wenn das Ziel schon wegrotiert ist (sonst fiel der Bereich weg und der
            # verworfene Zweig wurde wieder waehlbar)
            von = zeit_je_id.get(s["auf"][:8])
            if von is None and str(s.get("aufzeit") or "").isdigit():
                von = float(s["aufzeit"])
            bis = _zeit(s["zeit"])
            if von is not None and bis is not None:
                verworfen.append((von, bis))
    kand = []
    for s in staende:
        if s.get("art") == "vor-rollback":
            continue
        t = _zeit(s["zeit"])
        if t is None or any(von <= t <= bis for von, bis in verworfen):
            continue
        if jetzt - t >= KONF["mindestalter_s"]:
            kand.append((t, s))
    if not kand:
        return None
    t, s = max(kand, key=lambda x: x[0])
    s = dict(s)
    s["_t"] = t
    return s


def _zeit(iso):
    """restic schreibt Nanosekunden (9 Stellen), fromisoformat nimmt die nicht: Bruchteil weg,
    Zeitzone bleibt."""
    try:
        return datetime.datetime.fromisoformat(re.sub(r"\.\d+", "", iso)).timestamp()
    except ValueError:
        return None


def ansage(g, text):
    ok = arb.ankuendigen(g, text)
    if not ok:
        log("[%s] Ansage nicht abgesetzt: %s" % (g["name"], text))
    return ok


# --------------------------------------------------------------------------- Befehle

def befehl(g, name, arg, jetzt=None):
    """Einen !reset-Befehl von <name> auf Spiel g verarbeiten. Rueckgabe: Text der Antwort."""
    jetzt = jetzt or time.time()
    spiel = g["name"]
    arg = (arg or "").lower()
    if spiel in laeuft:
        if berechtigt(g, name) or offen.get(spiel):
            return ansage(g, "Ein Rollback laeuft gerade, bitte warten.")
        return None
    if arg == "ja":
        o = offen.get(spiel)
        if not o or jetzt > o["bis"]:
            offen.pop(spiel, None)
            if not berechtigt(g, name):
                return None
            return ansage(g, "Nichts zum Bestaetigen. Erst !reset, dann alle binnen %d s !reset ja." % KONF["bestaetigung_s"])
        o["ja"].add(name)
        n = verbundene(g)
        if n is None:
            return ansage(g, "Spielerzahl gerade nicht messbar, bitte gleich nochmal !reset ja.")
        o["noetig"] = n
        if len(o["ja"]) >= o["noetig"]:
            offen.pop(spiel, None)
            return rollback_starten(g, o["stand"], o["name"], jetzt)
        return ansage(g, "%d von %d bestaetigt, es fehlen noch %d: !reset ja"
                      % (len(o["ja"]), o["noetig"], o["noetig"] - len(o["ja"])))
    if not berechtigt(g, name):
        log("[%s] %s nicht berechtigt (%r)" % (spiel, name, arg))
        return None                      # bewusst stumm: kein Hinweis fuer Fremde
    if arg == "nein":
        offen.pop(spiel, None)
        return ansage(g, "Rollback abgesagt.")
    # Vorschlag
    if len(heute_gezaehlt(name, jetzt)) >= KONF["spieler_limit"]:
        return ansage(g, "%s hat heute schon zurueckgesetzt. Ein anderer Spieler muss !reset schreiben." % name)
    welt, _alle = arb.world_info(spiel) if arb.game_multi_world(spiel) else (None, None)
    if arb.game_multi_world(spiel) and not welt:
        # ohne Weltfilter kaeme der juengste Stand IRGENDEINER Welt, und der Neustart danach
        # liefe in dieser statt der bespielten
        log("[%s] aktive Welt unbekannt, kein Vorschlag" % spiel)
        return ansage(g, "Aktive Welt gerade nicht lesbar, kein Rollback. Bitte gleich nochmal.")
    try:
        s = stand_waehlen(staende_liste(spiel, welt), jetzt)
    except RuntimeError as e:
        log("[%s] %s" % (spiel, e))
        return ansage(g, "Verlauf nicht lesbar, kein Rollback moeglich.")
    if not s:
        return ansage(g, "Kein Stand aelter als %d min vorhanden." % (KONF["mindestalter_s"] // 60))
    n = verbundene(g)
    if n is None:
        return ansage(g, "Spielerzahl gerade nicht messbar, kein Rollback. Bitte gleich nochmal.")
    offen[spiel] = {"name": name, "stand": s, "bis": jetzt + KONF["bestaetigung_s"], "ja": {name}, "noetig": n}
    alter = int((jetzt - s["_t"]) // 60)
    if n <= 1:
        offen.pop(spiel, None)
        return rollback_starten(g, s, name, jetzt)
    # ANSAGE_RE erlaubt 120 Zeichen; mit einem 20-Zeichen-Namen bleibt das darunter.
    return ansage(g, "Stand %s (vor %d min, %s): Welt und Inventare zurueck, Neustart. Alle %d binnen %d s: !reset ja (%s zaehlt)"
                  % (time.strftime("%H:%M", time.localtime(s["_t"])), alter, s["art"], n, KONF["bestaetigung_s"], name[:20]))


def rollback_starten(g, stand, name, jetzt):
    spiel = g["name"]
    laeuft.add(spiel)
    zaehlen(name, jetzt)
    stand = dict(stand, _ausloeser=name, _gezaehlt=jetzt)
    log("[%s] Rollback auf %s (%s) ausgeloest von %s" % (spiel, stand["id"], stand["zeit"][:19], name))
    ansage(g, "Rollback auf %s bestaetigt von %s. Ansage folgt." % (time.strftime("%H:%M", time.localtime(stand["_t"])), name))
    t = threading.Thread(target=_rollback_lauf, args=(g, stand), daemon=True)
    t.start()
    return t


def _rollback_lauf(g, stand):
    spiel = g["name"]
    rc = 1
    try:
        r = subprocess.run([VERLAUF, "--zurueckspielen", spiel, stand["id"], "--laufend", "--starten", "--live"],
                           capture_output=True, text=True, timeout=1200)
        rc = r.returncode
        for z in (r.stdout + r.stderr).strip().splitlines()[-6:]:
            log("[%s]   %s" % (spiel, z))
    except Exception as e:
        log("[%s] Rollback-Aufruf scheiterte: %s" % (spiel, e))
    finally:
        laeuft.discard(spiel)
        metrik(spiel, rc)
        log("[%s] Rollback rc=%d" % (spiel, rc))
        if rc != 0:
            # Ein gescheiterter Rollback kostet kein Tageslimit: sonst sitzt der Spieler auf
            # dem Fehlstand fest, bis ein anderer seines hergibt.
            if stand.get("_ausloeser"):
                zurueckgeben(stand["_ausloeser"], stand.get("_gezaehlt"))
            # rc 1 = sauber abgelehnt (Dateien werden erst nach vollstaendigem Bereitlegen
            # umbenannt); alles andere ist ein Abbruch von aussen, dann heilt der naechste Lauf.
            ansage(g, ("Rollback NICHT eingespielt (rc %d), Stand unveraendert, %s darf erneut."
                       if rc == 1 else "Rollback abgebrochen (rc %d), wird aufgeraeumt, %s darf erneut.")
                   % (rc, (stand.get("_ausloeser") or "")[:20]))


def metrik(spiel, rc):
    if not os.path.isdir(TEXTFILE):
        return
    p = os.path.join(TEXTFILE, "spielstand-chat-reset.prom")
    alt = {}
    try:
        for z in open(p):
            m = re.match(r'spielstand_chat_reset_letzter_rc\{spiel="([^"]+)"\} (\d+)', z)
            if m:
                alt[m.group(1)] = int(m.group(2))
    except OSError:
        pass
    alt[spiel] = rc
    zl = ["# HELP spielstand_chat_reset_letzter_rc Ergebnis des letzten Chat-Rollbacks (0 = eingespielt)",
          "# TYPE spielstand_chat_reset_letzter_rc gauge"]
    zl += ['spielstand_chat_reset_letzter_rc{spiel="%s"} %d' % (_label(s), v) for s, v in sorted(alt.items())]
    zl += ["# HELP spielstand_chat_reset_heute Chat-Rollbacks heute je ausloesendem Spieler", "# TYPE spielstand_chat_reset_heute gauge"]
    zl += ['spielstand_chat_reset_heute{spieler="%s"} %d' % (_label(n), len(heute_gezaehlt(n)))
           for n in sorted(zustand_lesen().get("spieler", {}))]
    tmp = p + ".tmp"
    with open(tmp, "w") as fh:
        fh.write("\n".join(zl) + "\n")
    os.replace(tmp, p)


# --------------------------------------------------------------------------- Journal

def zeile_verarbeiten(eintrag, je_unit, jetzt=None):
    """Eine Journalzeile (dict mit MESSAGE und _SYSTEMD_UNIT). Rueckgabe wie befehl() oder None."""
    g = je_unit.get(eintrag.get("_SYSTEMD_UNIT", ""))
    msg = eintrag.get("MESSAGE")
    if not g or not isinstance(msg, str):
        return None
    return text_verarbeiten(g, msg, jetzt)


def text_verarbeiten(g, msg, jetzt=None):
    """Eine Chatzeile von Spiel g (Journal oder Datei). Rueckgabe wie befehl() oder None."""
    muster = CHAT_MUSTER.get(g["verlauf"].get("chat") or "tmodloader")
    if muster is None:
        return None
    m = muster.match(msg.strip())
    if not m:
        return None
    name, text = m.group(1), m.group(2).strip()
    b = BEFEHL_RE.match(text)
    if not b:
        return None
    with sperre:
        return befehl(g, name, b.group(1), jetzt)


def folgen(je_unit):
    cmd = ["journalctl", "-f", "-n", "0", "-o", "json"]
    for u in je_unit:
        cmd += ["-u", u]
    log("folge %s" % ", ".join(sorted(je_unit)))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
    for zeile in p.stdout:
        try:
            e = json.loads(zeile)
        except ValueError:
            continue
        try:
            zeile_verarbeiten(e, je_unit)
        except Exception as ex:
            log("Fehler bei Zeile: %s" % ex)
    return p.wait()


class DateiFolger:
    """Folgt der juengsten Datei zu verlauf.chat_datei eines Spiels (wie tail -F).

    Zomboid legt bei jedem Serverstart eine neue Logs/<zeit>_chat.txt an und schiebt die alte in
    einen Unterordner. Eine Datei, die beim ersten Blick schon da ist, wird ab ihrem Ende gelesen
    (alte Zeilen sind erledigt); jede spaeter erscheinende von vorn. Wird eine Datei kuerzer,
    beginnt das Lesen dort neu. Eine halbe letzte Zeile wartet auf ihren Zeilenumbruch."""

    def __init__(self, g):
        self.g = g
        self.pfad = None
        self.pos = 0
        self.rest = b""
        self.erster = True

    def neueste(self):
        muster = os.path.join(self.g["save"]["parent"], self.g["verlauf"]["chat_datei"])
        treffer = [p for p in glob.glob(muster) if os.path.isfile(p)]
        return max(treffer, key=lambda p: (os.path.getmtime(p), p)) if treffer else None

    def schritt(self, jetzt=None):
        erster, self.erster = self.erster, False
        p = self.neueste()
        if not p:
            return []
        try:
            groesse = os.path.getsize(p)
        except OSError:
            return []
        if p != self.pfad:
            self.pfad, self.rest = p, b""
            self.pos = groesse if erster else 0
            log("[%s] folge %s ab Byte %d" % (self.g["name"], p, self.pos))
        if groesse < self.pos:
            self.pos, self.rest = 0, b""
        if groesse == self.pos:
            return []
        with open(p, "rb") as fh:
            fh.seek(self.pos)
            roh = fh.read(groesse - self.pos)
        self.pos += len(roh)
        *zeilen, self.rest = (self.rest + roh).split(b"\n")
        erg = []
        for z in zeilen:
            text = z.decode("utf-8", "replace").rstrip("\r")
            try:
                erg.append(text_verarbeiten(self.g, text, jetzt))
            except Exception as ex:
                log("[%s] Fehler bei Zeile: %s" % (self.g["name"], ex))
        return erg


def datei_folgen(g, takt=1.0):
    f = DateiFolger(g)
    while True:
        try:
            f.schritt()
        except Exception as ex:
            log("[%s] Datei-Folger: %s" % (g["name"], ex))
        time.sleep(takt)


def main(argv):
    lade_arbiter()
    konfig_laden()
    je_unit = spiele_je_unit()
    mit_datei = spiele_mit_datei()
    if not je_unit and not mit_datei:
        log("kein Spiel mit verlauf-Block, nichts zu tun")
        return 0
    if "--einmal" in argv:
        # Probe: Ansagen bleiben trocken (arb.DRY), der Vorschlag steht im Log.
        e = json.loads(argv[argv.index("--einmal") + 1])
        zeile_verarbeiten(e, je_unit)
        return 0
    # arbiter.py startet im Trockenlauf (DRY=True) und wuerde jede Ansage nur loggen.
    arb.DRY = False
    if not KONF.get("berechtigt"):
        log("WARNUNG: berechtigt ist leer, jeder Befehl wird ignoriert")
    for g in mit_datei:
        log("[%s] Chat aus Datei %s" % (g["name"], g["verlauf"]["chat_datei"]))
        threading.Thread(target=datei_folgen, args=(g,), daemon=True).start()
    if not je_unit:
        while True:
            time.sleep(3600)
    while True:
        rc = folgen(je_unit)
        log("journalctl endete (rc=%s), neu in 10 s" % rc)
        time.sleep(10)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
