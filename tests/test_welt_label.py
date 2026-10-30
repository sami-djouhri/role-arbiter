#!/usr/bin/env python3
"""Der Anzeigename einer Welt muss nach draussen kommen.

Anlass (2026-10-30): die drei Terraria-Instanzen heissen auf Ansage
GreenForest, GreenerForest und Calamity. Diese Namen lagen im Discord-Bot als
SPIELname, also am falschen Ort (dreimal „Terraria" ist das Spiel, die Welt
unterscheidet sie), und sie alterten dort unbemerkt drei Wochen lang.

Der Grund fuer den falschen Ort war eine Luecke hier: `label` stand in der
Welt-Registry und `_welt_meta` gab es NICHT heraus. Eine Oberflaeche hatte damit nur
die ID (`greenleaf`, `greenleaf-se`) und musste sich einen Namen selbst merken. Ein
Name, der in der Registry steht und nicht abgefragt werden kann, wird anderswo neu
erfunden.
"""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")

SPIEL = {"name": "terraria", "unit": "terraria-server", "ram_mb": 2000,
         "idle_timeout_s": 1200, "unused_timeout_s": 900,
         "multi_world": True, "default_world": "greenleaf",
         "probe": {"type": "a2s", "ip": "127.0.0.1", "port": 7777}}


def lade(tmpdir, games=None, welten=None):
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_label_test_%d" % id(tmpdir), ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE = tmpdir
    m.METRICS_FILE = os.path.join(tmpdir, "spiele.prom")
    m.WORLDS_FILE = os.path.join(tmpdir, "worlds.json")
    m.STATUS_FILE = os.path.join(tmpdir, "status.json")
    with open(os.path.join(tmpdir, "games.json"), "w") as f:
        json.dump({"games": games if games is not None else [SPIEL]}, f)
    m.GAMES = m.load_games()
    if welten is not None:
        with open(m.WORLDS_FILE, "w") as f:
            json.dump(welten, f)
    return m


class LabelKommtHeraus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = lade(self.tmp, welten={"terraria": {
            "worlds": [{"id": "greenleaf", "label": "GreenForest"},
                       {"id": "zweitwelt", "label": "Zweite Runde"}],
            "active": "greenleaf"}})

    def test_welt_meta_traegt_das_label(self):
        meta = self.m._welt_meta("terraria")
        self.assertEqual(meta["greenleaf"]["label"], "GreenForest")
        self.assertEqual(meta["zweitwelt"]["label"], "Zweite Runde")

    def test_welt_label_einzeln(self):
        self.assertEqual(self.m.welt_label("terraria", "greenleaf"), "GreenForest")

    def test_ohne_label_gilt_die_id(self):
        """Eine Klammer ohne Inhalt sieht nach einem Fehler aus, die ID ist wenigstens
        wahr. Alte Welten haben kein Label."""
        m = lade(tempfile.mkdtemp(), welten={"terraria": {
            "worlds": [{"id": "altwelt"}], "active": "altwelt"}})
        self.assertEqual(m.welt_label("terraria", "altwelt"), "altwelt")

    def test_unbekannte_welt_ergibt_die_id(self):
        self.assertEqual(self.m.welt_label("terraria", "gibtsnicht"), "gibtsnicht")

    def test_ohne_welt_kein_label(self):
        self.assertIsNone(self.m.welt_label("terraria", None))


