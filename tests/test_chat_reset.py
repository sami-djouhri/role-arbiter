#!/usr/bin/env python3
"""Gegenproben fuer spielstand-chat-reset (Rollback per Chat). Ohne restic, ohne Server:
der Verlauf wird durch ein Skript ersetzt, das --liste beantwortet und --zurueckspielen protokolliert."""
import importlib.util, json, os, stat, sys, tempfile, time

HIER = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="chat-reset-test-")
FAKE = os.path.join(tmp, "verlauf.sh")
PROTO = os.path.join(tmp, "aufrufe.log")
LISTE = os.path.join(tmp, "liste.json")
with open(FAKE, "w") as f:
    f.write("#!/bin/sh\necho \"$@\" >> %s\nif [ \"$1\" = --liste ]; then cat %s; exit 0; fi\nexit ${FAKE_RC:-0}\n" % (PROTO, LISTE))
os.chmod(FAKE, 0o755)
os.environ.update({
    "VERLAUF_BIN": FAKE,
    "CHAT_RESET_KONFIG": os.path.join(tmp, "chat-reset.json"),
    "CHAT_RESET_ZUSTAND": os.path.join(tmp, "zustand.json"),
    "VERLAUF_TEXTFILE": os.path.join(tmp, "textfile"),
    "ARBITER_PY": os.path.join(HIER, "..", "arbiter", "arbiter.py"),
})
os.makedirs(os.environ["VERLAUF_TEXTFILE"])
PARENT = os.path.join(tmp, "calamity")
os.makedirs(os.path.join(PARENT, "SSC", "76561190000000001"))
open(os.path.join(PARENT, "SSC", "76561190000000001", "Ray.plr"), "wb").write(b"\x00" * 32)
os.makedirs(os.path.join(PARENT, "SSC", "76561190000000002"))
open(os.path.join(PARENT, "SSC", "76561190000000002", "Bong.plr"), "wb").write(b"\x00" * 32)
os.makedirs(os.path.join(PARENT, "SSC", "76561190000000009"))
open(os.path.join(PARENT, "SSC", "76561190000000009", "Fremd.plr"), "wb").write(b"\x00" * 32)
with open(os.environ["CHAT_RESET_KONFIG"], "w") as f:
    json.dump({"berechtigt": ["Ray", "Bong", "Fremd"], "steamids": ["76561190000000001", "76561190000000002"],
               "spieler_limit": 1, "mindestalter_s": 300, "bestaetigung_s": 120}, f)

spec = importlib.util.spec_from_file_location("cr", os.path.join(HIER, "..", "arbiter", "spielstand-chat-reset.py"))
cr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cr)
arb = cr.lade_arbiter()
cr.konfig_laden()
SSC = {"name": "terraria-calamity", "service": "terraria-calamity", "multi_world": True,
       "save": {"parent": PARENT}, "verlauf": {"charaktere": "SSC"}, "ansage": {"art": "fifo"}}
THOR = {"name": "terraria", "service": "terraria-server", "multi_world": True,
        "save": {"parent": tmp}, "verlauf": {}, "ansage": {"art": "fifo"}}
arb.GAMES = [SSC, THOR, {"name": "valheim", "service": "valheim", "save": {}}]
arb.world_info = lambda n: ("calamity" if n == "terraria-calamity" else "greenleaf", [])
arb.game_multi_world = lambda n: True
ONLINE = {"n": 2}
arb.game_players = lambda g: ONLINE["n"]
ANSAGEN = []
arb.ankuendigen = lambda g, text: ANSAGEN.append((g["name"], text)) or True

