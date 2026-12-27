#!/usr/bin/env python3
"""Mehrere Welten je Spiel: Vorgabewelt, Welt-Vorbereitung und Sicherungs-Muster.

Anlass (2026-10-11): mehrwelten-faehig waren nur Terraria und Project Zomboid, beide mit
einer Bestandswelt namens 'greenleaf'. Genau darauf stand die eingebaute Vorgabe im Code.
Als Valheim, Factorio, Avorion, DayZ und die zweite Terraria-Instanz dazukamen, stimmte
sie fuer die Haelfte von ihnen nicht mehr: Factorios Bestandswelt heisst greenleaf-se, die
der zweiten Instanz wildwuchs, DayZ' chernarus.

Was dabei schiefgeht, ist nicht eine Fehlermeldung, sondern ein stiller Weltwechsel:
eine falsche Vorgabe-ID ist aus Sicht des Arbiters eine noch nicht angelegte Welt, also
legt das Welt-Skript sie beim naechsten Start brav an und schiebt die bespielte Welt
beiseite. Der Server kommt sauber hoch, niemand bekommt einen Fehler zu seh, und die
Spieler stehen in einer leeren Welt. Diese Tests halten die drei Stellen fest, an denen
das verhindert wird.
"""
import importlib.util, json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ARBITER_PY = next(
    (p for p in (os.path.join(HERE, "..", "arbiter", "arbiter.py"),
                 os.path.join(HERE, "..", "arbiter.py"),
                 "/opt/game-arbiter/arbiter.py") if os.path.isfile(p)),
    os.path.join(HERE, "..", "arbiter", "arbiter.py"))


def lade(tmpdir, games):
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_welten_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE = tmpdir
    m.WORLDS_FILE = os.path.join(tmpdir, "worlds.json")
    m.AUDIT_LOG = os.path.join(tmpdir, "audit.log")
    m.METRICS_FILE = os.path.join(tmpdir, "spiele.prom")
    m.STATE_FILE = os.path.join(tmpdir, "state.json")
    m.GS_DIR = os.path.join(tmpdir, "gs")
    m.DRY = False
    m.LOG = []
    m.audit = lambda msg: m.LOG.append(msg)
    m.GAMES = games
    return m


# So stehen sie in games.gamehost.json: je Spiel die Bestandswelt und ihr eigenes Skript.
ECHTE_SPIELE = [
    {"name": "terraria", "kind": "systemd", "service": "terraria-server", "multi_world": True,
     "default_world": "greenleaf", "world_script": "/usr/local/bin/ensure-world-terraria.sh"},
    {"name": "terraria-wildwuchs", "kind": "systemd", "service": "terraria-wildwuchs",
     "multi_world": True, "default_world": "wildwuchs",
     "world_script": "/usr/local/bin/ensure-world-wildwuchs.sh"},
    {"name": "factorio", "kind": "systemd", "service": "factorio-server", "multi_world": True,
     "default_world": "greenleaf-se", "world_script": "/usr/local/bin/ensure-world-factorio.sh",
     "world_script_timeout_s": 900},
    {"name": "dayz", "kind": "systemd", "service": "dayz-server", "multi_world": True,
     "default_world": "chernarus", "world_script": "/usr/local/bin/ensure-world-dayz.sh"},
    {"name": "ohne_feld", "kind": "systemd", "service": "x-server", "multi_world": True},
    {"name": "single", "kind": "systemd", "service": "y-server"},
]


