#!/usr/bin/env python3
"""Letzter Verlauf-Stand im status.json (games.verlauf), Quelle zustand.json des Verlaufs."""
import importlib.util, json, os, sys, tempfile, unittest

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")

MEHR = {"name": "terraria", "unit": "terraria-server", "multi_world": True,
        "default_world": "greenleaf", "verlauf": {"kern": ["{w}.wld"]},
        "probe": {"type": "a2s", "ip": "127.0.0.1", "port": 7777}}
EINZEL = {"name": "astroneer", "kind": "systemd", "service": "astroneer-server",
          "verlauf": {"kern": ["SaveGames/greenleaf[$]*.savegame"]},
          "probe": {"type": "cmd", "cmd": "true"}}
OHNE = {"name": "valheim", "kind": "systemd", "service": "valheim",
        "probe": {"type": "a2s", "ip": "127.0.0.1", "port": 2457}}


def lade(tmp, zustand):
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_verlauf_%d" % id(tmp), ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE = tmp
    m.WORLDS_FILE = os.path.join(tmp, "worlds.json")
    m.VERLAUF_ZUSTAND = os.path.join(tmp, "zustand.json")
    with open(os.path.join(tmp, "games.json"), "w") as f:
        json.dump({"games": [MEHR, EINZEL, OHNE]}, f)
    m.GAMES = m.load_games()
    with open(m.WORLDS_FILE, "w") as f:
        json.dump({"terraria": {"worlds": [{"id": "greenleaf"}, {"id": "zweit"}],
                                "active": "zweit"}}, f)
    if zustand is not None:
        with open(m.VERLAUF_ZUSTAND, "w") as f:
            f.write(zustand if isinstance(zustand, str) else json.dumps(zustand))
    return m


class Zuletzt(unittest.TestCase):
    def test_aktive_welt_und_einzelspiel(self):
        m = lade(tempfile.mkdtemp(), {
            "terraria/greenleaf": {"letzter": "aaaa1111", "zeit": 2000.5},
            "terraria/zweit": {"letzter": "bbbb2222", "zeit": 1000.9},
            "astroneer/astroneer": {"letzter": "cccc3333", "zeit": 3000.0},
            "astroneer/greenleaf": {"letzter": "dddd4444", "zeit": 9000.0}})
        z = m._verlauf_zuletzt()
        # die aktive Welt zaehlt, nicht die juengste
        self.assertEqual(z["terraria"], {"zeit": 1000, "id": "bbbb2222", "welt": "zweit"})
        # ohne Mehrwelten ist die Welt der Spielname, alte Schluessel bleiben aussen vor
        self.assertEqual(z["astroneer"], {"zeit": 3000, "id": "cccc3333", "welt": "astroneer"})
        self.assertNotIn("valheim", z)

    def test_ohne_datei_oder_kaputt_leer(self):
        self.assertEqual(lade(tempfile.mkdtemp(), None)._verlauf_zuletzt(), {})
        self.assertEqual(lade(tempfile.mkdtemp(), "{kaputt")._verlauf_zuletzt(), {})

    def test_eintrag_ohne_stand_fehlt(self):
        m = lade(tempfile.mkdtemp(), {"astroneer/astroneer": {"fp": "x", "zeit": 5.0}})
        self.assertEqual(m._verlauf_zuletzt(), {})


class Probe(unittest.TestCase):
    """games.verlauf_probe aus der Textfile-Datei der Rueckspielprobe."""

    def _mit(self, inhalt):
        tmp = tempfile.mkdtemp()
        m = lade(tmp, None)
        m.VERLAUF_PROBE_PROM = os.path.join(tmp, "spielstand-verlauf-probe.prom")
        if inhalt is not None:
            with open(m.VERLAUF_PROBE_PROM, "w") as f:
                f.write(inhalt)
        return m._verlauf_probe()

    def test_je_welt_und_zeit(self):
        p = self._mit("# HELP x\n# TYPE spielstand_verlauf_probe_ok gauge\n"
                      'spielstand_verlauf_probe_ok{spiel="terraria",welt="greenleaf"} 1\n'
                      'spielstand_verlauf_probe_ok{spiel="astroneer",welt="astroneer"} 0\n'
                      "spielstand_verlauf_probe_zeitstempel 1797000000\n")
        self.assertEqual(p, {"zeit": 1797000000, "welten": {"terraria/greenleaf": True,
                                                           "astroneer/astroneer": False}})

    def test_ohne_datei_oder_ohne_zeit_leer(self):
        self.assertEqual(self._mit(None), {})
        self.assertEqual(self._mit('spielstand_verlauf_probe_ok{spiel="a",welt="b"} 1\n'), {})
        self.assertEqual(self._mit("spielstand_verlauf_probe_zeitstempel 5\n"), {})


if __name__ == "__main__":
    unittest.main()
