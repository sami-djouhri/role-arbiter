#!/usr/bin/env python3
"""Gegenproben fuer den Zomboid-Verlauf (seit 2026-12-26), ohne restic, ohne Server, ohne tmux.

  1  verlauf.speichern ueber die Konsole: tmux send-keys 'save' als Dienstnutzer, nur dieser
     Aufruf scharf (arb.DRY danach wie vorher), Stand erst nach Schreiben plus ruhe_s
  2  Konsole scheitert: sofort Fehler; Konsolenzeile mit Sonderzeichen wird abgelehnt
  3  verlauf.validate geht vor save.validate (die ini ist geheim und nie im Stand)
  4  ueberzaehlige_weg als Liste: nur der eigene Weltordner, rekursiv, .bak und geheim bleiben,
     eine Welt greenleaf2 bleibt unberuehrt; true verhaelt sich wie bisher
  5  die echte Registry: Zomboid hat verlauf mit save, chat zomboid, chat_datei, ruhe_s
Aufruf: python3 tests/test_verlauf_zomboid.py"""
import importlib.util, json, os, shutil, sys, tempfile, threading, time

HIER = os.path.dirname(os.path.abspath(__file__))
ARB_PY = os.path.join(HIER, "..", "arbiter", "arbiter.py")
tmp = tempfile.mkdtemp(prefix="verlauf-zomboid-test-")
os.environ.update({
    "VERLAUF_ARBEIT": os.path.join(tmp, "arbeit"), "VERLAUF_TEXTFILE": os.path.join(tmp, "tf"),
    "VERLAUF_AUTOSAVE_WARTEN_S": "6", "VERLAUF_RUHE_S": "0.1", "VERLAUF_POLL_S": "0.05",
    "ARBITER_PY": ARB_PY,
})
spec = importlib.util.spec_from_file_location("verlauf", os.path.join(HIER, "..", "arbiter", "spielstand-verlauf.py"))
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
arb = v.lade_arbiter(ARB_PY)
arb.audit = lambda msg: None
v.LIVE = True

