#!/usr/bin/env python3
"""Stand je Welt: eine Welt laeuft auf einem aufgehobenen Programmstand, die anderen
folgen dem Leitstand.

Was hier still falsch sein kann, und deshalb geprueft wird:
  * der Arbiter startet eine festgelegte Welt mit dem NEUEN Programm. Factorio und Valheim
    schreiben die Welt beim ersten Speichern im neuen Format, danach laedt der alte
    Stand sie nicht mehr. Scheitert der Tausch, darf der Server nicht starten.
  * das Aufraeumen wirft genau den Stand weg, auf dem eine Welt festgelegt ist.
  * das Einspielen hebt den Stand einer festgelegten Welt als "abgeloest" auf, statt des
    Leitstands, und der Rueckweg fuehrt danach woandershin, als er sagt.
  * der Probestart nach einem Update startet eine festgelegte Welt und prueft damit nur,
    dass der alte Stand noch laeuft.
  * das Hochziehen einer Welt laesst nach einem gescheiterten Probestart keinen Weg zurueck.

Aufruf:  python3 tests/test_stand_je_welt.py
"""
import importlib.util, json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_update as tu  # noqa: E402  (dieselbe Registry und dieselbe Attrappe)

ARBITER_PY = os.path.join(HERE, "..", "arbiter", "arbiter.py")


def welten_schreiben(base, eintraege):
    with open(os.path.join(base, "worlds.json"), "w") as f:
        json.dump(eintraege, f)


def stand_anlegen(m, name, stand, tag=1):
    p = os.path.join(m.STAENDE_DIR, name, stand)
    os.makedirs(os.path.join(p, "programm"), exist_ok=True)
    with open(os.path.join(p, "meta.json"), "w") as f:
        json.dump({"spiel": name, "stand": stand, "gesichert": "2026-11-%02dT00:00:00" % tag}, f)


