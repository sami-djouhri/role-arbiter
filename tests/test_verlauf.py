#!/usr/bin/env python3
"""Gegenproben fuer spielstand-verlauf (feinkoernige Staende im lokalen restic-Repo).

Laeuft ohne gamehost: eine nachgebaute Calamity-Instanz in einem Temp-Verzeichnis (Welt im
echten Terraria-Format: 'relogic' ab Byte 4, Weltname am Ende, .twld gzip; SSC-Charaktere;
serverconfig mit Passwort), echtes restic gegen ein Temp-Repo. Der Dienstzustand und die
Spielerzahl werden ersetzt, alles andere (Registry-Muster, Weltpruefung aus arbiter.py,
restic) ist das echte.

Die wichtigsten Faelle:
  2  das Beitritts-Passwort landet NIE im Stand (geheim-Regel der Registry)
  4  ein abgeschnittener Weltstand wird abgelehnt, statt einen guten zu verdraengen
  5  der Live-Stand entsteht erst NACH dem Autosave, und die Luecke Welt/Charaktere wird
     gemessen (Anlass: SSC speichert minuetlich, die Welt alle 10 min)
  7  Rotation: 24 h alles, danach stuendlich; vor-rollback wird nie rotiert
  8  Rollback: ohne Sicherheitsstand kein Einspielen, laufender Server ohne --laufend
     wird abgelehnt, falscher Mod-Satz bricht ab, ein Erfolg stellt die Dateien her
Aufruf: python3 tests/test_verlauf.py"""
import contextlib, gzip, importlib.util, io, json, os, shutil, subprocess, sys, tempfile, threading, time

HIER = os.path.dirname(os.path.abspath(__file__))
ARB_PY = os.path.join(HIER, "..", "arbiter", "arbiter.py")
VERLAUF_PY = os.path.join(HIER, "..", "arbiter", "spielstand-verlauf.py")

tmp = tempfile.mkdtemp(prefix="verlauf-test-")
os.environ.update({
    "VERLAUF_REPO": os.path.join(tmp, "repo"),
    "VERLAUF_PASSWORT": os.path.join(tmp, "etc", "repo.passwort"),
    "VERLAUF_ARBEIT": os.path.join(tmp, "arbeit"),
    "VERLAUF_CACHE": os.path.join(tmp, "cache"),
    "VERLAUF_TEXTFILE": os.path.join(tmp, "textfile"),
    "VERLAUF_AUTOSAVE_WARTEN_S": "8",
    "VERLAUF_RUHE_S": "0.6",
    "VERLAUF_POLL_S": "0.2",
    "VERLAUF_VORWARNUNG_S": "0",
    "ARBITER_PY": ARB_PY,
})
os.makedirs(os.environ["VERLAUF_TEXTFILE"])

spec = importlib.util.spec_from_file_location("verlauf", VERLAUF_PY)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
arb = v.lade_arbiter(ARB_PY)
arb.audit = lambda msg: None
v.LIVE = True

PARENT = os.path.join(tmp, "home", "calamity")
SPIEL = {
    "name": "terraria-calamity", "kind": "systemd", "service": "terraria-calamity",
    "multi_world": True, "default_world": "calamity",
    "probe": {"type": "tcp-conn", "ip": "127.0.0.1", "port": 7780},
    "save": {
        "parent": PARENT,
        "items": ["Mods"],
        "world_items": ["Worlds/{W}.*", "serverconfig-{w}.txt", "SSC"],
        "validate": [
            {"path": "Worlds/{W}.wld", "min_bytes": 2000, "magic": "relogic",
             "magic_offset": 4, "tail_contains": "{W}"},
            {"path": "Worlds/{W}.twld", "min_bytes": 20, "gzip_ok": True}],
        "geheim": [{"datei": "*serverconfig*.txt", "format": "ini", "schluessel": ["password"]}],
    },
    "verlauf": {"charaktere": "SSC", "beiwerk": ["Mods/enabled.json", "Mods/MANIFEST.txt"]},
}
arb.GAMES = [SPIEL]
arb.world_info = lambda name: ("calamity", ["calamity"])
ZUSTAND = {"unit": "inactive", "spieler": 0}
v._unit_zustand = lambda g: ZUSTAND["unit"]
arb.game_players = lambda g: ZUSTAND["spieler"]
CLI = []
def cli_stub(*args, timeout=900):
    CLI.append(args)
    if args and args[0] == "--sleep":
        ZUSTAND["unit"] = "inactive"
    if args and args[0] == "--wake":
        ZUSTAND["unit"] = "active"
    return 0, ""
