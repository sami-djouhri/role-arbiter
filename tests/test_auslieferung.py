#!/usr/bin/env python3
"""Prueft die Trennung von Sichern und Ausliefern (cmd_ausliefern + Scrubber).

Anlass 2026-10-17: die Welt-Archive des Nachtlaufs wurden 1:1 in den Ordner gespiegelt,
aus dem die Clan-Seite ihre Downloads ausliefert -- und zwar an jedes freigeschaltete
Mitglied (`require_verified`, nicht `require_admin`). In sieben der neun Archive standen
damit Zugangsdaten im Klartext: das ueber alle Spiele gemeinsame Beitritts-Passwort und
die RCON-/Admin-Passwoerter von Zomboid, Avorion und DayZ.

Der wichtigste Fall hier ist Nummer 5: die GEGENPROBE, nicht die Ersetzung, ist der
Schutz. Ein Scrubber, der sein Format verfehlt, aendert nichts und meldet trotzdem
Erfolg -- das ist die Fehlerform, die wie Normalbetrieb aussieht. Fall 5c prueft den
Grenzfall, auf den es ankommt: derselbe Wert in einer Datei, die KEINE Regel nennt.

Laeuft ohne Wirt: run()/audit()/Registry werden ersetzt.
"""
import importlib.util, io, json, os, sys, tarfile, tempfile, time

_HIER = os.path.dirname(os.path.abspath(__file__))
# Dieselbe Fallback-Kette wie test_timers.py: im Repo liegt arbiter.py einen Ordner
# daneben, auf dem Wirt flach ueber den Tests. Ohne die Kette braeuchte der Lauf dort
# ein Pfad-Argument, und wer es vergisst, liest einen FileNotFoundError statt eines
# Testergebnisses.
_STD = next(
    (p for p in (os.path.join(_HIER, "..", "arbiter", "arbiter.py"),
                 os.path.join(_HIER, "..", "arbiter.py"),
                 "/opt/game-arbiter/arbiter.py") if os.path.isfile(p)),
    os.path.join(_HIER, "..", "arbiter", "arbiter.py"))
_PFAD = sys.argv[1] if (len(sys.argv) > 1 and sys.argv[1].endswith(".py")
                        and os.path.isfile(sys.argv[1])) else _STD
spec = importlib.util.spec_from_file_location("arb", _PFAD)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

LOG = []
m.audit = lambda msg: LOG.append(msg)
m.run = lambda cmd, timeout=None: (0, "", "")

