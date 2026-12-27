#!/usr/bin/env python3
"""Probe-Typ `cmd`: Spielerzahl aus einem Befehl (Astroneer-Konsole)."""
import importlib.util, os, sys, unittest

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")


def lade():
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_probe_cmd_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


G = {"name": "astroneer", "kind": "systemd", "service": "astroneer-server",
     "probe": {"type": "cmd", "cmd": "/usr/local/bin/astro-konsole spieler"}}


class ProbeCmd(unittest.TestCase):
    def setUp(self):
        self.m = lade()
        self.antwort = (0, "0", "")
        self.gerufen = []
        self.m.run = lambda cmd, timeout=30: (self.gerufen.append(cmd), self.antwort)[1]

    def test_zahl_wird_gelesen(self):
        self.antwort = (0, "3", "")
        self.assertEqual(self.m.game_players(G), 3)
        self.assertEqual(self.gerufen, ["/usr/local/bin/astro-konsole spieler"])

    def test_letzte_zeile_zaehlt(self):
        self.antwort = (0, "Hinweis\n2", "")
        self.assertEqual(self.m.game_players(G), 2)

    def test_server_aus_ist_fehler_nicht_null(self):
        self.antwort = (2, "", "nicht erreichbar")
        self.assertEqual(self.m.game_players(G), -1)
        self.assertFalse(self.m.game_reachable(G))

    def test_muell_ist_fehler(self):
        for out in ("", "abc", "-4"):
            self.antwort = (0, out, "")
            self.assertEqual(self.m.game_players(G), -1, out)

    def test_ohne_befehl_fehler(self):
        self.assertEqual(self.m.game_players({"probe": {"type": "cmd"}}), -1)

    def test_zaehlt_echte_spieler(self):
        self.assertTrue(self.m.probe_counts_players(G))
        self.antwort = (0, "0", "")
        self.assertTrue(self.m.game_reachable(G))


if __name__ == "__main__":
    unittest.main()
