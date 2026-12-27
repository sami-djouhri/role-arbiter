#!/usr/bin/env python3
"""Tests fuer spiel-aktualisieren, ohne SteamCMD, ohne Server, ohne Netz.

Geprueft wird der Teil, der still falsch sein kann: WELCHES Spiel ueberhaupt einen
automatischen Weg hat, ob die Schutzschritte in der richtigen Reihenfolge kommen und ob
die Wartung auch dann wieder faellt, wenn zwischendrin etwas schiefgeht. Der Download
selbst ist nicht die Stelle, an der ein Update gefaehrlich wird.

Aufruf:  python3 tests/test_update.py
"""
import importlib.util, json, os, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
WERKZEUG = next(
    (p for p in (os.path.join(HERE, "..", "arbiter", "spiel-aktualisieren.py"),
                 os.path.join(HERE, "..", "spiel-aktualisieren.py"),
                 "/opt/game-arbiter/spiel-aktualisieren.py") if os.path.isfile(p)),
    os.path.join(HERE, "..", "arbiter", "spiel-aktualisieren.py"))

REGISTRY = {"games": [
    {"name": "valheim", "service": "valheim-server",
     "update": {"kind": "steam", "appid": 896660, "anonym": True, "user": "valheim",
                "steamcmd": "/home/valheim/steamcmd/steamcmd.sh", "dir": "/home/valheim/valheim-server"}},
    {"name": "zomboid", "service": "zomboid-server",
     "update": {"kind": "steam", "appid": 380870, "anonym": True, "user": "zomboid",
                "steamcmd": "/home/zomboid/steamcmd/steamcmd.sh", "dir": "/home/zomboid/pz-server",
                "nach_update": ["sed -i 's/8g/3g/' /home/zomboid/pz-server/ProjectZomboid64.json"]}},
    {"name": "dayz", "service": "dayz-server",
     "update": {"kind": "steam", "appid": 223350, "anonym": False, "user": "dayz",
                "dir": "/home/dayz/dayz-server", "hinweis": "laedt nicht anonym"}},
    {"name": "terraria", "service": "terraria-server",
     "update": {"kind": "manuell", "hinweis": "tModLoader von Hand"}},
    {"name": "factorio", "service": "factorio-server",
     "update": {"kind": "factorio", "user": "factorio", "dir": "/home/factorio/factorio",
                "url": "https://example.invalid/headless"}},
    {"name": "ohnefeld", "service": "ohnefeld-server"},
]}

# Terraria mit Mod-Weg: der Server bleibt 'manuell' (tModLoader kommt nicht ueber Steam),
# seine Workshop-Mods haben trotzdem einen automatischen Weg.
REGISTRY_MODS = {"games": [
    {"name": "terraria", "service": "terraria-server",
     "update": {"kind": "manuell", "hinweis": "tModLoader von Hand",
                "mods": {"kind": "workshop", "appid": 1281930, "user": "terraria",
                         "steamcmd": "/home/terraria/steamcmd/steamcmd.sh",
                         "install_dir": "/home/terraria",
                         "liste": "/home/terraria/Mods/install.txt",
                         "acf": "/home/terraria/steamapps/workshop/appworkshop_1281930.acf"}}},
    {"name": "zomboid", "service": "zomboid-server",
     "update": {"kind": "steam", "appid": 380870, "anonym": True, "user": "zomboid",
                "steamcmd": "/s", "dir": "/d"}},
]}


def load(tmpdir, registry=None):
    """Frische Modul-Instanz mit Registry in einem Wegwerf-Verzeichnis."""
    sys.argv = ["spiel-aktualisieren"]
    spec = importlib.util.spec_from_file_location("upd_under_test", WERKZEUG)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE = tmpdir
    m.GAMES_JSON = os.path.join(tmpdir, "games.json")
    with open(m.GAMES_JSON, "w") as f:
        json.dump(registry or REGISTRY, f)
    m.PROBE_INTERVALL_S = 0
    m.PROBE_TIMEOUT_S = 1
    m.HERUNTERFAHREN_PAUSE_S = 0
    m.STAENDE_DIR = os.path.join(tmpdir, "staende")
    m.VERSIONEN_FILE = os.path.join(tmpdir, "versionen.json")
    m.AUTO_ERGEBNIS = os.path.join(tmpdir, "auto-update.json")
    return m