v._arbiter_cli = cli_stub
arb.ankuendigen = lambda g, text: CLI.append(("ansage", text)) or True

fails = []
def t(name, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  " + str(detail)) if detail else ""))
    if not cond:
        fails.append(name)

def welt_schreiben(inhalt=b"A", kaputt=False):
    os.makedirs(os.path.join(PARENT, "Worlds"), exist_ok=True)
    kopf = b"\x00\x00\x00\x00relogic" + b"\x00" * 16
    rumpf = inhalt * 3000
    schluss = b"" if kaputt else b"\x08Calamity" + b"\x00" * 8
    with open(os.path.join(PARENT, "Worlds", "Calamity.wld"), "wb") as f:
        f.write(kopf + rumpf + schluss)
    with gzip.open(os.path.join(PARENT, "Worlds", "Calamity.twld"), "wb") as f:
        f.write(b"moddaten-" + inhalt * 50)

def charakter_schreiben(steam="76561190000000001", name="Ray", inhalt=b"P"):
    d = os.path.join(PARENT, "SSC", steam)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + ".plr"), "wb") as f:
        f.write(inhalt * 32)
    with open(os.path.join(d, name + ".tplr"), "wb") as f:
        f.write(gzip.compress(b"tag-" + inhalt * 10) + b"\x00" * 37)

def lies(rel):
    with open(os.path.join(PARENT, rel), "rb") as f:
        return f.read()

# Grundbestand
os.makedirs(os.path.join(PARENT, "Mods"))
with open(os.path.join(PARENT, "Mods", "enabled.json"), "w") as f:
    json.dump(["CalamityMod", "CalamityModMusic", "SSC"], f)
with open(os.path.join(PARENT, "Mods", "MANIFEST.txt"), "w") as f:
    f.write("# Stand\nCalamityMod 1 2026.7\n")
with open(os.path.join(PARENT, "serverconfig-calamity.txt"), "w") as f:
    f.write("worldname=Calamity\npassword=geheim-test-123\n")
welt_schreiben()
open(os.path.join(PARENT, "Worlds", "Calamity.wld.bak"), "wb").write(b"alt")
charakter_schreiben()

print("1. Dateiauswahl")
d = v.dateien(SPIEL, "calamity")
t("Welt, Begleitdatei und Charaktere drin",
  {"Worlds/Calamity.wld", "Worlds/Calamity.twld", "SSC/76561190000000001/Ray.plr",
   "SSC/76561190000000001/Ray.tplr"} <= set(d), d)
t("Mod-Listen (beiwerk) drin", "Mods/enabled.json" in d and "Mods/MANIFEST.txt" in d)
t("tModLoaders .bak draussen", not any(".bak" in x for x in d))
t("serverconfig (geheim-Regel) draussen", not any("serverconfig" in x for x in d))

print("2. Erster Lauf bei gestopptem Server: kalter Stand, ohne Passwort")
rc = v.cmd_lauf()
st = v.staende("terraria-calamity")
t("Lauf rc=0", rc == 0, rc)
t("genau ein Stand, art=kalt, luecke=keine",
  len(st) == 1 and st[0]["art"] == "kalt" and st[0]["luecke"] == "keine", st)
rc, out, err = v.restic("ls", st[0]["voll"])
t("serverconfig nicht im Repo", "serverconfig" not in out)
print("Liste fuers Dashboard: neueste zuerst, Charaktere-Angabe")
puffer = io.StringIO()
with contextlib.redirect_stdout(puffer):
    v.cmd_liste("terraria-calamity")
liste = json.loads(puffer.getvalue())
t("--liste neueste zuerst", [s["id"] for s in liste["staende"]] ==
  [s["id"] for s in reversed(v.staende("terraria-calamity"))])
t("--liste meldet serverseitige Charaktere", liste["charaktere"] is True, liste.get("charaktere"))

gr = subprocess.run(["grep", "-rl", "geheim-test-123", os.environ["VERLAUF_ARBEIT"]],
                    capture_output=True, text=True)
t("Passwort auch nicht auf der Buehne", gr.stdout.strip() == "", gr.stdout)
with open(os.path.join(os.environ["VERLAUF_TEXTFILE"], "spielstand-verlauf.prom")) as f:
    prom = f.read()
