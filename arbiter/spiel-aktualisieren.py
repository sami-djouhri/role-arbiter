#!/usr/bin/env python3
"""spiel-aktualisieren - bringt einen Spielserver auf den aktuellen Stand, auf Knopfdruck.

Warum es das gibt
=================
Spiel-Clients aktualisieren sich ueber Steam von selbst, Server nicht. Ein Server, der
zurueckliegt, weist aktualisierte Clients ab, steht in der Serverliste aber weiter als
"online" da. Der Platzhalter eines schlafenden Spiels verstaerkt das noch: er haelt es
sichtbar, waehrend dahinter ein Stand liegt, in den niemand mehr hineinkommt.

Gemeldet wurde das laengst (game-version-watcher auf host, taeglich). Gefehlt hat der
Weg vom Melden zum Einspielen: am 2026-09-19 lagen Valheim und Zomboid seit vier Wochen
zurueck, obwohl der Waechter jeden Morgen Bescheid gab. Genau diese Luecke schliesst
dieses Werkzeug. Bis 2026-11-23 nur als Knopfdruck; seitdem (Entscheid) auch
nachts als Automatik (--auto), mit zwei Bedingungen:
  * nur Patches. Ein Sprung, der eine Welt unumkehrbar migriert (Factorio-Serie wie
    2.1 -> 2.2, Minecraft-Hauptversion), wird gemeldet und bleibt eine Entscheidung.
  * jeder eingespielte Stand laesst sich zurueckdrehen (--zurueck). Dafuer bleiben die
    letzten STAENDE_BEHALTEN Programmstaende je Spiel liegen, denn Steam laedt anonym
    keine alten Builds nach, und Factorio wird an Ort und Stelle ueberschrieben.

Was es tut
==========
  1. fragt, ob gerade jemand spielt. Wenn ja, endet es hier. Es wird nie jemand aus
     einem Spiel geworfen, auch nicht fuer ein Update.
  2. setzt eine Wartung (arbiter --wartung-an). Damit lehnt JEDER Weckweg ab, solange
     die Installation halb alt und halb neu auf der Platte liegt: Discord, Dashboard,
     und vor allem die Greeter von Terraria und Factorio, die ein Beitrittsversuch
     ohne menschliches Zutun ausloest.
  3. faehrt den Server herunter, falls er lief (ueber den Arbiter, damit der Platzhalter
     wieder uebernimmt und die Welt sauber gespeichert wird).
  4. legt einen Welt-Schnappschuss an (arbiter --snapshot, landet im restic-Satz).
  5. spielt das Update ein.
  6. loest die Wartung, startet den Server probeweise und wartet, bis er wirklich
     joinbar ist. Ein Update, das erst beim naechsten Spieler auffaellt, waere kein
     Fortschritt gegenueber dem Zustand vorher.
  7. stellt den Ausgangszustand wieder her: schlief der Server vorher, schlaeft er
     danach wieder.

Die Wartung wird in JEDEM Fall wieder geloest, auch bei Abbruch oder Fehler. Eine
vergessene Wartung waere ein Spiel, das ohne erkennbaren Grund nicht mehr startet;
gegen den Rest deckt die Alarmregel SpielWartungVergessen ab.

Aufruf
======
    spiel-aktualisieren --nur-pruefen            # Stand aller Spiele, aendert nichts
    spiel-aktualisieren --nur-pruefen --json     # dasselbe ohne Probe, fuer die wake-bridge
    spiel-aktualisieren valheim                  # Trockenlauf: zeigt den Plan
    spiel-aktualisieren valheim --live           # Server einspielen
    spiel-aktualisieren terraria --mods --live   # Workshop-Mods nachladen
    spiel-aktualisieren --alle --live            # alle mit automatischem Weg
    spiel-aktualisieren valheim --live --ohne-probestart

    spiel-aktualisieren --auto --live [--json]   # Nachtlauf: nur was laut versionen.json
                                                 # hinterherliegt, nur Patches, nur leer
    spiel-aktualisieren valheim --staende        # aufgehobene Programmstaende
    spiel-aktualisieren valheim --zurueck [<stand>] [--mit-welt] --live
                                                 # Programm (und Mods) zurueck; ohne
                                                 # <stand> der zuletzt abgeloeste
    spiel-aktualisieren valheim --freigeben      # Halt nach --zurueck aufheben
    spiel-aktualisieren valheim --welt-hochziehen <welt> --live
                                                 # festgelegte Welt auf den Leitstand
    spiel-aktualisieren valheim --programm-fuer-welt <welt>
                                                 # nur fuer den Arbiter, beim Start

Stand je Welt (seit 2026-11-28, Owner-Wahl)
===========================================
Eine Welt kann auf einen aufgehobenen Programmstand festgelegt werden
(arbiter --welt-stand <spiel> <welt> <stand>), etwa weil ihre Mods die neue Version
nicht vertragen oder die Spieler mit einem alten Client spielen. Alle anderen Welten
folgen dem LEITSTAND: dem Stand, den das letzte Einspielen oder --zurueck hinterlassen
hat (Datei LEITSTAND im Stand-Ordner). Beim Start ruft der Arbiter
--programm-fuer-welt, und das spielt den passenden Stand ein, bevor das Welt-Skript
laeuft. Ohne festgelegte Welt tut dieser Schritt nichts, auch wenn jemand von Hand
eingespielt hat: der Abgleich greift nur, wenn es etwas abzugleichen gibt.
Festgelegte Staende und der Leitstand fallen nie der Aufraeum-Regel zum Opfer.
--welt-hochziehen hebt die Festlegung auf: Wartung, Schnappschuss der Welt, Probestart
mit dem Leitstand bis joinbar. Scheitert der Probestart, kommen Festlegung und
Schnappschuss zurueck.

--zurueck laesst die Welt, wie sie ist. Mit --mit-welt kommt zusaetzlich der
Schnappschuss, der direkt vor dem Abloesen dieses Stands entstand (Fortschritt seitdem
ist dann weg; der aktuelle Stand landet vorher selbst in vor-einspielen). Noetig ist
das, wenn die neue Version die Welt schon umgeschrieben hat und die alte sie nicht mehr
laedt (Factorio, Minecraft). Nach --zurueck haelt das Spiel diesen Stand: der Nachtlauf
laesst es aus, bis --freigeben oder ein Einspielen von Hand.

--mods ist die zweite Arbeit im selben Ablauf: nicht der Server altert, sondern seine
Workshop-Mods. Das betrifft Terraria, weil tModLoader die Mods NICHT beim Serverstart
nachzieht, sondern den lokalen Workshop-Cache nimmt (gemessen 2026-09-19: Recipe Browser
292 Tage zurueck). Project Zomboid braucht es nicht, sein Server prueft die WorkshopItems
bei jedem Start selbst.

Exit: 0 fertig (aktualisiert oder schon aktuell) · 1 Fehler · 3 kein automatischer Weg
      · 4 es wird gerade gespielt
"""
import calendar, fcntl, glob, json, os, re, shlex, shutil, subprocess, sys, tempfile, time

BASE = os.environ.get("ARBITER_BASE", "/opt/game-arbiter")
ARBITER = os.environ.get("ARBITER_PY", BASE + "/arbiter.py")
GAMES_JSON = BASE + "/games.json"
# Wie lange nach dem Probestart auf "joinbar" gewartet wird. DayZ braucht 2 bis 3 min,
# Zomboid lange genug, dass eine knappe Frist den Erfolg verschweigen wuerde.
PROBE_TIMEOUT_S = int(os.environ.get("PROBE_TIMEOUT_S", "300"))
PROBE_INTERVALL_S = 10

STAENDE_DIR = os.environ.get("STAENDE_DIR", "/var/lib/spiel-staende")
STAENDE_BEHALTEN = 3
HALTEN = "HALTEN"
LEITSTAND_DATEI = "LEITSTAND"
# Was vom Programm gesichert wird. Steam: das ganze Installationsverzeichnis (die Welten
# liegen bei allen Steam-Spielen hier ausserhalb, siehe save.parent in games.json).
HERUNTERFAHREN_PAUSE_S = 5

# Factorio: nur bin/, data/ und mods/; saves/, config/ und die Welt-Mod-Saetze mods-<id>
# liegen im selben Ordner und gehoeren nicht zum Programm.
FACTORIO_TEILE = ("bin", "data", "mods")
# Beim Zurueckspielen nie ueberschreiben oder loeschen: Konfiguration in data/ (nur die
# mitgelieferten *.example.json gehoeren zum Programm) und der Portal-Token in mods/.
RSYNC_SCHUTZ = {"data": ["--filter=+ /*.example.json", "--filter=- /*.json"],
                "mods": ["--filter=- /mod-fetch.env"]}

VERSIONEN_FILE = os.environ.get("VERSIONEN_FILE", BASE + "/versionen.json")
# Der Waechter auf host schreibt die Datei um 04:40. Aelter als das heisst: er lief
# heute nicht, und ein Nachtlauf auf dem Stand von gestern spielt nichts Falsches ein,
# verpasst aber, was seitdem kam. Deshalb Abbruch mit Meldung statt stiller Annahme.
VERSIONEN_MAX_ALTER_S = 6 * 3600
AUTO_ERGEBNIS = BASE + "/auto-update.json"
PAPER = os.environ.get("PAPER_AKTUALISIEREN", "/usr/local/bin/paper-aktualisieren")


def sagen(*teile):
    print(time.strftime("%H:%M:%S"), *teile, flush=True)


