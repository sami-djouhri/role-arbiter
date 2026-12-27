#!/usr/bin/env python3
"""Gemessener Speicher je Spiel fuer status.json (detail[spiel].speicher_bytes).

Geprueft wird, was still falsch sein kann: eine schlafende Unit meldet None und keine 0,
'[not set]' von systemd ist keine Messung, und der Docker-Weg liest die cgroup des
Containers, nicht 'docker stats'.
"""
import importlib.util, os, sys, unittest

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")


def lade():
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_speicher_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


SHOW = "ActiveState=%s\nSubState=running\nResult=success\nMemoryCurrent=%s\nCPUUsageNSec=5\nNRestarts=0\n"


class Speicher(unittest.TestCase):
    def setUp(self):
        self.m = lade()
        self.gerufen = []
        self.antwort = (0, "", "")
        self.m.run = lambda cmd, timeout=30: (self.gerufen.append(cmd), self.antwort)[1]
        self.unit = {"name": "valheim", "kind": "systemd", "service": "valheim-server"}

    def test_laufende_unit(self):
        self.antwort = (0, SHOW % ("active", "2147483648"), "")
        self.assertEqual(self.m.game_speicher_bytes(self.unit), 2147483648)

    def test_schlafende_unit_ist_keine_messung(self):
        self.antwort = (0, SHOW % ("inactive", "0"), "")
        self.assertIsNone(self.m.game_speicher_bytes(self.unit))

    def test_not_set_ist_keine_messung(self):
        self.antwort = (0, SHOW % ("active", "[not set]"), "")
        self.assertIsNone(self.m.game_speicher_bytes(self.unit))

    def test_docker_liest_cgroup(self):
        self.antwort = (0, "4123456789\n", "")
        g = {"name": "minecraft", "kind": "docker", "container": "mc-poc"}
        self.assertEqual(self.m.game_speicher_bytes(g), 4123456789)
        self.assertIn("memory.current", self.gerufen[0])
        self.assertNotIn("docker stats", self.gerufen[0])

    def test_docker_ohne_container_oder_fehler(self):
        self.antwort = (1, "", "No such object")
        g = {"name": "minecraft", "kind": "docker", "container": "mc-poc"}
        self.assertIsNone(self.m.game_speicher_bytes(g))
        self.assertIsNone(self.m.game_speicher_bytes({"name": "x", "kind": "docker"}))


if __name__ == "__main__":
    unittest.main()