class Attrappe:
    """Ersetzt jeden Aussenkontakt und protokolliert, was das Werkzeug tun WOLLTE."""

    def __init__(self, m, laeuft=False, spieler=0, wird_erreichbar=True, update_ok=True):
        self.m = m
        self.schritte = []
        self.laeuft = laeuft
        self.spieler = spieler
        # Ein Zaehler waere hier die falsche Attrappe: bei PROBE_INTERVALL_S=0 fragt das
        # Werkzeug in einer Sekunde tausendfach, und jede noch so hohe Schwelle waere
        # irgendwann erreicht. Der erste Entwurf dieser Datei meldete deshalb Erfolg fuer
        # einen Server, der nie hochkam, und der zugehoerige Test war gruen.
        self.wird_erreichbar = wird_erreichbar
        self.update_ok = update_ok
        self.stand = ["alt", "neu"]

        def arbiter(*args, live=False):
            self.schritte.append(" ".join(args) + (" --live" if live else ""))
            if args[0] == "--wake":
                self.laeuft = True
            if args[0] == "--sleep":
                self.laeuft = False
            return 0, ""

        def zustand(name):
            return {"game": name, "service_active": self.laeuft,
                    "reachable": self.laeuft and self.wird_erreichbar,
                    "players": self.spieler}

        def stand_lesen(g):
            return self.stand[min(len(self.schritte) // 3, len(self.stand) - 1)]

        def update_steam(u, trocken):
            # Das trocken-Flag muss auch die Attrappe beachten, sonst prueft der
            # Trockenlauf-Test gegen eine Attrappe, die immer "getan" meldet.
            self.schritte.append(("plan:" if trocken else "") + "steamcmd:" + str(u["appid"]))
            return self.update_ok, "Success! App"

        def update_factorio(u, trocken):
            self.schritte.append(("plan:" if trocken else "") + "factorio-download")
            return self.update_ok, "entpackt"

        # Eigene Liste statt self.schritte: stand_lesen oben zaehlt die Schritte.
        self.gesichert = []
        self.sichern_ok = True

        def stand_sichern(g, stand, snapshot=None, schonen=()):
            self.gesichert.append((g["name"], stand, len(self.schritte)))
            return self.sichern_ok, "Stand %s aufgehoben" % stand

        m.arbiter, m.zustand, m.stand_lesen = arbiter, zustand, stand_lesen
        m.update_steam, m.update_factorio = update_steam, update_factorio
        m.stand_sichern = stand_sichern
        m.os.geteuid = lambda: 0


class WelcheSpieleEinenWegHaben(unittest.TestCase):
    """Die Auswahl ist die Stelle, an der ein Werkzeug still zu viel tut. DayZ laedt nicht
    anonym, Terraria und Minecraft haben gar keinen automatischen Weg: alle drei duerfen
    nie in einem --alle-Lauf landen, sonst scheitert entweder SteamCMD an einer
    Passwortabfrage oder es passiert wortlos nichts."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)
        self.a = Attrappe(self.m)

    def test_die_auswahl_nennt_nur_automatische_wege(self):
        """Direkt an der Auswahl gemessen, nicht an ihrer Wirkung: dass ein
        durchgerutschtes DayZ spaeter noch einmal abgewiesen wird, ist ein zweites Netz
        und kein Ersatz dafuer, dass die Liste von vornherein stimmt."""
        self.assertEqual(self.m.automatische_spiele(), ["valheim", "zomboid", "factorio"])

    def test_alle_fasst_nur_diese_an(self):
        sys.argv = ["spiel-aktualisieren", "--alle"]
        self.m.main()
        angefasst = [s for s in self.a.schritte if s.startswith(("plan:steamcmd", "plan:factorio"))]
        self.assertEqual(len(angefasst), 3, "valheim, zomboid, factorio und sonst nichts")

    def test_dayz_wird_mit_begruendung_abgelehnt(self):
        rc = self.m.aktualisieren("dayz", live=True)
        self.assertEqual(rc, 3)
        self.assertEqual(self.a.schritte, [], "ein Spiel ohne Weg darf nichts anfassen")

    def test_manueller_weg_wird_abgelehnt(self):
        self.assertEqual(self.m.aktualisieren("terraria", live=True), 3)

    def test_fehlendes_update_feld_wird_abgelehnt(self):
        self.assertEqual(self.m.aktualisieren("ohnefeld", live=True), 3)

    def test_unbekanntes_spiel(self):
        self.assertEqual(self.m.aktualisieren("gibtsnicht", live=True), 3)


class NiemandWirdGestoert(unittest.TestCase):
    """Die Regel gilt auch fuer ein Update: wer spielt, wird nicht gestoert."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)

    def test_spieler_online_bricht_ab(self):
        a = Attrappe(self.m, laeuft=True, spieler=2)
        rc = self.m.aktualisieren("valheim", live=True)
        self.assertEqual(rc, 4)
        self.assertEqual(a.schritte, [], "kein Stopp, keine Wartung, kein Update")

    def test_leerer_server_wird_vorher_gestoppt(self):
        a = Attrappe(self.m, laeuft=True, spieler=0)
        self.m.aktualisieren("valheim", live=True)
        self.assertIn("--sleep valheim --live", a.schritte)
        self.assertLess(a.schritte.index("--sleep valheim --live"),
                        a.schritte.index("steamcmd:896660"),
                        "erst herunterfahren, dann die Dateien tauschen")


class SchutzschritteInDerRichtigenReihenfolge(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)
        self.a = Attrappe(self.m)

    def test_wartung_kommt_vor_dem_update(self):
        self.m.aktualisieren("valheim", live=True)
        s = self.a.schritte
        self.assertLess(s.index("--wartung-an valheim --grund Update laeuft (spiel-aktualisieren)"),
                        s.index("steamcmd:896660"))

    def test_snapshot_kommt_vor_dem_update(self):
        self.m.aktualisieren("valheim", live=True)
        s = self.a.schritte
        self.assertLess(s.index("--snapshot valheim --topf vor-einspielen --wer system:update --live"), s.index("steamcmd:896660"),
                        "ein Schnappschuss nach dem Update sichert den neuen Stand, nicht den alten")

    def test_wartung_faellt_auch_nach_einem_fehler(self):
        """Der wichtigste Test: eine vergessene Wartung ist ein Spiel, das ohne
        erkennbaren Grund nicht mehr startet."""
        self.a.update_ok = False
        rc = self.m.aktualisieren("valheim", live=True)
        self.assertEqual(rc, 1)
        self.assertTrue(any(s.startswith("--wartung-aus") for s in self.a.schritte),
                        "die Wartung muss auch im Fehlerfall wieder fallen")

    def test_wartung_faellt_auch_bei_einem_absturz(self):
        """Nicht nur bei rc != 0: auch wenn mitten im Lauf etwas wirft."""
        def knallt(u, trocken):
            raise RuntimeError("Platte voll")
        self.m.update_steam = knallt
        with self.assertRaises(RuntimeError):
            self.m.aktualisieren("valheim", live=True)
        self.assertTrue(any(s.startswith("--wartung-aus") for s in self.a.schritte))

    def test_wartung_faellt_vor_dem_probestart(self):
        """Sonst lehnt die eigene Sperre den eigenen Probestart ab."""
        self.m.aktualisieren("valheim", live=True)
        s = self.a.schritte
        self.assertLess(s.index("--wartung-aus valheim"), s.index("--wake valheim --live"))

    def test_nacharbeit_laeuft_nach_dem_update(self):
        rufe = []
        self.m.lauf = lambda cmd, timeout=1800, eingabe=None: (rufe.append(cmd) or (0, ""))
        self.m.aktualisieren("zomboid", live=True)
        self.assertTrue(any("ProjectZomboid64.json" in " ".join(c) for c in rufe),
                        "ohne die Nacharbeit steht der Java-Heap wieder auf 8g")


class AusgangszustandWirdWiederhergestellt(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)

    def test_schlafender_server_schlaeft_danach_wieder(self):
        a = Attrappe(self.m, laeuft=False)
        self.m.aktualisieren("valheim", live=True)
        self.assertEqual(a.schritte[-1], "--sleep valheim --live",
                         "ein Update darf kein Spiel dauerhaft wachlassen")

    def test_laufender_server_bleibt_danach_laufen(self):
        a = Attrappe(self.m, laeuft=True)
        self.m.aktualisieren("valheim", live=True)
        self.assertNotEqual(a.schritte[-1], "--sleep valheim --live")

    def test_probestart_ohne_erfolg_meldet_fehler(self):
        """Ein Update, dessen Server nicht mehr hochkommt, ist schlechter als keines.
        Es darf nicht als Erfolg zurueckkommen."""
        a = Attrappe(self.m, wird_erreichbar=False)
        rc = self.m.aktualisieren("valheim", live=True)
        self.assertEqual(rc, 1)

    def test_trockenlauf_fasst_nichts_an(self):
        a = Attrappe(self.m)
        rc = self.m.aktualisieren("valheim", live=False)
        self.assertEqual(rc, 0)
        self.assertEqual([s for s in a.schritte if "--live" in s or s.startswith("steamcmd")], [])


class ModWeg(unittest.TestCase):
    """Die zweite Arbeit im selben Ablauf. Terraria ist der Fall, der sie erzwungen hat:
    tModLoader zieht seine Mods NICHT beim Serverstart nach, sondern nimmt den lokalen
    Workshop-Cache. Gemessen am 2026-09-19 lag Recipe Browser 292 Tage zurueck, waehrend
    der Server selbst lief und bespielt wurde."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp, REGISTRY_MODS)
        self.a = Attrappe(self.m)
        self.geladen = []
        def update_mods(mods, trocken):
            self.a.schritte.append(("plan:" if trocken else "") + "workshop:%d" % mods["appid"])
            self.geladen.append(mods)
            return self.a.update_ok, "3 von 3 Mod(s) geladen oder bestaetigt"
        self.m.update_workshop_mods = update_mods
        self.m.mod_stand = lambda mods: {"2619954303": 1700000000}

    def test_mods_bekommen_dieselben_schutzschritte(self):
        """Der Grund, warum das keine zweite Funktion ist: ein Mod-Update ohne Wartung
        und Snapshot waere genauso riskant wie ein Server-Update ohne beides."""
        self.m.aktualisieren("terraria", live=True, mods=True)
        s = self.a.schritte
        self.assertLess(s.index("--snapshot terraria --topf vor-einspielen --wer system:update --live"), s.index("workshop:1281930"))
        wartung_an = [i for i, x in enumerate(s) if x.startswith("--wartung-an")]
        self.assertTrue(wartung_an, "ohne Wartung koennte ein Beitritt mitten im Laden wecken")
        self.assertLess(wartung_an[0], s.index("workshop:1281930"))
        self.assertLess(s.index("--wartung-aus terraria"), s.index("--wake terraria --live"),
                        "sonst lehnt die eigene Sperre den eigenen Probestart ab")

    def test_spieler_online_bricht_auch_beim_mod_update_ab(self):
        self.a.spieler = 3
        self.a.laeuft = True
        self.assertEqual(self.m.aktualisieren("terraria", live=True, mods=True), 4)
        self.assertEqual(self.a.schritte, [])

    def test_mod_weg_wird_nicht_mit_dem_server_weg_verwechselt(self):
        """Ohne --mods bleibt terraria abgelehnt: der SERVER hat weiter keinen
        automatischen Weg, auch wenn seine Mods jetzt einen haben."""
        self.assertEqual(self.m.aktualisieren("terraria", live=True, mods=False), 3)
        self.assertEqual(self.a.schritte, [])

    def test_ohne_mod_block_wird_abgelehnt(self):
        """Zomboid hat einen Server-Weg, aber bewusst keinen Mod-Weg: sein Server prueft
        die WorkshopItems bei jedem Start selbst."""
        rc = self.m.aktualisieren("zomboid", live=True, mods=True)
        self.assertEqual(rc, 3)
        self.assertEqual(self.a.schritte, [])

    def test_alle_mit_mods_nimmt_nur_spiele_mit_mod_weg(self):
        sys.argv = ["spiel-aktualisieren", "--alle", "--mods"]
        self.m.main()
        self.assertEqual([x for x in self.a.schritte if "workshop" in x], ["plan:workshop:1281930"])

    def test_geaenderte_mod_staende_werden_benannt(self):
        """Ein Update, das nichts veraendert hat, darf nicht wie eines aussehen, das etwas
        getan hat. Die Ausgabe ist das einzige, was ein Mensch davon sieht."""
        # Erster Aufruf liefert den alten Stand, jeder weitere den neuen. An der Schrittzahl
        # aufgehaengt war die Attrappe vom Ablauf abhaengig und damit vom naechsten Umbau.
        staende = iter([{"2619954303": 1700000000}])
        def stand(mods):
            return next(staende, {"2619954303": 1757000000})
        self.m.mod_stand = stand
        zeilen = []
        self.m.sagen = lambda *t: zeilen.append(" ".join(str(x) for x in t))
        self.m.aktualisieren("terraria", live=True, mods=True)
        self.assertTrue(any("2619954303" in z and "->" in z for z in zeilen),
                        "der geaenderte Mod-Stand muss in der Ausgabe stehen")


class ModWegMitInstanzen(unittest.TestCase):
    """Die .tmod liegen im geteilten Workshop-Cache. Bis 2026-12-09 prueften Spieler,
    Wartung und Stopp nur terraria (7777); wildwuchs und calamity bekamen die neuen Mods
    unter laufendem Server und starteten danach ohne Probestart."""

    def setUp(self):
        reg = json.loads(json.dumps(REGISTRY_MODS))
        reg["games"][0]["update"]["mods"]["teilen"] = ["terraria-wildwuchs", "terraria-calamity"]
        reg["games"] += [
            {"name": "terraria-wildwuchs", "service": "terraria-wildwuchs",
             "update": {"kind": "manuell"}},
            {"name": "terraria-calamity", "service": "terraria-calamity",
             "update": {"kind": "manuell"}},
        ]
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp, reg)
        self.a = Attrappe(self.m)
        self.m.update_workshop_mods = lambda mods, trocken: (
            self.a.schritte.append(("plan:" if trocken else "") + "workshop"), (True, "ok"))[1]
        self.m.mod_stand = lambda mods: {"2619954303": 1700000000}
        # Je Instanz eigener Zustand: wildwuchs laeuft, calamity schlaeft.
        self.laeuft = {"terraria": False, "terraria-wildwuchs": True, "terraria-calamity": False}
        self.spieler = {}

        def arbiter(*args, live=False):
            self.a.schritte.append(" ".join(args) + (" --live" if live else ""))
            if args[0] == "--wake":
                self.laeuft[args[1]] = True
            if args[0] == "--sleep":
                self.laeuft[args[1]] = False
            return 0, ""

        def zustand(name):
            an = self.laeuft.get(name, False)
            return {"game": name, "service_active": an, "reachable": an,
                    "players": self.spieler.get(name, 0)}

        self.m.arbiter, self.m.zustand = arbiter, zustand
        self.m.time.sleep = lambda s: None

    def test_spieler_auf_einer_mit_instanz_bricht_ab(self):
        self.spieler["terraria-calamity"] = 2
        self.assertEqual(self.m.aktualisieren("terraria", live=True, mods=True), 4)
        self.assertEqual(self.a.schritte, [], "nichts anfassen, solange dort jemand spielt")

    def test_mit_instanzen_bekommen_dieselben_schutzschritte(self):
        rc = self.m.aktualisieren("terraria", live=True, mods=True)
        s = self.a.schritte
        self.assertEqual(rc, 0)
        laden = s.index("workshop")
        for n in ("terraria-wildwuchs", "terraria-calamity"):
            an = [i for i, x in enumerate(s) if x.startswith("--wartung-an %s " % n)]
            self.assertTrue(an and an[0] < laden, "Wartung %s vor dem Laden" % n)
            self.assertIn("--wartung-aus %s" % n, s)
            self.assertLess(s.index("--snapshot %s --topf vor-einspielen --wer system:update --live" % n), laden)
        # Nur die laufende Mit-Instanz wird heruntergefahren, und vor dem Laden.
        self.assertLess(s.index("--sleep terraria-wildwuchs --live"), laden)
        self.assertNotIn("--sleep terraria-calamity --live", s[:laden])
        # calamity schlief vorher und schlaeft nach ihrem Probestart wieder.
        self.assertEqual(s[-1], "--sleep terraria-calamity --live")
        # Probestart je Instanz, nach dem Loesen der Wartung.
        for n in ("terraria-wildwuchs", "terraria-calamity"):
            self.assertLess(s.index("--wartung-aus %s" % n), s.index("--wake %s --live" % n))
        # Ausgangszustand: wildwuchs lief und laeuft wieder.
        self.assertTrue(self.laeuft["terraria-wildwuchs"])

    def test_trockenlauf_nennt_die_mit_instanzen(self):
        zeilen = []
        self.m.sagen = lambda *t: zeilen.append(" ".join(str(x) for x in t))
        self.m.aktualisieren("terraria", live=False, mods=True)
        self.assertTrue(any("terraria-wildwuchs" in z for z in zeilen))
        self.assertFalse([x for x in self.a.schritte if not x.startswith("plan:")])


class StandLesen(unittest.TestCase):
    """stand_lesen liest dieselbe Quelle wie der Waechter auf host. Liest es daneben,
    meldet das Werkzeug 'Stand unveraendert' fuer ein Update, das gelaufen ist."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)

    def test_buildid_aus_dem_steam_manifest(self):
        d = os.path.join(self.tmp, "valheim", "steamapps")
        os.makedirs(d)
        with open(os.path.join(d, "appmanifest_896660.acf"), "w") as f:
            f.write('"AppState"\n{\n\t"appid"\t\t"896660"\n\t"buildid"\t\t"25390671"\n}\n')
        g = {"update": {"kind": "steam", "appid": 896660, "dir": os.path.join(self.tmp, "valheim")}}
        self.assertEqual(self.m.stand_lesen(g), "25390671")

    def test_fehlendes_manifest_gibt_none_statt_zu_werfen(self):
        g = {"update": {"kind": "steam", "appid": 1, "dir": "/gibt/es/nicht"}}
        self.assertIsNone(self.m.stand_lesen(g))

    def test_factorio_version_aus_info_json(self):
        d = os.path.join(self.tmp, "factorio", "data", "base")
        os.makedirs(d)
        with open(os.path.join(d, "info.json"), "w") as f:
            json.dump({"name": "base", "version": "2.0.77"}, f)
        g = {"update": {"kind": "factorio", "dir": os.path.join(self.tmp, "factorio")}}
        self.assertEqual(self.m.stand_lesen(g), "2.0.77")


class FactorioMitPortalMods(unittest.TestCase):
    """Factorio 2.0 -> 2.1: eine Mod fuer 2.0 laedt 2.1 nicht, und die Welt verlangt jede
    ihrer Mods. Programm und Mods muessen zusammen wechseln, und scheitert der Mod-Abruf
    (am 2026-11-22 echt: factorio.com lehnte den Token ab), darf am laufenden Stand noch
    nichts veraendert sein. Geprueft wird das echte update_factorio, nur curl, tar und
    der Mod-Abruf sind Attrappen."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)
        self.basis = os.path.join(self.tmp, "home", "factorio")
        self._version(self.basis, "2.0.77")
        os.makedirs(os.path.join(self.basis, "mods"))
        for datei, inhalt in (("mod-list.json", '{"mods": ["alt"]}'),
                              ("mod-fetch.env", "FACTORIO_TOKEN=x"),
                              ("mod-settings.dat", "s")):
            with open(os.path.join(self.basis, "mods", datei), "w") as f:
                f.write(inhalt)
        # Welt namens 'neu' mit eigenem Mod-Satz: darf vom Tausch nie getroffen werden.
        os.makedirs(os.path.join(self.basis, "mods-neu"))
        self.u = {"kind": "factorio", "user": "factorio", "dir": self.basis,
                  "url": "https://example.invalid/headless",
                  "portal_mods": {"skript": "/s/fetch-mods.py", "liste": "/s/liste.json"}}
        self.schritte = []
        self.neu = "2.1.24"
        self.abruf_ok = True

        def lauf(cmd, timeout=1800, eingabe=None):
            self.schritte.append(cmd[0] if cmd[0] != "tar" else "tar " + cmd[-1])
            if cmd[0] == "tar":
                ziel = cmd[-1]
                if ziel == os.path.dirname(self.basis):
                    self._version(self.basis, self.neu)
                else:
                    self._version(os.path.join(ziel, "factorio"), self.neu)
            if cmd[0] == "runuser":
                self.schritte[-1] = "abruf " + cmd[cmd.index("--game-version") + 1]
                if not self.abruf_ok:
                    return 1, "urllib.error.HTTPError: HTTP Error 403: Forbidden"
                mods_dir = cmd[cmd.index("--mods-dir") + 1]
                with open(os.path.join(mods_dir, "mod-list.json"), "w") as f:
                    f.write('{"mods": ["neu"]}')
            return 0, ""

        self.m.lauf = lauf

    def _version(self, verzeichnis, version):
        d = os.path.join(verzeichnis, "data", "base")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "info.json"), "w") as f:
            json.dump({"version": version}, f)

    def _modliste(self):
        with open(os.path.join(self.basis, "mods", "mod-list.json")) as f:
            return f.read()

    def test_erfolg_tauscht_programm_und_mods(self):
        ok, meldung = self.m.update_factorio(self.u, False)
        self.assertTrue(ok, meldung)
        self.assertEqual(self.m._factorio_version(self.basis), "2.1.24")
        self.assertIn("neu", self._modliste())
        rueckweg = os.path.join(self.basis, "mods.vor-2.0.77")
        self.assertTrue(os.path.isfile(os.path.join(rueckweg, "mod-list.json")))
        self.assertFalse(os.path.exists(os.path.join(rueckweg, "mod-fetch.env")),
                         "der Rueckweg soll keine Kopie der Zugangsdaten tragen")
        self.assertTrue(os.path.isfile(os.path.join(self.basis, "mods", "mod-fetch.env")))

    def test_mods_kommen_vor_dem_entpacken_und_fuer_die_neue_serie(self):
        self.m.update_factorio(self.u, False)
        abruf = self.schritte.index("abruf 2.1")
        live = self.schritte.index("tar " + os.path.dirname(self.basis))
        self.assertLess(abruf, live)

    def test_gescheiterter_abruf_laesst_alles_wie_es_war(self):
        self.abruf_ok = False
        ok, meldung = self.m.update_factorio(self.u, False)
        self.assertFalse(ok)
        self.assertIn("Token", meldung)
        self.assertIn("2.0.77", meldung)
        self.assertEqual(self.m._factorio_version(self.basis), "2.0.77")
        self.assertIn("alt", self._modliste())
        self.assertFalse(os.path.exists(os.path.join(self.basis, "mods.neu")))
        self.assertNotIn("tar " + os.path.dirname(self.basis), self.schritte)

    def test_gleiche_version_fasst_nichts_an(self):
        self.neu = "2.0.77"
        ok, meldung = self.m.update_factorio(self.u, False)
        self.assertTrue(ok)
        self.assertIn("bereits", meldung)
        self.assertFalse(any(s.startswith("abruf") for s in self.schritte))
        self.assertIn("alt", self._modliste())

    def test_welt_mit_namen_neu_bleibt_unberuehrt(self):
        self.m.update_factorio(self.u, False)
        self.assertTrue(os.path.isdir(os.path.join(self.basis, "mods-neu")))

    def test_ohne_portal_mods_bleiben_die_mods_liegen(self):
        del self.u["portal_mods"]
        ok, _ = self.m.update_factorio(self.u, False)
        self.assertTrue(ok)
        self.assertIn("alt", self._modliste())
        self.assertFalse(os.path.exists(os.path.join(self.basis, "mods.vor-2.0.77")))

    def test_arbeitsverzeichnis_wird_aufgeraeumt(self):
        self.m.update_factorio(self.u, False)
        self.assertEqual([d for d in os.listdir(os.path.dirname(self.basis))
                          if d.startswith(".update-")], [])


class RueckwegVorDemEinspielen(unittest.TestCase):
    """Zusage zum Auto-Update (Owner 2026-11-23): jeder eingespielte Stand laesst sich
    zurueckdrehen. Ohne aufgehobenen Vorgaenger darf deshalb nichts eingespielt werden."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)
        self.a = Attrappe(self.m)

    def test_stand_wird_vor_dem_update_aufgehoben(self):
        self.m.aktualisieren("valheim", live=True)
        self.assertEqual(len(self.a.gesichert), 1)
        name, stand, schritt = self.a.gesichert[0]
        self.assertEqual(name, "valheim")
        self.assertLessEqual(schritt, self.a.schritte.index("steamcmd:896660"),
                             "aufgehoben, bevor SteamCMD lief")

    def test_ohne_rueckweg_kein_update(self):
        self.a.sichern_ok = False
        rc = self.m.aktualisieren("valheim", live=True)
        self.assertEqual(rc, 1)
        self.assertNotIn("steamcmd:896660", self.a.schritte)
        self.assertIn("--wartung-aus valheim", self.a.schritte, "Wartung faellt trotzdem")

    def test_mod_update_hebt_kein_programm_auf(self):
        m = load(tempfile.mkdtemp(), REGISTRY_MODS)
        a = Attrappe(m)
        m.update_workshop_mods = lambda mm, trocken: (True, "ok")
        m.mod_stand = lambda mm: {}
        m.aktualisieren("terraria", live=True, mods=True)
        self.assertEqual(a.gesichert, [])

    def test_einspielen_von_hand_hebt_den_halt_auf(self):
        self.m.halten_setzen("valheim", "alt")
        self.m.aktualisieren("valheim", live=True)
        self.assertIsNone(self.m.gehalten("valheim"))


class StaendeAufDerPlatte(unittest.TestCase):
    """Echtes Sichern und Zurueckspielen mit rsync in Wegwerf-Verzeichnissen."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)
        self.basis = os.path.join(self.tmp, "factorio")
        self.g = {"name": "factorio", "update": {"kind": "factorio", "user": "nobody",
                                                 "dir": self.basis}}
        self._schreiben("bin/x64/factorio", "programm-alt")
        self._schreiben("data/base/info.json", '{"version": "2.1.24"}')
        self._schreiben("data/server-settings.json", "EINSTELLUNGEN")
        self._schreiben("data/server-settings.example.json", "beispiel-alt")
        self._schreiben("mods/mod-list.json", "liste-alt")
        self._schreiben("mods/mod-fetch.env", "TOKEN")
        self._schreiben("saves/greenleaf-se.zip", "WELT")
        echt = self.m.lauf
        # chown auf 'nobody' gelingt als normaler Nutzer nicht und ist hier nicht Gegenstand.
        self.m.lauf = lambda cmd, **kw: (0, "") if cmd[0] == "chown" else echt(cmd, **kw)

    def _schreiben(self, rel, inhalt):
        p = os.path.join(self.basis, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(inhalt)

    def _lesen(self, rel):
        with open(os.path.join(self.basis, rel)) as f:
            return f.read()

    def test_sichern_nimmt_programm_aber_weder_welt_noch_token(self):
        ok, meldung = self.m.stand_sichern(self.g, "2.1.24", "vor-einspielen/factorio/a.tar.gz")
        self.assertTrue(ok, meldung)
        prog = os.path.join(self.m.STAENDE_DIR, "factorio", "2.1.24", "programm")
        self.assertTrue(os.path.isfile(os.path.join(prog, "bin", "x64", "factorio")))
        self.assertFalse(os.path.exists(os.path.join(prog, "saves")), "Welt gehoert nicht dazu")
        self.assertFalse(os.path.exists(os.path.join(prog, "mods", "mod-fetch.env")),
                         "kein Zugangsschluessel in der Kopie")
        self.assertEqual(self.m.staende("factorio")[0]["snapshot"], "vor-einspielen/factorio/a.tar.gz")

    def test_gescheiterter_schnappschuss_loescht_den_alten_vermerk(self):
        """Restfund 072169bc: ein zweites Sichern ohne Schnappschuss liess den alten
        Vermerk stehen, --mit-welt spielte dann eine Welt von frueher ein."""
        self.m.stand_sichern(self.g, "2.1.24", "vor-einspielen/factorio/a.tar.gz")
        self.m.stand_sichern(self.g, "2.1.24", None)
        s = self.m.staende("factorio")[0]
        self.assertIsNone(s.get("snapshot"))
        self.assertEqual(s.get("snapshot_frueher"), "vor-einspielen/factorio/a.tar.gz")

    def test_zurueckspielen_schuetzt_einstellungen_welt_und_token(self):
        self.m.stand_sichern(self.g, "2.1.24")
        # Update simulieren: neues Programm, neue Datei, geaenderte Einstellungen.
        self._schreiben("bin/x64/factorio", "programm-neu")
        self._schreiben("data/recycler/info.json", "{}")
        self._schreiben("data/server-settings.json", "EINSTELLUNGEN-GEAENDERT")
        self._schreiben("data/server-settings.example.json", "beispiel-neu")
        self._schreiben("mods/mod-list.json", "liste-neu")
        self._schreiben("saves/greenleaf-se.zip", "WELT-WEITERGESPIELT")
        ok, meldung = self.m.stand_zurueckspielen(self.g, "2.1.24")
        self.assertTrue(ok, meldung)
        self.assertEqual(self._lesen("bin/x64/factorio"), "programm-alt")
        self.assertFalse(os.path.exists(os.path.join(self.basis, "data", "recycler")),
                         "Dateien der neueren Version muessen weg")
        self.assertEqual(self._lesen("data/server-settings.example.json"), "beispiel-alt")
        self.assertEqual(self._lesen("data/server-settings.json"), "EINSTELLUNGEN-GEAENDERT")
        self.assertEqual(self._lesen("mods/mod-list.json"), "liste-alt")
        self.assertEqual(self._lesen("mods/mod-fetch.env"), "TOKEN")
        self.assertEqual(self._lesen("saves/greenleaf-se.zip"), "WELT-WEITERGESPIELT")

    def _alt_machen(self, stand, tag):
        meta = os.path.join(self.m.STAENDE_DIR, "factorio", stand, "meta.json")
        with open(meta) as f:
            d = json.load(f)
        d["gesichert"] = "2026-11-%02dT00:00:00" % tag
        with open(meta, "w") as f:
            json.dump(d, f)

    def test_nur_die_neuesten_bleiben_aber_das_ziel_wird_geschont(self):
        for i, stand in enumerate(["a", "b", "c"]):
            self.m.stand_sichern(self.g, stand)
            self._alt_machen(stand, 10 + i)
        # --zurueck auf a hebt vorher den installierten Stand d auf: a ist der aelteste.
        self.m.stand_sichern(self.g, "d", schonen=("a",))
        uebrig = sorted(s["stand"] for s in self.m.staende("factorio"))
        self.assertEqual(uebrig, ["a", "b", "c", "d"],
                         "Ziel von --zurueck darf nicht weggeraeumt werden")
        # Ohne Schonung gilt wieder: die neuesten drei.
        self._alt_machen("d", 13)
        self.m.stand_sichern(self.g, "e")
        self.assertEqual(sorted(s["stand"] for s in self.m.staende("factorio")), ["c", "d", "e"])


class Zurueckdrehen(unittest.TestCase):
    """--zurueck: dieselben Schutzschritte wie das Einspielen, und nichts darf halb passieren."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)
        self.a = Attrappe(self.m)
        self.a.stand = ["neu"]
        self.m.staende = lambda name: [{"stand": "neu"}, {"stand": "alt", "snapshot": "vor-einspielen/valheim/w-1.tar.gz"}]
        self.getauscht = []
        self.m.stand_zurueckspielen = lambda g, stand: (self.getauscht.append((stand, len(self.a.schritte))) or (True, "ok"))
        self.liste = "vor-einspielen/valheim/w-1.tar.gz"
        echt = self.a.m.arbiter

        def arbiter(*args, live=False):
            if args[0] == "--list-snapshots":
                return 0, '{"snapshots": [{"file": "%s"}]}' % self.liste
            if args[0] == "--snapshot":
                echt(*args, live=live)
                return 0, "[snapshot:valheim] vor-einspielen/valheim/w-2.tar.gz ok (1M)"
            return echt(*args, live=live)

        self.m.arbiter = arbiter

    def test_ohne_ziel_der_juengste_nicht_installierte(self):
        self.assertEqual(self.m.zurueck("valheim", None, False, live=True), 0)
        self.assertEqual(self.getauscht[0][0], "alt")
        self.assertEqual(self.m.gehalten("valheim"), "alt", "der Nachtlauf darf nicht sofort wieder hochziehen")

    def test_installierter_stand_wird_vorher_aufgehoben_und_ziel_geschont(self):
        self.m.zurueck("valheim", None, False, live=True)
        name, stand, schritt = self.a.gesichert[0]
        self.assertEqual(stand, "neu")
        self.assertLessEqual(schritt, self.getauscht[0][1], "erst aufheben, dann tauschen")

    def test_wartung_davor_und_danach(self):
        self.m.zurueck("valheim", None, False, live=True)
        s = self.a.schritte
        self.assertTrue(s[0].startswith("--wartung-an valheim"))
        self.assertIn("--wartung-aus valheim", s)

    def test_ohne_mit_welt_bleibt_die_welt(self):
        self.m.zurueck("valheim", None, False, live=True)
        self.assertFalse(any(x.startswith("--restore") for x in self.a.schritte))

    def test_mit_welt_spielt_den_vermerkten_schnappschuss_ein(self):
        self.m.zurueck("valheim", None, True, live=True)
        self.assertIn("--restore valheim vor-einspielen/valheim/w-1.tar.gz --live", self.a.schritte)

    def test_rotierter_schnappschuss_bricht_vor_jeder_aenderung_ab(self):
        self.liste = "vor-einspielen/valheim/anderer.tar.gz"
        self.assertEqual(self.m.zurueck("valheim", None, True, live=True), 1)
        self.assertEqual(self.getauscht, [])
        self.assertEqual(self.a.schritte, [])

    def test_spieler_online_fasst_nichts_an(self):
        self.a.spieler = 3
        self.a.laeuft = True
        self.assertEqual(self.m.zurueck("valheim", None, False, live=True), 4)
        self.assertEqual(self.getauscht, [])

    def test_server_der_nicht_stoppt_wird_nicht_getauscht(self):
        """Restfund 072169bc: die Rueckgabe von --sleep wurde nicht gelesen."""
        self.a.laeuft = True
        vorher = self.m.arbiter

        def arbiter(*args, live=False):
            if args[0] == "--sleep":
                self.a.schritte.append("--sleep gescheitert")
                return 1, "Lock belegt"
            return vorher(*args, live=live)

        self.m.arbiter = arbiter
        self.assertEqual(self.m.zurueck("valheim", None, False, live=True), 1)
        self.assertEqual(self.getauscht, [])
        self.assertEqual(self.a.gesichert, [])
        self.assertIn("--wartung-aus valheim", self.a.schritte, "Wartung faellt auch hier")

    def test_unbekannter_stand(self):
        self.assertEqual(self.m.zurueck("valheim", "gibtsnicht", False, live=True), 1)
        self.assertEqual(self.getauscht, [])

    def test_trockenlauf_fasst_nichts_an(self):
        self.assertEqual(self.m.zurueck("valheim", None, True, live=False), 0)
        self.assertEqual(self.getauscht, [])
        self.assertIsNone(self.m.gehalten("valheim"))


class Nachtlauf(unittest.TestCase):
    """--auto: nur was hinterherliegt, nur Patches, nichts Gehaltenes, nie bei Spielern."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load(self.tmp)
        self.aufgerufen = []
        self.rc = {}

        def aktualisieren(name, live, probestart=True, mods=False):
            self.aufgerufen.append((name, mods))
            return self.rc.get(name, 0)

        self.m.aktualisieren = aktualisieren

    def _versionen(self, spiele, alter_s=60):
        stand = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - alter_s))
        with open(self.m.VERSIONEN_FILE, "w") as f:
            json.dump({"stand": stand, "spiele": spiele}, f)

    def _bericht(self):
        with open(self.m.AUTO_ERGEBNIS) as f:
            return {(e["spiel"], e["art"]): e for e in json.load(f)["ergebnisse"]}

    def test_alte_messung_spielt_nichts_ein(self):
        self._versionen({"valheim": {"installiert": "1", "aktuell": "2", "hinterher": True}},
                        alter_s=8 * 3600)
        self.assertEqual(self.m.auto(live=True), 1)
        self.assertEqual(self.aufgerufen, [])

    def test_nur_was_hinterherliegt(self):
        self._versionen({"valheim": {"installiert": "1", "aktuell": "2", "hinterher": True},
                         "zomboid": {"installiert": "5", "aktuell": "5", "hinterher": False}})
        self.assertEqual(self.m.auto(live=True), 0)
        self.assertEqual(self.aufgerufen, [("valheim", False)])
        self.assertEqual(self._bericht()[("valheim", "server")]["status"], "eingespielt")
        with open(self.m.VERSIONEN_FILE) as f:
            self.assertFalse(json.load(f)["spiele"]["valheim"]["hinterher"])

    def test_factorio_patch_ja_serie_nein(self):
        self._versionen({"factorio": {"installiert": "2.1.24", "aktuell": "2.1.25", "hinterher": True}})
        self.m.auto(live=True)
        self.assertEqual(self.aufgerufen, [("factorio", False)])
        self.aufgerufen.clear()
        self._versionen({"factorio": {"installiert": "2.1.25", "aktuell": "2.2.0", "hinterher": True}})
        self.m.auto(live=True)
        self.assertEqual(self.aufgerufen, [], "ein Serienwechsel ist ein Sprung")
        self.assertEqual(self._bericht()[("factorio", "server")]["status"], "sprung")

    def test_gehaltenes_spiel_bleibt_stehen(self):
        self.m.halten_setzen("valheim", "1")
        self._versionen({"valheim": {"installiert": "1", "aktuell": "2", "hinterher": True}})
        self.m.auto(live=True)
        self.assertEqual(self.aufgerufen, [])
        self.assertEqual(self._bericht()[("valheim", "server")]["status"], "gehalten")

    def test_spieler_heisst_naechste_nacht_kein_fehler(self):
        self.rc["valheim"] = 4
        self._versionen({"valheim": {"installiert": "1", "aktuell": "2", "hinterher": True}})
        self.assertEqual(self.m.auto(live=True), 0)
        self.assertEqual(self._bericht()[("valheim", "server")]["status"], "spieler")

    def test_ein_fehler_haelt_die_anderen_nicht_auf(self):
        self.rc["valheim"] = 1
        self._versionen({"valheim": {"installiert": "1", "aktuell": "2", "hinterher": True},
                         "zomboid": {"installiert": "5", "aktuell": "6", "hinterher": True}})
        self.assertEqual(self.m.auto(live=True), 1)
        self.assertEqual([n for n, _ in self.aufgerufen], ["valheim", "zomboid"])

    def test_dayz_ohne_weg_wird_nie_angefasst(self):
        self._versionen({"dayz": {"installiert": "1", "aktuell": "2", "hinterher": True}})
        self.m.auto(live=True)
        self.assertEqual(self.aufgerufen, [])

    def test_workshop_mods_im_nachtlauf(self):
        m = load(tempfile.mkdtemp(), REGISTRY_MODS)
        aufgerufen = []
        m.aktualisieren = lambda n, live, probestart=True, mods=False: aufgerufen.append((n, mods)) or 0
        stand = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(m.VERSIONEN_FILE, "w") as f:
            json.dump({"stand": stand, "spiele": {"terraria": {"mods_hinterher": ["1"]}}}, f)
        m.auto(live=True)
        self.assertEqual(aufgerufen, [("terraria", True)])

    def test_trockenlauf_fasst_nichts_an(self):
        self._versionen({"valheim": {"installiert": "1", "aktuell": "2", "hinterher": True}})
        self.m.auto(live=False)
        self.assertEqual(self.aufgerufen, [])
        self.assertFalse(os.path.exists(self.m.AUTO_ERGEBNIS))


class WegeAlsJson(unittest.TestCase):
    """Die wake-bridge liest daraus, welches Spiel einen Knopf bekommt. Dieselbe Auswahl
    wie --alle, sonst bietet die Seite einen Knopf an, den das Werkzeug ablehnt."""

    def test_automatisch_deckt_sich_mit_der_auswahl(self):
        m = load(tempfile.mkdtemp())
        wege = {w["name"]: w for w in m.wege_json()}
        self.assertEqual(sorted(n for n, w in wege.items() if w["automatisch"]),
                         sorted(m.automatische_spiele()))
        self.assertEqual(wege["dayz"]["hinweis"], "laedt nicht anonym")
        self.assertEqual(wege["ohnefeld"]["weg"], "fehlt")
        self.assertIn("nacht", wege["dayz"])


    def test_nachtlauf_je_spiel(self):
        d = tempfile.mkdtemp()
        m = load(d)
        pfad = os.path.join(d, "auto.json")
        self.assertEqual(m.nachtlauf_je_spiel(pfad), {})          # kein Bericht
        with open(pfad, "w") as f:
            json.dump({"stand": "2026-12-19T04:41:00", "live": False, "ergebnisse": [
                {"spiel": "valheim", "status": "eingespielt"}]}, f)
        self.assertEqual(m.nachtlauf_je_spiel(pfad), {})          # Trockenlauf zaehlt nicht
        with open(pfad, "w") as f:
            json.dump({"stand": "2026-12-19T04:41:00", "live": True, "ergebnisse": [
                {"spiel": "valheim", "art": "server", "status": "eingespielt", "von": "1", "nach": "2"}]}, f)
        n = m.nachtlauf_je_spiel(pfad)
        self.assertEqual(n["valheim"]["stand"], "2026-12-19T04:41:00")
        self.assertEqual(n["valheim"]["ergebnisse"][0]["nach"], "2")
        self.assertNotIn("dayz", n)
        with open(pfad, "w") as f:
            json.dump({"stand": "x", "live": True, "ergebnisse": [
                {"spiel": "*", "status": "fehler", "meldung": "versionen alt"}]}, f)
        n = m.nachtlauf_je_spiel(pfad)
        self.assertEqual(n["dayz"]["ergebnisse"][0]["status"], "fehler")   # gilt fuer jedes Spiel
        with open(pfad, "w") as f:
            f.write("{kaputt")
        self.assertEqual(m.nachtlauf_je_spiel(pfad), {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