t("Metrik lauf_ok 1 geschrieben", "spielstand_verlauf_lauf_ok 1" in prom)

print("3. Unveraendert: kein neuer Stand; veraendert: neuer kalter Stand")
v.cmd_lauf()
t("kein zweiter Stand ohne Aenderung", len(v.staende("terraria-calamity")) == 1)
time.sleep(0.05)
welt_schreiben(b"B")
v.cmd_lauf()
st = v.staende("terraria-calamity")
t("nach Aenderung zweiter Stand", len(st) == 2 and st[-1]["art"] == "kalt", [s["art"] for s in st])

print("4. Abgeschnittene Welt wird abgelehnt")
time.sleep(0.05)
welt_schreiben(b"C", kaputt=True)
rc = v.cmd_lauf()
t("Lauf meldet Fehler (rc=1)", rc == 1, rc)
t("kein Stand dazugekommen", len(v.staende("terraria-calamity")) == 2)
with open(os.path.join(os.environ["VERLAUF_TEXTFILE"], "spielstand-verlauf.prom")) as f:
    prom = f.read()
t("Metrik nennt den Fehler je Welt",
  'spielstand_verlauf_fehler{spiel="terraria-calamity",welt="calamity"} 1' in prom
  and "spielstand_verlauf_lauf_ok 0" in prom)
welt_schreiben(b"B")

print("4b. Abgeschnittener Charakter wird abgelehnt, Fuellbytes allein nicht")
p_tplr = os.path.join(PARENT, "SSC/76561190000000001/Ray.tplr")
heil = open(p_tplr, "rb").read()
t("heiler Charakter mit Fuellbytes besteht", v._gzip_strom_ganz(p_tplr))
open(p_tplr, "wb").write(heil[:12])
t("abgeschnittener Charakter faellt durch", not v._gzip_strom_ganz(p_tplr))
rc = v.cmd_lauf()
t("Lauf lehnt den Stand ab", rc == 1 and len(v.staende("terraria-calamity")) == 2, rc)
open(p_tplr, "wb").write(heil)

print("5. Live: Stand erst nach dem Autosave, Luecke gemessen")
ZUSTAND.update(unit="active", spieler=1)
def autosave():
    time.sleep(1.0)
    charakter_schreiben(inhalt=b"Q")       # SSC speichert ...
    time.sleep(0.4)
    welt_schreiben(b"D")                   # ... und 0,4 s spaeter der Welt-Autosave
th = threading.Thread(target=autosave); th.start()
t0 = time.time()
rc = v.cmd_lauf()
th.join()
st = v.staende("terraria-calamity")
t("Live-Stand angelegt", rc == 0 and st[-1]["art"] == "live", (rc, st[-1]))
t("er wartete auf den Autosave (>= 1 s)", time.time() - t0 >= 1.0, round(time.time() - t0, 2))
t("Luecke gemessen und plausibel (0 s nach Rundung)", st[-1]["luecke"] == "0", st[-1]["luecke"])
with open(os.path.join(os.environ["VERLAUF_TEXTFILE"], "spielstand-verlauf.prom")) as f:
    prom = f.read()
t("ohne_stand_sekunden klein nach frischem Stand",
  'spielstand_verlauf_ohne_stand_sekunden{spiel="terraria-calamity"} 0' in prom
  or 'spielstand_verlauf_ohne_stand_sekunden{spiel="terraria-calamity"} 1' in prom, prom)
n_vorher = len(st)
rc = v.cmd_lauf()
t("Mindestabstand: sofortiger zweiter Lauf legt keinen Live-Stand an",
  len(v.staende("terraria-calamity")) == n_vorher)
ZUSTAND.update(unit="inactive", spieler=0)

print("5b. Live ohne Autosave: Fehler statt still")
z = v.zustand_lesen(); z["terraria-calamity/calamity"]["live_zeit"] = 0; v.zustand_schreiben(z)
ZUSTAND.update(unit="active", spieler=2)
rc = v.cmd_lauf()
t("kein Autosave binnen Frist -> rc=1", rc == 1, rc)
ZUSTAND.update(unit="inactive", spieler=0)

