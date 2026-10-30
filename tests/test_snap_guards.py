#!/usr/bin/env python3
"""Prueft die beiden Schutzmechanismen im Arbiter-Snapshotpfad selbst:
   - _snap_tar bricht bei rc=9 (Welt-Pruefung) ab und laesst den alten Stand liegen
   - _shrink_ok verhindert, dass ein stark geschrumpftes Archiv ein gutes ueberschreibt
Beide entscheiden darueber, ob ein kaputter Weltstand den letzten guten verdraengt.
Laeuft ohne LXC: run()/audit() werden ersetzt."""
import importlib.util, os, shutil, sys, tempfile

# Der Pfad zur arbiter.py darf als Argument kommen (so ruft deploy.sh/arbiter-tests.sh
# diese Datei auf), MUSS aber nicht: ohne Fallback scheiterte schon der Import, sobald
# jemand den naheliegenden Befehl 'python3 -m unittest discover -s tests' benutzt. Dann
# stand in argv[1] ein unittest-Argument, spec_from_file_location gab None zurueck und
# der Lauf meldete drei Fehlschlaege, von denen KEINER echt war: zwei davon in
# test_toepfe, das allein gestartet gruen ist. Ein Pruefbefehl, der Falsches meldet, ist
# schlechter als keiner, weil man anfaengt, den gemeldeten Fehlern nachzugehen.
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
m._lxc_running = lambda ctid: True
# Der Ort, an dem die Welt liegt: hier ein LXC-Spiel wie terraria auf .18.
TERRARIA_LXC = {"name": "terraria", "kind": "lxc-systemd", "ctid": 205}