class ProgrammFuerWelt(unittest.TestCase):
    """Der Schritt, den der Arbiter vor dem Welt-Skript ruft."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = tu.load(self.tmp)
        self.installiert = "neu"
        self.m.stand_lesen = lambda g: self.installiert
        self.getauscht = []
        self.gesichert = []

        def zurueckspielen(g, stand):
            self.getauscht.append(stand)
            self.installiert = stand
            return True, "ok"

        def sichern(g, stand, snapshot=None, schonen=()):
            self.gesichert.append(stand)
            stand_anlegen(self.m, g["name"], stand, tag=20)
            return True, "Stand %s aufgehoben" % stand

        self.m.stand_zurueckspielen = zurueckspielen
        self.m.stand_sichern = sichern
        self.m.nach_update = lambda u, trocken: (True, "")

    def test_ohne_festlegung_wird_nichts_getauscht(self):
        """Auch wenn jemand von Hand eingespielt hat: ohne Festlegung kein Abgleich."""
        welten_schreiben(self.tmp, {"valheim": {"active": "a", "worlds": [{"id": "a"}, {"id": "b"}]}})
        self.m.leitstand_setzen("valheim", "alt")
        self.assertEqual(self.m.programm_fuer_welt("valheim", "a"), 0)
        self.assertEqual(self.getauscht, [])

    def test_nach_letzter_festlegung_kommt_der_leitstand_zurueck(self):
        """Hochziehen/Aufheben der letzten Festlegung: deren alter Stand liegt noch auf der
        Platte. Ohne Ruecktausch liefen ab dann alle Welten still mit ihm (2026-11-30)."""
        stand_anlegen(self.m, "valheim", "alt")
        stand_anlegen(self.m, "valheim", "neu")
        self.m.leitstand_setzen("valheim", "neu")
        self.installiert = "alt"
        welten_schreiben(self.tmp, {"valheim": {"active": "a", "worlds": [{"id": "a"}, {"id": "b"}]}})
        self.assertEqual(self.m.programm_fuer_welt("valheim", "a"), 0)
        self.assertEqual(self.getauscht, ["neu"])

    def test_festgelegt_aber_stand_unlesbar_startet_nicht(self):
        stand_anlegen(self.m, "valheim", "alt")
        self.installiert = None
        welten_schreiben(self.tmp, {"valheim": {"active": "a", "worlds": [
            {"id": "a"}, {"id": "b", "stand": "alt"}]}})
        self.assertEqual(self.m.programm_fuer_welt("valheim", "a"), 1)
        self.assertEqual(self.getauscht, [], "ohne lesbaren Stand nichts ueberschreiben")

    def test_festgelegte_welt_bekommt_ihren_stand(self):
        stand_anlegen(self.m, "valheim", "alt")
        welten_schreiben(self.tmp, {"valheim": {"active": "a", "worlds": [
            {"id": "a"}, {"id": "b", "stand": "alt"}]}})
        self.assertEqual(self.m.programm_fuer_welt("valheim", "b"), 0)
        self.assertEqual(self.getauscht, ["alt"])
        self.assertEqual(self.gesichert, ["neu"], "der installierte muss vorher aufgehoben werden")
        self.assertEqual(self.m.leitstand_datei("valheim"), "neu",
                         "die erste Festlegung merkt sich, wohin die freien Welten gehoeren")

    def test_freie_welt_bekommt_den_leitstand_zurueck(self):
        stand_anlegen(self.m, "valheim", "alt")
        stand_anlegen(self.m, "valheim", "neu")
        self.m.leitstand_setzen("valheim", "neu")
        self.installiert = "alt"   # zuletzt lief die festgelegte Welt
        welten_schreiben(self.tmp, {"valheim": {"active": "a", "worlds": [
            {"id": "a"}, {"id": "b", "stand": "alt"}]}})
        self.assertEqual(self.m.programm_fuer_welt("valheim", "a"), 0)
        self.assertEqual(self.getauscht, ["neu"])
        self.assertEqual(self.gesichert, [], "beide Staende liegen schon vor")

    def test_passender_stand_wird_nicht_angefasst(self):
        stand_anlegen(self.m, "valheim", "alt")
        self.installiert = "alt"
        self.m.leitstand_setzen("valheim", "neu")
        welten_schreiben(self.tmp, {"valheim": {"worlds": [{"id": "b", "stand": "alt"}]}})
        self.assertEqual(self.m.programm_fuer_welt("valheim", "b"), 0)
        self.assertEqual(self.getauscht, [])

    def test_fehlender_stand_bricht_ab(self):
        welten_schreiben(self.tmp, {"valheim": {"worlds": [{"id": "b", "stand": "weg"}]}})
        self.assertEqual(self.m.programm_fuer_welt("valheim", "b"), 1)
        self.assertEqual(self.getauscht, [])

    def test_gescheiterter_tausch_meldet_fehler(self):
        stand_anlegen(self.m, "valheim", "alt")
        welten_schreiben(self.tmp, {"valheim": {"worlds": [{"id": "b", "stand": "alt"}]}})
        self.m.stand_zurueckspielen = lambda g, stand: (False, "rsync kaputt")
        self.assertEqual(self.m.programm_fuer_welt("valheim", "b"), 1)

    def test_spiel_ohne_automatischen_weg_bleibt_unberuehrt(self):
        welten_schreiben(self.tmp, {"dayz": {"worlds": [{"id": "b", "stand": "alt"}]}})
        self.assertEqual(self.m.programm_fuer_welt("dayz", "b"), 0)
        self.assertEqual(self.getauscht, [])


class AufraeumenSchontFestgelegte(unittest.TestCase):
    """Echtes stand_sichern: die neuesten drei bleiben, dazu alles Festgelegte."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = tu.load(self.tmp)
        self.basis = os.path.join(self.tmp, "valheim-server")
        os.makedirs(self.basis)
        with open(os.path.join(self.basis, "server"), "w") as f:
            f.write("x")
        self.g = {"name": "valheim", "update": {"kind": "steam", "dir": self.basis, "user": "nobody"}}

    def _alt(self, stand, tag):
        p = os.path.join(self.m.STAENDE_DIR, "valheim", stand, "meta.json")
        with open(p) as f:
            d = json.load(f)
        d["gesichert"] = "2026-11-%02dT00:00:00" % tag
        with open(p, "w") as f:
            json.dump(d, f)

    def test_festgelegter_stand_ueberlebt_das_aufraeumen(self):
        welten_schreiben(self.tmp, {"valheim": {"worlds": [{"id": "alt-welt", "stand": "a"}]}})
        for i, stand in enumerate(["a", "b", "c", "d"]):
            self.m.stand_sichern(self.g, stand)
            self._alt(stand, 10 + i)
        self.m.stand_sichern(self.g, "e")
        uebrig = sorted(s["stand"] for s in self.m.staende("valheim"))
        self.assertIn("a", uebrig, "auf a ist eine Welt festgelegt")
        self.assertNotIn("b", uebrig)
        self.assertEqual(uebrig, ["a", "c", "d", "e"])