def lauf(cmd, timeout=1800, eingabe=None):
    """Kommando ausfuehren, (rc, ausgabe). Wirft nie."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=eingabe)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return 1, "%s: %s" % (type(e).__name__, e)


def arbiter(*args, live=False):
    """Den Arbiter aufrufen. Start, Stopp, Snapshot und Wartung laufen bewusst ueber ihn
    und nicht an ihm vorbei: er haelt den Lock, fuehrt das audit.log und weiss, in welcher
    Reihenfolge Platzhalter und Server den geteilten Port uebernehmen."""
    cmd = [sys.executable, ARBITER] + list(args) + (["--live"] if live else [])
    # Ein --wake kann vor dem Start einen Programmtausch ausloesen (STAND_TAUSCH_TIMEOUT_S
    # 1800 im Arbiter). Mit 600 s wurde dann nur der Arbiter getoetet, sein Kind tauschte
    # ohne Lock weiter, und der Lauf meldete trotzdem "fertig".
    return lauf(cmd, timeout=1900 if "--wake" in args else 600)


def _probewelt_arg(name):
    """--world fuer den Schnappschuss vor einem Einspielen: die Welt, die der Probestart
    danach mit dem neuen Programm laedt (und dabei ins neue Format umschreibt). Ohne
    Festlegungen ist das die aktive, dann bleibt es beim Aufruf ohne --world."""
    pw = freie_welt(name)
    return ["--world", pw] if pw and pw != aktive_welt(name) else []


def schlafen_wenn_leer(name):
    """--sleep, aber nur, wenn niemand spielt. Der Arbiter selbst prueft beim Stopp keine
    Spieler; die Rueckwege hier laufen nach dem Loesen der Wartung, und in diesem Spalt
    kann ein Greeter oder /wake das Spiel geweckt haben. True = schlaeft jetzt."""
    z = zustand(name)
    if (z.get("players") or 0) > 0:
        sagen("   NICHT gestoppt: es spielen %d Person(en). Der Rueckweg wartet auf dich." % z["players"])
        return False
    arbiter("--sleep", name, live=True)
    return True


def herunterfahren(name):
    """--sleep und danach nachsehen, ob der Dienst wirklich steht. (ok, meldung).

    Der Rueckgabewert von --sleep allein sagt nichts: der Arbiter kann am Lock oder
    am Platzhalter scheitern, und dann tauschte der Lauf Programm oder Mods unter einem
    laufenden Server (Restfund 072169bc). Deshalb zaehlt der gemessene Zustand."""
    rc, out = arbiter("--sleep", name, live=True)
    time.sleep(HERUNTERFAHREN_PAUSE_S)
    z = zustand(name)
    if rc != 0 or z.get("service_active") or z.get("error"):
        return False, "%s steht nicht (rc=%d, %s): %s" % (
            name, rc, "Dienst laeuft noch" if z.get("service_active") else (z.get("error") or "Zustand ok"),
            (out or "").strip()[-200:])
    return True, "%s heruntergefahren" % name


def registry():
    with open(GAMES_JSON) as f:
        return (json.load(f) or {}).get("games") or []


def spiel(name):
    for g in registry():
        if g.get("name") == name:
            return g
    return None


def hat_automatischen_weg(g):
    """Laesst sich dieses Spiel ohne menschlichen Zwischenschritt aktualisieren?

    Drei Faelle sagen nein, und alle drei sind echt: DayZ laedt nicht anonym (SteamCMD
    verlangt ein Konto samt Steam-Guard), tModLoader und Paper haben gar keinen Steam-Weg,
    und ein Eintrag ohne update-Block ist schlicht noch nicht hinterlegt. Die Pruefung
    steht hier als eigene Funktion, damit --alle und der Einzelaufruf dieselbe Antwort
    geben: eine zweite, abweichende Auswahl waere genau die Sorte Fehler, die erst bei
    einer Passwortabfrage mitten in der Nacht auffaellt."""
    u = g.get("update") or {}
    if u.get("kind") not in ("steam", "factorio"):
        return False
    return bool(u.get("anonym", True))


def automatische_spiele():
    return [g["name"] for g in registry() if hat_automatischen_weg(g)]


# ── Stand lesen ────────────────────────────────────────────────

def stand_lesen(g):
    """Installierter Stand als Zeichenkette, oder None. Dieselbe Quelle, die der
    game-version-watcher auf host liest: die buildid aus dem Steam-Manifest bzw. die
    Version aus Factorios info.json. Ein eigener zweiter Weg waere eine zweite Wahrheit."""
    u = g.get("update") or {}
    if u.get("kind") == "steam":
        pfad = u.get("manifest") or os.path.join(
            u.get("dir", ""), "steamapps", "appmanifest_%s.acf" % u.get("appid"))
        try:
            with open(pfad) as f:
                m = re.search(r'"buildid"\s*"(\d+)"', f.read())
            return m.group(1) if m else None
        except Exception:
            return None
    if u.get("kind") == "factorio":
        return _factorio_version(u.get("dir", ""))
    return None


def wege_json():
    """Je Spiel: welcher Weg, ob automatisch, installierter Stand, Hinweis. Nur Dateien
    lesen, keine Arbiter-Probe: die wake-bridge fragt das bei jedem Aufruf der
    Admin-Seite ab, und ob gespielt wird, weiss sie ohnehin aus status.json."""
    nacht = nachtlauf_je_spiel()
    aus = []
    for g in registry():
        u = g.get("update") or {}
        aus.append({"name": g["name"], "weg": u.get("kind") or "fehlt",
                    "automatisch": hat_automatischen_weg(g),
                    # "installiert" ist der Leitstand: lief zuletzt eine festgelegte Welt,
                    # liegt ein alter Stand auf der Platte, und die Seite meldete sonst
                    # "veraltet" fuer ein Spiel, das laengst aktuell ist.
                    "installiert": leitstand(g), "auf_der_platte": stand_lesen(g),
                    "staende": [{"stand": s.get("stand"), "gesichert": s.get("gesichert")}
                                for s in staende(g["name"])],
                    "festgelegt": festgelegte(g["name"]), "gehalten": gehalten(g["name"]),
                    "hinweis": u.get("hinweis") or "",
                    # Ergebnis des letzten Nachtlaufs fuer dieses Spiel (None = der
                    # Lauf hat es nicht angefasst oder es gibt noch keinen Bericht).
                    "nacht": nacht.get(g["name"])})
    return aus


def nachtlauf_je_spiel(pfad=None):
    """Den letzten scharfen Nachtlauf (auto-update.json) je Spiel aufteilen.

    {spiel: {"stand": Zeitpunkt des Laufs, "ergebnisse": [...]}}. Ein Fehler, der den
    ganzen Lauf traf (spiel "*"), gilt fuer jedes Spiel: sonst sieht eine Karte nach
    einem gescheiterten Lauf genauso aus wie nach einer ruhigen Nacht. Nur lesen, nie
    werfen: die Admin-Seite darf an einem kaputten Bericht nicht scheitern."""
    try:
        with open(pfad or AUTO_ERGEBNIS) as f:
            bericht = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(bericht, dict) or not bericht.get("live"):
        return {}
    stand = bericht.get("stand")
    aus = {}
    alle = []
    for e in bericht.get("ergebnisse") or []:
        if not isinstance(e, dict):
            continue
        if e.get("spiel") == "*":
            alle.append(e)
            continue
        aus.setdefault(e.get("spiel"), {"stand": stand, "ergebnisse": []})["ergebnisse"].append(e)
    if alle:
        for g in registry():
            aus.setdefault(g["name"], {"stand": stand, "ergebnisse": []})["ergebnisse"].extend(alle)
    return aus


def zustand(name):
    """Was der Arbiter ueber das Spiel weiss (rein lesend, ohne Lock)."""
    rc, out = arbiter("--probe", name)
    try:
        return json.loads(out.strip().splitlines()[-1])
    except Exception:
        return {"game": name, "error": "probe-unlesbar", "rohtext": out[-200:]}


# ── Update-Wege ────────────────────────────────────────────────

def update_steam(u, trocken):
    """SteamCMD als Dienstnutzer. runuser statt su: die Dienstnutzer haben bewusst
    /usr/sbin/nologin als Shell, und 'su - valheim' scheitert daran. runuser fuehrt das
    Kommando direkt aus, ohne Login-Shell."""
    # "plattform": "windows" fuer Server, die es nur als Windows-Build gibt (Astroneer
    # laeuft unter Wine). Ohne den Schalter laedt SteamCMD auf Linux nichts oder den
    # falschen Build und meldet trotzdem Erfolg.
    plattform = ["+@sSteamCmdForcePlatformType", u["plattform"]] if u.get("plattform") else []
    cmd = ["runuser", "-u", u["user"], "--", u["steamcmd"]] + plattform + [
           "+force_install_dir", u["dir"], "+login", "anonymous",
           "+app_update", str(u["appid"]), "validate", "+quit"]
    if trocken:
        sagen("   wuerde laufen:", " ".join(shlex.quote(c) for c in cmd))
        return True, "Trockenlauf"
    # Der bekannte Self-Update-Quirk: der erste Lauf nach einem SteamCMD-Update bricht
    # mit "Missing configuration" ab und ist beim zweiten Versuch weg.
    letzte = ""
    for versuch in (1, 2, 3, 4):
        rc, out = lauf(cmd, timeout=3600)
        letzte = out[-1500:]
        if rc == 0 and "Success! App" in out:
            # Die Erfolgszeile suchen statt die letzte Zeile zu nehmen: SteamCMD haengt
            # danach noch Zeilen ueber seinen eigenen Start an, und im Bericht stand dann
            # "Starting /home/.../steamcmd" als Ergebnis eines gelungenen Updates.
            erfolg = [z for z in out.splitlines() if "Success! App" in z]
            return True, erfolg[-1].strip()
        sagen("   SteamCMD-Versuch %d ohne Erfolg (rc=%d), erneut" % (versuch, rc))
        time.sleep(5)
    return False, letzte


def _serie(version):
    """'2.1.24' -> '2.1'. Das Mod-Portal gibt Mods je Serie frei, nicht je Patch."""
    teile = (version or "").split(".")
    return ".".join(teile[:2]) if len(teile) >= 2 else None


def _factorio_version(verzeichnis):
    try:
        with open(os.path.join(verzeichnis, "data", "base", "info.json")) as f:
            return (json.load(f) or {}).get("version")
    except Exception:
        return None


# Mit Punkt im Namen, nicht mit Bindestrich: 'mods-<id>' ist das Mod-Verzeichnis einer
# Welt (ensure-world-factorio.sh), und Welt-IDs koennen keinen Punkt enthalten. Ein
# 'mods-neu' waere der Mod-Satz einer Welt namens 'neu'.
MODS_NEU = "mods.neu"
MODS_VOR = "mods.vor-"


def _portal_mods_laden(u, pm, serie):
    """Die Mods fuer die neue Serie in ein frisches Verzeichnis neben mods/ laden.

    Der Headless-Server laedt Mods nicht selbst, und eine Mod fuer 2.0 laedt 2.1 nicht.
    Programm und Mods muessen also zusammen wechseln, sonst startet die Welt nicht mehr
    (sie verlangt jede ihrer Mods). Deshalb wird hier nur vorbereitet: scheitert der
    Abruf, ist am laufenden Stand noch nichts veraendert."""
    basis = u["dir"].rstrip("/")
    neu = os.path.join(basis, MODS_NEU)
    shutil.rmtree(neu, ignore_errors=True)
    os.makedirs(neu)
    for datei in ("mod-fetch.env", "mod-settings.dat"):
        quelle = os.path.join(basis, "mods", datei)
        if os.path.exists(quelle):
            shutil.copy2(quelle, os.path.join(neu, datei))
    lauf(["chown", "-R", "%s:%s" % (u["user"], u["user"]), neu])
    rc, out = lauf(["runuser", "-u", u["user"], "--", "python3", pm["skript"],
                    "--mods-dir", neu, "--list", pm["liste"], "--game-version", serie],
                   timeout=3600)
    if rc != 0 or not os.path.isfile(os.path.join(neu, "mod-list.json")):
        shutil.rmtree(neu, ignore_errors=True)
        grund = out.strip()[-400:]
        if "403" in out:
            grund = ("factorio.com lehnt die Zugangsdaten in mods/mod-fetch.env ab (Token "
                     "abgelaufen oder Konto nicht mehr mit dem Spiel verknuepft). Neuer Token "
                     "unter factorio.com/profile. " + grund[-160:])
        return False, grund
    return True, neu


def _mods_tauschen(basis, alt_version):
    """mods/ wird zu mods.vor-<alt>, mods.neu zu mods/. Nur der letzte Rueckweg bleibt."""
    for d in glob.glob(os.path.join(basis, MODS_VOR + "*")):
        shutil.rmtree(d, ignore_errors=True)
    rueckweg = os.path.join(basis, MODS_VOR + (alt_version or "unbekannt"))
    os.rename(os.path.join(basis, "mods"), rueckweg)
    os.rename(os.path.join(basis, MODS_NEU), os.path.join(basis, "mods"))
    # Der Rueckweg braucht die Zugangsdaten nicht, eine zweite Kopie waere nur Ballast.
    try:
        os.unlink(os.path.join(rueckweg, "mod-fetch.env"))
    except OSError:
        pass
    return rueckweg


def update_factorio(u, trocken):
    """Factorio kommt als tar.xz von factorio.com. Entpackt wird ueber das bestehende
    Verzeichnis: das Archiv bringt bin/ und data/ mit, saves/ und mods/ bleiben liegen.

    Mit `portal_mods` in der Registry wechseln die Mods im selben Lauf auf die neue Serie.
    Reihenfolge: erst das Archiv laden und seine Version lesen, dann die Mods vorab laden,
    und erst wenn beides da ist, das Programm entpacken und die Mod-Verzeichnisse tauschen.
    Scheitert einer der ersten Schritte, bleibt der Server unveraendert auf seinem Stand.
    Welt-eigene Mod-Saetze (mods-<id>) zieht das nicht nach."""
    basis = u["dir"].rstrip("/")
    ziel_eltern = os.path.dirname(basis)
    pm = u.get("portal_mods") or {}
    if trocken:
        sagen("   wuerde laden:", u["url"], "-> Version pruefen, dann entpacken nach", ziel_eltern)
        if pm:
            sagen("   wuerde vorher die Mods fuer die neue Serie nach %s laden (%s) und erst "
                  "nach Erfolg tauschen" % (MODS_NEU, pm.get("liste")))
        return True, "Trockenlauf"
    arbeit = tempfile.mkdtemp(prefix=".update-", dir=ziel_eltern)
    archiv = os.path.join(arbeit, "headless.tar.xz")
    try:
        rc, out = lauf(["curl", "-sSL", "--fail", "-o", archiv, u["url"]], timeout=1800)
        if rc != 0:
            return False, "Download fehlgeschlagen: " + out[-300:]
        rc, out = lauf(["tar", "-xJf", archiv, "-C", arbeit], timeout=900)
        if rc != 0:
            return False, "Archiv nicht lesbar: " + out[-300:]
        neu_version = _factorio_version(os.path.join(arbeit, os.path.basename(basis)))
        alt_version = _factorio_version(basis)
        if not neu_version:
            return False, "Archiv ohne data/base/info.json, unerwarteter Aufbau"
        if neu_version == alt_version:
            return True, "bereits auf %s" % neu_version
        if pm:
            sagen("   Mods fuer Factorio %s laden (Serie %s), der Server bleibt solange auf %s"
                  % (neu_version, _serie(neu_version), alt_version))
            ok, ergebnis = _portal_mods_laden(u, pm, _serie(neu_version))
            if not ok:
                return False, ("Mods fuer %s nicht ladbar, nichts getauscht, Server bleibt auf "
                               "%s. %s" % (neu_version, alt_version, ergebnis))
        rc, out = lauf(["tar", "-xJf", archiv, "-C", ziel_eltern], timeout=900)
        if rc != 0:
            return False, "Entpacken fehlgeschlagen: " + out[-300:]
        meldung = "Factorio %s -> %s" % (alt_version, neu_version)
        if pm:
            rueckweg = _mods_tauschen(basis, alt_version)
            meldung += ", Mods getauscht (alter Satz in %s)" % os.path.basename(rueckweg)
        rc, out = lauf(["chown", "-R", "%s:%s" % (u["user"], u["user"]), u["dir"]], timeout=300)
        if rc != 0:
            return False, "chown fehlgeschlagen: " + out[-300:]
        return True, meldung
    finally:
        shutil.rmtree(arbeit, ignore_errors=True)


def mod_stand(m):
    """{workshop_id: timeupdated} aus dem acf. Gleiche Quelle wie der Waechter auf host."""
    try:
        with open(m["acf"]) as f:
            text = f.read()
    except Exception:
        return {}
    return {w: int(t) for w, t in
            ((x.group(1), re.search(r'"timeupdated"\s*"(\d+)"', x.group(2)).group(1))
             for x in re.finditer(r'"(\d{6,})"\s*\{(.*?)\n\t\t\}', text, re.S)
             if re.search(r'"timeupdated"\s*"(\d+)"', x.group(2)))}


def update_workshop_mods(m, trocken):
    """Workshop-Mods nachladen, mit demselben Aufruf, den manage-tModLoaderServer.sh nutzt.

    SteamCMD laedt nur, was fehlt oder neuer ist, deshalb geht die ganze Liste hinein und
    nicht nur die als veraltet erkannten: so kann die Liste hier nicht von der wirklichen
    Bestueckung abweichen. Anonym, weil tModLoader ein freies Spiel ist.
    """
    try:
        with open(m["liste"]) as f:
            ids = [z.strip() for z in f if z.strip() and not z.startswith("#")]
    except Exception as e:
        return False, "Mod-Liste %s nicht lesbar: %s" % (m["liste"], e)
    if not ids:
        return False, "Mod-Liste %s ist leer" % m["liste"]
    cmd = ["runuser", "-u", m["user"], "--", m["steamcmd"],
           "+force_install_dir", m["install_dir"], "+login", "anonymous"]
    for w in ids:
        cmd += ["+workshop_download_item", str(m["appid"]), w]
    cmd.append("+quit")
    if trocken:
        sagen("   wuerde laden: %d Mod(s) via %s" % (len(ids), os.path.basename(m["steamcmd"])))
        return True, "Trockenlauf"
    letzte = ""
    for versuch in (1, 2, 3):
        rc, out = lauf(cmd, timeout=3600)
        letzte = out[-1500:]
        erfolge = [z.strip() for z in out.splitlines() if "Success. Downloaded item" in z]
        if rc == 0 and erfolge:
            return True, "%d von %d Mod(s) geladen oder bestaetigt" % (len(erfolge), len(ids))
        sagen("   SteamCMD-Versuch %d ohne Erfolg (rc=%d), erneut" % (versuch, rc))
        time.sleep(5)
    return False, letzte


def nach_update(u, trocken):
    """Nacharbeiten, die das Update selbst zunichte macht. Zomboid ist der Fall, der das
    Feld erzwungen hat: SteamCMD schreibt ProjectZomboid64.json neu und setzt den Heap
    zurueck auf -Xmx8g, womit der gemessene Bedarf ueber dem min_free_mb laege, gegen das
    der Arbiter seine Startzusagen rechnet."""
    for befehl in (u.get("nach_update") or []):
        if trocken:
            sagen("   wuerde nacharbeiten:", befehl)
            continue
        rc, out = lauf(["bash", "-c", befehl], timeout=120)
        sagen("   Nacharbeit %s: %s" % ("ok" if rc == 0 else "FEHLER", befehl))
        if rc != 0:
            return False, out[-300:]
    return True, ""


# ── Programmstaende (Rueckweg) ─────────────────────────────────

def _teile(u):
    """[(quelle, ziel_relativ)] des Programms. '' = das ganze Verzeichnis."""
    if u.get("kind") == "factorio":
        return list(FACTORIO_TEILE)
    return [""]


def _stand_ordner(name, stand=None):
    p = os.path.join(STAENDE_DIR, name)
    return os.path.join(p, stand) if stand else p


def staende(name):
    """Aufgehobene Staende, neuester zuerst: [{stand, gesichert, snapshot}]."""
    aus = []
    for meta in glob.glob(os.path.join(_stand_ordner(name), "*", "meta.json")):
        try:
            with open(meta) as f:
                aus.append(json.load(f))
        except (OSError, ValueError):
            continue
    return sorted(aus, key=lambda x: x.get("gesichert") or "", reverse=True)


def stand_sichern(g, stand, snapshot=None, schonen=()):
    """Programm (und bei Factorio seine Mods) VOR dem Einspielen beiseitelegen.

    Liegt der Stand schon da, wird nur der Schnappschuss nachgetragen: dasselbe Programm
    zweimal zu kopieren kostet bei Zomboid 7 GB und bringt nichts. Kopiert wird in einen
    .tmp-Ordner und erst danach umbenannt, damit ein abgebrochener Lauf keinen halben
    Stand hinterlaesst, der wie ein ganzer aussieht. Gibt (ok, meldung)."""
    u = g.get("update") or {}
    if not stand:
        return False, "installierter Stand unbekannt, nichts zum Zurueckdrehen"
    ziel = _stand_ordner(g["name"], stand)
    meta_pfad = os.path.join(ziel, "meta.json")
    jetzt = time.strftime("%Y-%m-%dT%H:%M:%S")
    if os.path.isfile(meta_pfad):
        with open(meta_pfad) as f:
            meta = json.load(f)
        # Der Schnappschuss gehoert zu DIESEM Sichern. Scheitert er, darf der alte
        # Vermerk nicht stehen bleiben: --mit-welt spielte sonst eine Welt von frueher
        # ein, und `gesichert` behauptete einen frischen Stand (Restfund 072169bc).
        # Der alte Pfad bleibt als snapshot_frueher fuer den Handweg lesbar.
        if meta.get("snapshot") and meta.get("snapshot") != snapshot:
            meta["snapshot_frueher"] = meta["snapshot"]
        meta["snapshot"] = snapshot
        meta["gesichert"] = jetzt
    else:
        tmp = ziel + ".tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(os.path.join(tmp, "programm"))
        for teil in _teile(u):
            quelle = os.path.join(u["dir"], teil)
            if not os.path.exists(quelle):
                continue
            rc, out = lauf(["rsync", "-a", "--exclude=/mod-fetch.env",
                            quelle.rstrip("/") + "/",
                            os.path.join(tmp, "programm", teil).rstrip("/") + "/"],
                           timeout=3600)
            if rc != 0:
                shutil.rmtree(tmp, ignore_errors=True)
                return False, "Kopie von %s fehlgeschlagen: %s" % (quelle, out[-300:])
        meta = {"spiel": g["name"], "stand": stand, "gesichert": jetzt, "snapshot": snapshot}
        os.rename(tmp, ziel)
    with open(meta_pfad, "w") as f:
        json.dump(meta, f, indent=1)
    # Aufraeumen: die neuesten STAENDE_BEHALTEN bleiben.
    # `schonen`: der Stand, auf den --zurueck gerade wechselt, ist oft der aelteste und
    # wuerde sonst genau in dem Moment geloescht, in dem er gebraucht wird.
    # Dazu kommen alle Staende, auf die eine Welt festgelegt ist, und der Leitstand.
    schonen = set(schonen) | geschont(g["name"])
    for alt in [x for x in staende(g["name"]) if x.get("stand") not in schonen][STAENDE_BEHALTEN:]:
        shutil.rmtree(_stand_ordner(g["name"], alt["stand"]), ignore_errors=True)
    return True, "Stand %s aufgehoben" % stand


def stand_zurueckspielen(g, stand):
    """Programm aus dem aufgehobenen Stand zurueck an seinen Ort. --delete, damit keine
    Dateien der neueren Version liegen bleiben; Konfiguration und Token geschuetzt."""
    u = g.get("update") or {}
    quelle = os.path.join(_stand_ordner(g["name"], stand), "programm")
    if not os.path.isdir(quelle):
        return False, "Stand %s liegt nicht vor" % stand
    for teil in _teile(u):
        q = os.path.join(quelle, teil)
        if not os.path.isdir(q):
            continue
        # --checksum: nach dem Update zaehlt der Inhalt, nicht Groesse und Zeitstempel.
        # Gleich grosse Dateien mit gleicher Sekunde wuerden sonst still uebersprungen.
        rc, out = lauf(["rsync", "-a", "--checksum", "--delete"] + RSYNC_SCHUTZ.get(teil, []) +
                       [q.rstrip("/") + "/", os.path.join(u["dir"], teil).rstrip("/") + "/"],
                       timeout=3600)
        if rc != 0:
            return False, "Zurueckspielen von %s fehlgeschlagen: %s" % (teil or "Programm", out[-300:])
    rc, out = lauf(["chown", "-R", "%s:%s" % (u["user"], u["user"]), u["dir"]], timeout=600)
    if rc != 0:
        return False, "chown fehlgeschlagen: " + out[-300:]
    return True, "Programm auf %s zurueckgesetzt" % stand


def gehalten(name):
    """Stand, auf dem das Spiel nach --zurueck festgehalten wird, oder None."""
    try:
        with open(os.path.join(_stand_ordner(name), HALTEN)) as f:
            return f.read().strip() or "?"
    except OSError:
        return None


def halten_setzen(name, stand):
    os.makedirs(_stand_ordner(name), exist_ok=True)
    with open(os.path.join(_stand_ordner(name), HALTEN), "w") as f:
        f.write(stand + "\n")


def halten_loesen(name):
    try:
        os.unlink(os.path.join(_stand_ordner(name), HALTEN))
        return True
    except OSError:
        return False


# ── Stand je Welt ──────────────────────────────────────────────

def leitstand_datei(name):
    """Der Stand, dem die Welten ohne Festlegung folgen, oder None, solange ihn noch
    kein Einspielen und kein --zurueck gesetzt hat."""
    try:
        with open(os.path.join(_stand_ordner(name), LEITSTAND_DATEI)) as f:
            return f.read().strip() or None
    except OSError:
        return None


def leitstand(g):
    """Leitstand, ersatzweise der installierte. Ist eine Welt festgelegt und lief sie
    zuletzt, liegt ein ALTER Stand auf der Platte; wer dann nach dem installierten
    fragt, um zu entscheiden, ob ein Update faellig ist, bekaeme die falsche Antwort."""
    return leitstand_datei(g["name"]) or stand_lesen(g)


def leitstand_setzen(name, stand):
    if not stand:
        return
    os.makedirs(_stand_ordner(name), exist_ok=True)
    with open(os.path.join(_stand_ordner(name), LEITSTAND_DATEI), "w") as f:
        f.write(stand + "\n")


def _welten():
    try:
        with open(os.path.join(BASE, "worlds.json")) as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def festgelegte(name):
    """{welt_id: stand} fuer die Welten dieses Spiels, die auf einen Stand festgelegt sind.
    Die Festlegung schreibt der Arbiter (--welt-stand), hier wird sie nur gelesen."""
    eintrag = _welten().get(name) or {}
    return {w["id"]: str(w["stand"]) for w in eintrag.get("worlds", [])
            if isinstance(w, dict) and w.get("id") and w.get("stand")}


def aktive_welt(name):
    eintrag = _welten().get(name) or {}
    ids = [w.get("id") for w in eintrag.get("worlds", []) if isinstance(w, dict)]
    return eintrag.get("active") if eintrag.get("active") in ids else (ids[0] if ids else None)


def freie_welt(name):
    """Eine Welt, die dem Leitstand folgt: die aktive, wenn sie frei ist, sonst die erste.
    None, wenn alle festgelegt sind. Fuer Spiele ohne Welt-Liste "" (= ohne --world)."""
    eintrag = _welten().get(name) or {}
    ids = [w.get("id") for w in eintrag.get("worlds", []) if isinstance(w, dict) and w.get("id")]
    if not ids:
        return ""
    fest = festgelegte(name)
    akt = aktive_welt(name)
    if akt not in fest:
        return akt
    return next((w for w in ids if w not in fest), None)


def geschont(name):
    """Staende, die nie weggeraeumt werden: alle festgelegten und der Leitstand."""
    aus = set(festgelegte(name).values())
    if leitstand_datei(name):
        aus.add(leitstand_datei(name))
    return aus


def programm_fuer_welt(name, welt):
    """Vom Arbiter beim Start gerufen, unter SEINEM Lock: deshalb ruft diese Funktion den
    Arbiter nie selbst auf. Der Server ist aus. rc 0 = passt (oder nichts zu tun), 1 = der
    Stand liess sich nicht einstellen, dann startet der Arbiter nicht.

    Lieber gar nicht starten als mit dem falschen Programm: eine festgelegte Welt, die mit
    dem neuen Stand geladen wird, ist danach oft fuer den alten verloren (Factorio und
    Valheim schreiben sie beim ersten Speichern im neuen Format)."""
    g = spiel(name)
    if not g or not hat_automatischen_weg(g):
        return 0
    fest = festgelegte(name)
    ist = stand_lesen(g)
    if not fest:
        # Ohne Festlegung bleibt nur ein Fall: die letzte festgelegte Welt lief zuletzt
        # (ihr alter Stand liegt auf der Platte) und ihre Festlegung ist inzwischen weg
        # (--welt-hochziehen, /welt-stand leitstand). Dann muss der Leitstand zurueck, sonst
        # laufen ab jetzt alle Welten still mit dem alten Programm, und der Nachtlauf haelt
        # das Spiel fuer aktuell, weil er den Leitstand liest. Erkennbar daran, dass der
        # installierte Stand selbst ein aufgehobener ist. Hat jemand von Hand eingespielt,
        # ist der installierte keiner davon: dann bleibt alles, wie es ist.
        leit = leitstand_datei(name)
        if not leit or not ist or ist == leit \
                or ist not in {s.get("stand") for s in staende(name)}:
            return 0
    if not ist:
        sagen("%s: installierter Stand nicht lesbar, ohne ihn wird nichts getauscht" % name)
        return 1
    if not leitstand_datei(name):
        # Erste Festlegung seit dem Einbau: was jetzt installiert ist, ist der Leitstand.
        leitstand_setzen(name, ist)
    ziel = fest.get(welt) or leitstand_datei(name)
    if ziel == ist:
        sagen("%s: Welt %s laeuft mit Stand %s, passt" % (name, welt, ist))
        return 0
    if ziel not in {s.get("stand") for s in staende(name)}:
        sagen("%s: Stand %s fuer Welt %s liegt nicht vor (spiel-aktualisieren %s --staende)"
              % (name, ziel, welt, name))
        return 1
    sperre = open(os.path.join(BASE, "update-%s.lock" % name), "w")
    try:
        fcntl.flock(sperre, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sagen("%s: ein Update laeuft gerade, der Stand wird nicht getauscht" % name)
        return 1
    try:
        if ist and ist not in {s.get("stand") for s in staende(name)}:
            ok, meldung = stand_sichern(g, ist, schonen=(ziel,))
            if not ok:
                sagen("%s: %s -> Stand bleibt %s" % (name, meldung, ist))
                return 1
            sagen("%s: %s" % (name, meldung))
        ok, meldung = stand_zurueckspielen(g, ziel)
        if not ok:
            sagen("%s: %s" % (name, meldung))
            return 1
        ok, meldung = nach_update(g.get("update") or {}, False)
        if not ok:
            sagen("%s: Nacharbeit: %s" % (name, meldung))
            return 1
        sagen("%s: Welt %s, Programm %s -> %s%s" % (
            name, welt, ist or "?", ziel, "" if welt in fest else " (Leitstand)"))
        return 0
    finally:
        try:
            fcntl.flock(sperre, fcntl.LOCK_UN)
        except Exception:
            pass


def _leitstand_vorher(g, ist):
    """Welcher Stand wird beim Einspielen oder Zuruecknehmen abgeloest? Der Leitstand,
    nicht zwingend der installierte. (stand, fehler)."""
    leit = leitstand_datei(g["name"])
    if not leit or leit == ist:
        return ist, None
    if leit not in {s.get("stand") for s in staende(g["name"])}:
        # Ohne diese Pruefung kopierte stand_sichern das INSTALLIERTE Programm unter dem
        # Namen des Leitstands weg: ein Rueckweg, der etwas anderes einspielt, als er sagt.
        return None, ("Leitstand %s liegt nicht als Stand vor, installiert ist %s"
                      % (leit, ist or "?"))
    return leit, None


def _snapshot_datei(name, ausgabe):
    """Relativer Pfad des eben angelegten Schnappschusses aus der Arbiter-Ausgabe
    ('[snapshot:<g>] vor-einspielen/<g>/<welt>-<ts>.tar.gz ok'), sonst None."""
    m = re.findall(r"\[snapshot:%s\] (\S+\.tar\.gz) ok" % re.escape(name), ausgabe or "")
    return m[-1] if m else None


# ── Ablauf je Spiel ────────────────────────────────────────────

def pruefen(name):
    """Rein lesend: was ist hinterlegt, was ist installiert, laeuft gerade jemand darauf."""
    g = spiel(name)
    u = (g or {}).get("update") or {}
    z = zustand(name)
    spieler = z.get("players")
    print("%-10s %-9s Stand %-12s %s%s" % (
        name, u.get("kind", "FEHLT"), stand_lesen(g) or "?",
        "laeuft" if z.get("service_active") else "schlaeft",
        (", %d Spieler" % spieler) if spieler else ""))
    if u.get("hinweis"):
        print("           %s" % u["hinweis"])


def aktualisieren(name, live, probestart=True, mods=False):
    """mods=False: den SERVER einspielen. mods=True: seine Workshop-Mods nachladen.

    Zwei Arbeiten, ein Ablauf: beide brauchen dieselben Schutzschritte (niemanden stoeren,
    Wartung, herunterfahren, sichern, probeweise starten). Sie getrennt zu bauen haette
    genau diese Schritte dupliziert, und die Kopie waere die, die man beim naechsten Mal
    vergisst nachzuziehen.
    """
    g = spiel(name)
    if not g:
        sagen("unbekanntes Spiel '%s'. Bekannt: %s" % (name, ", ".join(x["name"] for x in registry())))
        return 3
    u = g.get("update") or {}
    m = u.get("mods") or {}
    if mods:
        if m.get("kind") != "workshop":
            sagen("%s: kein Mod-Weg hinterlegt." % name)
            sagen("   Project Zomboid braucht keinen: sein Server prueft die WorkshopItems "
                  "bei jedem Start selbst. Minecraft und DayZ laden Mods nicht ueber den "
                  "Steam-Workshop.")
            return 3
    elif not hat_automatischen_weg(g):
        sagen("%s: kein automatischer Update-Weg." % name)
        if u.get("hinweis"):
            sagen("   " + u["hinweis"])
        return 3

    sperre = open(os.path.join(BASE, "update-%s.lock" % name), "w")
    try:
        fcntl.flock(sperre, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sagen("%s: ein Update laeuft bereits" % name)
        return 1

    z = zustand(name)
    if z.get("error"):
        sagen("%s: Zustand nicht lesbar (%s) -> abgebrochen" % (name, z["error"]))
        return 1
    if (z.get("players") or 0) > 0:
        # Der Kern der Regel: wer spielt, wird nicht gestoert. Auch nicht kurz.
        sagen("%s: es spielen gerade %d Person(en). Nichts angefasst, spaeter erneut versuchen."
              % (name, z["players"]))
        return 4
    lief_vorher = bool(z.get("service_active"))
    mit = []
    if mods:
        for n in m.get("teilen") or []:
            gn = spiel(n)
            if not gn:
                sagen("%s: Mit-Instanz '%s' fehlt in der Registry -> nichts angefasst" % (name, n))
                return 1
            zn = zustand(n)
            if zn.get("error"):
                sagen("%s: Zustand von %s nicht lesbar (%s) -> abgebrochen" % (name, n, zn["error"]))
                return 1
            if (zn.get("players") or 0) > 0:
                sagen("%s: auf %s spielen gerade %d Person(en), sie teilt die Mods. Nichts "
                      "angefasst, spaeter erneut versuchen." % (name, n, zn["players"]))
                return 4
            mit.append((n, gn, bool(zn.get("service_active"))))
    vorher = mod_stand(m) if mods else stand_lesen(g)
    abgeloest = vorher
    if not mods:
        # Lief zuletzt eine festgelegte Welt, liegt ihr alter Stand auf der Platte. Abgeloest
        # wird trotzdem der Leitstand: er ist es, dem die freien Welten bisher folgten.
        abgeloest, fehler = _leitstand_vorher(g, vorher)
        if fehler:
            sagen("%s: %s -> nichts angefasst" % (name, fehler))
            return 1
    sagen("%s: %s, Server %s%s" % (
        name,
        ("%d Workshop-Mod(s) installiert" % len(vorher)) if mods else ("Stand %s" % (vorher or "unbekannt")),
        "laeuft" if lief_vorher else "schlaeft",
        "" if live else "  [TROCKENLAUF, --live fehlt]"))
    for n, _gn, lief in mit:
        sagen("   teilt die Mods: %s, Server %s" % (n, "laeuft" if lief else "schlaeft"))

    if not live:
        sagen("   wuerde: Wartung setzen, %sSnapshot anlegen, %s einspielen, "
              "probeweise starten, %s" % ("Server stoppen, " if lief_vorher else "",
                                          "Mods" if mods else "Update",
                                          "wieder schlafen legen" if not lief_vorher else "laufen lassen"))
        if mods:
            update_workshop_mods(m, True)
        elif u["kind"] == "steam":
            update_steam(u, True)
        else:
            update_factorio(u, True)
        nach_update(u, True)
        return 0

    wartung_gesetzt = False
    mit_wartung = []
    try:
        rc, out = arbiter("--wartung-an", name, "--grund",
                          "%s laeuft (spiel-aktualisieren)" % ("Mod-Update" if mods else "Update"))
        if rc != 0:
            sagen("%s: Wartung liess sich nicht setzen -> abgebrochen (%s)" % (name, out[-200:]))
            return 1
        wartung_gesetzt = True
        sagen("   Wartung gesetzt: Weckversuche werden ab jetzt abgelehnt")
        for n, _gn, _lief in mit:
            rc, out = arbiter("--wartung-an", n, "--grund",
                              "Mod-Update von %s laeuft (spiel-aktualisieren)" % name)
            if rc != 0:
                sagen("%s: Wartung fuer %s liess sich nicht setzen -> abgebrochen (%s)"
                      % (name, n, out[-200:]))
                return 1
            mit_wartung.append(n)
            sagen("   Wartung gesetzt: %s" % n)

        if lief_vorher:
            sagen("   Server herunterfahren (Welt speichern, Platzhalter uebernimmt)")
            ok, meldung = herunterfahren(name)
            if not ok:
                sagen("   FEHLER: %s -> nichts eingespielt" % meldung)
                return 1
        for n, _gn, lief in mit:
            if lief:
                sagen("   %s herunterfahren (teilt die Mods)" % n)
                ok, meldung = herunterfahren(n)
                if not ok:
                    sagen("   FEHLER: %s -> nichts eingespielt" % meldung)
                    return 1

        sagen("   Welt-Schnappschuss anlegen")
        # Topf vor-einspielen, nicht manuell: das ist eine Sicherung vor einer Aenderung,
        # keine Admin-Sicherung, und zaehlt deshalb nicht gegen deren Tageslimit.
        rc, out = arbiter("--snapshot", name, *_probewelt_arg(name), "--topf", "vor-einspielen",
                          "--wer", "system:update", live=True)
        if rc != 0:
            # Kein Abbruch: die Welt liegt zusaetzlich im naechtlichen Schnappschuss und im
            # restic-Satz. Aber es gehoert in den Bericht, damit niemand glaubt, es haenge
            # ein frisches Netz darunter.
            sagen("   WARNUNG: Snapshot meldet rc=%d. Naechtlicher Stand und restic bleiben, "
                  "ein FRISCHER Rueckweg fehlt aber. (%s)" % (rc, out.strip()[-200:]))
        for n, _gn, _lief in mit:
            rc_n, out_n = arbiter("--snapshot", n, *_probewelt_arg(n), "--topf", "vor-einspielen",
                                  "--wer", "system:update", live=True)
            if rc_n != 0:
                sagen("   WARNUNG: Snapshot %s meldet rc=%d, ein frischer Rueckweg fehlt dort. (%s)"
                      % (n, rc_n, out_n.strip()[-200:]))

        if not mods:
            # Rueckweg fuer das Programm. Anders als beim Schnappschuss IST das ein Abbruch:
            # die Zusage zum Auto-Update war "jeder Stand laesst sich zurueckdrehen", und
            # ein Update ohne aufgehobenen Vorgaenger waere genau die Ausnahme davon.
            ok, meldung = stand_sichern(g, abgeloest, _snapshot_datei(name, out) if rc == 0 else None)
            if not ok:
                sagen("   FEHLER: %s -> nichts eingespielt" % meldung)
                return 1
            sagen("   %s (Rueckweg: spiel-aktualisieren %s --zurueck)" % (meldung, name))

        sagen("   %s einspielen (%s)" % ("Mods" if mods else "Update",
                                         m.get("kind") if mods else u["kind"]))
        if mods:
            ok, meldung = update_workshop_mods(m, False)
        elif u["kind"] == "steam":
            ok, meldung = update_steam(u, False)
        else:
            ok, meldung = update_factorio(u, False)
        if not ok:
            sagen("   FEHLER beim Update: %s" % meldung[-500:])
            return 1
        sagen("   %s" % meldung)

        ok, meldung = nach_update(u, False)
        if not ok:
            sagen("   FEHLER in der Nacharbeit: %s" % meldung)
            return 1

        if mods:
            nachher = mod_stand(m)
            geaendert = [w for w, t in nachher.items() if vorher.get(w) != t]
            if geaendert:
                for w in geaendert:
                    sagen("   Mod %s: %s -> %s" % (
                        w, time.strftime("%Y-%m-%d", time.localtime(vorher.get(w, 0))),
                        time.strftime("%Y-%m-%d", time.localtime(nachher[w]))))
            else:
                sagen("   Kein Mod-Stand veraendert: alle waren bereits aktuell")
        else:
            nachher = stand_lesen(g)
            if abgeloest and nachher and abgeloest == nachher:
                sagen("   Stand unveraendert (%s): war bereits aktuell" % nachher)
            else:
                sagen("   Stand %s -> %s" % (abgeloest or "?", nachher or "?"))
            leitstand_setzen(name, nachher)
            fest = festgelegte(name)
            if fest:
                sagen("   festgelegt bleiben: %s" % ", ".join(
                    "%s auf %s" % (w, st) for w, st in sorted(fest.items())))
            if gehalten(name) and halten_loesen(name):
                sagen("   Halt aufgehoben: von Hand eingespielt, der Nachtlauf nimmt %s wieder mit" % name)
    finally:
        if wartung_gesetzt:
            arbiter("--wartung-aus", name)
            sagen("   Wartung geloest")
        for n in mit_wartung:
            arbiter("--wartung-aus", n)
            sagen("   Wartung geloest: %s" % n)
        try:
            fcntl.flock(sperre, fcntl.LOCK_UN)
        except Exception:
            pass

    if not probestart:
        for n, _gn, lief in mit:
            if lief:
                sagen("   %s wieder starten (Ausgangszustand)" % n)
                arbiter("--wake", n, live=True)
        sagen("%s: fertig (Probestart uebersprungen)" % name)
        return 0
    rc = probe_starten(name, g, lief_vorher)
    # Jede Mit-Instanz startet mit dem neuen Mod-Stand so geprueft wie die erste.
    for n, gn, lief in mit:
        rc = max(rc, probe_starten(n, gn, lief))
    return rc


def probe_starten(name, g, lief_vorher, welt=None):
    """Starten, bis wirklich joinbar warten, Ausgangszustand herstellen. rc 0/1.

    Geprueft wird der LEITSTAND, also mit einer Welt ohne Festlegung. Mit der aktiven Welt
    zu starten, waere falsch, sobald sie festgelegt ist: der Arbiter spielte dann ihren
    alten Stand ein, und der Probestart bewiese nur, dass der alte noch laeuft. Weicht die
    Probewelt von der aktiven ab, wird die aktive danach wieder eingestellt."""
    vorher_aktiv = aktive_welt(name)
    if welt is None:
        welt = freie_welt(name)
        if welt is None:
            sagen("   kein Probestart: alle Welten sind auf einen Stand festgelegt, keine "
                  "laeuft mit dem neuen. Die naechste Welt ohne Festlegung zeigt ihn.")
            if lief_vorher:
                # Ausgangszustand: das Einspielen hat den Server gestoppt, er lief vorher.
                sagen("   Ausgangszustand: Server wieder starten")
                rc, out = arbiter("--wake", name, *(["--world", vorher_aktiv] if vorher_aktiv else []),
                                  live=True)
                if rc != 0:
                    sagen("   FEHLER: Neustart abgelehnt (%s)" % (out.strip().splitlines() or ["?"])[-1][:200])
                    return 1
            return 0
    sagen("   Probestart%s: der Server muss wirklich joinbar werden"
          % ((" mit Welt %s" % welt) if welt else ""))
    rc, out = arbiter("--wake", name, *(["--world", welt] if welt else []), live=True)
    if rc != 0:
        letzte = (out.strip().splitlines() or ["ohne Ausgabe"])[-1]
        sagen("   FEHLER: Start abgelehnt (%s)" % letzte[:200])
        return 1
    begonnen = time.time()
    erreichbar = False
    while time.time() - begonnen < PROBE_TIMEOUT_S:
        time.sleep(PROBE_INTERVALL_S)
        z = zustand(name)
        if z.get("reachable"):
            erreichbar = True
            break
        if not z.get("service_active"):
            sagen("   Unit ist wieder aus -> Start hat nicht gehalten")
            break
    if erreichbar:
        sagen("   joinbar nach %ds" % int(time.time() - begonnen))
    else:
        sagen("   NICHT joinbar innerhalb von %ds. Ursache lesen: journalctl -u %s -n 50"
              % (PROBE_TIMEOUT_S, g.get("service") or name))

    if welt and vorher_aktiv and welt != vorher_aktiv:
        sagen("   aktive Welt zurueck auf %s" % vorher_aktiv)
        if not schlafen_wenn_leer(name):
            pass
        elif lief_vorher:
            arbiter("--wake", name, "--world", vorher_aktiv, live=True)
        else:
            arbiter("--welt-aktiv", name, vorher_aktiv, live=True)
    elif not lief_vorher:
        sagen("   wieder schlafen legen (Ausgangszustand)")
        schlafen_wenn_leer(name)

    sagen("%s: %s" % (name, "fertig" if erreichbar else "FERTIG, ABER OHNE BELEG: der Server "
                      "kam im Probestart nicht hoch"))
    return 0 if erreichbar else 1


# ── Zurueckdrehen ──────────────────────────────────────────────

def staende_zeigen(name):
    g = spiel(name)
    if not g:
        sagen("unbekanntes Spiel '%s'" % name)
        return 3
    if name == "minecraft":
        sagen("minecraft: Paper-Staende stehen als Compose-Sicherungen in /opt/mc "
              "(docker-compose.yml.vor-paper-<version>-<bau>-*).")
        for v, b in _paper_staende():
            print("  %s-%s" % (v, b))
        return 0
    ist = stand_lesen(g)
    halt = gehalten(name)
    print("%s: installiert %s%s" % (name, ist or "?", ("  [GEHALTEN auf %s]" % halt) if halt else ""))
    for s in staende(name):
        print("  %-14s aufgehoben %s  Welt-Schnappschuss: %s%s" % (
            s.get("stand"), s.get("gesichert"), s.get("snapshot") or "keiner",
            "  (= installiert)" if s.get("stand") == ist else ""))
    if not staende(name):
        print("  (noch keiner: Staende entstehen beim ersten Einspielen nach 2026-11-23)")
    return 0


def _paper_staende():
    """[(version, bau)] aus den Compose-Sicherungen, neueste zuerst, ohne Doppelte."""
    gesehen, aus = set(), []
    for p in sorted(glob.glob("/opt/mc/docker-compose.yml.vor-paper-*"), reverse=True):
        m = re.search(r"vor-paper-([0-9][0-9.]*)-(\d+)-\d+$", p)
        if m and m.groups() not in gesehen:
            gesehen.add(m.groups())
            aus.append(m.groups())
    return aus


def zurueck(name, ziel, mit_welt, live, probestart=True):
    """Programm (bei Factorio mit Mods) auf einen aufgehobenen Stand, wahlweise mit Welt.
    Dieselben Schutzschritte wie beim Einspielen: niemand wird gestoert, Wartung,
    herunterfahren, sichern, probeweise starten."""
    g = spiel(name)
    if not g:
        sagen("unbekanntes Spiel '%s'" % name)
        return 3
    if name == "minecraft":
        if mit_welt:
            sagen("minecraft: --mit-welt gibt es hier nicht. Innerhalb einer Version laedt ein "
                  "aelterer Paper-Bau die Welt unveraendert; ein Wechsel der Hauptversion "
                  "zurueck braucht die Welt-Sicherung von Hand (arbiter --list-snapshots minecraft).")
            return 3
        kandidaten = _paper_staende()
        if ziel:
            kandidaten = [k for k in kandidaten if "%s-%s" % k == ziel]
        if not kandidaten:
            sagen("minecraft: kein Paper-Stand %s gefunden (spiel-aktualisieren minecraft --staende)"
                  % (ziel or ""))
            return 1
        v, b = kandidaten[0]
        cmd = [PAPER, "--version", v, "--bau", b] + (["--live"] if live else [])
        sagen("minecraft: Paper zurueck auf %s Bau %s ueber %s" % (v, b, os.path.basename(PAPER)))
        rc, out = lauf(cmd, timeout=1800)
        for z in out.strip().splitlines()[-6:]:
            sagen("   " + z)
        if rc == 0 and live:
            halten_setzen(name, "%s-%s" % (v, b))
        return 4 if rc == 3 else rc

    installiert = stand_lesen(g)
    ist, fehler = _leitstand_vorher(g, installiert)
    if fehler:
        sagen("%s: %s -> nichts angefasst" % (name, fehler))
        return 1
    kandidaten = [s for s in staende(name) if s.get("stand") != ist]
    if ziel:
        kandidaten = [s for s in kandidaten if s.get("stand") == ziel]
    if not kandidaten:
        sagen("%s: kein aufgehobener Stand%s ausser dem installierten (%s). "
              "Liste: spiel-aktualisieren %s --staende"
              % (name, (" '%s'" % ziel) if ziel else "", ist or "?", name))
        return 1
    s = kandidaten[0]
    snapshot = s.get("snapshot")
    if mit_welt and not snapshot:
        sagen("%s: zu Stand %s ist kein Welt-Schnappschuss vermerkt, --mit-welt geht nicht. "
              "Ohne --mit-welt bleibt die Welt, oder von Hand: arbiter --list-snapshots %s"
              % (name, s["stand"], name))
        return 1
    if mit_welt:
        # Vorab pruefen, ob es die Datei noch gibt (Rotation 30 je Welt): erst NACH dem
        # Programmtausch festzustellen, dass die Welt fehlt, liesse einen halben Rueckweg.
        rc, out = arbiter("--list-snapshots", name)
        if snapshot not in out:
            sagen("%s: der Schnappschuss %s ist nicht mehr da (rotiert?) -> nichts angefasst"
                  % (name, snapshot))
            return 1

    z = zustand(name)
    if z.get("error"):
        sagen("%s: Zustand nicht lesbar (%s) -> abgebrochen" % (name, z["error"]))
        return 1
    if (z.get("players") or 0) > 0:
        sagen("%s: es spielen gerade %d Person(en). Nichts angefasst." % (name, z["players"]))
        return 4
    lief_vorher = bool(z.get("service_active"))
    sagen("%s: %s -> %s%s, Server %s%s" % (
        name, ist or "?", s["stand"], " mit Welt %s" % snapshot if mit_welt else " (Welt bleibt)",
        "laeuft" if lief_vorher else "schlaeft", "" if live else "  [TROCKENLAUF, --live fehlt]"))
    if not live:
        sagen("   wuerde: Wartung setzen, %saktuellen Stand %s aufheben, Programm%s zurueckspielen, "
              "%shalten, probeweise starten" % ("Server stoppen, " if lief_vorher else "", ist,
                                                " und Mods" if (g.get("update") or {}).get("kind") == "factorio" else "",
                                                "Welt einspielen, " if mit_welt else ""))
        return 0

    sperre = open(os.path.join(BASE, "update-%s.lock" % name), "w")
    try:
        fcntl.flock(sperre, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sagen("%s: ein Update laeuft bereits" % name)
        return 1
    wartung_gesetzt = False
    try:
        rc, out = arbiter("--wartung-an", name, "--reparatur", "--grund", "Rueckweg laeuft (spiel-aktualisieren)")
        if rc != 0:
            sagen("%s: Wartung liess sich nicht setzen -> abgebrochen (%s)" % (name, out[-200:]))
            return 1
        wartung_gesetzt = True
        if lief_vorher:
            sagen("   Server herunterfahren")
            ok, meldung = herunterfahren(name)
            if not ok:
                sagen("   FEHLER: %s -> nichts zurueckgespielt" % meldung)
                return 1
        rc, out = arbiter("--snapshot", name, *_probewelt_arg(name), "--topf", "vor-einspielen",
                          "--wer", "system:zurueck", live=True)
        # Den abgeloesten Stand ebenfalls aufheben: so fuehrt derselbe Befehl wieder vorwaerts.
        ok, meldung = stand_sichern(g, ist, _snapshot_datei(name, out) if rc == 0 else None,
                                    schonen=(s["stand"],))
        if not ok:
            sagen("   FEHLER: %s -> nichts zurueckgespielt" % meldung)
            return 1
        sagen("   " + meldung)
        ok, meldung = stand_zurueckspielen(g, s["stand"])
        if not ok:
            sagen("   FEHLER: %s" % meldung)
            return 1
        sagen("   " + meldung)
        ok, meldung = nach_update(g.get("update") or {}, False)
        if not ok:
            sagen("   FEHLER in der Nacharbeit: %s" % meldung)
            return 1
        if mit_welt:
            rc, out = arbiter("--restore", name, snapshot, live=True)
            if rc != 0:
                sagen("   FEHLER: Welt liess sich nicht einspielen (rc=%d): %s" % (rc, out.strip()[-200:]))
                return 1
            sagen("   Welt %s eingespielt (der Stand davor liegt in vor-einspielen)" % snapshot)
        leitstand_setzen(name, s["stand"])
        halten_setzen(name, s["stand"])
        sagen("   gehalten auf %s: der Nachtlauf laesst %s aus bis "
              "'spiel-aktualisieren %s --freigeben'" % (s["stand"], name, name))
    finally:
        if wartung_gesetzt:
            arbiter("--wartung-aus", name)
            sagen("   Wartung geloest")
        try:
            fcntl.flock(sperre, fcntl.LOCK_UN)
        except Exception:
            pass
    if not probestart:
        return 0
    return probe_starten(name, g, lief_vorher)


# ── Welt hochziehen ────────────────────────────────────────────

def welt_hochziehen(name, welt, live):
    """Eine festgelegte Welt auf den Leitstand bringen, mit Netz.

    Ablauf: niemand spielt, Wartung, herunterfahren, Schnappschuss DIESER Welt (Pflicht:
    ohne ihn kein Rueckweg, denn der neue Stand schreibt die Welt beim ersten Speichern
    um), Festlegung aufheben, Probestart mit dieser Welt bis joinbar. Kommt sie nicht
    hoch, wird die Festlegung wiederhergestellt und der Schnappschuss eingespielt.
    rc 0 fertig · 1 Fehler (zurueckgerollt) · 3 nichts zu tun · 4 es wird gespielt."""
    g = spiel(name)
    if not g:
        sagen("unbekanntes Spiel '%s'" % name)
        return 3
    alt = festgelegte(name).get(welt)
    if not alt:
        sagen("%s: Welt %s ist auf keinen Stand festgelegt, sie folgt schon dem Leitstand %s"
              % (name, welt, leitstand(g) or "?"))
        return 3
    ziel = leitstand(g)
    z = zustand(name)
    if z.get("error"):
        sagen("%s: Zustand nicht lesbar (%s) -> abgebrochen" % (name, z["error"]))
        return 1
    if (z.get("players") or 0) > 0:
        sagen("%s: es spielen gerade %d Person(en). Nichts angefasst." % (name, z["players"]))
        return 4
    lief_vorher = bool(z.get("service_active"))
    vorher_aktiv = aktive_welt(name)
    sagen("%s: Welt %s von Stand %s auf %s, Server %s%s" % (
        name, welt, alt, ziel or "?", "laeuft" if lief_vorher else "schlaeft",
        "" if live else "  [TROCKENLAUF, --live fehlt]"))
    if not live:
        sagen("   wuerde: Wartung setzen, %sWelt %s sichern, Festlegung aufheben, mit %s "
              "probeweise starten, bei Fehler Festlegung und Sicherung zurueck"
              % ("Server stoppen, " if lief_vorher else "", welt, ziel))
        return 0

    sperre = open(os.path.join(BASE, "update-%s.lock" % name), "w")
    try:
        fcntl.flock(sperre, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sagen("%s: ein Update laeuft bereits" % name)
        return 1
    wartung_gesetzt = False
    try:
        rc, out = arbiter("--wartung-an", name, "--grund", "Welt %s wird hochgezogen" % welt)
        if rc != 0:
            sagen("%s: Wartung liess sich nicht setzen -> abgebrochen (%s)" % (name, out[-200:]))
            return 1
        wartung_gesetzt = True
        if lief_vorher:
            sagen("   Server herunterfahren")
            arbiter("--sleep", name, live=True)
            time.sleep(5)
        rc, out = arbiter("--snapshot", name, "--world", welt, "--topf", "vor-einspielen",
                          "--wer", "system:hochziehen", live=True)
        snapshot = _snapshot_datei(name, out) if rc == 0 else None
        if not snapshot:
            sagen("   FEHLER: Welt %s liess sich nicht sichern (rc=%d) -> nichts angefasst. %s"
                  % (welt, rc, out.strip()[-200:]))
            return 1
        sagen("   Welt gesichert: %s" % snapshot)
        rc, out = arbiter("--welt-stand", name, welt, "leitstand", live=True)
        if rc != 0:
            sagen("   FEHLER: Festlegung liess sich nicht aufheben: %s" % out.strip()[-200:])
            return 1
        sagen("   Festlegung aufgehoben")
    finally:
        if wartung_gesetzt:
            arbiter("--wartung-aus", name)
            sagen("   Wartung geloest")
        try:
            fcntl.flock(sperre, fcntl.LOCK_UN)
        except Exception:
            pass

    # Probestart IMMER mit dieser Welt, danach die vorher aktive wieder einstellen.
    rc = probe_starten(name, g, False, welt=welt)
    if rc != 0:
        sagen("   Rueckweg: Festlegung auf %s und Sicherung %s zurueck" % (alt, snapshot))
        arbiter("--welt-stand", name, welt, alt, live=True)
        if not schlafen_wenn_leer(name):
            sagen("   Sicherung NICHT eingespielt, solange gespielt wird. Danach von Hand: "
                  "arbiter --restore %s %s --live" % (name, snapshot))
            rc2 = 0
        else:
            rc2, out = arbiter("--restore", name, snapshot, live=True)
        if rc2 != 0:
            sagen("   FEHLER: Sicherung liess sich nicht einspielen (rc=%d), von Hand: "
                  "arbiter --restore %s %s --live" % (rc2, name, snapshot))
    if vorher_aktiv and vorher_aktiv != welt:
        arbiter("--welt-aktiv", name, vorher_aktiv, live=True)
    if lief_vorher:
        sagen("   Ausgangszustand: Server wieder starten")
        arbiter("--wake", name, *(["--world", vorher_aktiv] if vorher_aktiv else []), live=True)
    sagen("%s: %s" % (name, "Welt %s laeuft jetzt mit %s" % (welt, ziel) if rc == 0
                      else "Welt %s bleibt auf %s" % (welt, alt)))
    return rc


# ── Nachtlauf ──────────────────────────────────────────────────

def _versionen_lesen():
    """(spiele, fehler). spiele = versionen.json['spiele'], wenn frisch genug."""
    try:
        with open(VERSIONEN_FILE) as f:
            v = json.load(f)
    except (OSError, ValueError) as e:
        return None, "versionen.json nicht lesbar (%s)" % e
    try:
        stand = calendar.timegm(time.strptime(v["stand"], "%Y-%m-%dT%H:%M:%SZ"))
    except (KeyError, ValueError):
        return None, "versionen.json ohne lesbaren Zeitstempel"
    alter = time.time() - stand
    if alter > VERSIONEN_MAX_ALTER_S:
        return None, ("versionen.json ist %d h alt, der Waechter auf host lief heute nicht; "
                      "ohne frische Messung wird nichts eingespielt" % (alter // 3600))
    return v.get("spiele") or {}, None


def _versionen_nachtragen(name, mods=False):
    """Nach erfolgreichem Einspielen den Eintrag als aktuell markieren, damit die
    Admin-Seite nicht bis zur naechsten Messung 'hinterher' zeigt."""
    try:
        with open(VERSIONEN_FILE) as f:
            v = json.load(f)
        e = (v.get("spiele") or {}).get(name)
        if not e:
            return
        if mods:
            e["mods_hinterher"] = []
        else:
            e["installiert"], e["hinterher"] = e.get("aktuell"), False
        tmp = VERSIONEN_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(v, f, indent=1)
        os.chmod(tmp, 0o644)
        os.replace(tmp, VERSIONEN_FILE)
    except (OSError, ValueError):
        pass


def _ist_sprung(name, e):
    """Patch oder Sprung? Ein Sprung migriert die Welt unumkehrbar und bleibt beim Owner.
    Steam-Builds kennen keine Serie: dort entscheidet der Hersteller, sie gelten als Patch."""
    alt, neu = e.get("installiert"), e.get("aktuell")
    if name == "factorio":
        return _serie(alt) != _serie(neu)
    if name == "minecraft":
        # '26.2-134' -> '26.2'. paper-aktualisieren bleibt ohnehin in seiner Linie, das hier
        # haelt nur die Meldung ehrlich, falls der Waechter einmal die naechste Linie misst.
        return (alt or "").split("-")[0] != (neu or "").split("-")[0]
    return False


def auto(live, als_json=False):
    """Nachtlauf. Nur was laut Waechter hinterherliegt, nur Patches, nur ohne Spieler,
    nichts Gehaltenes. Jedes Spiel einzeln: ein Fehler bei einem haelt die anderen nicht auf."""
    spiele, fehler = _versionen_lesen()
    ergebnisse = []

    def merken(name, status, meldung="", von=None, nach=None, art="server"):
        ergebnisse.append({"spiel": name, "art": art, "status": status, "von": von,
                           "nach": nach, "meldung": meldung})
        sagen("auto %s (%s): %s%s" % (name, art, status, (" - " + meldung) if meldung else ""))

    if fehler:
        merken("*", "fehler", fehler)
    else:
        kandidaten = automatische_spiele() + (["minecraft"] if "minecraft" in spiele else [])
        for name in kandidaten:
            e = spiele.get(name) or {}
            if not e.get("hinterher"):
                continue
            von, nach = e.get("installiert"), e.get("aktuell")
            if nach and leitstand_datei(name) == nach:
                # Der Waechter liest den Stand auf der Platte. Lief zuletzt eine festgelegte
                # Welt, ist das ihr alter Stand, obwohl der Leitstand laengst aktuell ist.
                merken(name, "aktuell", "Leitstand ist %s, auf der Platte liegt der Stand "
                       "einer festgelegten Welt" % nach, von, nach)
                continue
            if gehalten(name):
                merken(name, "gehalten", "nach --zurueck auf %s festgehalten, freigeben mit "
                       "'spiel-aktualisieren %s --freigeben'" % (gehalten(name), name), von, nach)
                continue
            if _ist_sprung(name, e):
                merken(name, "sprung", "migriert die Welt unumkehrbar, bleibt deine Entscheidung"
                       + (": spiel-aktualisieren %s --live" % name if name != "minecraft"
                          else ": paper-aktualisieren --version <v> --bau <n> --live"), von, nach)
                continue
            if not live:
                merken(name, "geplant", "", von, nach)
                continue
            if name == "minecraft":
                rc, out = lauf([PAPER, "--live"], timeout=1800)
                for z in out.strip().splitlines()[-3:]:
                    sagen("   " + z)
            else:
                rc = aktualisieren(name, True)
            if rc == 0:
                _versionen_nachtragen(name)
                merken(name, "eingespielt", "", von, nach)
            elif (rc == 4) or (name == "minecraft" and rc == 3):
                merken(name, "spieler", "es wurde gespielt, naechste Nacht erneut", von, nach)
            else:
                merken(name, "fehler", "rc=%d, Einzelheiten: journalctl -u spiel-aktualisieren-auto "
                       "oder Probelauf 'spiel-aktualisieren %s'" % (rc, name), von, nach)
        for g in registry():
            m = ((g.get("update") or {}).get("mods") or {})
            e = spiele.get(g["name"]) or {}
            if m.get("kind") != "workshop" or not e.get("mods_hinterher"):
                continue
            name, anzahl = g["name"], len(e["mods_hinterher"])
            if not live:
                merken(name, "geplant", "%d Mod(s)" % anzahl, art="mods")
                continue
            rc = aktualisieren(name, True, mods=True)
            if rc == 0:
                _versionen_nachtragen(name, mods=True)
                merken(name, "eingespielt", "%d Mod(s)" % anzahl, art="mods")
            elif rc == 4:
                merken(name, "spieler", "es wurde gespielt, naechste Nacht erneut", art="mods")
            else:
                merken(name, "fehler", "rc=%d" % rc, art="mods")

    bericht = {"stand": time.strftime("%Y-%m-%dT%H:%M:%S"), "live": live, "ergebnisse": ergebnisse}
    if live:
        try:
            with open(AUTO_ERGEBNIS + ".tmp", "w") as f:
                json.dump(bericht, f, indent=1)
            os.chmod(AUTO_ERGEBNIS + ".tmp", 0o644)
            os.replace(AUTO_ERGEBNIS + ".tmp", AUTO_ERGEBNIS)
        except OSError:
            pass
    if als_json:
        # Letzte Zeile, damit der Aufrufer (Waechter auf host) sie ohne Parser findet.
        print(json.dumps(bericht, ensure_ascii=False))
    return 1 if any(x["status"] == "fehler" for x in ergebnisse) else 0


def main():
    args = [a for a in sys.argv[1:]]
    live = "--live" in args
    probestart = "--ohne-probestart" not in args
    mods = "--mods" in args
    namen = [a for a in args if not a.startswith("-")]

    if os.geteuid() != 0:
        print("Das Werkzeug braucht root (systemctl, runuser, Schreibrechte in den "
              "Spiel-Verzeichnissen).", file=sys.stderr)
        return 1
    if not os.path.isfile(GAMES_JSON):
        print("Registry %s fehlt: laeuft dieses Werkzeug auf dem richtigen Wirt?" % GAMES_JSON,
              file=sys.stderr)
        return 1

    if "--nur-pruefen" in args and "--json" in args:
        print(json.dumps(wege_json()))
        return 0
    if "--nur-pruefen" in args:
        for g in registry():
            pruefen(g["name"])
        return 0

    if "--programm-fuer-welt" in args:
        i = args.index("--programm-fuer-welt")
        welt = args[i + 1] if i + 1 < len(args) else ""
        spiele_namen = [n for n in namen if n != welt]
        if len(spiele_namen) != 1 or not re.match(r"^[a-z0-9-]{3,24}$", welt):
            print("--programm-fuer-welt braucht genau ein Spiel und eine Welt", file=sys.stderr)
            return 1
        return programm_fuer_welt(spiele_namen[0], welt)
    if "--welt-hochziehen" in args:
        i = args.index("--welt-hochziehen")
        welt = args[i + 1] if i + 1 < len(args) else ""
        spiele_namen = [n for n in namen if n != welt]
        if len(spiele_namen) != 1 or not re.match(r"^[a-z0-9-]{3,24}$", welt):
            print("--welt-hochziehen braucht genau ein Spiel und eine Welt: "
                  "spiel-aktualisieren <spiel> --welt-hochziehen <welt> --live", file=sys.stderr)
            return 1
        return welt_hochziehen(spiele_namen[0], welt, live)
    if "--auto" in args:
        return auto(live, als_json="--json" in args)
    if "--staende" in args:
        return max([staende_zeigen(n) for n in namen] or [1])
    if "--freigeben" in args:
        for n in namen:
            sagen("%s: %s" % (n, "Halt aufgehoben, der Nachtlauf nimmt es wieder mit"
                              if halten_loesen(n) else "war nicht gehalten"))
        return 0 if namen else 1
    if "--zurueck" in args:
        i = args.index("--zurueck")
        ziel = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("-") else None
        spiele_namen = [n for n in namen if n != ziel]
        if len(spiele_namen) != 1:
            print("--zurueck braucht genau ein Spiel: spiel-aktualisieren <spiel> --zurueck "
                  "[<stand>] [--mit-welt] --live", file=sys.stderr)
            return 1
        return zurueck(spiele_namen[0], ziel, "--mit-welt" in args, live, probestart)

    if "--alle" in args:
        namen = ([g["name"] for g in registry()
                  if ((g.get("update") or {}).get("mods") or {}).get("kind") == "workshop"]
                 if mods else automatische_spiele())
        sagen("alle Spiele mit %s: %s" % ("Mod-Weg" if mods else "automatischem Weg",
                                          ", ".join(namen) or "(keine)"))
    if not namen:
        print("Kein Spiel genannt. Beispiele:\n"
              "  spiel-aktualisieren --nur-pruefen        Stand aller Spiele, aendert nichts\n"
              "  spiel-aktualisieren valheim              Trockenlauf mit Plan\n"
              "  spiel-aktualisieren valheim --live       einspielen\n"
              "  spiel-aktualisieren --alle --live        alle mit automatischem Weg",
              file=sys.stderr)
        return 1

    schlechtester = 0
    for n in namen:
        rc = aktualisieren(n, live, probestart, mods=mods)
        schlechtester = max(schlechtester, rc)
    return schlechtester


if __name__ == "__main__":
    sys.exit(main())
