#!/usr/bin/env python3
"""spielstand-verlauf und die naechtliche Beitrittsprobe (seit 2026-12-27).

Anlass, gemessen 25./26.12.: die Probe weckte jede Welt, der Server schrieb sie beim Stoppen,
und der naechste Lauf legte je Welt und Nacht einen kalten Stand an. Die Rotation zaehlt vom
juengsten Stand aus; ein taeglicher Probe-Stand schob das Fenster ruhender Welten nach vorn.
Dazu wartete ein Lauf am 25.12. auf einen Autosave, weil die Verbindung der Probe bei Terraria
als Spieler zaehlt, und die Unit endete als failed, als der Server schlafen ging.

Geprueft mit echten Dateien und echtem Fingerabdruck (nur Dienstzustand, Spielerzahl und das
Anlegen im restic-Repo sind gestellt):
  1  nur die Probe hat geschrieben  -> Fingerabdruck uebernommen, der Lauf legt keinen Stand an
  2  Sitzung kurz vor der Probe     -> probe_vorher gibt nichts frei, der kalte Stand kommt
  3  Lauf dazwischen                -> probe_nachher fasst den Zustand nicht an
  4  Server laeuft noch             -> nichts uebernommen
  5  Laufsperre belegt              -> probe_nachher gibt nach der Frist auf, ohne zu schreiben
  6  Markierung der Probe           -> der Lauf ueberspringt das Spiel, auch mit "Spieler"
  7  Auto-Off waehrend des Wartens  -> kein Fehler, rc 0
  8  ohne Probe                     -> eine Aenderung bekommt wie immer ihren kalten Stand
"""
import fcntl, importlib.util, json, os, shutil, sys, tempfile, time, unittest

HIER = os.path.dirname(os.path.abspath(__file__))
ARB_PY = os.path.join(HIER, "..", "arbiter", "arbiter.py")
VERLAUF_PY = os.path.join(HIER, "..", "arbiter", "spielstand-verlauf.py")

TMP = tempfile.mkdtemp(prefix="verlauf-probe-test-")
os.environ.update({
    "VERLAUF_REPO": os.path.join(TMP, "repo"),
    "VERLAUF_PASSWORT": os.path.join(TMP, "repo.passwort"),
    "VERLAUF_ARBEIT": os.path.join(TMP, "arbeit"),
    "VERLAUF_CACHE": os.path.join(TMP, "cache"),
    "VERLAUF_TEXTFILE": os.path.join(TMP, "textfile"),
    "VERLAUF_AUTOSAVE_WARTEN_S": "3",
    "VERLAUF_POLL_S": "0.1",
    "ARBITER_PY": ARB_PY,
})
os.makedirs(os.environ["VERLAUF_TEXTFILE"])

spec = importlib.util.spec_from_file_location("verlauf_probe", VERLAUF_PY)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
sys.argv = ["arbiter.py"]
arb = v.lade_arbiter(ARB_PY)
arb.audit = lambda msg: None
arb.BEITRITT_ERGEBNIS = os.path.join(TMP, "beitrittsprobe.json")
arb.BEITRITT_LAEUFT = os.path.join(TMP, "beitrittsprobe.laeuft")

PARENT = os.path.join(TMP, "home", "terraria")
SPIEL = {
    "name": "terraria", "kind": "systemd", "service": "terraria-server",
    "multi_world": True, "default_world": "greenleaf",
    "probe": {"type": "tcp-conn", "ip": "127.0.0.1", "port": 7777},
    "save": {"parent": PARENT, "items": [], "world_items": ["Worlds/{W}.*"],
             "validate": [{"path": "Worlds/{W}.wld", "min_bytes": 10}]},
    "verlauf": {"beiwerk": []},
}
arb.GAMES = [SPIEL]
arb.world_info = lambda name: ("greenleaf", ["greenleaf"])
ZUSTAND = {"unit": "inactive", "spieler": 0}
v._unit_zustand = lambda g: ZUSTAND["unit"]
arb.game_players = lambda g: ZUSTAND["spieler"]
v.repo_bereit = lambda: True
v._rollback_heilen = lambda: None
ANGELEGT = []