class EinspielenMitFestgelegterWelt(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = tu.load(self.tmp)
        self.a = tu.Attrappe(self.m)
        stand_anlegen(self.m, "valheim", "leit")
        stand_anlegen(self.m, "valheim", "alt")
        self.m.leitstand_setzen("valheim", "leit")
        welten_schreiben(self.tmp, {"valheim": {"active": "fest", "worlds": [
            {"id": "frei"}, {"id": "fest", "stand": "alt"}]}})
        self.a.stand = ["alt", "neu"]   # auf der Platte liegt der Stand der festgelegten Welt

    def test_abgeloest_wird_der_leitstand_nicht_der_installierte(self):
        self.m.aktualisieren("valheim", live=True)
        self.assertEqual(self.a.gesichert[0][1], "leit")
        self.assertEqual(self.m.leitstand_datei("valheim"), "neu")

    def test_probestart_mit_freier_welt_und_aktive_kommt_zurueck(self):
        self.m.aktualisieren("valheim", live=True)
        s = self.a.schritte
        self.assertIn("--wake valheim --world frei --live", s)
        self.assertIn("--welt-aktiv valheim fest --live", s)
        self.assertLess(s.index("--wake valheim --world frei --live"),
                        s.index("--welt-aktiv valheim fest --live"))

    def test_fehlender_leitstand_bricht_vor_jeder_aenderung_ab(self):
        import shutil
        shutil.rmtree(os.path.join(self.m.STAENDE_DIR, "valheim", "leit"))
        self.assertEqual(self.m.aktualisieren("valheim", live=True), 1)
        self.assertEqual(self.a.schritte, [])

    def test_alle_welten_festgelegt_kein_probestart(self):
        welten_schreiben(self.tmp, {"valheim": {"active": "fest", "worlds": [
            {"id": "fest", "stand": "alt"}]}})
        self.assertEqual(self.m.aktualisieren("valheim", live=True), 0)
        self.assertFalse(any(x.startswith("--wake") for x in self.a.schritte))


class Nachtlauf(unittest.TestCase):
    def test_leitstand_schon_aktuell_wird_nicht_eingespielt(self):
        tmp = tempfile.mkdtemp()
        m = tu.load(tmp)
        m.leitstand_setzen("valheim", "neu")
        aufgerufen = []
        m.aktualisieren = lambda name, live, probestart=True, mods=False: aufgerufen.append(name) or 0
        import time as _t
        with open(m.VERSIONEN_FILE, "w") as f:
            json.dump({"stand": _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime()),
                       "spiele": {"valheim": {"installiert": "alt", "aktuell": "neu",
                                              "hinterher": True},
                                  "zomboid": {"installiert": "1", "aktuell": "2",
                                              "hinterher": True}}}, f)
        m.auto(live=True)
        self.assertNotIn("valheim", aufgerufen)
        # Gegenfall: ohne Leitstand-Datei wird das hinterherliegende Spiel eingespielt.
        # Ohne ihn bestuende der Test auch dann, wenn auto() an etwas ganz anderem scheitert.
        self.assertIn("zomboid", aufgerufen)


