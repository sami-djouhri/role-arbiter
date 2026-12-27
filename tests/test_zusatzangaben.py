#!/usr/bin/env python3
"""Zusatzangaben in status.json: Factorio-Statistik und Minecraft-Spieler je Welt.

Nur erfundene Namen. Geprueft wird, was still falsch sein kann: kein Lua-Befehl geht an
Factorio (der schaltet Errungenschaften ab), eine unlesbare Antwort ergibt keine Zahl
statt einer 0, und ein Spielername, der nicht wie einer aussieht, erreicht nie eine
Befehlszeile.
"""
import importlib.util, os, sys, unittest

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")


def lade():
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_zusatz_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Factorio(unittest.TestCase):
    def setUp(self):
        self.m = lade()
        self.befehle = []
        self.antworten = {}
        self.m._rcon_befehl = lambda g, ip, port, b: (self.befehle.append(b), self.antworten.get(b))[1]
        self.g = {"name": "factorio", "kind": "systemd", "probe": {"type": "rcon", "ip": "127.0.0.1", "port": 1}}

    def test_dauer(self):
        f = self.m._factorio_dauer_parsen
        self.assertEqual(f("2 days, 3 hours, 12 minutes and 5 seconds"), 2 * 86400 + 3 * 3600 + 12 * 60 + 5)
        self.assertEqual(f("1 hour and 1 second"), 3601)
        self.assertEqual(f("45 seconds"), 45)
        self.assertIsNone(f("Unknown command"))
        self.assertIsNone(f(None))

    def test_evolution(self):
        f = self.m._factorio_evolution_parsen
        self.assertEqual(f("Evolution factor: 0.4321. (Time 12%) (Pollution 80%) (Spawner kills 8%)"), 0.4321)
        mehrere = ("Calidus Orbit - Evolution factor: 0.0000. (Time 0%)\n"
                   "Nauvis - Evolution factor: 0.6100. (Time 20%)")
        self.assertEqual(f(mehrere), 0.61)
        self.assertEqual(f("Vulcanus - Evolution factor: 0.2. (Time 100%)"), 0.2)
        self.assertIsNone(f("Evolution factor: 7.5."))
        self.assertIsNone(f(""))

    def test_statistik_ohne_lua(self):
        self.antworten = {"/time": "3 hours and 2 minutes", "/evolution": "Evolution factor: 0.5."}
        self.assertEqual(self.m.game_statistik(self.g), {"karte_s": 10920, "evolution": 0.5})
        self.assertEqual(self.befehle, ["/time", "/evolution"])
        for b in self.befehle:
            self.assertFalse(b.startswith(("/c", "/sc", "/silent-command", "/command")), b)

    def test_teilantwort_und_keine_antwort(self):
        self.antworten = {"/time": "3 hours"}
        self.assertEqual(self.m.game_statistik(self.g), {"karte_s": 10800})
        self.antworten = {}
        self.assertIsNone(self.m.game_statistik(self.g))

    def test_andere_spiele_werden_nicht_gefragt(self):
        self.assertIsNone(self.m.game_statistik({"name": "valheim", "probe": {"type": "a2s"}}))
        self.assertEqual(self.befehle, [])


class Minecraft(unittest.TestCase):
    def setUp(self):
        self.m = lade()
        self.gerufen = []
        self.wo = {"anna": "minecraft:farmwelt", "bert": "minecraft:hub", ".carla": "minecraft:farmwelt"}
        def run(cmd, timeout=30):
            self.gerufen.append(cmd)
            name = cmd.split()[-2]
            if name in self.wo:
                return (0, '%s has the following entity data: "%s"\n' % (name, self.wo[name]), "")
            return (0, "No entity was found\n", "")
        self.m.run = run
        self.g = {"name": "minecraft", "kind": "docker", "container": "mc", "probe": {"type": "rcon-cli"}}

    def test_je_welt(self):
        erg = self.m.game_spieler_je_welt(self.g, ["anna", "bert", ".carla", "weg"])
        self.assertEqual(erg, {"farmwelt": ["anna", ".carla"], "hub": ["bert"]})
        self.assertEqual(self.gerufen[0], "docker exec mc rcon-cli data get entity anna Dimension")

    def test_unsauberer_name_erreicht_keine_befehlszeile(self):
        boese = ["anna; rm -rf /", "$(reboot)", "a b", "x" * 17, "`id`", "anna\nstop"]
        self.assertIsNone(self.m.game_spieler_je_welt(self.g, boese))
        self.assertEqual(self.gerufen, [])

    def test_niemand_zuzuordnen_und_andere_spiele(self):
        self.assertIsNone(self.m.game_spieler_je_welt(self.g, ["weg"]))
        self.assertIsNone(self.m.game_spieler_je_welt(self.g, []))
        self.assertIsNone(self.m.game_spieler_je_welt({"name": "valheim", "probe": {"type": "a2s"}}, ["anna"]))

    def test_dimension_parser(self):
        f = self.m._minecraft_dimension_parsen
        self.assertEqual(f('anna has the following entity data: "minecraft:the_nether"'), "the_nether")
        self.assertIsNone(f("No entity was found"))
        self.assertIsNone(f('entity data: "minecraft:x\\"; stop"'))


if __name__ == "__main__":
    unittest.main()