def stand_anlegen(g, welt, art, luecke=None, zusatz=None):
    ANGELEGT.append((welt, art))
    return "sid%d" % len(ANGELEGT)


v.stand_anlegen = stand_anlegen
v.speichern_ausloesen = lambda g, w: True
v.LIVE = True
K = "terraria/greenleaf"


def welt_schreiben(inhalt):
    os.makedirs(os.path.join(PARENT, "Worlds"), exist_ok=True)
    p = os.path.join(PARENT, "Worlds", "Greenleaf.wld")
    with open(p, "wb") as fh:
        fh.write(inhalt * 50)
    # mtime_ns sicher verschieden, auch auf groben Dateisystemen
    t = time.time() + len(ANGELEGT) + len(inhalt)
    os.utime(p, (t, t))


def markieren(seit):
    with open(arb.BEITRITT_LAEUFT, "w") as fh:
        json.dump({"spiel": "terraria", "seit": seit}, fh)


def prom():
    with open(os.path.join(os.environ["VERLAUF_TEXTFILE"], "spielstand-verlauf.prom")) as fh:
        return fh.read()


class Klammer(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(os.environ["VERLAUF_ARBEIT"], ignore_errors=True)
        os.makedirs(os.environ["VERLAUF_ARBEIT"])
        for p in (arb.BEITRITT_LAEUFT, arb.BEITRITT_ERGEBNIS):
            if os.path.exists(p):
                os.remove(p)
        ANGELEGT.clear()
        ZUSTAND.update(unit="inactive", spieler=0)
        welt_schreiben(b"A")
        self.assertEqual(v.cmd_lauf(), 0)            # Ausgangslage: Verlauf aktuell
        self.assertEqual(ANGELEGT, [("greenleaf", "kalt")])
        ANGELEGT.clear()

    def probe(self, schreiben=b"P"):
        """Was die Beitrittsprobe tut: vorher messen, wecken, Server schreibt, schlafen, nachher."""
        vorher = v.probe_vorher(SPIEL)
        ZUSTAND["unit"] = "active"
        welt_schreiben(schreiben)
        ZUSTAND["unit"] = "inactive"
        return vorher, v.probe_nachher(SPIEL, vorher)

    def test_1_nur_die_probe_kein_stand(self):
        vorher, ohne = self.probe()
        self.assertEqual(list(vorher), ["greenleaf"])
        self.assertEqual(ohne, ["greenleaf"])
        self.assertIn("probe_zeit", v.zustand_lesen()[K])
        self.assertEqual(v.cmd_lauf(), 0)
        self.assertEqual(ANGELEGT, [])
        welt_schreiben(b"S")                          # danach eine echte Sitzung
        v.cmd_lauf()
        self.assertEqual(ANGELEGT, [("greenleaf", "kalt")])

    def test_2_sitzung_kurz_vor_der_probe(self):
        welt_schreiben(b"S")                          # Sitzung zu Ende, Lauf war noch nicht da
        vorher, ohne = self.probe()
        self.assertEqual((vorher, ohne), ({}, []))
        v.cmd_lauf()
        self.assertEqual(ANGELEGT, [("greenleaf", "kalt")])

    def test_3_lauf_dazwischen(self):
        vorher = v.probe_vorher(SPIEL)
        welt_schreiben(b"P")
        z = v.zustand_lesen(); z[K]["fp"] = "anderer"; v.zustand_schreiben(z)
        self.assertEqual(v.probe_nachher(SPIEL, vorher), [])
        self.assertEqual(v.zustand_lesen()[K]["fp"], "anderer")

    def test_4_server_laeuft_noch(self):
        vorher = v.probe_vorher(SPIEL)
        ZUSTAND["unit"] = "active"
        welt_schreiben(b"P")
        self.assertEqual(v.probe_nachher(SPIEL, vorher), [])
        ZUSTAND["unit"] = "inactive"
        v.cmd_lauf()
        self.assertEqual(ANGELEGT, [("greenleaf", "kalt")])

    def test_5_laufsperre_belegt(self):
        vorher = v.probe_vorher(SPIEL)
        welt_schreiben(b"P")
        fp_alt = v.zustand_lesen()[K]["fp"]
        with open(os.path.join(os.environ["VERLAUF_ARBEIT"], "lauf.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            t0 = time.time()
            self.assertEqual(v.probe_nachher(SPIEL, vorher, warten_s=1), [])
            self.assertLess(time.time() - t0, 5)
        self.assertEqual(v.zustand_lesen()[K]["fp"], fp_alt)

    def test_6_markierung_ueberspringt_das_spiel(self):
        markieren(int(time.time()))
        ZUSTAND.update(unit="active", spieler=1)      # die Verbindung der Probe
        t0 = time.time()
        self.assertEqual(v.cmd_lauf(), 0)
        self.assertLess(time.time() - t0, 2)          # kein Warten auf einen Autosave
        ZUSTAND.update(unit="inactive", spieler=0)
        welt_schreiben(b"P")
        v.cmd_lauf()
        self.assertEqual(ANGELEGT, [])                # auch kein kalter Stand, solange markiert
        self.assertIn("spielstand_verlauf_lauf_ok 1", prom())
        os.remove(arb.BEITRITT_LAEUFT)
        v.cmd_lauf()
        self.assertEqual(ANGELEGT, [("greenleaf", "kalt")])

    def test_6b_alte_markierung_gilt_nicht(self):
        markieren(int(time.time()) - 3600)
        welt_schreiben(b"P")
        v.cmd_lauf()
        self.assertEqual(ANGELEGT, [("greenleaf", "kalt")])

    def test_7_auto_off_beim_warten_ist_kein_fehler(self):
        alt_t = time.time() - 600                     # letzter Autosave vor dem Lauf
        os.utime(os.path.join(PARENT, "Worlds", "Greenleaf.wld"), (alt_t, alt_t))
        z = v.zustand_lesen(); z[K]["fp"] = v.fingerabdruck(SPIEL, "greenleaf"); v.zustand_schreiben(z)
        ZUSTAND.update(unit="active", spieler=1)
        stand = {"aufrufe": 0}
        alt = v._unit_zustand

        def geht_aus(g):
            stand["aufrufe"] += 1
            return "active" if stand["aufrufe"] == 1 else "inactive"
        v._unit_zustand = geht_aus
        try:
            rc = v.cmd_lauf()
        finally:
            v._unit_zustand = alt
        self.assertEqual(rc, 0)
        self.assertIn("spielstand_verlauf_lauf_ok 1", prom())
        self.assertNotIn('spielstand_verlauf_fehler{spiel="terraria"', prom())
        self.assertEqual(ANGELEGT, [])

    def test_8_ohne_probe_wie_immer(self):
        welt_schreiben(b"B")
        v.cmd_lauf()
        self.assertEqual(ANGELEGT, [("greenleaf", "kalt")])

    def test_ohne_verlauf_block_nichts(self):
        self.assertEqual(v.probe_vorher({"name": "dayz", "save": {"parent": "/x"}}), {})
        self.assertEqual(v.probe_nachher(SPIEL, {}), [])

    def test_probe_laedt_das_modul(self):
        """Die Probe laedt spielstand-verlauf.py ueber _lade und setzt arb und LIVE von aussen."""
        spec = importlib.util.spec_from_file_location(
            "beitritt_ladetest", os.path.join(HIER, "..", "arbiter", "beitrittsprobe.py"))
        b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(b)
        m = b._lade("spielstand-verlauf.py", "verlauf_ladetest")
        for f in ("probe_vorher", "probe_nachher", "probe_spiel"):
            self.assertTrue(callable(getattr(m, f)), f)
        self.assertIsNone(m.arb)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