class Vorgabewelt(unittest.TestCase):
    def setUp(self):
        self.m = lade(tempfile.mkdtemp(), ECHTE_SPIELE)

    def test_vorgabe_kommt_aus_der_registry_und_nicht_aus_dem_code(self):
        for spiel, welt in (("terraria", "greenleaf"), ("terraria-wildwuchs", "wildwuchs"),
                            ("factorio", "greenleaf-se"), ("dayz", "chernarus")):
            self.assertEqual(self.m.default_world(spiel), welt, spiel)

    def test_ohne_feld_bleibt_der_eingebaute_notnagel(self):
        self.assertEqual(self.m.default_world("ohne_feld"), "greenleaf")

    def test_unbekanntes_spiel_ergibt_den_notnagel_statt_eines_absturzes(self):
        self.assertEqual(self.m.default_world("gibtsnicht"), "greenleaf")

    def test_ungueltiges_feld_wird_verworfen(self):
        # Eine ID, die das Welt-Muster nicht erfuellt, darf nicht durchrutschen: sie
        # landet sonst in einer Shell-Zeile (world_script-Aufruf).
        for schlecht in ("Greenleaf", "ab", "mit leerzeichen", "../etc", "x" * 30, ""):
            self.m.GAMES = [{"name": "p", "multi_world": True, "default_world": schlecht}]
            self.assertEqual(self.m.default_world("p"), "greenleaf", repr(schlecht))

    def test_leere_registry_liefert_die_bestandswelt_des_spiels(self):
        # Der Kernfall: worlds.json kennt das Spiel noch nicht. Frueher kam hier fuer
        # JEDES Spiel 'greenleaf' heraus, also fuer Factorio eine Welt, die es auf der
        # Platte nicht gibt (dort liegt greenleaf-se.zip).
        self.assertEqual(self.m.world_info("factorio"), ("greenleaf-se", ["greenleaf-se"]))
        self.assertEqual(self.m.world_info("terraria-wildwuchs"), ("wildwuchs", ["wildwuchs"]))

    def test_erste_angelegte_welt_stellt_die_bestandswelt_davor(self):
        # cmd_create_world traegt die Bestandswelt nach, wenn die Liste leer ist. Stand
        # dort faelschlich 'greenleaf', bekam Factorio eine Welt-Liste mit einem Eintrag,
        # zu dem keine Datei gehoert, und die echte Welt fehlte darin.
        self.assertEqual(self.m.cmd_create_world("factorio", "vanilla", owner=True), "created")
        aktiv, ids = self.m.world_info("factorio")
        self.assertEqual(aktiv, "greenleaf-se")
        self.assertEqual(sorted(ids), ["greenleaf-se", "vanilla"])

    def test_geloeschte_aktive_welt_faellt_auf_die_bestandswelt(self):
        w = {"factorio": {"worlds": [{"id": "vanilla"}], "active": "vanilla"}}
        self.m.save_worlds(w)
        # Letzte Welt laesst sich nicht loeschen, also zwei anlegen und die aktive wechseln.
        self.m.cmd_create_world("factorio", "testwelt", owner=True)
        self.m.set_active_world("factorio", "testwelt")
        self.m.run = lambda cmd, timeout=30: (0, "", "")   # Datei-Loeschung am Spiel-Ort
        self.assertEqual(self.m.cmd_delete_world({}, "factorio", "vanilla", owner=True), 0)
        self.assertEqual(self.m.world_info("factorio")[0], "testwelt")


    def test_muster_ohne_welt_platzhalter_loescht_nichts(self):
        # Astroneer: world_items greenleaf[$]*.savegame. Wuerde eine zweite Welt geloescht,
        # griffe das rm auf die Dateien der bespielten Welt.
        self.m.GAMES = [{"name": "astro", "kind": "systemd", "service": "a", "multi_world": True,
                         "default_world": "greenleaf",
                         "save": {"parent": "/x", "world_items": ["SaveGames/greenleaf[$]*.savegame"]}}]
        self.m.save_worlds({"astro": {"worlds": [{"id": "greenleaf"}, {"id": "probewelt"}],
                                      "active": "greenleaf"}})
        befehle = []
        self.m.run = lambda cmd, timeout=30: (befehle.append(cmd), (0, "", ""))[1]
        self.m.cmd_snapshot = lambda *a, **k: 0
        self.assertEqual(self.m.cmd_delete_world({}, "astro", "probewelt", owner=True), 4)
        self.assertFalse([b for b in befehle if "rm " in b], befehle)
        self.assertEqual(sorted(self.m.world_info("astro")[1]), ["greenleaf", "probewelt"])