class Hochziehen(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = tu.load(self.tmp)
        self.a = tu.Attrappe(self.m)
        self.m.leitstand_setzen("valheim", "neu")
        welten_schreiben(self.tmp, {"valheim": {"active": "frei", "worlds": [
            {"id": "frei"}, {"id": "fest", "stand": "alt"}]}})
        echt = self.m.arbiter

        def arbiter(*args, live=False):
            r = echt(*args, live=live)
            if args[0] == "--snapshot":
                return 0, "[snapshot:valheim] vor-einspielen/valheim/fest-1.tar.gz ok (1M)"
            return r

        self.m.arbiter = arbiter

    def test_reihenfolge(self):
        self.assertEqual(self.m.welt_hochziehen("valheim", "fest", live=True), 0)
        s = self.a.schritte
        snap = "--snapshot valheim --world fest --topf vor-einspielen --wer system:hochziehen --live"
        self.assertTrue(s[0].startswith("--wartung-an valheim"))
        self.assertLess(s.index(snap), s.index("--welt-stand valheim fest leitstand --live"))
        self.assertLess(s.index("--wartung-aus valheim"), s.index("--wake valheim --world fest --live"),
                        "der Probestart braucht die geloeste Wartung")
        self.assertIn("--welt-aktiv valheim frei --live", s, "die vorher aktive Welt kommt zurueck")

    def test_gescheiterter_probestart_rollt_zurueck(self):
        self.a.wird_erreichbar = False
        self.assertEqual(self.m.welt_hochziehen("valheim", "fest", live=True), 1)
        s = self.a.schritte
        self.assertIn("--welt-stand valheim fest alt --live", s)
        self.assertIn("--restore valheim vor-einspielen/valheim/fest-1.tar.gz --live", s)

    def test_ohne_sicherung_kein_hochziehen(self):
        self.m.arbiter = lambda *args, live=False: (
            self.a.schritte.append(" ".join(args)) or ((1, "voll") if args[0] == "--snapshot" else (0, "")))
        self.assertEqual(self.m.welt_hochziehen("valheim", "fest", live=True), 1)
        self.assertFalse(any(x.startswith("--welt-stand") for x in self.a.schritte))
        self.assertIn("--wartung-aus valheim", self.a.schritte)

    def test_spieler_online_fasst_nichts_an(self):
        self.a.laeuft, self.a.spieler = True, 2
        self.assertEqual(self.m.welt_hochziehen("valheim", "fest", live=True), 4)
        self.assertEqual(self.a.schritte, [])

    def test_freie_welt_hat_nichts_zu_tun(self):
        self.assertEqual(self.m.welt_hochziehen("valheim", "frei", live=True), 3)
        self.assertEqual(self.a.schritte, [])


def lade_arbiter(tmpdir, games):
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_stand_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE = tmpdir
    m.WORLDS_FILE = os.path.join(tmpdir, "worlds.json")
    m.STAENDE_DIR = os.path.join(tmpdir, "staende")
    m.DRY = False
    m.LOG = []
    m.audit = lambda msg: m.LOG.append(msg)
    m.GAMES = games
    return m


SPIELE = [{"name": "valheim", "kind": "systemd", "service": "valheim-server", "multi_world": True,
           "default_world": "greenleaf", "world_script": "/usr/local/bin/ensure-world-valheim.sh"}]


class ArbiterSeite(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = lade_arbiter(self.tmp, SPIELE)
        welten_schreiben(self.tmp, {"valheim": {"active": "greenleaf", "worlds": [
            {"id": "greenleaf"}, {"id": "alt-welt"}]}})
        self.aufrufe = []

        def run(cmd, timeout=30):
            self.aufrufe.append((cmd, timeout))
            return (self.rc_tausch if "--programm-fuer-welt" in cmd else 0), "", ""
        self.rc_tausch = 0
        self.m.run = run

    def _stand(self, stand):
        os.makedirs(os.path.join(self.m.STAENDE_DIR, "valheim", stand))
        with open(os.path.join(self.m.STAENDE_DIR, "valheim", stand, "meta.json"), "w") as f:
            f.write("{}")

    def test_festlegen_nur_auf_vorhandenen_stand(self):
        self.assertEqual(self.m.cmd_welt_stand("valheim", "alt-welt", "123"), "kein-stand")
        self._stand("123")
        self.assertEqual(self.m.cmd_welt_stand("valheim", "alt-welt", "123"), "ok")
        self.assertEqual(self.m.welt_staende("valheim"), {"alt-welt": "123"})
        self.assertEqual(self.m._welt_meta("valheim")["alt-welt"]["stand"], "123",
                         "die Oberflaechen lesen den Stand aus dem Status")
        self.assertEqual(self.m.cmd_welt_stand("valheim", "alt-welt", "leitstand"), "ok")
        self.assertEqual(self.m.welt_staende("valheim"), {})

    def test_pfad_im_stand_wird_abgelehnt(self):
        self.assertEqual(self.m.cmd_welt_stand("valheim", "alt-welt", "../x"), "kein-stand")

    def test_ohne_festlegung_kein_aufruf_des_werkzeugs(self):
        self.assertTrue(self.m.game_start(self.m.game_by_name("valheim")))
        self.assertFalse(any("--programm-fuer-welt" in c for c, _ in self.aufrufe))

    def test_mit_festlegung_tausch_vor_dem_welt_skript(self):
        self._stand("123")
        self.m.cmd_welt_stand("valheim", "alt-welt", "123")
        self.assertTrue(self.m.game_start(self.m.game_by_name("valheim"), world="alt-welt"))
        cmds = [c for c, _ in self.aufrufe]
        i = next(i for i, c in enumerate(cmds) if "--programm-fuer-welt alt-welt" in c)
        j = next(i for i, c in enumerate(cmds) if "ensure-world-valheim" in c)
        self.assertLess(i, j)
        self.assertEqual(self.aufrufe[i][1], self.m.STAND_TAUSCH_TIMEOUT_S)

    def test_gescheiterter_tausch_startet_nicht(self):
        self._stand("123")
        self.m.cmd_welt_stand("valheim", "alt-welt", "123")
        self.rc_tausch = 1
        self.assertFalse(self.m.game_start(self.m.game_by_name("valheim"), world="alt-welt"))
        self.assertFalse(any("systemctl start" in c for c, _ in self.aufrufe))


if __name__ == "__main__":
    unittest.main(verbosity=1)