fails = []
def t(name, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  " + str(detail)) if detail else ""))
    if not cond:
        fails.append(name)

PARENT = os.path.join(tmp, "Zomboid")
WELT = os.path.join(PARENT, "Saves", "Multiplayer", "greenleaf")
os.makedirs(os.path.join(WELT, "map", "10"))
os.makedirs(os.path.join(PARENT, "Server"))
os.makedirs(os.path.join(PARENT, "db"))
KERN = ["map_t.bin", "map_meta.bin", "map_zone.bin"]
alt = time.time() - 3600
for f in KERN:
    open(os.path.join(WELT, f), "wb").write(b"\x00" * 2000)
    os.utime(os.path.join(WELT, f), (alt, alt))
open(os.path.join(WELT, "players.db"), "wb").write(b"SQLite format 3\x00" + b"\x00" * 100)
open(os.path.join(PARENT, "db", "greenleaf.db"), "wb").write(b"SQLite format 3\x00" + b"\x00" * 9000)
open(os.path.join(PARENT, "Server", "greenleaf.ini"), "w").write("Password=geheim\n" + "x=1\n" * 400)

REG = json.load(open(os.path.join(HIER, "..", "arbiter", "games.gamehost.json")))["games"]
ECHT = next(g for g in REG if g["name"] == "zomboid")
SPIEL = json.loads(json.dumps(ECHT))
SPIEL["save"]["parent"] = PARENT
arb.GAMES = [SPIEL]
v._unit_zustand = lambda g: "active"
ANGELEGT = []
v.stand_anlegen = lambda g, w, art, luecke=None, zusatz=None: ANGELEGT.append((w, art)) or "abc123"
v.luecke_messen = lambda g, w, m: None

print("1. 'save' ueber die tmux-Konsole, Stand erst nach Schreiben und Ruhe")
SPIEL["verlauf"]["ruhe_s"] = 0.6
LAUF = []
DRY_BEIM_LAUF = []
def run_fake(cmd, timeout=None):
    LAUF.append(cmd)
    DRY_BEIM_LAUF.append(arb.DRY)
    def speichert():
        time.sleep(0.3)
        for f in KERN:
            open(os.path.join(WELT, f), "wb").write(b"\x01" * 2100)
    threading.Thread(target=speichert).start()
    return 0, "", ""
arb.run = run_fake
arb.DRY = True
t0 = time.time()
erg = v.auf_autosave_warten([(SPIEL, "greenleaf")])
t("ein Konsolenaufruf", len(LAUF) == 1, LAUF)
t("tmux -L zomboid send-keys -t main, als Nutzer zomboid, Zeile save",
  LAUF and "runuser -u zomboid -- tmux -L zomboid send-keys -t main -l save" in LAUF[0] and LAUF[0].endswith("Enter"), LAUF[:1])
t("nur dieser Aufruf scharf, danach wieder Trockenlauf", DRY_BEIM_LAUF == [False] and arb.DRY is True, (DRY_BEIM_LAUF, arb.DRY))
t("Stand angelegt", erg == {("zomboid", "greenleaf"): "abc123"} and ANGELEGT == [("greenleaf", "live")], (erg, ANGELEGT))
t("erst nach Schreiben (0,3 s) plus ruhe_s (0,6 s)", time.time() - t0 >= 0.85, round(time.time() - t0, 2))

print("2. Konsole scheitert, Sonderzeichen")
ANGELEGT.clear()
arb.run = lambda cmd, timeout=None: (1, "", "kein tmux-Server")
t0 = time.time()
erg = v.auf_autosave_warten([(SPIEL, "greenleaf")])
t("kein Stand, sofort", erg == {("zomboid", "greenleaf"): None} and not ANGELEGT and time.time() - t0 < 2, erg)
arb.run = run_fake
t("Konsolenzeile mit Anfuehrungszeichen abgelehnt", arb.konsole(SPIEL, 'save"; rm') is False)
t("Konsolenzeile mit Semikolon abgelehnt", arb.konsole(SPIEL, "save; quit") is False)
t("rcon-Spiel ohne Konsole bleibt abgelehnt",
  v.speichern_ausloesen(dict(SPIEL, probe={"type": "a2s"}, ansage={"art": "rcon"}), "x") is False)

print("3. verlauf.validate statt save.validate")
buehne = os.path.join(tmp, "buehne")
for rel in v.dateien(SPIEL, "greenleaf"):
    ziel = os.path.join(buehne, rel)
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    shutil.copy2(os.path.join(PARENT, rel), ziel)
t("die ini liegt nicht im Stand (geheim)", not os.path.exists(os.path.join(buehne, "Server", "greenleaf.ini")))
t("players.db liegt im Stand", os.path.exists(os.path.join(buehne, "Saves", "Multiplayer", "greenleaf", "players.db")))
t("Pruefung mit verlauf.validate gruen", v._pruefen(SPIEL, "greenleaf", buehne) == [], v._pruefen(SPIEL, "greenleaf", buehne))
ohne = json.loads(json.dumps(SPIEL)); ohne["verlauf"].pop("validate")
t("mit save.validate waere sie rot (Grund fuer das Feld)", v._pruefen(ohne, "greenleaf", buehne) != [])

print("4. ueberzaehlige_weg nur im eigenen Weltordner")
NEU = os.path.join(WELT, "map", "10", "neu.bin")
open(NEU, "wb").write(b"x")
open(os.path.join(WELT, "players.db.bak-20260810-umsetzen"), "wb").write(b"x")
ANDERE = os.path.join(PARENT, "Saves", "Multiplayer", "greenleaf2")
os.makedirs(ANDERE)
open(os.path.join(ANDERE, "map_t.bin"), "wb").write(b"x")
im_stand = [os.path.relpath(os.path.join(w, f), PARENT) for w, _d, fs in os.walk(WELT) for f in fs
            if f != "neu.bin" and ".bak" not in f]
weg = v.ueberzaehlige(SPIEL, "greenleaf", im_stand)
t("das neue Kartenstueck geht weg", weg == ["Saves/Multiplayer/greenleaf/map/10/neu.bin"], weg)
t(".bak und die Welt greenleaf2 bleiben", not any(".bak" in w or "greenleaf2" in w for w in weg), weg)
mit_true = json.loads(json.dumps(SPIEL)); mit_true["verlauf"]["ueberzaehlige_weg"] = True
weg2 = v.ueberzaehlige(mit_true, "greenleaf", im_stand)
t("mit true (save.world_items) traefe es greenleaf2 und die ini nicht",
  "Saves/Multiplayer/greenleaf2/map_t.bin" in weg2 and "Server/greenleaf.ini" not in weg2, weg2)
t("ohne Feld nichts", v.ueberzaehlige(ohne | {"verlauf": {}}, "greenleaf", im_stand) == [])

print("5. Registry gamehost")
vb = ECHT.get("verlauf") or {}
t("speichern=save, chat=zomboid, chat_datei Logs/*_chat.txt",
  vb.get("speichern") == "save" and vb.get("chat") == "zomboid" and vb.get("chat_datei") == "Logs/*_chat.txt", sorted(vb))
t("Konsole tmux als zomboid (Voraussetzung fuer speichern)", ECHT["ansage"]["art"] == "tmux" and ECHT["ansage"]["nutzer"] == "zomboid")
t("save passt durch KONSOLE_RE", bool(arb.KONSOLE_RE.match(vb["speichern"])))
t("inventare_in_welt, ruhe_s >= 5", vb.get("inventare_in_welt") is True and vb.get("ruhe_s", 0) >= 5)
t("validate nennt keine geheim-Datei", not any(c["path"].startswith("Server/") for c in vb["validate"]))
t("ueberzaehlige_weg ist eine Liste ohne Stern", isinstance(vb.get("ueberzaehlige_weg"), list)
  and all("*" not in m for m in vb["ueberzaehlige_weg"]), vb.get("ueberzaehlige_weg"))

shutil.rmtree(tmp, ignore_errors=True)
print("\n%d Fehler" % len(fails))
sys.exit(1 if fails else 0)
