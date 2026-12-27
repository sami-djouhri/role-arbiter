#!/usr/bin/env python3
"""SteamCMD mit erzwungener Plattform (Astroneer gibt es nur als Windows-Build)."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_update import load


class SteamPlattform(unittest.TestCase):
    def setUp(self):
        self.m = load(tempfile.mkdtemp())
        self.befehle = []
        self.m.lauf = lambda cmd, timeout=1800, eingabe=None: (
            self.befehle.append(cmd), (0, "Success! App '728470' fully installed."))[1]

    def test_windows_schalter_steht_vor_dem_login(self):
        ok, _ = self.m.update_steam({"user": "astroneer", "steamcmd": "/s", "dir": "/d",
                                     "appid": 728470, "plattform": "windows"}, False)
        self.assertTrue(ok)
        cmd = self.befehle[0]
        i = cmd.index("+@sSteamCmdForcePlatformType")
        self.assertEqual(cmd[i + 1], "windows")
        self.assertLess(i, cmd.index("+login"))

    def test_ohne_plattform_unveraendert(self):
        self.m.update_steam({"user": "valheim", "steamcmd": "/s", "dir": "/d", "appid": 896660}, False)
        self.assertNotIn("+@sSteamCmdForcePlatformType", self.befehle[0])


if __name__ == "__main__":
    unittest.main()
