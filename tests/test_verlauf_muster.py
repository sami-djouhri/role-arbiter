#!/usr/bin/env python3
"""Spielstand-Verlauf fuer Spiele mit Zeitstempel im Dateinamen (Astroneer)."""
import importlib.util, os, sys, tempfile, time, unittest

HIER = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="verlauf-muster-")
os.environ.update({"VERLAUF_ARBEIT": os.path.join(tmp, "arbeit"),
                   "VERLAUF_TEXTFILE": os.path.join(tmp, "tf"),
                   "ARBITER_PY": os.path.join(HIER, "..", "arbiter", "arbiter.py")})
spec = importlib.util.spec_from_file_location("verlauf_muster", os.path.join(HIER, "..", "arbiter", "spielstand-verlauf.py"))
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
v.arb = v.lade_arbiter(os.environ["ARBITER_PY"])


def spiel(parent, weg=True):
    return {"name": "astroneer",
            "save": {"parent": parent, "items": [], "world_items": ["SaveGames/{w}[$]*.savegame"]},
            "verlauf": {"kern": ["SaveGames/{w}[$]*.savegame"], "ueberzaehlige_weg": weg}}


class Muster(unittest.TestCase):
    def setUp(self):
        self.p = tempfile.mkdtemp(dir=tmp)
        os.makedirs(os.path.join(self.p, "SaveGames"))

    def lege(self, name, alter):
        f = os.path.join(self.p, "SaveGames", name)
        open(f, "w").write("x")
        t = time.time() - alter
        os.utime(f, (t, t))
        return "SaveGames/" + name

    def test_kern_ist_die_juengste_datei_der_welt(self):
        self.lege("greenleaf$2026.12.18-06.00.00.savegame", 600)
        neu = self.lege("greenleaf$2026.12.18-06.10.00.savegame", 10)
        self.lege("mond$2026.12.18-06.20.00.savegame", 1)
        self.assertEqual(v.kern(spiel(self.p), "greenleaf"), [neu])

    def test_kern_ohne_treffer_gilt_als_fehlend(self):
        k = v.kern(spiel(self.p), "greenleaf")
        self.assertFalse(os.path.exists(os.path.join(self.p, k[0])))

    def test_ueberzaehlige_nur_eigene_welt(self):
        alt = self.lege("greenleaf$2026.12.18-06.00.00.savegame", 600)
        neu = self.lege("greenleaf$2026.12.18-06.10.00.savegame", 10)
        self.lege("mond$2026.12.18-06.20.00.savegame", 1)
        self.assertEqual(v.ueberzaehlige(spiel(self.p), "greenleaf", [alt]), [neu])

    def test_ohne_schalter_wird_nichts_entfernt(self):
        alt = self.lege("greenleaf$a.savegame", 600)
        self.lege("greenleaf$b.savegame", 10)
        self.assertEqual(v.ueberzaehlige(spiel(self.p, weg=False), "greenleaf", [alt]), [])


class RegistryMuster(unittest.TestCase):
    def test_kein_nacktes_dollar_in_sicherungsmustern(self):
        """Der Schnappschuss gibt die Muster ungequotet an die Shell (es sind Globs):
        ein nacktes $ wird dort zur Variable, aus '{w}$*.savegame' wurde 'greenleaf' plus
        die Argumente, und der Schnappschuss vor dem Astroneer-Update scheiterte (18.12.).
        Ein Dollarzeichen im Dateinamen gehoert als [$] ins Muster."""
        import json, re
        reg = json.load(open(os.path.join(HIER, "..", "arbiter", "games.gamehost.json")))
        for g in reg["games"]:
            sp = g.get("save") or {}
            for mu in (sp.get("items") or []) + (sp.get("world_items") or []):
                self.assertIsNone(re.search(r"(?<!\[)\$", mu), "%s: %s" % (g["name"], mu))


if __name__ == "__main__":
    unittest.main()
