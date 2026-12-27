#!/usr/bin/env python3
"""Die Restzeit bis zum Auto-Off wird am Arbiter gerechnet, nicht beim Leser.

Anlass (2026-10-30): der Discord-Bot soll im Spieler-Kanal anzeigen, wie lange ein
Server nach dem letzten Verlassen noch steht. Die Zahl dafuer muss von hier kommen --
ein Leser, der sie aus `idle_since` selbst ausrechnet, braucht dieselbe Uhr und
Zeitzone wie dieser Wirt, und der Bot laeuft in einem Container auf einem anderen
Host. Eine Restzeit, die um eine Stunde daneben liegt, sieht dabei genauso plausibel
aus wie eine richtige.

Die Tests halten vor allem fest, welche Faelle **None** ergeben muessen. None heisst
"geht nicht von selbst aus" und nicht "unbekannt": wer die beiden verwechselt, zeigt
bei einem reservierten Server eine ablaufende Uhr an, die nie ablaeuft.
"""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")


def lade(tmpdir, games):
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_restzeit_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE = tmpdir
    m.METRICS_FILE = os.path.join(tmpdir, "spiele.prom")
    with open(os.path.join(tmpdir, "games.json"), "w") as f:
        json.dump({"games": games}, f)
    m.GAMES = m.load_games()
    return m


SPIEL = {"name": "terraria", "unit": "terraria-server", "ram_mb": 2000,
         "idle_timeout_s": 1200, "unused_timeout_s": 900,
         "probe": {"type": "a2s", "port": 7777}}


class Restzeit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = lade(self.tmp, [SPIEL])

    # --- die Faelle, in denen eine Uhr laeuft ---------------------------------
    #
    # Geprueft wird auf eine Sekunde genau und nicht exakt: `_aus_in_s` schneidet mit
    # `int()` ab, und zwischen dem `time.time()` im Test und dem in der Funktion liegt
    # ein Bruchteil. Eine exakte Erwartung faellt hier je nach Laufzeit mal so und mal
    # so -- ein Test, der gelegentlich rot wird, wird irgendwann ignoriert.

    def nahe(self, wert, soll):
        self.assertIsNotNone(wert)
        self.assertIn(wert, (soll - 1, soll), "%r weicht von %r um mehr als 1 s ab" % (wert, soll))

    def test_nach_nutzung_zaehlt_idle_timeout_herunter(self):
        slot = {"idle_since": time.time() - 200, "was_used": True}
        self.nahe(self.m._aus_in_s("terraria", slot, False), 1000)

    def test_geweckt_und_nie_betreten_zaehlt_unused_timeout_herunter(self):
        slot = {"unused_since": time.time() - 100}
        self.nahe(self.m._aus_in_s("terraria", slot, False), 800)

    def test_idle_hat_vorrang_vor_unused(self):
        """Beide Uhren gleichzeitig kommen im Betrieb nicht vor -- der Tick setzt die
        jeweils andere zurueck. Faellt diese Reihenfolge doch einmal zusammen, muss die
        Nutzungs-Uhr gelten: sie ist die laengere Frist, und wer schon gespielt hat,
        soll nicht die kuerzere bekommen."""
        jetzt = time.time()
        slot = {"idle_since": jetzt - 10, "unused_since": jetzt - 800, "was_used": True}
        self.nahe(self.m._aus_in_s("terraria", slot, False), 1190)

    def test_abgelaufene_uhr_wird_nicht_negativ(self):
        """Zwischen Ablauf und dem Tick, der stoppt, liegen bis zu 30 s. In dieser
        Luecke darf keine negative Restzeit nach draussen gehen: '-12 min' liest sich
        wie ein Fehler der Anzeige, 0 wie 'jeden Moment', und das stimmt dann auch."""
        slot = {"idle_since": time.time() - 5000, "was_used": True}
        self.assertEqual(self.m._aus_in_s("terraria", slot, False), 0)

    # --- die Faelle, die None ergeben MUESSEN --------------------------------

    def test_reserviert_hat_keine_restzeit(self):
        slot = {"idle_since": time.time() - 200, "was_used": True}
        self.assertIsNone(self.m._aus_in_s("terraria", slot, True))

    def test_waehrend_jemand_spielt_gibt_es_keine_restzeit(self):
        """Spielt jemand, setzt der Tick beide Uhren zurueck. Ohne laufende Uhr gibt es
        keine Restzeit, und das ist richtig: der Server geht nicht aus, solange jemand
        drauf ist."""
        self.assertIsNone(self.m._aus_in_s("terraria", {"was_used": True}, False))

    def test_immer_online_hat_keine_restzeit(self):
        m = lade(tempfile.mkdtemp(), [dict(SPIEL, idle_timeout_s=0)])
        slot = {"idle_since": time.time() - 200, "was_used": True}
        self.assertIsNone(m._aus_in_s("terraria", slot, False))

    def test_abgeschalteter_unused_timeout_ergibt_keine_restzeit(self):
        m = lade(tempfile.mkdtemp(), [dict(SPIEL, unused_timeout_s=0)])
        self.assertIsNone(m._aus_in_s("terraria", {"unused_since": time.time()}, False))

    def test_unbekanntes_spiel_ergibt_keine_restzeit(self):
        self.assertIsNone(self.m._aus_in_s("gibtsnicht", {"idle_since": time.time()}, False))