class WeltVorbereitung(unittest.TestCase):
    """game_start ruft vor dem Serverstart das Welt-Skript des Spiels auf."""

    def setUp(self):
        self.m = lade(tempfile.mkdtemp(), ECHTE_SPIELE)
        self.aufrufe = []

    def _run(self, rc_fuer_welt=0):
        def fake(cmd, timeout=30):
            self.aufrufe.append((cmd, timeout))
            if "ensure-world" in cmd:
                return rc_fuer_welt, "", ("abgebrochen" if rc_fuer_welt else "")
            return 0, "", ""
        self.m.run = fake

    def test_skript_des_spiels_wird_mit_der_aktiven_welt_aufgerufen(self):
        self._run()
        self.assertTrue(self.m.game_start(self.m.game_by_name("terraria-wildwuchs")))
        welt_cmds = [c for c, _ in self.aufrufe if "ensure-world" in c]
        self.assertEqual(welt_cmds, ["/usr/local/bin/ensure-world-wildwuchs.sh wildwuchs"])

    def test_jedes_spiel_bekommt_sein_eigenes_skript(self):
        # Der Grund fuer world_script je Spiel: auf einem geteilten Wirt traegt ein
        # gemeinsamer Pfad nur genau ein Spiel. Terrarias Skript schreibt
        # /home/terraria/serverconfig.txt, Factorios /etc/factorio/world.env.
        for spiel, erwartet in (("terraria", "ensure-world-terraria.sh greenleaf"),
                                ("factorio", "ensure-world-factorio.sh greenleaf-se"),
                                ("dayz", "ensure-world-dayz.sh chernarus")):
            self.aufrufe = []
            self._run()
            self.m.game_start(self.m.game_by_name(spiel))
            welt_cmds = [c for c, _ in self.aufrufe if "ensure-world" in c]
            self.assertEqual(welt_cmds, ["/usr/local/bin/" + erwartet], spiel)

    def test_gescheiterte_vorbereitung_haelt_den_server_aus(self):
        self._run(rc_fuer_welt=1)
        self.assertFalse(self.m.game_start(self.m.game_by_name("factorio")))
        gestartet = [c for c, _ in self.aufrufe if "systemctl start factorio-server" in c]
        self.assertEqual(gestartet, [], "Server wurde trotz gescheiterter Weltwahl gestartet")
        self.assertTrue(any("ABGEBROCHEN" in z for z in self.m.LOG),
                        "Abbruch stand in keiner Protokollzeile: %s" % self.m.LOG)

    def test_ungueltige_welt_geht_nie_in_die_shell(self):
        self._run()
        g = dict(self.m.game_by_name("factorio"))
        self.assertFalse(self.m.game_start(g, world="; rm -rf /"))
        self.assertEqual([c for c, _ in self.aufrufe if "ensure-world" in c], [])

    def test_factorio_bekommt_mehr_zeit_als_die_anderen(self):
        # Factorio ERZEUGT eine fehlende Welt und laedt dafuer sein ganzes Mod-Set. Mit
        # den 90 s, die sonst gelten, liefe der Erzeugungslauf in einen Timeout, und der
        # Fehlschlag sahe nach einem kaputten Skript aus statt nach zu wenig Zeit.
        self._run()
        self.m.game_start(self.m.game_by_name("factorio"))
        t = [t for c, t in self.aufrufe if "ensure-world" in c]
        self.assertEqual(t, [900])
        self.aufrufe = []
        self._run()
        self.m.game_start(self.m.game_by_name("dayz"))
        self.assertEqual([t for c, t in self.aufrufe if "ensure-world" in c], [90])

    def test_spiel_ohne_mehrwelten_ruft_kein_skript(self):
        self._run()
        self.assertTrue(self.m.game_start(self.m.game_by_name("single")))
        self.assertEqual([c for c, _ in self.aufrufe if "ensure-world" in c], [])