fails = []
def t(name, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  " + detail) if detail else ""))
    if not cond:
        fails.append(name)

tmpd = tempfile.mkdtemp()
m.GS_DIR = os.path.join(tmpd, "game-saves")
m.METRICS_FILE = os.path.join(tmpd, "textfile", "spiele.prom")
m.AUSLIEFER_STAND = os.path.join(tmpd, "ausliefern.json")
AUS = os.path.join(tmpd, "dashboard", "worlds")
PROM = os.path.join(os.path.dirname(m.METRICS_FILE), "spiele-ausliefern.prom")
os.makedirs(m.GS_DIR, exist_ok=True)
os.makedirs(os.path.dirname(m.METRICS_FILE), exist_ok=True)

GEHEIM = "Green!sehrGeheim42"          # 18 Zeichen, lang genug fuer die Gegenprobe
RCONPW = "rcon-xyzabc-123456789012"    # 24 Zeichen


def tar_bauen(pfad, dateien):
    """dateien: {name: bytes}. Erzeugt ein .tar.gz wie der Nachtlauf."""
    os.makedirs(os.path.dirname(pfad), exist_ok=True)
    with tarfile.open(pfad, "w:gz") as tf:
        for name, inhalt in dateien.items():
            info = tarfile.TarInfo(name)
            info.size = len(inhalt)
            info.mtime = int(time.time())
            tf.addfile(info, io.BytesIO(inhalt))


def tar_lesen(pfad):
    with tarfile.open(pfad, "r:gz") as tf:
        return {msg.name: tf.extractfile(msg).read() for msg in tf if msg.isfile()}


# ─────────────────────────────────────────────────────────────────────────────
print("1. _geheimnis_leeren trifft beide Formate und laesst den Rest stehen")

ini = ("RCONPort=16263\n"
       "RCONPassword=%s\n"
       "SandboxVars=greenleaf\n"
       "Password=%s\n" % (RCONPW, GEHEIM))
neu, werte, ohne = m._geheimnis_leeren(
    ini, {"format": "ini", "schluessel": ["RCONPassword", "Password"]})
t("ini: RCONPassword geleert", "RCONPassword=\n" in neu)
t("ini: Password geleert", "Password=\n" in neu)
t("ini: der Port bleibt stehen", "RCONPort=16263" in neu)
t("ini: andere Zeilen unberuehrt", "SandboxVars=greenleaf" in neu)
t("ini: beide Werte fuer die Gegenprobe gemerkt", werte == {RCONPW, GEHEIM},
  "%d Werte" % len(werte))
t("ini: kein Schluessel ohne Treffer", ohne == [], str(ohne))

cfg = ('hostname = "Greenleaf";          // Servername\n'
       'password = "%s";                 // Beitritts-Passwort\n'
       'passwordAdmin = "geheim-admin-1";// Admin/RCon\n' % GEHEIM)
neu, werte, ohne = m._geheimnis_leeren(
    cfg, {"format": "quoted", "schluessel": ["password", "passwordAdmin"]})
t("quoted: Wert weg, Anfuehrungszeichen bleiben", 'password = "";' in neu)
t("quoted: der Kommentar dahinter bleibt", "// Beitritts-Passwort" in neu, neu)
t("quoted: hostname unberuehrt", 'hostname = "Greenleaf";' in neu)

js = ('{\n  "name": "Greenleaf",\n  "game_password": "%s",\n'
      '  "token": "",\n  "visibility": {"public": false}\n}\n' % GEHEIM)
neu, werte, ohne = m._geheimnis_leeren(
    js, {"format": "quoted", "schluessel": ["game_password", "token"]})
t("json: Wert geleert, Komma bleibt", '"game_password": "",' in neu, neu)
t("json: leerer token zaehlt als Treffer, nicht als Fehlen", ohne == [], str(ohne))
t("json: leerer Wert kommt NICHT in die Gegenprobe", werte == {GEHEIM},
  "%d Werte" % len(werte))
t("json bleibt lesbar", json.loads(neu).get("game_password") == "")

print("1b. Format 'yaml': Trenner ':', Wert nackt oder in beiderlei Anfuehrungszeichen")
# YAML haelt denselben Wert in drei Formen. Alle drei muessen zu 'KEY:' werden, und
# das ist gueltiges YAML fuer null.
yml = ("storage-method: h2\n"
       "data:\n"
       "  password: %s\n"
       "  token: ''\n"
       '  BotToken: "%s"\n'
       "  address: localhost\n" % (GEHEIM, RCONPW))
neu, werte, ohne = m._geheimnis_leeren(
    yml, {"format": "yaml", "schluessel": ["password", "token", "BotToken"]})
t("yaml: nackter Wert geleert", "  password:\n" in neu, repr(neu))
t("yaml: einfache Anfuehrungszeichen geleert", "  token:\n" in neu, repr(neu))
t("yaml: doppelte Anfuehrungszeichen geleert", "  BotToken:\n" in neu, repr(neu))
t("yaml: Einrueckung bleibt", "\n  password:" in neu)
t("yaml: andere Zeilen unberuehrt",
  "storage-method: h2" in neu and "address: localhost" in neu)
# Die Werte gehen OHNE ihre Anfuehrungszeichen in die Gegenprobe. Sonst wuerde nach
# '"wert"' gesucht und derselbe Wert in einer Datei, die ihn nackt schreibt, entginge --
# also genau der Fall, fuer den die Gegenprobe da ist.
t("yaml: nur die echten Werte in der Gegenprobe", werte == {GEHEIM, RCONPW},
  "%d Werte: %s" % (len(werte), sorted(len(w) for w in werte)))
t("yaml: entquotet, nicht mit Anfuehrungszeichen",
  all(not w.startswith(("'", '"')) for w in werte), str(sorted(len(w) for w in werte)))
t("yaml: der leere String faellt weg", "''" not in werte and "" not in werte)
# ⚠️ Der Grund, warum es ein eigenes Format ist und nicht 'ini' mit erweitertem
# Trenner: ini kennt nur '=' und haette hier NICHTS getroffen.
neu2, _, ohne2 = m._geheimnis_leeren(
    "  password: %s\n" % GEHEIM, {"format": "ini", "schluessel": ["password"]})
t("'ini' trifft eine YAML-Zeile NICHT", GEHEIM in neu2)
t("und meldet sich als Schluessel ohne Treffer", ohne2 == ["password"], str(ohne2))

print("1c. Windows-Zeilenenden (CRLF) in allen drei Formaten")
# GSits data.yml traegt CRLF. Ohne '\r?' vor dem '$' matcht keines der Muster, der
# Scrubber laesst die Datei unangetastet und meldet nichts -- die Fehlerform, die wie
# Normalbetrieb aussieht. Gefunden am 2026-10-17 durch die eigene
# 'greift in keiner Datei'-Meldung, nicht beim Lesen des Codes.
for fmt, zeile, schluessel, erwartet in [
        ("ini",    "RCONPassword=%s\r\n" % RCONPW,          "RCONPassword", "RCONPassword=\r\n"),
        ("quoted", 'password = "%s";  // x\r\n' % GEHEIM,   "password",     'password = "";  // x\r\n'),
        ("yaml",   "  password: %s\r\n" % GEHEIM,           "password",     "  password:\r\n")]:
    neu, w, ohne = m._geheimnis_leeren(zeile, {"format": fmt, "schluessel": [schluessel]})
    t("%s: CRLF-Zeile wird geleert" % fmt, neu == erwartet, repr(neu))
    t("%s: kein Schluessel ohne Treffer" % fmt, ohne == [], str(ohne))
    t("%s: das \\r bleibt erhalten" % fmt, neu.endswith("\r\n"), repr(neu[-4:]))
    t("%s: der Wert kommt ohne \\r in die Gegenprobe" % fmt,
      all(not x.endswith("\r") for x in w), str([repr(x[-3:]) for x in w]))
# Und der Pruefer: ein CRLF-Wert darf nicht um ein Zeichen zu lang gemeldet werden.
funde_crlf = m._verdaechtige_zeilen("  password: %s\r\n" % GEHEIM)
t("Pruefer meldet die CRLF-Zeile", len(funde_crlf) == 1, str(funde_crlf))
t("und zwar mit der richtigen Laenge",
  funde_crlf and funde_crlf[0][2] == len(GEHEIM),
  "%s gegen %d" % (funde_crlf[0][2] if funde_crlf else "-", len(GEHEIM)))

print("2. Der Schluessel ist am Zeilenanfang verankert")
# Sonst traefe 'Password' auch 'RCONPassword' und wuerde den laengeren Schluessel
# als erledigt ausweisen, ohne ihn in der Liste zu haben.
neu, werte, ohne = m._geheimnis_leeren(
    "RCONPassword=%s\n" % RCONPW, {"format": "ini", "schluessel": ["Password"]})
t("'Password' trifft 'RCONPassword' NICHT", "RCONPassword=%s" % RCONPW in neu)
t("und meldet sich als Schluessel ohne Treffer", ohne == ["Password"], str(ohne))

print("3. Der stille Fehlerfall wird laut")
neu, werte, ohne = m._geheimnis_leeren(
    "irgendwas=1\n", {"format": "ini", "schluessel": ["Password"]})
t("Regel ohne Treffer wird gemeldet", ohne == ["Password"], str(ohne))
neu, werte, ohne = m._geheimnis_leeren(
    "Password=%s\n" % GEHEIM, {"format": "gibtsnicht", "schluessel": ["Password"]})
t("unbekanntes Format aendert nichts", "Password=%s" % GEHEIM in neu)
t("und wird gemeldet statt verschluckt", ohne and "unbekannt" in ohne[0], str(ohne))

print("4. _regel_fuer: Globs, auch ueber Verzeichnisgrenzen")
regeln = [{"datei": "Server/*.ini"}, {"datei": "*serverconfig*.txt"},
          {"datei": "*/server.ini"}]
t("Server/greenleaf.ini trifft", m._regel_fuer("Server/greenleaf.ini", regeln) is not None)
t("Saves/.../erosion.ini trifft NICHT",
  m._regel_fuer("Saves/Multiplayer/greenleaf/erosion.ini", regeln) is None)
t("wildwuchs/serverconfig-wildwuchs.txt trifft",
  m._regel_fuer("wildwuchs/serverconfig-wildwuchs.txt", regeln) is not None)
t("Greenleaf/server.ini trifft", m._regel_fuer("Greenleaf/server.ini", regeln) is not None)
t("Worlds/Greenleaf.wld trifft nichts",
  m._regel_fuer("Worlds/Greenleaf.wld", regeln) is None)

# ─────────────────────────────────────────────────────────────────────────────
print("5. Die Gegenprobe ist der eigentliche Schutz")

print("  5a. sauber bereinigt -> nichts uebrig")
quelle = os.path.join(tmpd, "q1.tar.gz")
tar_bauen(quelle, {
    "Server/greenleaf.ini": ("RCONPassword=%s\nPassword=%s\n" % (RCONPW, GEHEIM)).encode(),
    "Saves/Multiplayer/greenleaf/map.bin": b"\x00\x01\x02 Weltdaten " * 100,
})
ziel = os.path.join(tmpd, "z1.tar.gz")
werte, meldungen = m._archiv_bereinigen(
    quelle, ziel, [{"datei": "Server/*.ini", "format": "ini",
                    "schluessel": ["RCONPassword", "Password"]}])
t("beide Werte erfasst", werte == {RCONPW, GEHEIM}, "%d" % len(werte))
t("keine Meldung", meldungen == [], str(meldungen))
t("Gegenprobe findet nichts", m._gegenprobe(ziel, werte) == [])
inhalt = tar_lesen(ziel)
t("die Weltdatei kam bitgleich durch",
  inhalt["Saves/Multiplayer/greenleaf/map.bin"] == b"\x00\x01\x02 Weltdaten " * 100)
t("die Konfiguration ist noch da, nur ohne Werte",
  inhalt["Server/greenleaf.ini"] == b"RCONPassword=\nPassword=\n",
  repr(inhalt["Server/greenleaf.ini"]))

print("  5b. die GRENZE der Gegenprobe: sie kennt nur, was sie selbst entfernt hat")
# Steht ein Geheimnis unter einem Schluessel, den KEINE Regel nennt, findet die
# Gegenprobe es nicht -- sie sucht nach Werten, und diesen Wert hat sie nie gesehen.
# Dagegen gibt es zwei Dinge: `ohne_treffer` (eine Regel, die nicht greift, meldet sich)
# und cmd_pruefen_auslieferung, das die Gegenrichtung geht und nach SCHLUESSELNAMEN
# sucht. Hier wird die Grenze festgehalten, damit niemand sie fuer Deckung haelt.
quelle2 = os.path.join(tmpd, "q2.tar.gz")
tar_bauen(quelle2, {"Server/greenleaf.ini": ("GeheimesWort=%s\n" % GEHEIM).encode()})
ziel2 = os.path.join(tmpd, "z2.tar.gz")
werte2, meldungen2 = m._archiv_bereinigen(
    quelle2, ziel2, [{"datei": "Server/*.ini", "format": "ini",
                      "schluessel": ["Password"]}])
t("ein Schluessel, den die Datei nicht hat, wird gemeldet",
  any("greift in keiner Datei" in x for x in meldungen2), str(meldungen2))
t("es bleibt nichts zu loeschen uebrig (werte leer)", werte2 == set())
t("das Geheimnis steht also noch im Archiv -- das ist die Grenze",
  GEHEIM.encode() in tar_lesen(ziel2)["Server/greenleaf.ini"])
t("und die Gegenprobe kann es nicht finden", m._gegenprobe(ziel2, werte2) == [])

print("  5b3. eine breite Regel meldet 'ohne Treffer' je REGEL, nicht je Datei")
# Am 2026-10-17 lief die Regel 'plugins/*/config.yml' ueber dreissig Dateien im echten
# Minecraft-Archiv. Je Datei gemeldet ergab das 165 Zeilen "Schluessel ohne Treffer",
# und damit sagte die Metrik nichts mehr. Verdaechtig ist ein Schluessel, der in KEINER
# der erfassten Dateien greift -- dann stimmt sein Name oder das Format nicht.
quelle_breit = os.path.join(tmpd, "q-breit.tar.gz")
tar_bauen(quelle_breit, {
    "plugins/A/config.yml": ("password: %s\n" % GEHEIM).encode(),
    "plugins/B/config.yml": b"irgendwas: 1\n",
    "plugins/C/config.yml": b"nochwas: 2\n",
    "plugins/D/config.yml": b"und-noch: 3\n",
})
ziel_breit = os.path.join(tmpd, "z-breit.tar.gz")
w_breit, meld_breit = m._archiv_bereinigen(
    quelle_breit, ziel_breit, [{"datei": "plugins/*/config.yml", "format": "yaml",
                                "schluessel": ["password", "gibtsnirgends"]}])
t("'password' greift in EINER Datei -> keine Meldung",
  not any("'password' greift" in x for x in meld_breit), str(meld_breit))
t("'gibtsnirgends' greift nirgends -> genau EINE Meldung",
  sum(1 for x in meld_breit if "gibtsnirgends" in x) == 1, str(meld_breit))
t("insgesamt eine Meldung, nicht vier", len(meld_breit) == 1, str(meld_breit))
t("und der Wert wurde trotzdem geleert",
  GEHEIM.encode() not in tar_lesen(ziel_breit)["plugins/A/config.yml"])

print("  5b4. Platzhalter kommen nicht in die Gegenprobe")
# JobSystems config.yml traegt als Vorgabe das Wort 'password'. Danach zu suchen ergab
# am 2026-10-17 achtzehn Treffer -- in jeder Datei, die das Wort irgendwo enthaelt --
# und das saubere Archiv wurde deshalb zurueckgehalten.
quelle_ph = os.path.join(tmpd, "q-ph.tar.gz")
tar_bauen(quelle_ph, {
    "plugins/A/config.yml": b"password: password\n",
    "plugins/B/liesmich.txt": b"Hier steht das Wort password in einem Satz.\n",
})
ziel_ph = os.path.join(tmpd, "z-ph.tar.gz")
w_ph, _ = m._archiv_bereinigen(
    quelle_ph, ziel_ph, [{"datei": "plugins/*/config.yml", "format": "yaml",
                          "schluessel": ["password"]}])
t("der Platzhalter steht nicht in der Gegenprobe-Liste", w_ph == set(), str(w_ph))
t("also keine Treffer in der Prosa-Datei", m._gegenprobe(ziel_ph, w_ph) == [])
t("geleert wurde die Zeile dennoch",
  tar_lesen(ziel_ph)["plugins/A/config.yml"] == b"password:\n",
  repr(tar_lesen(ziel_ph)["plugins/A/config.yml"]))

print("  5b2. ein falsch gewaehltes Format leert den Wert, beschaedigt aber die Zeile")
# Begruendung dafuer, dass jede Regel ihr Format ausdruecklich nennt statt es zu raten:
# das ini-Muster liest 'bis Zeilenende' und nimmt die Anfuehrungszeichen mit.
neu2, w2, _ = m._geheimnis_leeren(
    'password = "%s";   // Beitritt\n' % GEHEIM,
    {"format": "ini", "schluessel": ["password"]})
t("der Wert ist weg", GEHEIM not in neu2)
t("aber die Zeile ist keine gueltige cfg mehr", '"";' not in neu2, repr(neu2))

print("  5c. derselbe Wert in einer Datei OHNE Regel")
# Der Grenzfall, auf den es ankommt: das Beitritts-Passwort steht auf diesem Wirt in
# mehreren Dateien. Eine Regel, die nur eine davon kennt, ist nicht genug -- und nur
# die Gegenprobe ueber ALLE Eintraege findet das.
quelle3 = os.path.join(tmpd, "q3.tar.gz")
tar_bauen(quelle3, {
    "Server/greenleaf.ini": ("Password=%s\n" % GEHEIM).encode(),
    "Server/greenleaf_SandboxVars.lua": ("-- joinPassword = %s\n" % GEHEIM).encode(),
})
ziel3 = os.path.join(tmpd, "z3.tar.gz")
werte3, _ = m._archiv_bereinigen(
    quelle3, ziel3, [{"datei": "Server/*.ini", "format": "ini",
                      "schluessel": ["Password"]}])
uebrig = m._gegenprobe(ziel3, werte3)
t("die .ini ist bereinigt", tar_lesen(ziel3)["Server/greenleaf.ini"] == b"Password=\n")
t("die Gegenprobe findet den Wert in der .lua",
  uebrig == ["Server/greenleaf_SandboxVars.lua"], str(uebrig))

print("  5d. ueber die Blockgrenze hinweg")
# Gelesen wird in 1-MiB-Bloecken. Ohne Ueberlappung rutscht ein Wert, der genau auf
# der Grenze liegt, durch -- und zwar ausgerechnet in grossen Weltdateien.
GRENZE = 1 << 20
quelle4 = os.path.join(tmpd, "q4.tar.gz")
tar_bauen(quelle4, {"welt.bin": b"x" * (GRENZE - 5) + GEHEIM.encode() + b"y" * 1000})
t("Wert auf der Blockgrenze wird gefunden",
  m._gegenprobe(quelle4, {GEHEIM}) == ["welt.bin"],
  str(m._gegenprobe(quelle4, {GEHEIM})))

print("  5e. zu kurze Werte werden nicht gesucht")
t("Mindestlaenge ist gesetzt", m.GEHEIM_MIN_LEN >= 6, str(m.GEHEIM_MIN_LEN))
t("kurzer Wert loest keinen Fehlalarm aus",
  m._gegenprobe(quelle4, {"xxx"}) == [])

# ─────────────────────────────────────────────────────────────────────────────
print("6. cmd_ausliefern: der ganze Weg")

m.game_names = lambda: ["zomboid", "valheim"]
_SPECS = {
    "zomboid": {"parent": "/home/zomboid", "world_items": ["Server/{w}*"],
                "geheim": [{"datei": "Server/*.ini", "format": "ini",
                            "schluessel": ["Password"]}]},
    "valheim": {"parent": "/home/valheim", "world_items": ["worlds_local/{W}"]},
}
m._save_spec = lambda name: _SPECS.get(name)
m.game_multi_world = lambda name: name in _SPECS
m.world_info = lambda name: ("greenleaf", ["greenleaf"])
m._expand_world = lambda p, w: p.replace("{w}", w).replace("{W}", w.capitalize())

tar_bauen(m._nightly_ziel("zomboid", "greenleaf", True),
          {"Server/greenleaf.ini": ("Password=%s\n" % GEHEIM).encode()})
tar_bauen(m._nightly_ziel("valheim", "greenleaf", True),
          {"worlds_local/Greenleaf/_main.db": b"Welt ohne Zugangsdaten"})

print("  6a. ohne ausliefern_dir im Profil passiert nichts")
m.PROFILE = {"node": "node18", "roles": {}, "ausliefern_dir": None}
LOG.clear()
t("rc 0 und kein Ziel angelegt", m.cmd_ausliefern() == 0 and not os.path.exists(AUS))

print("  6b. mit Profil: bereinigt bzw. unveraendert kopiert")
m.PROFILE = {"node": "gamehost", "roles": {}, "ausliefern_dir": AUS}
LOG.clear()
rc = m.cmd_ausliefern()
t("kein Fehler", rc == 0, "rc=%d, Log: %s" % (rc, LOG))
zpfad = os.path.join(AUS, "zomboid", "greenleaf.tar.gz")
vpfad = os.path.join(AUS, "valheim", "greenleaf.tar.gz")
t("zomboid ausgeliefert", os.path.exists(zpfad))
t("valheim ausgeliefert", os.path.exists(vpfad))
t("das Passwort steht nicht mehr im zomboid-Archiv",
  tar_lesen(zpfad)["Server/greenleaf.ini"] == b"Password=\n")
t("valheim kam bitgleich durch (keine Regel)",
  tar_lesen(vpfad)["worlds_local/Greenleaf/_main.db"] == b"Welt ohne Zugangsdaten")
txt = open(PROM).read()
t("Metrik: zomboid als bereinigt",
  'welt_auslieferung_bereinigt{spiel="zomboid",welt="greenleaf"} 1' in txt)
t("Metrik: valheim nicht bereinigt (braucht es nicht)",
  'welt_auslieferung_bereinigt{spiel="valheim",welt="greenleaf"} 0' in txt)
t("Metrik: nichts uebrig geblieben",
  'welt_auslieferung_geheimnis_rest{spiel="zomboid",welt="greenleaf"} 0' in txt)
t("Metrik: Fehlersumme 0", "spiele_auslieferung_fehler_gesamt 0" in txt)
t("Metrik: Lauf-Zeitstempel gesetzt", "spiele_auslieferung_lauf_zeitstempel 1" in txt)

print("  6c. zweiter Lauf packt nicht neu")
vorher = os.stat(zpfad).st_mtime_ns
m.cmd_ausliefern()
t("Zielarchiv unangetastet", os.stat(zpfad).st_mtime_ns == vorher)

print("  6d. geaenderte Regel erzwingt den Neubau")
_SPECS["zomboid"]["geheim"][0]["schluessel"] = ["Password", "RCONPassword"]
LOG.clear()
m.cmd_ausliefern()
t("Neubau gelaufen", any("ausliefern:zomboid" in x for x in LOG), str(LOG))
txt = open(PROM).read()
t("der fehlende Schluessel wird gezaehlt",
  'welt_auslieferung_regel_ohne_treffer{spiel="zomboid",welt="greenleaf"} 1' in txt, txt)

print("  6e. scheitert die Gegenprobe, wird NICHTS ausgeliefert")
# Lieber ein fehlender Download (sieht wie ein Defekt aus und ist einer) als ein
# liegengebliebenes unbereinigtes Archiv (sieht wie Normalbetrieb aus und ist das Leck).
_SPECS["zomboid"]["geheim"][0]["schluessel"] = ["Password"]
tar_bauen(m._nightly_ziel("zomboid", "greenleaf", True), {
    "Server/greenleaf.ini": ("Password=%s\n" % GEHEIM).encode(),
    "Server/greenleaf_SandboxVars.lua": ("-- %s\n" % GEHEIM).encode(),
})
LOG.clear()
rc = m.cmd_ausliefern()
t("Lauf meldet einen Fehler", rc == 1, "rc=%d" % rc)
t("das alte Archiv ist WEG, nicht liegengeblieben", not os.path.exists(zpfad))
t("kein .tmp liegengelassen", not os.path.exists(zpfad + ".tmp"))
t("die Begruendung steht im Protokoll",
  any("ABGEBROCHEN" in x and "Zugangsdatum" in x for x in LOG), str(LOG))
t("der Wert selbst steht NICHT im Protokoll",
  not any(GEHEIM in x for x in LOG))
txt = open(PROM).read()
t("Metrik nennt die Restfunde",
  'welt_auslieferung_geheimnis_rest{spiel="zomboid",welt="greenleaf"} 1' in txt, txt)
t("Metrik: Fehlersumme 1", "spiele_auslieferung_fehler_gesamt 1" in txt)
t("valheim ist davon unberuehrt", os.path.exists(vpfad))

print("  6f. Archive verschwundener Welten werden abgeraeumt")
verwaist = os.path.join(AUS, "terraria", "abgeschafft.tar.gz")
os.makedirs(os.path.dirname(verwaist), exist_ok=True)
tar_bauen(verwaist, {"x": b"alt"})
fremd = os.path.join(AUS, "LIESMICH.txt")
with open(fremd, "w") as f:
    f.write("gehoert dem Dashboard")
LOG.clear()
m.cmd_ausliefern()
t("verwaistes Archiv entfernt", not os.path.exists(verwaist))
t("und die Entfernung ist protokolliert",
  any("keine Welt dazu" in x for x in LOG), str(LOG))
t("fremde Datei im Ordner bleibt unangetastet", os.path.exists(fremd))

# ─────────────────────────────────────────────────────────────────────────────
print("7. cmd_pruefen_auslieferung: die Gegenrichtung (nach NAMEN, nicht nach Werten)")
# Das ist der Waechter fuer die Grenze aus Fall 5b. Er findet, was keine Regel kennt.
PRUEFPROM = os.path.join(os.path.dirname(m.METRICS_FILE),
                         "spiele-auslieferung-pruefung.prom")

print("  7a. _verdaechtige_zeilen: Verdacht am Namen, Harmlosigkeit am Wert")
probe = ("\n".join([
    "RCONPort=16263",                        # Name verdaechtig, Wert eine Zahl
    "rconIp=127.0.0.1",                      # Name verdaechtig, Wert eine lokale Adresse
    "DiscordToken=",                         # leer
    "RCONPassword=%s" % RCONPW,              # echter Fund
    "# password=steht-im-Archiv-trotzdem",   # '#' faellt an der Zuweisungs-Regex durch
    "Hinweis=enthaelt das Wort password",     # Name unverdaechtig
    'game_password: "%s",' % GEHEIM,         # echter Fund, JSON-Form
    "Authenticated=true",                    # Name verdaechtig, Wert ein Wahrheitswert
]) + "\n")
funde = m._verdaechtige_zeilen(probe)
namen = sorted(f[1] for f in funde)
t("genau die zwei echten Funde", namen == ["RCONPassword", "game_password"], str(namen))
t("die Laengen stimmen", sorted(f[2] for f in funde) == sorted([len(RCONPW), len(GEHEIM)]),
  str([f[2] for f in funde]))
t("Zeilennummern mitgeliefert", all(f[0] > 0 for f in funde), str(funde))

# Ein auskommentiertes Zugangsdatum steht genauso im Archiv wie ein aktives. Die
# Form, die durch die Zuweisungs-Regex kommt, ist die mit Bindestrichen (Lua/SQL) --
# und die soll gemeldet werden, nicht uebergangen.
lua = "-- rconPassword=%s\n--rconPassword=%s\n" % (RCONPW, RCONPW)
lua_funde = m._verdaechtige_zeilen(lua)
t("auskommentiertes '--rconPassword=' wird gemeldet",
  len(lua_funde) == 1 and lua_funde[0][1] == "--rconPassword", str(lua_funde))

print("  7a2. die vier Fehlalarme des ersten echten Laufs (2026-10-17)")
# Alle vier kamen aus dem Pruefer, nicht aus den Archiven. Sie stehen hier, damit sie
# nicht zurueckkommen -- ein Waechter mit Fehlalarmen wird nach einer Woche nicht gelesen.
t("'MultiplierConfig' ist kein rcon (es enthaelt 'rCon')",
  not m._ist_verdaechtig("MultiplierConfig"))
t("'rconPassword' schon", m._ist_verdaechtig("rconPassword"))
t("'RCONPort' schon (der Wert macht es dann harmlos)", m._ist_verdaechtig("RCONPort"))
t("'server_rcon_pw' schon", m._ist_verdaechtig("server_rcon_pw"))
t("'Author' ist kein auth", not m._ist_verdaechtig("Author"))
t("'AuthToken' schon", m._ist_verdaechtig("AuthToken"))
t("'BotToken' schon (camelCase mitten im Wort)", m._ist_verdaechtig("BotToken"))
# Avorions mitgeliefertes 'server.ini - readme.txt': Schluessel mit LEEREM Wert und
# einer Beschreibung dahinter, abgetrennt durch '#'.
readme = ("rconIp=                  # The RCON interface IP that the server uses.\n"
          "rconPassword=            # The RCON interface password of the server.\n"
          "rconPort=27019           # The RCON interface port that the server uses.\n"
          "password=                # Password required for users that log in.\n")
t("die Beschreibung hinter '#' ist kein Wert",
  m._verdaechtige_zeilen(readme) == [], str(m._verdaechtige_zeilen(readme)))
t("'MultiplierConfig = {' ist kein Fund",
  m._verdaechtige_zeilen("    MultiplierConfig = {\n") == [])
t("ein ECHTER Wert hinter '#'-Nachbarn wird weiter gefunden",
  len(m._verdaechtige_zeilen("rconPassword=%s   # erklaert\n" % RCONPW)) == 1)

print("  7a2b. der Pruefer darf das Ergebnis der eigenen Bereinigung nicht melden")
# Genau das passierte am 2026-10-17: nach dem Bereinigen steht in serverDZ.cfg
# 'password = "";              // Beitritts-Passwort'. Eine am Zeilenende verankerte
# Quote-Regex traf das nicht (hinter dem ';' folgt noch der Kommentar), der Wert wurde
# als '""' gelesen -- zwei Zeichen statt leer -- und DayZ meldete beide frisch
# bereinigten Zeilen als Fund.
bereinigt = ('password = "";              // Beitritts-Passwort\n'
             'passwordAdmin = "";       // Admin/RCon-Passwort\n')
t("bereinigte cfg-Zeilen ergeben keinen Fund",
  m._verdaechtige_zeilen(bereinigt) == [], str(m._verdaechtige_zeilen(bereinigt)))
t("die unbereinigte Fassung schon",
  len(m._verdaechtige_zeilen('password = "%s";   // Beitritt\n' % GEHEIM)) == 1)
t("auch in einfachen Anfuehrungszeichen mit Kommentar",
  m._verdaechtige_zeilen("password: ''   # leer\n") == [])

print("  7a3. die vierzehn Fehlalarme des ersten Minecraft-Laufs (2026-10-17)")
# 18 Meldungen, 4 echt. Alle drei Ursachen stehen hier als Fall, damit der Pruefer
# nicht wieder ins Rauschen kippt -- und dahinter jeweils die Gegenprobe, dass er
# den ECHTEN Fund derselben Form weiter findet.
mc = ("  password: ''\n"                      # YAML-Leerstring (6x so gemeldet)
      '  token: ""\n'                         # dasselbe mit doppelten
      "  user-password: ''\n"
      "  BotToken: BOTTOKEN\n"                # Platzhalter, mit dem das Plugin kommt
      "  password: password\n"                # Vorgabewert
      "  incorrectPassword: Falsches Passwort, versuche es erneut!\n"   # Meldungstext
      "  authentication-servers-down: Die Anmeldeserver antworten nicht\n"
      "  secret: null\n")
t("kein einziger Fehlalarm mehr", m._verdaechtige_zeilen(mc) == [],
  str(m._verdaechtige_zeilen(mc)))
# Und die Gegenprobe: dieselben Schluessel mit ECHTEN Werten muessen weiter auffallen.
echt = ("  password: %s\n"
        "  rcon.password=%s\n"
        "  secret: %s\n" % (GEHEIM, RCONPW, RCONPW))
namen = sorted(f[1] for f in m._verdaechtige_zeilen(echt))
t("die echten Funde derselben Schluessel bleiben sichtbar",
  namen == ["password", "rcon.password", "secret"], str(namen))
t("ein 30-stelliges Geheimnis ohne Leerzeichen ist kein 'Text'",
  not m._wert_ist_text("a" * 30))
t("ein Satz dagegen schon", m._wert_ist_text("Falsches Passwort, bitte erneut"))
# Papers Vorgabe fuer 'authentication-servers-down': ein Uebersetzungsschluessel ohne
# jedes Leerzeichen, 46 Zeichen lang. Sieht wie ein Geheimnis aus, ist ein Textverweis.
t("Minecrafts <lang:...>-Form ist Text",
  m._wert_ist_text("<lang:multiplayer.disconnect.authservers_down>"))
t("und wird nicht gemeldet",
  m._verdaechtige_zeilen(
      "  authentication-servers-down: <lang:multiplayer.disconnect.authservers_down>\n") == [])
t("ein echtes 46-stelliges Geheimnis OHNE Klammern schon",
  len(m._verdaechtige_zeilen("  secret: %s\n" % ("x" * 46))) == 1)

print("  7b. ueber die echten Archive")
# Ausgangslage aus Abschnitt 6: zomboid wurde zurueckgehalten (Gegenprobe), valheim liegt.
m.PROFILE = {"node": "gamehost", "roles": {}, "ausliefern_dir": AUS}
LOG.clear()
erg = m.cmd_pruefen_auslieferung()
t("sauberes Archiv ergibt keinen Fund", erg["funde"] == 0, json.dumps(erg))
t("und es wurde wirklich gelesen", len(erg["gepruefte"]) >= 1, str(len(erg["gepruefte"])))
t("Metrik geschrieben", "spiele_auslieferung_offene_geheimnisse 0" in open(PRUEFPROM).read())

print("  7c. ein Archiv mit einem Schluessel, den keine Regel kennt")
schmuggel = os.path.join(AUS, "terraria", "greenleaf.tar.gz")
tar_bauen(schmuggel, {
    "serverconfig.txt": ("worldname=Greenleaf\nMeinNeuerToken=%s\n" % RCONPW).encode(),
    "Worlds/Greenleaf.wld": b"\x00relogic" + b"z" * 5000,
})
LOG.clear()
erg = m.cmd_pruefen_auslieferung()
t("der Fund wird gemeldet", erg["funde"] == 1, json.dumps(erg))
fund = [e for e in erg["gepruefte"] if e["funde"]][0]
t("mit Archiv, Datei, Zeile und Schluessel",
  fund["archiv"] == "terraria/greenleaf.tar.gz"
  and fund["funde"][0]["datei"] == "serverconfig.txt"
  and fund["funde"][0]["zeile"] == 2
  and fund["funde"][0]["schluessel"] == "MeinNeuerToken", json.dumps(fund))
t("der WERT steht nicht im Bericht", RCONPW not in json.dumps(erg))
t("und nicht im Protokoll", not any(RCONPW in x for x in LOG), str(LOG))
t("Metrik nennt den Fund",
  "spiele_auslieferung_offene_geheimnisse 1" in open(PRUEFPROM).read())

print("  7d. die Weltdatei wird nicht durchsucht (keine Konfiguration)")
gross = os.path.join(AUS, "avorion", "greenleaf.tar.gz")
tar_bauen(gross, {"Greenleaf/db.bin": ("password=%s\n" % RCONPW).encode()})
erg = m.cmd_pruefen_auslieferung()
betroffen = [e["archiv"] for e in erg["gepruefte"] if e["funde"]]
t("Endung .bin wird uebergangen", "avorion/greenleaf.tar.gz" not in betroffen,
  str(betroffen))

print("  7e. ohne ausliefern_dir tut die Pruefung nichts")
m.PROFILE = {"node": "node18", "roles": {}, "ausliefern_dir": None}
erg = m.cmd_pruefen_auslieferung()
t("leeres Ergebnis, kein Absturz", erg["funde"] == 0 and erg["gepruefte"] == [])
m.PROFILE = {"node": "gamehost", "roles": {}, "ausliefern_dir": AUS}

print("8. load_profile nimmt ausliefern_dir an -- und weist Unsinn ab")
# Ohne diesen Durchlass waere das Feld in der arbiter.json stumm geblieben: die
# Funktion kopierte bis 2026-10-17 nur node und roles. Eine Datei, die gelesen wird,
# ist kein Beleg dafuer, dass ein Feld darin ankommt.
def profil_mit(inhalt):
    m.BASE = tmpd
    m.AUSLIEFER_STAND = os.path.join(tmpd, "ausliefern.json")
    with open(os.path.join(tmpd, "arbiter.json"), "w") as f:
        json.dump(inhalt, f)
    return m.load_profile()

p = profil_mit({"node": "gamehost", "roles": {"minecraft": False},
                "ausliefern_dir": "/opt/game-dashboard/worlds"})
t("gueltiger Pfad kommt an", p["ausliefern_dir"] == "/opt/game-dashboard/worlds", str(p))
t("roles weiter wie bisher", p["roles"]["minecraft"] is False)
t("Wurzel wird abgewiesen", profil_mit({"ausliefern_dir": "/"})["ausliefern_dir"] is None)
t("eine Ebene wird abgewiesen", profil_mit({"ausliefern_dir": "/opt"})["ausliefern_dir"] is None)
t("relativer Pfad wird abgewiesen",
  profil_mit({"ausliefern_dir": "worlds"})["ausliefern_dir"] is None)
t("ohne Feld bleibt es None", profil_mit({"node": "node18"})["ausliefern_dir"] is None)

print("9. Ein Teillauf darf das Aggregat nicht eindampfen")
# Dieselbe Falle wie bei der Sicherungs-Metrik: wer die Datei aus einem Einzelschritt
# schriebe, liesse alle anderen Welten als verschwunden erscheinen.
quelltext = open(_PFAD).read()
block = quelltext.split("def _archiv_bereinigen(", 1)[1].split("\ndef ", 1)[0]
t("_archiv_bereinigen schreibt keine Metrik",
  "_auslieferung_metrik_schreiben" not in block)
block_all = quelltext.split("def cmd_ausliefern(", 1)[1].split("\ndef ", 1)[0]
t("cmd_ausliefern schreibt sie", "_auslieferung_metrik_schreiben" in block_all)
t("und raeumt verwaiste Ziele auf", "_ausliefern_aufraeumen" in block_all)

print()
if fails:
    print("FEHLGESCHLAGEN: %d (%s)" % (len(fails), ", ".join(fails)))
    sys.exit(1)
print("Alle Pruefungen bestanden.")