class ImStatus(unittest.TestCase):
    """Die Zahl muss auch wirklich im status.json landen -- eine Funktion, die
    niemand aufruft, ist fuer den Bot dasselbe wie keine Funktion."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = lade(self.tmp, [SPIEL])
        self.m.STATUS_FILE = os.path.join(self.tmp, "status.json")

    def test_detail_traegt_restzeit_und_beide_grenzen(self):
        st = self.m.load_state()
        st["mode"] = "LIVE"
        st["games"] = {"terraria": {"since": time.time() - 3600, "was_used": True,
                                    "idle_since": time.time() - 300}}
        self.m.emit_state(st, [], "absent", "n/a", -1, 9000,
                          gate_up=False, game_players_known={"terraria": 0})
        with open(self.m.STATUS_FILE) as f:
            snap = json.load(f)
        d = snap["games"]["detail"]["terraria"]
        self.assertIn(d["aus_in_s"], (899, 900))   # int() schneidet ab, siehe nahe() oben
        self.assertEqual(d["idle_timeout_s"], 1200)
        self.assertEqual(d["unused_timeout_s"], 900)

    def test_spieler_auf_dem_server_bedeutet_keine_restzeit_im_status(self):
        st = self.m.load_state()
        st["mode"] = "LIVE"
        st["games"] = {"terraria": {"since": time.time() - 3600, "was_used": True}}
        self.m.emit_state(st, [], "absent", "n/a", -1, 9000,
                          gate_up=False, game_players_known={"terraria": 3})
        with open(self.m.STATUS_FILE) as f:
            snap = json.load(f)
        d = snap["games"]["detail"]["terraria"]
        self.assertEqual(d["players"], 3)
        self.assertIsNone(d["aus_in_s"])

    def test_namen_nur_bei_spielern(self):
        """detail.namen kommt aus game_player_names, aber nur, wenn jemand da ist."""
        gefragt = []
        self.m.game_player_names = lambda g, n: (gefragt.append((g["name"], n)), ["anna"])[1]
        st = self.m.load_state()
        st["mode"] = "LIVE"
        st["games"] = {"terraria": {"since": time.time() - 3600, "was_used": True}}
        for spieler, erwartet in ((2, ["anna"]), (0, None)):
            self.m.emit_state(st, [], "absent", "n/a", -1, 9000,
                              gate_up=False, game_players_known={"terraria": spieler})
            with open(self.m.STATUS_FILE) as f:
                self.assertEqual(json.load(f)["games"]["detail"]["terraria"]["namen"], erwartet)
        self.assertEqual(gefragt, [("terraria", 2)])


if __name__ == "__main__":
    unittest.main()
