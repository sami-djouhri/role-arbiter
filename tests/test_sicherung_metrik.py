#!/usr/bin/env python3
"""Prueft die Sichtbarkeit des Nachtlaufs: spiele-sicherung.prom.

Anlass 2026-10-17: der Minecraft-Nachtstand war einen Tag alt, weil der Schrumpf-Schutz
zugeschlagen hatte (legitim, es war eine Welt geloescht worden). Der Lauf meldete
trotzdem 'ok: 9 Archive' -- er zaehlt Dateien, nicht ihr Alter -- und die Fehlerzeile
stand allein im fluechtigen Journal. Ohne Metrik waere das dauerhaft geblieben: der
Schutz vergleicht gegen das liegengebliebene alte Archiv und greift jede Nacht erneut.

Der wichtigste Fall hier ist Nummer 5: Pruefer und geprueftes Ding muessen denselben
Pfad bilden. Am 17.10. meldeten vier frisch gebaute Pruefer hintereinander Fehlalarme,
jeder weil er seinen Vergleichswert anders schrieb als die Sache, die er prueft.
Laeuft ohne Wirt: run()/audit()/die Registry-Zugriffe werden ersetzt."""
import importlib.util, os, sys, tempfile, time

_HIER = os.path.dirname(os.path.abspath(__file__))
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