print("6. Rueckspielprobe")
v.cmd_lauf()                               # kalter Stand nach Sitzungsende
t("nach Sitzungsende kalter Stand", v.staende("terraria-calamity")[-1]["art"] == "kalt")
rc = v.cmd_probe()
with open(os.path.join(os.environ["VERLAUF_TEXTFILE"], "spielstand-verlauf-probe.prom")) as f:
    prom = f.read()
t("Probe rc=0 und Metrik 1", rc == 0 and
  'spielstand_verlauf_probe_ok{spiel="terraria-calamity",welt="calamity"} 1' in prom, prom)

print("7. Rotation")
rot = os.path.join(tmp, "rot")
os.makedirs(rot)
open(os.path.join(rot, "x"), "w").write("x")
basis = time.time() - 40 * 3600
for i in range(0, 40 * 4):                 # 40 h im 15-min-Takt
    zeit = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(basis + i * 900))
    v.restic("backup", "--quiet", "--time", zeit, "--tag", "art=live", rot)
alt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(basis - 90 * 86400))
v.restic("backup", "--quiet", "--time", alt, "--tag", "art=vor-rollback", rot)
v.restic("forget", "--quiet", "--group-by", "paths", "--path", rot, *v.BEHALTEN)
rc, out, _e = v.restic("snapshots", "--json", "--path", rot)
rest = json.loads(out)
juengst = max(time.mktime(time.strptime(s["time"][:19], "%Y-%m-%dT%H:%M:%S")) for s in rest)
neu = [s for s in rest if juengst - time.mktime(time.strptime(s["time"][:19], "%Y-%m-%dT%H:%M:%S")) < 24 * 3600]
aelter = [s for s in rest if s not in neu and "art=vor-rollback" not in s.get("tags", [])]
# keep-within ist strikt: der Stand auf genau -24 h faellt schon in die Stundenstufe.
t("letzte 24 h vollstaendig (96 Staende im 15-min-Takt)", len(neu) == 96, len(neu))
t("davor einer je Stunde (16 h -> 15 oder 16)", len(aelter) in (15, 16), len(aelter))
t("vor-rollback von vor 90 Tagen bleibt", any("art=vor-rollback" in s.get("tags", []) for s in rest))

print("8. Rollback")
ziel = v.staende("terraria-calamity")[1]   # zweiter kalter Stand (Welt 'B')
welt_schreiben(b"E"); charakter_schreiben(inhalt=b"Z")
charakter_schreiben(steam="76561190000000002", name="Neu")
ZUSTAND.update(unit="active", spieler=1)
rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"])
t("laufender Server ohne --laufend -> rc=4, nichts angefasst", rc == 4 and CLI == [], (rc, CLI))
ZUSTAND.update(unit="inactive", spieler=0)
with open(os.path.join(PARENT, "Mods", "enabled.json"), "w") as f:
    json.dump(["CalamityMod", "SSC"], f)
rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"])
t("anderer Mod-Satz -> Abbruch", rc == 1 and b"E" * 100 in lies("Worlds/Calamity.wld"), rc)
t("Wartung trotzdem wieder aufgehoben", CLI[-1][0] == "--wartung-aus", CLI[-1])
with open(os.path.join(PARENT, "Mods", "enabled.json"), "w") as f:
    json.dump(["CalamityMod", "CalamityModMusic", "SSC"], f)
CLI.clear()
n_vorher = len(v.staende("terraria-calamity"))
rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"])
t("Rollback rc=0", rc == 0, rc)
t("Welt auf Stand 'B'", b"B" * 100 in lies("Worlds/Calamity.wld"))
t("Charakter auf dem Stand von damals", lies("SSC/76561190000000001/Ray.plr") == b"P" * 32)
t("neuer Charakter seit dem Stand bleibt", os.path.isfile(os.path.join(PARENT, "SSC/76561190000000002/Neu.plr")))
t("Passwort-Datei unberuehrt", b"geheim-test-123" in lies("serverconfig-calamity.txt"))
reihen = [c[0] for c in CLI]
t("Reihenfolge: Wartung an, Topf-Sicherung, Wartung aus",
  reihen[:2] == ["--wartung-an", "--snapshot"] and "--wartung-aus" in reihen, reihen)
t("Topf-Sicherung im Topf vor-einspielen",
  any(c[0] == "--snapshot" and "vor-einspielen" in c for c in CLI))