class ImStatus(unittest.TestCase):
    """Das Label muss im detail-Block landen, sonst muesste der Bot die Welt-Registry
    getrennt abfragen -- und genau das Ersparen war der Zweck."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = lade(self.tmp, welten={"terraria": {
            "worlds": [{"id": "greenleaf", "label": "GreenForest"}],
            "active": "greenleaf"}})
        # ⚠️ `booting_reserve_mb` probt die echte Erreichbarkeit jedes frisch
        # gestarteten Spiels (A2S-Paket aufs Netz). Ein Test darf das nicht tun: er
        # haengt sonst am Timeout und sein Ergebnis haengt davon ab, ob zufaellig
        # etwas auf dem Port antwortet. Beide Faelle hier brauchen ein FRISCHES
        # `since`, also laeuft genau dieser Zweig mit.
        self.m.game_reachable = lambda _g: True

    def _snap(self, slot):
        st = self.m.load_state()
        st["mode"] = "LIVE"
        st["games"] = {"terraria": slot}
        self.m.emit_state(st, [], "absent", "n/a", -1, 9000,
                          gate_up=False, game_players_known={"terraria": 1})
        with open(self.m.STATUS_FILE) as f:
            return json.load(f)["games"]["detail"]["terraria"]

    def test_detail_nennt_den_anzeigenamen(self):
        d = self._snap({"since": time.time() - 60, "world": "greenleaf", "was_used": True})
        self.assertEqual(d["world"], "greenleaf")
        self.assertEqual(d["world_label"], "GreenForest")

    def test_ohne_slot_welt_gilt_die_aktive(self):
        """Beim ersten Start steht im Slot noch keine Welt, der Server laedt aber
        sehr wohl eine. „Terraria ()" waere dann falsch."""
        d = self._snap({"since": time.time() - 5, "was_used": False})
        self.assertEqual(d["world_label"], "GreenForest")


class Umbenennen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = lade(self.tmp, welten={"terraria": {
            "worlds": [{"id": "greenleaf", "label": "Greenleaf"}], "active": "greenleaf"}})

    def test_label_setzen(self):
        self.assertEqual(self.m.cmd_rename_world("terraria", "greenleaf", "GreenForest"), "ok")
        self.assertEqual(self.m.welt_label("terraria", "greenleaf"), "GreenForest")

    def test_die_id_bleibt_unberuehrt(self):
        """⚠️ An der ID haengen Dateinamen, Sicherungs-Muster, default_world, die
        Welt-Skripte und die Metrik-Labels. Ein Umbenennen der ID waere ein Umzug."""
        self.m.cmd_rename_world("terraria", "greenleaf", "GreenForest")
        aktiv, ids = self.m.world_info("terraria")
        self.assertEqual(ids, ["greenleaf"])
        self.assertEqual(aktiv, "greenleaf")

    def test_unbekannte_welt_wird_abgelehnt(self):
        self.assertEqual(self.m.cmd_rename_world("terraria", "gibtsnicht", "X"), "unknown-world")

    def test_leeres_label_wird_abgelehnt(self):
        self.assertEqual(self.m.cmd_rename_world("terraria", "greenleaf", "   "), "invalid")
        self.assertEqual(self.m.welt_label("terraria", "greenleaf"), "Greenleaf")

    def test_kein_multiwelten_spiel_wird_abgelehnt(self):
        m = lade(tempfile.mkdtemp(), games=[dict(SPIEL, multi_world=False)])
        self.assertEqual(m.cmd_rename_world("terraria", "greenleaf", "X"), "unknown")

    def test_welt_ohne_registry_eintrag_laesst_sich_benennen(self):
        """Erststart: die Vorgabewelt existiert als Datei, aber noch nicht als
        Registry-Eintrag (sie entsteht lazy). Sonst liesse sich genau die Welt nicht
        benennen, die als einzige sicher da ist."""
        m = lade(tempfile.mkdtemp())          # keine worlds.json
        self.assertEqual(m.cmd_rename_world("terraria", "greenleaf", "GreenForest"), "ok")
        self.assertEqual(m.welt_label("terraria", "greenleaf"), "GreenForest")

    def test_label_wird_auf_40_zeichen_begrenzt(self):
        self.m.cmd_rename_world("terraria", "greenleaf", "x" * 90)
        self.assertEqual(len(self.m.welt_label("terraria", "greenleaf")), 40)


if __name__ == "__main__":
    unittest.main()