fails = []
def t(name, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  " + detail) if detail else ""))
    if not cond:
        fails.append(name)

tmpd = tempfile.mkdtemp()
m.GS_DIR = os.path.join(tmpd, "game-saves")
m.METRICS_FILE = os.path.join(tmpd, "textfile", "spiele.prom")
os.makedirs(m.GS_DIR, exist_ok=True)
os.makedirs(os.path.dirname(m.METRICS_FILE), exist_ok=True)
PROM = os.path.join(os.path.dirname(m.METRICS_FILE), "spiele-sicherung.prom")

def schreibe(pfad, nbytes, alter_s=0):
    os.makedirs(os.path.dirname(pfad), exist_ok=True)
    with open(pfad, "wb") as f:
        f.write(b"x" * nbytes)
    if alter_s:
        wann = time.time() - alter_s
        os.utime(pfad, (wann, wann))

def lies():
    with open(PROM) as f:
        return f.read()

print("1. _nightly_ziel bildet beide Layouts")
t("ohne Multi-Welt: <spiel>.tar.gz",
  m._nightly_ziel("minecraft", "minecraft", False) == os.path.join(m.GS_DIR, "minecraft.tar.gz"),
  m._nightly_ziel("minecraft", "minecraft", False))
t("mit Multi-Welt: <spiel>/<welt>.tar.gz",
  m._nightly_ziel("dayz", "chernarus", True) == os.path.join(m.GS_DIR, "dayz", "chernarus.tar.gz"),
  m._nightly_ziel("dayz", "chernarus", True))
# Der Grenzfall, den eine Namensvergleich-Heuristik verfehlt haette: Welt heisst wie das
# Spiel. Deshalb traegt _nightly_ziel ein ausdrueckliches multi-Flag statt token != name.
t("Welt heisst wie das Spiel -> trotzdem Unterordner",
  m._nightly_ziel("valheim", "valheim", True) == os.path.join(m.GS_DIR, "valheim", "valheim.tar.gz"),
  m._nightly_ziel("valheim", "valheim", True))

print("2. Ein gelungener Lauf: Zeit und Groesse stehen drin, nichts abgelehnt")
schreibe(os.path.join(m.GS_DIR, "minecraft.tar.gz"), 4096)
schreibe(os.path.join(m.GS_DIR, "dayz", "chernarus.tar.gz"), 8192)
n = m._sicherung_metrik_schreiben([("minecraft", "minecraft", 0, False),
                                   ("dayz", "chernarus", 0, True)])
txt = lies()
t("kein Stand abgelehnt", n == 0, "n=%d" % n)
t("Groesse minecraft steht drin", 'spiel_sicherung_bytes{spiel="minecraft",welt="minecraft"} 4096' in txt)
t("Groesse dayz steht drin", 'spiel_sicherung_bytes{spiel="dayz",welt="chernarus"} 8192' in txt)
t("abgelehnt-Summe ist 0", "spiele_sicherung_abgelehnt_gesamt 0" in txt)
t("Lauf-Zeitstempel gesetzt", "spiele_sicherung_lauf_zeitstempel 1" in txt)

print("3. Ein abgelehnter Stand faellt auf -- und die ALTE Datei liegt noch da")
# Genau der Fall vom 17.10.: das Archiv existiert, ist aber von gestern, weil der
# Schrumpf-Schutz den neuen Stand nicht uebernommen hat.
schreibe(os.path.join(m.GS_DIR, "minecraft.tar.gz"), 4096, alter_s=36 * 3600)
n = m._sicherung_metrik_schreiben([("minecraft", "minecraft", 1, False),
                                   ("dayz", "chernarus", 0, True)])
txt = lies()
t("ein Stand abgelehnt", n == 1, "n=%d" % n)
t("minecraft als abgelehnt markiert",
  'spiel_sicherung_abgelehnt{spiel="minecraft",welt="minecraft"} 1' in txt)
t("dayz bleibt bei 0", 'spiel_sicherung_abgelehnt{spiel="dayz",welt="chernarus"} 0' in txt)
t("Summe zaehlt mit", "spiele_sicherung_abgelehnt_gesamt 1" in txt)
alt = [z for z in txt.splitlines() if z.startswith('spiel_sicherung_zeit{spiel="minecraft"')]
wann = int(alt[0].rsplit(" ", 1)[1]) if alt else 0
t("die Zeit ist die des ALTEN Archivs, nicht die des Laufs",
  0 < wann < int(time.time()) - 30 * 3600, "alter=%ds" % (int(time.time()) - wann))

print("4. Fehlendes Archiv ergibt 0 statt eines Absturzes")
n = m._sicherung_metrik_schreiben([("gibtsnicht", "nirgends", 1, False)])
txt = lies()
t("Zeit 0", 'spiel_sicherung_zeit{spiel="gibtsnicht",welt="nirgends"} 0' in txt)
t("Groesse 0", 'spiel_sicherung_bytes{spiel="gibtsnicht",welt="nirgends"} 0' in txt)

print("5. Pruefer und Lauf bilden DENSELBEN Pfad")
# Der Kern: cmd_snapshot schreibt nach dest, die Metrik liest _nightly_ziel. Laufen die
# beiden auseinander, meldet die Metrik dauerhaft 'kein Stand da' fuer ein Spiel, das
# sauber gesichert wird -- oder, schlimmer, 'frisch' fuer eines, das es nicht ist.
gesehen = {}
def falsches_snap_tar(ctx, parent, items, dest, check="", shrink_max_pct=None, exclude=None):
    gesehen["dest"] = dest
    schreibe(dest, 2048)
    return True
m._snap_tar = falsches_snap_tar
m._snap_pre_cmd = lambda ctx, spec: None
m._tagesstand = lambda name, token, quelle: False
m.run = lambda cmd, timeout=None: (0, "2K", "")
m._save_spec = lambda name: {"parent": "/opt/mc/data", "items": ["world"]}
m._snap_ctx = lambda name: {"name": name, "kind": "docker", "container": "mc-poc"}
m._check_frag = lambda checks, world: ""

m.game_multi_world = lambda name: False
rc = m.cmd_snapshot("minecraft", nightly=True)
t("Nachtlauf ohne Multi-Welt gelingt", rc == 0, "rc=%d" % rc)
t("Lauf schreibt genau dorthin, wo die Metrik nachsieht",
  gesehen.get("dest") == m._nightly_ziel("minecraft", "minecraft", False),
  "%s gegen %s" % (gesehen.get("dest"), m._nightly_ziel("minecraft", "minecraft", False)))

m.game_multi_world = lambda name: True
m.world_info = lambda name: ("chernarus", ["chernarus", "livonia"])
m.default_world = lambda name: "chernarus"
m._snapshot_items = lambda name, world=None: ["world"]
rc = m.cmd_snapshot("dayz", world="livonia", nightly=True)
t("Nachtlauf mit Multi-Welt gelingt", rc == 0, "rc=%d" % rc)
t("auch bei Multi-Welt derselbe Pfad",
  gesehen.get("dest") == m._nightly_ziel("dayz", "livonia", True),
  "%s gegen %s" % (gesehen.get("dest"), m._nightly_ziel("dayz", "livonia", True)))

print("6. Ein Teillauf darf das Aggregat nicht eindampfen")
# Dieselbe Falle wie bei --pruefen-welten: wer die Metrik aus einem Einzel-Snapshot
# schriebe, liesse alle anderen Spiele als verschwunden erscheinen. Deshalb ruft nur
# cmd_snapshot_all sie auf -- hier festgehalten, damit es jemand merkt, der es aendert.
quelle = open(_PFAD).read()
block = quelle.split("def cmd_snapshot(", 1)[1].split("\ndef ", 1)[0]
t("cmd_snapshot ruft die Metrik NICHT", "_sicherung_metrik_schreiben" not in block)
block_all = quelle.split("def cmd_snapshot_all(", 1)[1].split("\ndef ", 1)[0]
t("cmd_snapshot_all ruft sie schon", "_sicherung_metrik_schreiben" in block_all)

print()
if fails:
    print("FEHLGESCHLAGEN: %d (%s)" % (len(fails), ", ".join(fails)))
    sys.exit(1)
print("Alle Pruefungen bestanden.")
