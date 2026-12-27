#!/usr/bin/env python3
"""Spielernamen fuer "wer ist gerade online" (status.json detail[spiel].namen).

Nur erfundene Namen. Geprueft wird, was still falsch sein kann: ein leerer Server wird
gar nicht gefragt, Valheims leere Namen fallen weg statt als "" zu erscheinen,
Steuerzeichen kommen nicht durch, und ein Spiel ohne Namensweg liefert None (unbekannt)
statt [] (niemand da).
"""
import importlib.util, os, struct, sys, unittest

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")


def lade():
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_spielernamen_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def a2s_antwort(namen):
    b = b"\xFF\xFF\xFF\xFF\x44" + bytes([len(namen)])
    for i, n in enumerate(namen):
        b += bytes([i]) + n.encode() + b"\x00" + struct.pack("<if", 7, 123.5)
    return b


class Spielernamen(unittest.TestCase):
    def setUp(self):
        self.m = lade()
        self.gerufen = []
        self.antwort = (0, "", "")
        self.m.run = lambda cmd, timeout=30: (self.gerufen.append(cmd), self.antwort)[1]

    def test_a2s_parser_mit_leeren_namen(self):
        self.assertEqual(self.m._a2s_player_parsen(a2s_antwort(["Anna", "", "Bert"])), ["Anna", "Bert"])

    def test_a2s_falsche_antwort_ist_unbekannt(self):
        self.assertIsNone(self.m._a2s_player_parsen(b"\xFF\xFF\xFF\xFF\x49xx"))

    def test_steuerzeichen_und_laenge(self):
        namen = self.m._a2s_player_parsen(a2s_antwort(["Ra\x1b[31my", "x" * 50]))
        self.assertEqual(namen, ["Ra[31my", "x" * 32])

    def test_factorio(self):
        text = "Online players (2):\n  anna (online)\n  bert (online)"
        self.assertEqual(self.m._factorio_namen_parsen(text), ["anna", "bert"])
        self.assertIsNone(self.m._factorio_namen_parsen(None))

    def test_minecraft_ueber_rcon_cli(self):
        self.antwort = (0, "There are 2 of a max of 20 players online: anna, bert\n", "")
        g = {"name": "minecraft", "kind": "docker", "container": "mc", "probe": {"type": "rcon-cli"}}
        self.assertEqual(self.m.game_player_names(g, 2), ["anna", "bert"])
        self.assertEqual(self.gerufen, ["docker exec mc rcon-cli list"])

    def test_leerer_server_wird_nicht_gefragt(self):
        g = {"name": "minecraft", "kind": "docker", "container": "mc", "probe": {"type": "rcon-cli"}}
        self.assertEqual(self.m.game_player_names(g, 0), [])
        self.assertEqual(self.gerufen, [])

    def test_terraria_kennt_keine_namen(self):
        g = {"name": "terraria", "kind": "systemd", "probe": {"type": "tcp-conn", "port": 7777}}
        self.assertIsNone(self.m.game_player_names(g, 3))
        self.assertEqual(self.gerufen, [])

    def test_fehler_kippt_den_status_nicht(self):
        def kaputt(g, n):
            raise RuntimeError("x")
        self.m.game_player_names = kaputt
        self.assertIsNone(self.m._spielernamen({"name": "x"}, 2))


if __name__ == "__main__":
    unittest.main()
