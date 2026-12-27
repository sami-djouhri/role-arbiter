#!/usr/bin/env python3
"""Bereit-Zeile im Journal (probe.bereit_journal, seit 2026-12-27).

Anlass: DayZ beantwortet die Steam-Abfrage ~90 s bevor es Spieler annimmt. Geprueft wird,
was still falsch sein kann: eine A2S-Antwort ohne Bereit-Zeile gilt nicht als erreichbar,
eine Zeile vom letzten Start zaehlt nicht (Suche nur in der laufenden Invocation), ein lange
laufender Server scheitert nie an einer weggedrehten Zeile, und ein kaputtes Journal sperrt
nichts. Spiele ohne das Feld verhalten sich wie vorher.
"""
import importlib.util, json, os, sys, time, unittest

HIER = os.path.dirname(os.path.abspath(__file__))
ARB_PY = os.path.join(HIER, "..", "arbiter", "arbiter.py")
GAMES_GAMEVPS = os.path.join(HIER, "..", "arbiter", "games.gamehost.json")
LAUF = "207edc94a7f646ff81510ba30b349ed7"


def lade():
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_bereit", ARB_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.audit = lambda msg: None
    return m


class Bereit(unittest.TestCase):
    def setUp(self):
        self.m = lade()
        self.g = {"name": "dayz", "kind": "systemd", "service": "dayz-server",
                  "probe": {"type": "a2s", "ip": "127.0.0.1", "port": 27016,
                            "bereit_journal": "Player connect enabled"}}
        self.m.GAMES = [self.g]
        self.seit = 1000
        self.invocation = LAUF
        self.journal = (1, "0")
        self.aufrufe = []
        self.m.run = self.stub_run
        self.m._a2s_players = lambda ip, port: 0

    def stub_run(self, cmd, timeout=30):
        self.aufrufe.append(cmd)
        if cmd.startswith("systemctl show"):
            return 0, "ActiveEnterTimestamp=@%s\nInvocationID=%s" % (self.seit, self.invocation), ""
        if "journalctl" in cmd:
            return self.journal[0], self.journal[1], ""
        return 1, "", "unerwartet"

    def test_ohne_feld_keine_aussage(self):
        del self.g["probe"]["bereit_journal"]
        self.assertIsNone(self.m._log_bereit(self.g, jetzt=1030))
        self.assertEqual(self.aufrufe, [])
        self.assertTrue(self.m.game_reachable(self.g))
        self.assertTrue(self.m._erreichbar("dayz", 0))
        self.assertEqual(self.aufrufe, [])

    def test_a2s_ohne_zeile_ist_nicht_erreichbar(self):
        self.assertIs(self.m._log_bereit(self.g, jetzt=1030), False)
        self.seit = int(time.time()) - 30
        self.assertFalse(self.m.game_reachable(self.g))
        self.assertFalse(self.m._erreichbar("dayz", 0))

    def test_mit_zeile_erreichbar(self):
        self.journal = (0, "1")
        self.seit = int(time.time()) - 130
        self.assertTrue(self.m.game_reachable(self.g))
        self.assertTrue(self.m._erreichbar("dayz", 0))

    def test_sucht_nur_in_dieser_invocation(self):
        self.m._log_bereit(self.g, jetzt=1030)
        journal = [c for c in self.aufrufe if "journalctl" in c]
        self.assertEqual(len(journal), 1)
        self.assertIn("_SYSTEMD_INVOCATION_ID=%s" % LAUF, journal[0])
        self.assertNotIn("-u ", journal[0])

    def test_nach_dem_fenster_keine_aussage_und_kein_journal(self):
        self.assertIsNone(self.m._log_bereit(self.g, jetzt=1000 + 901))
        self.assertFalse(any("journalctl" in c for c in self.aufrufe))
        self.g["probe"]["bereit_fenster_s"] = 2000
        self.assertIs(self.m._log_bereit(self.g, jetzt=1000 + 901), False)

    def test_kaputtes_journal_sperrt_nicht(self):
        self.journal = (2, "")
        self.assertIsNone(self.m._log_bereit(self.g, jetzt=1030))
        self.journal = (124, "")
        self.assertIsNone(self.m._log_bereit(self.g, jetzt=1030))

    def test_unlesbare_unit_keine_aussage(self):
        self.invocation = ""
        self.assertIsNone(self.m._log_bereit(self.g, jetzt=1030))
        self.invocation = "x; rm -rf /"
        self.assertIsNone(self.m._log_bereit(self.g, jetzt=1030))
        self.assertFalse(any("journalctl" in c for c in self.aufrufe))
        self.seit = "n/a"
        self.invocation = LAUF
        self.assertIsNone(self.m._log_bereit(self.g, jetzt=1030))

    def test_spieler_da_heisst_erreichbar(self):
        self.assertTrue(self.m._erreichbar("dayz", 2))
        self.assertEqual(self.aufrufe, [])
        self.assertFalse(self.m._erreichbar("dayz", -1))

    def test_marke_wird_gequotet(self):
        self.g["probe"]["bereit_journal"] = "it's \"ready\" $(x)"
        self.m._log_bereit(self.g, jetzt=1030)
        journal = [c for c in self.aufrufe if "journalctl" in c][0]
        self.assertNotIn("$(x) ", journal.replace("'", " ").replace('"', " ").split("grep")[0])
        self.assertTrue(journal.startswith("sh -c '"), journal)

    def test_registry_dayz_traegt_die_zeile(self):
        with open(GAMES_GAMEVPS) as fh:
            spiele = {g["name"]: g for g in json.load(fh)["games"]}
        self.assertEqual(spiele["dayz"]["probe"].get("bereit_journal"), "Player connect enabled")
        for name in ("valheim", "zomboid", "avorion"):
            self.assertNotIn("bereit_journal", spiele[name]["probe"], name)


if __name__ == "__main__":
    unittest.main()