fails = []
def t(name, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  " + detail) if detail else ""))
    if not cond:
        fails.append(name)

tmpd = tempfile.mkdtemp()
dest = os.path.join(tmpd, "welt.tar.gz")

def write(path, nbytes):
    with open(path, "wb") as f:
        f.write(b"x" * nbytes)

print("1. Welt-Pruefung schlaegt fehl (rc=9) -> alter Stand bleibt unangetastet")
write(dest, 14_000_000)
before = open(dest, "rb").read()
def fake_run(cmd, timeout=30):
    # so verhaelt sich der echte Aufruf: das Pruef-Fragment beendet mit 9,
    # der Tar-Strom bleibt leer -> die .tmp-Datei entsteht trotzdem (Redirect).
    out = cmd.split(" > ")[-1].strip()
    open(out, "wb").close()
    return 9, "", "zu klein: Worlds/Greenleaf.wld (0 < 4000000 Byte)"
m.run = fake_run
LOG.clear()
ok = m._snap_tar(TERRARIA_LXC, "/home/terraria", ["Worlds"], dest, check="pruef", shrink_max_pct=50)
t("meldet Misserfolg", ok is False)
t("alter Stand unveraendert", open(dest, "rb").read() == before)
t("keine .tmp-Leiche", not os.path.exists(dest + ".tmp"))
t("Meldung nennt den Grund", any("Welt-Pruefung fehlgeschlagen" in x and "zu klein" in x for x in LOG),
  "-> " + (LOG[0][:80] if LOG else "keine"))

print("2. Archiv schrumpft stark (Welt fehlt im Tar) -> Uebernahme verweigert")
write(dest, 14_000_000)
before = open(dest, "rb").read()
def fake_run_small(cmd, timeout=30):
    out = cmd.split(" > ")[-1].strip()
    write(out, 200_000)          # 200 KB gegen 14 MB = 98,6 % geschrumpft
    return 0, "", ""
m.run = fake_run_small
LOG.clear()
ok = m._snap_tar(TERRARIA_LXC, "/home/terraria", ["Worlds"], dest, shrink_max_pct=50)
t("meldet Misserfolg", ok is False)
t("alter Stand unveraendert", open(dest, "rb").read() == before)
t("Meldung nennt Groessen + Ausweg", any("geschrumpft" in x and "loeschen" in x for x in LOG),
  "-> " + (LOG[0][:90] if LOG else "keine"))

print("3. normales Wachstum (Mods kommen dazu) -> wird uebernommen")
write(dest, 14_000_000)
def fake_run_big(cmd, timeout=30):
    out = cmd.split(" > ")[-1].strip()
    write(out, 117_000_000)
    return 0, "", ""
m.run = fake_run_big
ok = m._snap_tar(TERRARIA_LXC, "/home/terraria", ["Worlds"], dest, shrink_max_pct=50)
t("uebernommen", ok is True)
t("neue Groesse aktiv", os.path.getsize(dest) == 117_000_000)

print("4. leichtes Schrumpfen (normale gzip-Schwankung) -> wird uebernommen")
write(dest, 14_000_000)
def fake_run_slightly_smaller(cmd, timeout=30):
    out = cmd.split(" > ")[-1].strip()
    write(out, 13_000_000)       # -7 %
    return 0, "", ""
m.run = fake_run_slightly_smaller
ok = m._snap_tar(TERRARIA_LXC, "/home/terraria", ["Worlds"], dest, shrink_max_pct=50)
t("uebernommen", ok is True)

print("5. erster Lauf einer neuen Welt (kein Vorgaenger) -> kein Fehlalarm")
os.remove(dest)
m.run = fake_run_small
ok = m._snap_tar(TERRARIA_LXC, "/home/terraria", ["Worlds"], dest, shrink_max_pct=50)
t("uebernommen", ok is True)

print("6. manueller Snapshot (shrink_max_pct=None) -> Schutz greift nicht")
write(dest, 14_000_000)
m.run = fake_run_small
ok = m._snap_tar(TERRARIA_LXC, "/home/terraria", ["Worlds"], dest, shrink_max_pct=None)
t("uebernommen", ok is True, "(Timestamp-Namen verdraengen nichts)")

print("7. tar rc=1 ('file changed as we read it') bleibt toleriert")
write(dest, 14_000_000)
def fake_run_rc1(cmd, timeout=30):
    out = cmd.split(" > ")[-1].strip()
    write(out, 14_100_000)
    return 1, "", "tar: file changed as we read it"
m.run = fake_run_rc1
ok = m._snap_tar(TERRARIA_LXC, "/home/terraria", ["Worlds"], dest, shrink_max_pct=50)
t("uebernommen", ok is True, "(Server schreibt live weiter, kein Fehler)")

print("8. Ausschluss-Muster: GEQUOTET in den tar-Aufruf, anders als die items")
# Der Unterschied ist der ganze Punkt: items sind Shell-Globs und muessen von der
# Shell aufgeloest werden (_COLLECT sammelt, was existiert); ein --exclude-Muster deutet
# tar selbst. Ungequotet loeste die Shell 'plugins/*/libs' vorher auf, und tar bekaeme
# entweder einen festen Pfad oder -- wenn gerade nichts passt -- das Muster woertlich.
# In beiden Faellen greift der Ausschluss nur zufaellig, und das Archiv traegt die
# 108 MB Jars und nachgeladenen Bibliotheken wieder mit.
write(dest, 14_000_000)
gesehen = {}
def fake_run_merkt(cmd, timeout=30):
    gesehen["cmd"] = cmd
    out = cmd.split(" > ")[-1].strip()
    write(out, 14_500_000)
    return 0, "", ""
m.run = fake_run_merkt
ok = m._snap_tar({"name": "minecraft", "kind": "docker", "container": "mc-poc"},
                 "/opt/mc/data", ["world", "plugins"], dest, shrink_max_pct=50,
                 exclude=["plugins/*.jar", "plugins/*/libs"])
cmd = gesehen.get("cmd", "")
t("uebernommen", ok is True)
t("beide Muster stehen im Aufruf",
  "--exclude='plugins/*.jar'" in cmd and "--exclude='plugins/*/libs'" in cmd,
  cmd[-160:])
# ⚠️ Nicht cmd.find("$d") nehmen: '$d' kommt schon in _COLLECT vor ('d="$d $x"'), also
# weit VOR dem tar-Aufruf, und die Pruefung waere dann immer falsch. Gemessen wird der
# tar-Aufruf selbst -- erst der Fehlschlag hat gezeigt, dass die Erwartung daneben lag,
# nicht der Code.
tarteil = cmd.split("; tar czf")[-1]
t("sie stehen VOR den Pfaden (GNU tar wertet sie dann global)",
  tarteil.find("--exclude=") < tarteil.find("$d"), tarteil[:140])
t("die items bleiben ungequotet",
  "for x in world plugins;" in cmd, cmd[:120])

print("9. ohne Ausschluesse bleibt der Aufruf wie vorher")
write(dest, 14_000_000)
gesehen.clear()
m.run = fake_run_merkt
m._snap_tar(TERRARIA_LXC, "/home/terraria", ["Worlds"], dest, shrink_max_pct=50)
t("kein leeres --exclude im Befehl", "--exclude" not in gesehen.get("cmd", ""))
t("auch kein doppeltes Leerzeichen vor $d",
  "tar czf -  $d" not in gesehen.get("cmd", ""), gesehen.get("cmd", "")[-80:])

shutil.rmtree(tmpd, ignore_errors=True)
print()
print("ERGEBNIS: %s" % ("alle Faelle wie erwartet" if not fails else "%d abweichend: %s" % (len(fails), fails)))
# Nur beenden, wenn diese Datei selbst gestartet wurde. Beim Import durch
# 'unittest discover' wuerde ein sys.exit() den ganzen Lauf abbrechen, und ein
# abgebrochener Lauf sieht je nach Stelle wie ein bestandener aus.
if __name__ == "__main__":
    sys.exit(1 if fails else 0)
elif fails:
    raise AssertionError("Snapshot-Schutz abweichend: %s" % fails)
