#!/usr/bin/env python3
"""Weltgroessen je Multiverse-Welt (Minecraft): nur erfundene Ordner im Temp-Verzeichnis.

Geprueft wird, was still falsch sein kann: ein Spiel ohne Dimensionsordner bekommt keine
Angabe (statt einer leeren 0), der Cache spart die Messung innerhalb einer Stunde, und
eine gescheiterte Messung loescht den alten Wert nicht.
"""
import importlib.util, json, os, sys, tempfile, unittest

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")


def lade():
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_weltgroessen_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class WeltGroessen(unittest.TestCase):
    def setUp(self):
        self.m = lade()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        dim = os.path.join(self.root, "data", "world", "dimensions")
        for ns, welt, groesse in [("minecraft", "farmwelt", 1000), ("minecraft", "hub", 250),
                                  ("plugin", "hub", 7)]:
            d = os.path.join(dim, ns, welt, "region")
            os.makedirs(d)
            with open(os.path.join(d, "r.0.0.mca"), "wb") as fh:
                fh.write(b"x" * groesse)
        self.mc = {"name": "minecraft", "probe": {"type": "rcon-cli"},
                   "save": {"parent": os.path.join(self.root, "data")}}
        self.andere = {"name": "valheim", "probe": {"type": "a2s"}, "save": {"parent": self.root}}
        self.m.GAMES = [self.mc, self.andere]
        self.cache = os.path.join(self.root, "cache.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_messen(self):
        w = self.m.welt_groessen_messen(self.mc)
        self.assertEqual(w, {"farmwelt": 1000, "hub": 250, "plugin:hub": 7})

    def test_ohne_dimensionen_keine_angabe(self):
        self.assertIsNone(self.m.welt_groessen_messen(self.andere))
        self.assertIsNone(self.m.welt_groessen_messen({"name": "x", "probe": {"type": "rcon-cli"},
                                                       "save": {"parent": "/gibt/es/nicht"}}))

    def test_cache_spart_messung(self):
        erg = self.m._welt_groessen(jetzt=1000, cache=self.cache)
        self.assertEqual(erg["minecraft"]["welten"]["farmwelt"], 1000)
        self.assertNotIn("valheim", erg)
        aufrufe = []
        self.m.welt_groessen_messen = lambda g: (aufrufe.append(g["name"]), {"farmwelt": 1})[1]
        erg = self.m._welt_groessen(jetzt=1000 + 600, cache=self.cache)
        self.assertEqual(erg["minecraft"]["welten"]["farmwelt"], 1000)
        self.assertNotIn("minecraft", aufrufe)
        erg = self.m._welt_groessen(jetzt=1000 + 3600, cache=self.cache)
        self.assertEqual(erg["minecraft"]["welten"]["farmwelt"], 1)

    def test_gescheiterte_messung_behaelt_alten_wert(self):
        with open(self.cache, "w") as fh:
            json.dump({"minecraft": {"zeit": 1, "welten": {"hub": 5}}}, fh)
        self.m.welt_groessen_messen = lambda g: None
        erg = self.m._welt_groessen(jetzt=99999, cache=self.cache)
        self.assertEqual(erg["minecraft"], {"zeit": 1, "welten": {"hub": 5}})


if __name__ == "__main__":
    unittest.main()