fails = []
def t(name, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  " + str(detail)) if detail else ""))
    if not cond:
        fails.append(name)

def iso(sek_vorher, jetzt):
    return time.strftime("%Y-%m-%dT%H:%M:%S.123456789+01:00", time.localtime(jetzt - sek_vorher))

JETZT = time.time()
def liste_setzen(*alter):
    st = [{"id": "s%d" % i, "voll": "s%d" % i, "zeit": iso(a, JETZT), "art": "live", "welt": "calamity"}
          for i, a in enumerate(alter)]
    st.append({"id": "vr", "voll": "vr", "zeit": iso(60, JETZT), "art": "vor-rollback", "welt": "calamity"})
    with open(LISTE, "w") as f:
        json.dump({"staende": st}, f)
def aufrufe():
    return open(PROTO).read().splitlines() if os.path.exists(PROTO) else []
def chat(unit, name, text, jetzt=None):
    return cr.zeile_verarbeiten({"_SYSTEMD_UNIT": unit, "MESSAGE": "<%s> %s" % (name, text)}, je_unit, jetzt or JETZT)

je_unit = cr.spiele_je_unit()
print("1. Zuordnung Unit -> Spiel, nur mit verlauf-Block")
t("terraria-calamity.service und terraria-server.service, valheim nicht",
  set(je_unit) == {"terraria-calamity.service", "terraria-server.service"}, sorted(je_unit))

print("2. Standwahl: juengster mindestens 5 min alter Stand, vor-rollback nie")
liste_setzen(120, 420, 1500)
s = cr.stand_waehlen(cr.staende_liste("terraria-calamity", "calamity"), JETZT)
t("Stand von vor 7 min gewaehlt", s and s["id"] == "s1", s and s["id"])
liste_setzen(120)
t("nur juengere als 5 min -> keiner", cr.stand_waehlen(cr.staende_liste("terraria-calamity", "calamity"), JETZT) is None)

print("3. Fremde und Nicht-Befehle bleiben stumm")
liste_setzen(120, 420)
ANSAGEN.clear()
chat("terraria-calamity.service", "Unbekannt", "!reset")
chat("terraria-calamity.service", "Ray", "wo wurmloch...")
chat("terraria-calamity.service", "Ray", "!resetten")
cr.zeile_verarbeiten({"_SYSTEMD_UNIT": "valheim.service", "MESSAGE": "<Ray> !reset"}, je_unit, JETZT)
t("keine Ansage, kein Aufruf", ANSAGEN == [] and all("--zurueckspielen" not in a for a in aufrufe()), ANSAGEN)
chat("terraria-calamity.service", "Fremd", "!reset")
t("berechtigter Name mit fremdem SSC-Ordner bleibt stumm", ANSAGEN == [], ANSAGEN)

print("4. Vorschlag, Bestaetigung durch alle Verbundenen")
ANSAGEN.clear(); ONLINE["n"] = 2
chat("terraria-calamity.service", "Ray", "!reset")
t("Vorschlag nennt Alter und Zahl der Verbundenen", len(ANSAGEN) == 1 and "vor 7 min" in ANSAGEN[0][1] and "Alle 2 binnen" in ANSAGEN[0][1], ANSAGEN)
t("Vorschlag ist ASCII fuer die Konsole", arb.ANSAGE_RE.match(ANSAGEN[0][1]) is not None, ANSAGEN[0][1])
chat("terraria-calamity.service", "Ray", "!reset ja")
t("ja des Ausloesers allein reicht nicht (1 von 2)", "1 von 2" in ANSAGEN[-1][1] and not any("--zurueckspielen" in a for a in aufrufe()), ANSAGEN[-1])
chat("terraria-calamity.service", "Bong", "!reset ja", JETZT + 121)
t("ja nach 120 s zaehlt nicht", "Nichts zum Bestaetigen" in ANSAGEN[-1][1], ANSAGEN[-1])
chat("terraria-calamity.service", "Ray", "!reset")
th = chat("terraria-calamity.service", "Gast", "!RESET ja", JETZT + 30)
th.join(10)
z = [a for a in aufrufe() if "--zurueckspielen" in a]
t("zweiter Verbundener (auch ohne Berechtigung) bestaetigt: Rollback aufgerufen",
  z == ["--zurueckspielen terraria-calamity s1 --laufend --starten --live"], z)
t("Bestaetigung nennt den Ausloeser", any("bestaetigt von Ray" in a[1] for a in ANSAGEN), ANSAGEN[-2:])
t("Zaehler 1 fuer Ray heute", len(cr.heute_gezaehlt("Ray", JETZT)) == 1)
t("Metrik rc 0", 'letzter_rc{spiel="terraria-calamity"} 0' in open(os.path.join(os.environ["VERLAUF_TEXTFILE"], "spielstand-chat-reset.prom")).read())

print("5. Absage, Limit je Spieler, laufender Rollback, allein online")
ANSAGEN.clear()
chat("terraria-calamity.service", "Bong", "!reset"); chat("terraria-calamity.service", "Bong", "!reset nein")
t("nein raeumt den Vorschlag weg", "abgesagt" in ANSAGEN[-1][1] and "terraria-calamity" not in cr.offen)
chat("terraria-calamity.service", "Ray", "!reset")
t("Ray hat sein Tageslimit verbraucht", "schon zurueckgesetzt" in ANSAGEN[-1][1] and "terraria-calamity" not in cr.offen, ANSAGEN[-1])
chat("terraria-calamity.service", "Bong", "!reset"); chat("terraria-calamity.service", "Ray", "!reset ja", JETZT + 1).join(10)
t("Bong gibt sein Limit her, Ray darf bestaetigen", len([a for a in aufrufe() if "--zurueckspielen" in a]) == 2 and len(cr.heute_gezaehlt("Bong", JETZT)) == 1)
chat("terraria-calamity.service", "Ray", "!reset", JETZT + 86400)
t("am naechsten Tag wieder frei", "Alle 2 binnen" in ANSAGEN[-1][1], ANSAGEN[-1]); cr.offen.clear()
cr.laeuft.add("terraria")
chat("terraria-server.service", "Ray", "!reset")
t("waehrend eines Rollbacks: Hinweis", "laeuft gerade" in ANSAGEN[-1][1])
cr.laeuft.clear()
ONLINE["n"] = 1
os.remove(os.environ["CHAT_RESET_ZUSTAND"])
chat("terraria-calamity.service", "Ray", "!reset").join(10)
t("allein online: sofort, ohne Bestaetigungsrunde", len([a for a in aufrufe() if "--zurueckspielen" in a]) == 3)
ONLINE["n"] = 2

print("6. Thorium-Instanz ohne SSC: Name reicht, Fehlschlag wird gemeldet")
ANSAGEN.clear()
with open(LISTE, "w") as f:
    json.dump({"staende": [{"id": "g1", "voll": "g1", "zeit": iso(900, JETZT), "art": "kalt", "welt": "greenleaf"}]}, f)
os.environ["FAKE_RC"] = "1"
chat("terraria-server.service", "Bong", "!reset")
chat("terraria-server.service", "Ray", "!reset ja", JETZT + 5).join(10)
t("Aufruf mit Welt greenleaf-Stand", any("--zurueckspielen terraria g1" in a for a in aufrufe()))
t("rc 1 im Chat gemeldet", any("NICHT eingespielt" in a[1] for a in ANSAGEN), ANSAGEN[-1])
t("Metrik rc 1", 'letzter_rc{spiel="terraria"} 1' in open(os.path.join(os.environ["VERLAUF_TEXTFILE"], "spielstand-chat-reset.prom")).read())

print("7. Verlauf nicht lesbar")
ANSAGEN.clear(); os.environ["FAKE_RC"] = "1"; os.remove(LISTE)
chat("terraria-calamity.service", "Bong", "!reset", JETZT + 86400)   # anderer Tag: Limit frei
t("Hinweis statt Absturz", "nicht lesbar" in ANSAGEN[-1][1], ANSAGEN)

print("8. Durchsicht 2026-12-09: verworfener Zweig, Namensdoppel, Probe scheitert, Timeout")
# Rollback um 20:00 auf den Stand von 19:50 (s_ziel), danach Live-Staende 19:55 aus dem
# verworfenen Zweig: das zweite !reset muss weiter zurueck, nicht nach 19:55.
staende = [
    {"id": "alt", "voll": "alt", "zeit": iso(1800, JETZT), "art": "kalt", "welt": "calamity"},
    {"id": "ziel", "voll": "zielvoll", "zeit": iso(960, JETZT), "art": "live", "welt": "calamity"},
    {"id": "zweig", "voll": "zweig", "zeit": iso(660, JETZT), "art": "live", "welt": "calamity"},
    {"id": "vr2", "voll": "vr2", "zeit": iso(360, JETZT), "art": "vor-rollback", "welt": "calamity", "auf": "zielvoll"},
]
s = cr.stand_waehlen(staende, JETZT)
t("zweites !reset geht vor das Rollback-Ziel", s and s["id"] == "alt", s and s["id"])
t("ohne auf-Tag bleibt die alte Wahl", cr.stand_waehlen([dict(x, auf=None) for x in staende], JETZT)["id"] == "zweig")
os.makedirs(os.path.join(PARENT, "SSC", "76561190000000666"))
open(os.path.join(PARENT, "SSC", "76561190000000666", "Ray.plr"), "wb").write(b"\x00" * 32)
t("fremde SteamID mit gleichem Charakternamen: nicht berechtigt", not cr.berechtigt(SSC, "Ray"))
os.remove(os.path.join(PARENT, "SSC", "76561190000000666", "Ray.plr"))
t("ohne den Doppelgaenger wieder berechtigt", cr.berechtigt(SSC, "Ray"))
ONLINE["n"] = -1
t("Probe -1 ergibt keine Spielerzahl", cr.verbundene(SSC) is None)
ANSAGEN.clear(); os.environ["FAKE_RC"] = "0"
liste_setzen(420)
chat("terraria-calamity.service", "Bong", "!reset", JETZT + 2 * 86400)
t("Probe scheitert: kein Rollback, Hinweis", "nicht messbar" in ANSAGEN[-1][1] and "terraria-calamity" not in cr.offen, ANSAGEN[-1])
ONLINE["n"] = 2
import subprocess as _sp
_alt = cr.subprocess.run
def _haengt(*a, **k):
    raise _sp.TimeoutExpired(a[0], 120)
cr.subprocess.run = _haengt
try:
    raised = False
    try:
        cr.staende_liste("terraria-calamity", "calamity")
    except RuntimeError:
        raised = True
    t("Timeout von --liste wird RuntimeError (Chat antwortet)", raised)
finally:
    cr.subprocess.run = _alt

print("9. Haertung 2026-12-09 (Fall Ray 2026-12-08 22:27)")
def st(i, alter, art, **k):
    return dict({"id": i, "voll": i + "voll", "zeit": iso(alter, JETZT), "art": art, "welt": "calamity"}, **k)
gestern = [
    st("zweig2115", 25 * 3600, "kalt"),
    st("gut1939", 27 * 3600, "live"),
    st("vr1727", 5 * 3600, "vor-rollback", auf="gut1939v"[:8], aufzeit=str(int(JETZT - 27 * 3600))),
    st("nr1727", 5 * 3600 - 5, "nach-rollback", auf="gut1939v"[:8]),
    st("live2227", 3, "live"),
]
s = cr.stand_waehlen(gestern, JETZT)
t("!reset 9 min nach Sitzungsbeginn faellt auf nach-rollback (Anfang der Sitzung)", s and s["id"] == "nr1727", s and s["id"])
ohne = [x for x in gestern if x["art"] != "nach-rollback"]
t("ohne nach-rollback: lieber kein Stand als der verworfene Zweig vom Vorabend",
  cr.stand_waehlen(ohne, JETZT) is None, cr.stand_waehlen(ohne, JETZT))
# Zweiter !reset binnen 5 min nach einem Rollback: weiter zurueck, nicht auf denselben Stand
zweit = [
    st("alt", 3 * 3600, "kalt"),
    st("ziel", 3600, "live"),
    st("zweig", 1800, "live"),
    st("vr", 120, "vor-rollback", auf="zielvoll"),
    st("nr", 115, "nach-rollback", auf="zielvoll"),
]
t("zweiter !reset binnen 5 min: vor das Ziel", cr.stand_waehlen(zweit, JETZT)["id"] == "alt", cr.stand_waehlen(zweit, JETZT)["id"])
t("!reset 7 min nach dem Rollback ohne neuen Autosave: zurueck auf das Eingespielte",
  cr.stand_waehlen(zweit, JETZT + 300)["id"] == "nr", cr.stand_waehlen(zweit, JETZT + 300)["id"])
# Ziel wegrotiert: auf zeigt ins Leere, aufzeit traegt den Bereich weiter
rot = [st("alt", 3 * 3600, "kalt"), st("zweig", 1800, "live"),
       st("vr", 600, "vor-rollback", auf="weg00000", aufzeit=str(int(JETZT - 3600)))]
t("Ziel wegrotiert: aufzeit haelt den Zweig verworfen", cr.stand_waehlen(rot, JETZT)["id"] == "alt", cr.stand_waehlen(rot, JETZT)["id"])
t("kaputte aufzeit: kein Absturz",
  cr.stand_waehlen([dict(x, aufzeit="xx") for x in rot], JETZT)["id"] == "zweig")

print("10. Gescheiterter Rollback gibt das Tageslimit zurueck")
ANSAGEN.clear(); ONLINE["n"] = 1
os.environ["FAKE_RC"] = "1"
liste_setzen(420)
TAG4 = JETZT + 4 * 86400
chat("terraria-calamity.service", "Ray", "!reset", TAG4).join(10)
t("Ray hat nach Fehlschlag wieder frei", len(cr.heute_gezaehlt("Ray", TAG4)) == 0, cr.zustand_lesen())
t("Chat sagt, dass er erneut darf", any("darf erneut" in a[1] for a in ANSAGEN), ANSAGEN[-1:])
t("Fehlerantwort passt durch die Konsolen-Pruefung",
  all(arb.ANSAGE_RE.match(a[1]) for a in ANSAGEN), ANSAGEN)
os.environ["FAKE_RC"] = "0"
chat("terraria-calamity.service", "Ray", "!reset", TAG4 + 60).join(10)
t("Erfolg zaehlt weiter", len(cr.heute_gezaehlt("Ray", TAG4 + 60)) == 1)
ONLINE["n"] = 2

print("11. Aktive Welt unbekannt, Metrik-Namen")
ANSAGEN.clear()
_wi = arb.world_info
arb.world_info = lambda n: (None, [])
chat("terraria-calamity.service", "Bong", "!reset", JETZT + 6 * 86400)
arb.world_info = _wi
t("kein Vorschlag ohne aktive Welt", "Welt gerade nicht lesbar" in ANSAGEN[-1][1] and "terraria-calamity" not in cr.offen, ANSAGEN[-1:])
t("Label maskiert", cr._label('a"b\\c') == 'a\\"b\\\\c', cr._label('a"b\\c'))

print("12. Factorio: Chatzeile aus dem Journal, Antworten des Servers zaehlen nicht")
FAC = {"name": "factorio", "service": "factorio-server", "multi_world": True,
       "save": {"parent": tmp}, "verlauf": {"chat": "factorio"}, "ansage": {"art": "rcon"}}
arb.GAMES.append(FAC)
je_unit = cr.spiele_je_unit()
t("factorio-server.service wird gelesen", "factorio-server.service" in je_unit, sorted(je_unit))
def fchat(msg, jetzt):
    return cr.zeile_verarbeiten({"_SYSTEMD_UNIT": "factorio-server.service", "MESSAGE": msg}, je_unit, jetzt)
ANSAGEN.clear(); ONLINE["n"] = 2
TAG7 = JETZT + 7 * 86400
liste_setzen(420)
with open(LISTE) as fh:
    rohe = json.load(fh)
for s_ in rohe["staende"]:
    s_["zeit"] = iso(420 if s_["art"] == "live" else 60, TAG7)
with open(LISTE, "w") as fh:
    json.dump(rohe, fh)
fchat("2026-12-22 19:00:00 [CHAT] <server>: !reset", TAG7)
fchat("<Ray> !reset", TAG7)
t("Server-Zeile und Terraria-Format bleiben stumm", ANSAGEN == [], ANSAGEN)
fchat("2026-12-22 19:00:01 [CHAT] Unbekannt: !reset", TAG7)
t("Fremder Name stumm", ANSAGEN == [], ANSAGEN)
fchat("2026-12-22 19:00:02 [CHAT] Bong: !reset", TAG7)
t("Vorschlag auf Factorio", len(ANSAGEN) == 1 and ANSAGEN[0][0] == "factorio" and "Alle 2 binnen" in ANSAGEN[0][1], ANSAGEN)
th = fchat("2026-12-22 19:00:20 [CHAT] Gast_2: !reset ja", TAG7 + 20)
th.join(10)
z = [a for a in aufrufe() if "--zurueckspielen factorio" in a]
t("Bestaetigung startet den Rollback auf factorio", z == ["--zurueckspielen factorio s0 --laufend --starten --live"], z)
t("Terraria-Muster ist fuer Factorio-Zeilen blind", cr.CHAT_MUSTER["tmodloader"].match("2026-12-22 19:00:02 [CHAT] Bong: !reset") is None)

print("13. Zomboid: Chat aus Logs/<zeit>_chat.txt, nicht aus dem Journal")
ZPARENT = os.path.join(tmp, "Zomboid")
os.makedirs(os.path.join(ZPARENT, "Logs", "logs_alt"))
ZOM = {"name": "zomboid", "service": "zomboid-server", "multi_world": True, "save": {"parent": ZPARENT},
       "verlauf": {"chat": "zomboid", "chat_datei": "Logs/*_chat.txt"}, "ansage": {"art": "tmux"}}
arb.GAMES.append(ZOM)
je_unit = cr.spiele_je_unit()
t("zomboid-server.service nicht im Journal-Folger", "zomboid-server.service" not in je_unit, sorted(je_unit))
t("zomboid im Datei-Folger", [g["name"] for g in cr.spiele_mit_datei()] == ["zomboid"])
def zzeile(name, text, chat="General"):
    return "[26-12-26 19:00:00.123][info] Got message:ChatMessage{chat=%s, author='%s', text='%s'}." % (chat, name, text)
m = cr.CHAT_MUSTER["zomboid"].match(zzeile("Bong", "!reset ja"))
t("Muster liest Name und Text", m and m.group(1) == "Bong" and m.group(2) == "!reset ja", m and m.groups())
m = cr.CHAT_MUSTER["zomboid"].match(zzeile("Ray", "it's a 'test'"))
t("Text mit Apostrophen bleibt ganz", m and m.group(2) == "it's a 'test'", m and m.groups())
t("eigene Ansage (Server alert) trifft nicht",
  cr.CHAT_MUSTER["zomboid"].match("[26-12-26 19:00:01.000][info] Server alert message: 'Alle 2 binnen 120 s: !reset ja' sent..") is None)
t("Factorio- und Terraria-Zeilen treffen nicht",
  cr.CHAT_MUSTER["zomboid"].match("<Ray> !reset") is None and cr.CHAT_MUSTER["zomboid"].match("2026-12-22 19:00:02 [CHAT] Bong: !reset") is None)

ALT_LOG = os.path.join(ZPARENT, "Logs", "2026-12-26_04-47_chat.txt")
open(ALT_LOG, "w").write("[26-12-26 04:48:18.666][info] Start chat server initialization....\n" + zzeile("Bong", "!reset") + "\n")
os.utime(ALT_LOG, (JETZT - 600, JETZT - 600))
open(os.path.join(ZPARENT, "Logs", "logs_alt", "2026-12-25_06-29_chat.txt"), "w").write(zzeile("Bong", "!reset") + "\n")
fo = cr.DateiFolger(ZOM)
ANSAGEN.clear(); ONLINE["n"] = 2
TAG8 = JETZT + 8 * 86400
with open(LISTE) as fh:
    rohe = json.load(fh)
for s_ in rohe["staende"]:
    s_["zeit"] = iso(420 if s_["art"] == "live" else 60, TAG8)
with open(LISTE, "w") as fh:
    json.dump(rohe, fh)
fo.schritt(TAG8)
t("beim ersten Blick ab Dateiende: altes !reset bleibt stumm", ANSAGEN == [] and fo.pfad == ALT_LOG, ANSAGEN)
GANZ = zzeile("Bong", "!reset")
with open(ALT_LOG, "a") as fh:
    fh.write(zzeile("Unbekannt", "!reset") + "\n" + GANZ[:-8])
fo.schritt(TAG8)
t("fremder Name stumm, halbe Zeile wartet", ANSAGEN == [] and fo.rest == GANZ[:-8].encode(), (ANSAGEN, fo.rest[-10:]))
with open(ALT_LOG, "a") as fh:
    fh.write(GANZ[-8:] + "\n")
fo.schritt(TAG8)
t("ergaenzte Zeile ergibt den Vorschlag", len(ANSAGEN) == 1 and ANSAGEN[0][0] == "zomboid" and "Alle 2 binnen" in ANSAGEN[0][1], ANSAGEN)
cr.offen.pop("zomboid", None)

ANSAGEN.clear()
NEU_LOG = os.path.join(ZPARENT, "Logs", "2026-12-26_20-00_chat.txt")
open(NEU_LOG, "w").write("[26-12-26 20:00:01.000][info] Start chat server initialization....\n" + zzeile("Bong", "!reset", chat="Say") + "\n")
fo.schritt(TAG8 + 86400)
t("neue Datei nach Serverstart wird von vorn gelesen", fo.pfad == NEU_LOG and len(ANSAGEN) == 1, (fo.pfad, ANSAGEN))
cr.offen.pop("zomboid", None)
ANSAGEN.clear()
open(NEU_LOG, "w").write("")
fo.schritt(TAG8 + 86400)
open(NEU_LOG, "a").write(zzeile("Bong", "!reset nein") + "\n")
fo.schritt(TAG8 + 86400)
t("gekuerzte Datei: Lesen beginnt neu", ANSAGEN and "abgesagt" in ANSAGEN[-1][1], ANSAGEN)
leer = cr.DateiFolger(dict(ZOM, save={"parent": os.path.join(tmp, "gibtsnicht")}))
t("ohne Datei kein Fehler", leer.schritt(TAG8) == [] and leer.pfad is None)

print("\n%d Fehler" % len(fails))
sys.exit(1 if fails else 0)
