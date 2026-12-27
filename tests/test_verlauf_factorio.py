#!/usr/bin/env python3
"""Gegenproben fuer den Factorio-Verlauf (seit 2026-12-22), ohne restic und ohne Server.

  1  verlauf.speichern: der Live-Lauf schickt '/server-save' per RCON und legt den Stand erst an,
     wenn saves/<welt>.zip danach geschrieben ist (Factorio schreibt sie sonst nur beim Stoppen)
  2  RCON scheitert: sofort Fehler, kein 11-min-Warten
  3  Mod-Satz-Vergleich liest Factorios mod-list.json (nur eingeschaltete Mods zaehlen)
  4  die echte Registry: Factorio hat verlauf mit speichern, chat und Mod-Liste
Aufruf: python3 tests/test_verlauf_factorio.py"""
import importlib.util, json, os, shutil, sys, tempfile, threading, time

HIER = os.path.dirname(os.path.abspath(__file__))
ARB_PY = os.path.join(HIER, "..", "arbiter", "arbiter.py")
tmp = tempfile.mkdtemp(prefix="verlauf-factorio-test-")
os.environ.update({
    "VERLAUF_ARBEIT": os.path.join(tmp, "arbeit"), "VERLAUF_TEXTFILE": os.path.join(tmp, "tf"),
    "VERLAUF_AUTOSAVE_WARTEN_S": "6", "VERLAUF_RUHE_S": "0.4", "VERLAUF_POLL_S": "0.1",
    "ARBITER_PY": ARB_PY,
})
spec = importlib.util.spec_from_file_location("verlauf", os.path.join(HIER, "..", "arbiter", "spielstand-verlauf.py"))
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
arb = v.lade_arbiter(ARB_PY)
arb.audit = lambda msg: None
v.LIVE = True

PARENT = os.path.join(tmp, "factorio")
os.makedirs(os.path.join(PARENT, "saves"))
os.makedirs(os.path.join(PARENT, "mods"))
ZIP = os.path.join(PARENT, "saves", "greenleaf-se.zip")
open(ZIP, "wb").write(b"PK" + b"\x00" * 200)
alt = time.time() - 3600
os.utime(ZIP, (alt, alt))
SPIEL = {"name": "factorio", "service": "factorio-server", "multi_world": True,
         "probe": {"type": "rcon", "ip": "127.0.0.1", "port": 27015},
         "save": {"parent": PARENT, "world_items": ["saves/{w}.zip"],
                  "validate": [{"path": "saves/{w}.zip", "min_bytes": 100, "magic": "PK"}]},
         "verlauf": {"speichern": "/server-save", "chat": "factorio", "beiwerk": ["mods/mod-list.json"]}}
arb.GAMES = [SPIEL]
v._unit_zustand = lambda g: "active"
ANGELEGT = []
v.stand_anlegen = lambda g, w, art, luecke=None, zusatz=None: ANGELEGT.append((w, art)) or "abc123"
v.luecke_messen = lambda g, w, m: None

fails = []
def t(name, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  " + str(detail)) if detail else ""))
    if not cond:
        fails.append(name)

print("1. /server-save per RCON, Stand erst nach dem Schreiben")
RCON = []
def rcon_ok(g, ip, port, befehl):
    RCON.append((port, befehl))
    def speichert():
        time.sleep(0.5)
        open(ZIP, "wb").write(b"PK" + b"\x01" * 300)
    threading.Thread(target=speichert).start()
    return ""
arb._rcon_befehl = rcon_ok
t0 = time.time()
erg = v.auf_autosave_warten([(SPIEL, "greenleaf-se")])
t("RCON-Befehl /server-save an Port 27015", RCON == [(27015, "/server-save")], RCON)
t("Stand angelegt", erg == {("factorio", "greenleaf-se"): "abc123"} and ANGELEGT == [("greenleaf-se", "live")], (erg, ANGELEGT))
t("erst nach dem Schreiben (>= 0,5 s)", time.time() - t0 >= 0.5, round(time.time() - t0, 2))

print("2. RCON scheitert: sofort Fehler")
ANGELEGT.clear()
arb._rcon_befehl = lambda g, ip, port, befehl: None
t0 = time.time()
erg = v.auf_autosave_warten([(SPIEL, "greenleaf-se")])
t("kein Stand, Ergebnis None", erg == {("factorio", "greenleaf-se"): None} and not ANGELEGT, erg)
t("ohne die Wartefrist abzusitzen", time.time() - t0 < 2, round(time.time() - t0, 2))
ohne = dict(SPIEL, verlauf={"beiwerk": []})
t("ohne verlauf.speichern kein RCON-Aufruf", v.speichern_ausloesen(ohne, "x") is True)
t("speichern ohne rcon-Probe wird abgelehnt", v.speichern_ausloesen(dict(SPIEL, probe={"type": "tcp-conn"}), "x") is False)

print("3. Mod-Satz aus mod-list.json")
def modliste(pfad, mods):
    os.makedirs(os.path.dirname(pfad), exist_ok=True)
    json.dump({"mods": [{"name": n, "enabled": an} for n, an in mods]}, open(pfad, "w"))
stand = os.path.join(tmp, "stand")
modliste(os.path.join(PARENT, "mods", "mod-list.json"), [("base", True), ("space-exploration", True), ("quality", False)])
modliste(os.path.join(stand, "mods", "mod-list.json"), [("space-exploration", True), ("base", True)])
t("gleiche eingeschaltete Mods, ausgeschaltete egal", v._modsatz_gleich(SPIEL, stand) is True)
modliste(os.path.join(stand, "mods", "mod-list.json"), [("base", True)])
t("fehlender Mod wird erkannt", v._modsatz_gleich(SPIEL, stand) is False)
t("tModLoader-Liste bleibt wie bisher", v._mods_an(["b", "a"]) == ["a", "b"])

print("4. Registry gamehost")
reg = json.load(open(os.path.join(HIER, "..", "arbiter", "games.gamehost.json")))["games"]
f = next(g for g in reg if g["name"] == "factorio")
vb = f.get("verlauf") or {}
t("verlauf mit speichern=/server-save und chat=factorio", vb.get("speichern") == "/server-save" and vb.get("chat") == "factorio", vb.keys())
t("probe ist rcon (Voraussetzung fuer speichern)", f["probe"]["type"] == "rcon")
t("Mod-Liste im beiwerk", "mods/mod-list.json" in vb.get("beiwerk", []))
t("keine geheim-Datei im Stand (server-settings.json nicht in world_items)",
  not any("server-settings" in p for p in f["save"]["world_items"] + vb.get("beiwerk", [])))

shutil.rmtree(tmp, ignore_errors=True)
print("\n%d Fehler" % len(fails))
sys.exit(1 if fails else 0)