nach = v.staende("terraria-calamity")
t("Verlauf-Sicherheitsstand art=vor-rollback und Stand art=nach-rollback angelegt",
  len(nach) == n_vorher + 2 and [s["art"] for s in nach[-2:]] == ["vor-rollback", "nach-rollback"],
  [s["art"] for s in nach])
t("beide tragen auf= und aufzeit= des Ziels",
  all(s["auf"] == ziel["voll"][:8] and s["aufzeit"] and abs(int(s["aufzeit"]) - v._epoch(ziel["zeit"])) < 2
      for s in nach[-2:]), [(s["auf"], s["aufzeit"]) for s in nach[-2:]])
t("Merker nach Erfolg weg", not os.path.exists(v._merker("terraria-calamity")))
t("gestoppter Server bleibt ohne --starten aus", "--wake" not in reihen, reihen)
v.cmd_lauf()
t("folgender Lauf legt keinen Doppel-Stand des Eingespielten an",
  len(v.staende("terraria-calamity")) == n_vorher + 2)

print("8d. --nur-charaktere: Inventare aus dem Stand, die Welt bleibt stehen")
CLI.clear()
ZUSTAND.update(unit="inactive", spieler=0)
welt_schreiben(b"G"); charakter_schreiben(inhalt=b"Y")
n_vorher = len(v.staende("terraria-calamity"))
rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"], nur_charaktere=True)
t("rc=0", rc == 0, rc)
t("Charakter auf dem Stand von damals", lies("SSC/76561190000000001/Ray.plr") == b"P" * 32)
t("Welt NICHT angefasst ('G' bleibt)", b"G" * 100 in lies("Worlds/Calamity.wld"))
t("Sicherheitsstaende trotzdem beide (Topf + vor-rollback), dazu nach-rollback",
  any(c[0] == "--snapshot" for c in CLI) and len(v.staende("terraria-calamity")) == n_vorher + 2)
gemisch = v.staende("terraria-calamity")[-1]
welt_schreiben(b"H"); charakter_schreiben(inhalt=b"X")
rc = v.cmd_zurueckspielen("terraria-calamity", gemisch["id"])
t("nach-rollback stellt das Gemisch wieder her (Welt G, Charakter P)",
  rc == 0 and b"G" * 100 in lies("Worlds/Calamity.wld") and lies("SSC/76561190000000001/Ray.plr") == b"P" * 32,
  (rc, gemisch["art"]))
t("Wartung an und wieder aus", [c[0] for c in CLI][0] == "--wartung-an" and "--wartung-aus" in [c[0] for c in CLI])
SPIEL["verlauf"].pop("charaktere")
rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"], nur_charaktere=True)
t("ohne serverseitige Charaktere -> rc=5", rc == 5, rc)
SPIEL["verlauf"]["charaktere"] = "SSC"
welt_schreiben(b"B")

print("8e. Bereitlegen scheitert in der Mitte: nichts ersetzt, keine Reste, kein nach-rollback")
CLI.clear()
welt_schreiben(b"K"); charakter_schreiben(inhalt=b"K")
n_vorher = len(v.staende("terraria-calamity"))
_copy = v.shutil.copy2
zaehler = {"n": 0}
def copy_platte_voll(a, b, *x, **k):
    if str(b).endswith(".verlauf-tmp"):
        zaehler["n"] += 1
    if zaehler["n"] == 3:
        raise OSError(28, "No space left on device")
    return _copy(a, b, *x, **k)
v.shutil.copy2 = copy_platte_voll
try:
    rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"])
finally:
    v.shutil.copy2 = _copy
reste = [f for _d, _u, fs in os.walk(PARENT) for f in fs if f.endswith(".verlauf-tmp")]
t("rc=1", rc == 1, rc)
t("Welt und Charakter unveraendert ('K')",
  b"K" * 100 in lies("Worlds/Calamity.wld") and lies("SSC/76561190000000001/Ray.plr") == b"K" * 32)
t("keine .verlauf-tmp-Reste", reste == [], reste)
t("nur vor-rollback, kein nach-rollback", [s["art"] for s in v.staende("terraria-calamity")[n_vorher:]] == ["vor-rollback"])
t("Wartung wieder aus, Merker weg", CLI[-1][0] == "--wartung-aus" and not os.path.exists(v._merker("terraria-calamity")), CLI[-1])

print("8g. Platte voll schon beim Sicherheitsstand: sauberer Abbruch statt Ausnahme")
CLI.clear()
n_vorher = len(v.staende("terraria-calamity"))
def copy_immer_voll(a, b, *x, **k):
    raise OSError(28, "No space left on device")