class SicherungsMuster(unittest.TestCase):
    """{W} und {w} in den world_items: der Dateiname auf der Platte ist nicht die ID."""

    def setUp(self):
        self.m = lade(tempfile.mkdtemp(), [
            {"name": "valheim", "kind": "systemd", "service": "v", "multi_world": True,
             "default_world": "greenleaf",
             "save": {"parent": "/home/valheim/data", "items": [],
                      "world_items": ["worlds_local/{W}.db*", "worlds_local/{W}.fwl*"]}},
            {"name": "factorio", "kind": "systemd", "service": "f", "multi_world": True,
             "default_world": "greenleaf-se",
             "save": {"parent": "/home/factorio/factorio",
                      "items": ["mods/mod-list.json"],
                      "world_items": ["saves/{w}.zip", "mods-{w}"]}},
        ])

    def test_valheim_sucht_die_datei_mit_grossem_anfangsbuchstaben(self):
        # Die Bestandswelt liegt als Greenleaf.db auf der Platte, die Welt-ID ist klein.
        # Ohne {W} griffe das Muster ins Leere, und ein Snapshot ohne Treffer bricht ab
        # (gewollt), sieht aber wie ein kaputtes Spiel aus.
        self.assertEqual(self.m._snapshot_items("valheim", "greenleaf"),
                         ["worlds_local/Greenleaf.db*", "worlds_local/Greenleaf.fwl*"])

    def test_factorio_behaelt_die_kleinschreibung_und_den_bindestrich(self):
        self.assertEqual(self.m._snapshot_items("factorio", "greenleaf-se"),
                         ["saves/greenleaf-se.zip", "mods-greenleaf-se", "mods/mod-list.json"])

    def test_geteilte_items_sind_in_jeder_welt_dabei(self):
        for welt in ("greenleaf-se", "vanilla"):
            self.assertIn("mods/mod-list.json", self.m._snapshot_items("factorio", welt))

    def test_nachtlauf_deckt_jede_welt_einzeln_ab(self):
        self.m.cmd_create_world("valheim", "zweitwelt", owner=True)
        gesichert = []
        self.m.cmd_snapshot = lambda name, world=None, **kw: (gesichert.append((name, world)), 0)[1]
        self.m.cmd_snapshot_all()
        self.assertEqual(sorted(w for n, w in gesichert if n == "valheim"),
                         ["greenleaf", "zweitwelt"])



VORLAGE_T = {"groesse": {"werte": {"klein": "1", "mittel": "2", "groß": "3"}},
             "schwierigkeit": {"werte": {"klassisch": "0", "meister": "2"}},
             "seed": {"muster": "^[A-Za-z0-9._-]{1,32}$"}}


class WeltVorlagen(unittest.TestCase):
    """Seed, Groesse, Schwierigkeit beim Anlegen (Aufgabe 04337120). Die Felder stehen in
    der Registry; gespeichert wird der Anzeigewert, das Skript bekommt den Skriptwert."""

    def setUp(self):
        spiele = [dict(g) for g in ECHTE_SPIELE]
        spiele[0]["world_vorlage"] = dict(VORLAGE_T, _note="x")
        self.m = lade(tempfile.mkdtemp(), spiele)
        self.aufrufe = []
        self.m.run = lambda cmd, timeout=30: (self.aufrufe.append(cmd), (0, "", ""))[1]

    def test_vorlage_wird_gespeichert_und_ans_skript_gereicht(self):
        r = self.m.cmd_create_world("terraria", "herbst", wer="anna", owner=True,
                                    vorlage={"groesse": "mittel", "seed": "abc-1", "schwierigkeit": ""})
        self.assertEqual(r, "created")
        self.assertEqual(self.m.welt_vorlage("terraria", "herbst"), {"groesse": "mittel", "seed": "abc-1"})
        self.assertEqual(self.m._welt_meta("terraria")["herbst"]["vorlage"], {"groesse": "mittel", "seed": "abc-1"})
        self.m.game_start(self.m.game_by_name("terraria"), world="herbst")
        welt_cmds = [c for c in self.aufrufe if "ensure-world" in c]
        self.assertEqual(welt_cmds, ["/usr/local/bin/ensure-world-terraria.sh herbst groesse=2 seed=abc-1"])

    def test_falsche_werte_legen_nichts_an(self):
        for vorlage in ({"groesse": "riesig"}, {"seed": "a b;rm"}, {"farbe": "rot"}, "kaputt"):
            self.assertEqual(self.m.cmd_create_world("terraria", "falsch", owner=True, vorlage=vorlage),
                             "invalid", vorlage)
        self.assertNotIn("falsch", self.m.world_info("terraria")[1])

    def test_spiel_ohne_vorlage_lehnt_felder_ab_und_bleibt_wie_vorher(self):
        self.assertEqual(self.m.cmd_create_world("dayz", "neu", owner=True, vorlage={"seed": "1"}), "invalid")
        self.assertEqual(self.m.cmd_create_world("dayz", "neu", owner=True), "created")
        self.m.game_start(self.m.game_by_name("dayz"), world="neu")
        self.assertEqual([c for c in self.aufrufe if "ensure-world" in c],
                         ["/usr/local/bin/ensure-world-dayz.sh neu"])

    def test_status_nennt_die_felder_ohne_notiz(self):
        spec = {k: v for k, v in self.m.welt_vorlage_spec("terraria").items() if not k.startswith("_")}
        self.assertEqual(sorted(spec), ["groesse", "schwierigkeit", "seed"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