v.shutil.copy2 = copy_immer_voll
try:
    rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"])
    rc_lauf_stand = v.stand_anlegen(SPIEL, "calamity", "kalt")
finally:
    v.shutil.copy2 = _copy
t("Rollback rc=1, nichts eingespielt ('K')", rc == 1 and b"K" * 100 in lies("Worlds/Calamity.wld"), rc)
t("stand_anlegen liefert None statt Ausnahme", rc_lauf_stand is None, rc_lauf_stand)
t("kein neuer Stand, Wartung aus, Merker weg",
  len(v.staende("terraria-calamity")) == n_vorher and CLI[-1][0] == "--wartung-aus"
  and not os.path.exists(v._merker("terraria-calamity")))

print("8f. Selbstheilung: Rollback-Prozess starb (Merker, Reste, Wartung an, Server war an)")
CLI.clear()
ZUSTAND.update(unit="inactive", spieler=0)
v._merker_schreiben("terraria-calamity", {"pid": 999999, "start": time.time() - 600, "welt": "calamity",
                                           "lief": True, "starten": True, "stand": ziel["id"]})
rest = os.path.join(PARENT, "Worlds", "Calamity.wld.verlauf-tmp")
open(rest, "wb").write(b"halb")
geheilt = v._rollback_heilen()
reihen = [c[0] for c in CLI]
t("geheilt gemeldet", geheilt == ["terraria-calamity"], geheilt)
t("Rest entfernt, Welt unberuehrt", not os.path.exists(rest) and b"K" * 100 in lies("Worlds/Calamity.wld"))
t("Wartung aus, dann Neustart", reihen == ["--wartung-aus", "--wake"] and ZUSTAND["unit"] == "active", reihen)
t("Merker weg", not os.path.exists(v._merker("terraria-calamity")))
CLI.clear()
t("ohne Merker: nichts zu tun", v._rollback_heilen() == [] and CLI == [])
v._merker_schreiben("terraria-calamity", {"lief": False, "stand": "x"})
def cli_wartung_scheitert(*args, timeout=900):
    CLI.append(args); return 1, "arbiter weg"
v._arbiter_cli = cli_wartung_scheitert
t("Wartung laesst sich nicht aufheben: Merker bleibt fuer den naechsten Lauf",
  v._rollback_heilen() == [] and os.path.exists(v._merker("terraria-calamity")))
v._arbiter_cli = cli_stub
v._rollback_heilen()
ZUSTAND.update(unit="inactive", spieler=0)

print("8b. Rollback bei laufendem Server mit --laufend: ansagen, stoppen, wieder starten")
CLI.clear()
ZUSTAND.update(unit="active", spieler=1)
rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"], laufend=True)
reihen = [c[0] for c in CLI]
t("rc=0", rc == 0, rc)
t("Wartung VOR Ansage und Stopp",
  reihen.index("--wartung-an") < reihen.index("ansage") < reihen.index("--sleep"), reihen)
t("danach wieder gestartet", reihen[-1] == "--wake" and ZUSTAND["unit"] == "active", reihen)

print("8c. Fehlender Sicherheitsstand: nichts eingespielt, laufender Server wieder oben")
CLI.clear()
welt_schreiben(b"F")
def cli_snapshot_scheitert(*args, timeout=900):
    if args and args[0] == "--snapshot":
        CLI.append(args); return 1, "kaputt"
    return cli_stub(*args, timeout=timeout)
v._arbiter_cli = cli_snapshot_scheitert
ZUSTAND.update(unit="active", spieler=1)
rc = v.cmd_zurueckspielen("terraria-calamity", ziel["id"], laufend=True)
reihen = [c[0] for c in CLI]
t("rc=1, Welt unveraendert ('F')", rc == 1 and b"F" * 100 in lies("Worlds/Calamity.wld"), rc)
t("Server nach Abbruch wieder gestartet", reihen[-1] == "--wake" and ZUSTAND["unit"] == "active", reihen)
v._arbiter_cli = cli_stub

shutil.rmtree(tmp, ignore_errors=True)
print()
print("ERGEBNIS: %s" % ("alle Pruefungen gruen" if not fails else "%d FEHLER: %s" % (len(fails), fails)))
sys.exit(1 if fails else 0)
