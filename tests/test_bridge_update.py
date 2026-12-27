#!/usr/bin/env python3
"""wake-bridge: Updates auf Knopfdruck (POST /update/<game>, GET /updates).

Startet die echte Bridge gegen Stellvertreter fuer Arbiter und spiel-aktualisieren. Geprueft
wird, was still falsch sein kann: wer ein Update ausloesen darf, dass ein Spiel ohne
automatischen Weg keinen Lauf bekommt, dass ein zweiter Klick keinen zweiten Lauf startet,
und ob "veraltet" nach einem gelungenen Update verschwindet, statt bis zur naechsten
Messung des Waechters stehenzubleiben.
"""
import json, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error

_WARTE = time.sleep

BRIDGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "wake-bridge.py")

ARBITER = r'''#!/usr/bin/env python3
import json, sys
if "--list-games" in sys.argv:
    print(json.dumps([{"name": "tg"}, {"name": "tm"}, {"name": "tl"}])); sys.exit(0)
print("ARGS " + " ".join(sys.argv[1:]))
'''

WERKZEUG = r'''#!/usr/bin/env python3
import json, sys, time
if "--json" in sys.argv:
    print(json.dumps([
        {"name": "tg", "weg": "steam", "automatisch": True, "installiert": "2", "hinweis": "",
         "staende": [{"stand": "1"}]},
        {"name": "tm", "weg": "manuell", "automatisch": False, "installiert": None,
         "hinweis": "von Hand"},
        {"name": "tl", "weg": "steam", "automatisch": True, "installiert": "5", "hinweis": ""}]))
    sys.exit(0)
print("lauf " + sys.argv[1] + " " + " ".join(sys.argv[2:]), flush=True)
if sys.argv[1] == "tl":
    time.sleep(3)
'''

VERSIONEN = {"stand": "2026-11-22T04:48:33Z", "spiele": {
    "tg": {"installiert": "1", "aktuell": "2", "hinterher": True},
    "tm": {"installiert": "26.2-134", "aktuell": "26.2-135", "hinterher": True},
    "tl": {"installiert": "5", "aktuell": "6", "hinterher": True, "mods_hinterher": ["42"]},
}}


def freier_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class BridgeUpdate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        for name, inhalt in (("arbiter.py", ARBITER), ("werkzeug.py", WERKZEUG)):
            pfad = os.path.join(cls.tmp, name)
            with open(pfad, "w") as f: f.write(inhalt)
            os.chmod(pfad, 0o755)
        with open(os.path.join(cls.tmp, "wake.token"), "w") as f: f.write("admintok")
        with open(os.path.join(cls.tmp, "wake.owner.token"), "w") as f: f.write("ownertok")
        with open(os.path.join(cls.tmp, "versionen.json"), "w") as f: json.dump(VERSIONEN, f)
        cls.port = freier_port()
        env = dict(os.environ, ARBITER=os.path.join(cls.tmp, "arbiter.py"),
                   WAKE_PORT=str(cls.port), WAKE_BIND="127.0.0.1",
                   UPDATE_TOOL=os.path.join(cls.tmp, "werkzeug.py"),
                   UPDATE_STATE_DIR=os.path.join(cls.tmp, "lauf"),
                   UPDATE_OHNE_SYSTEMD="1")
        cls.proc = subprocess.Popen([sys.executable, BRIDGE], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        frist = time.monotonic() + 15
        while time.monotonic() < frist:
            try:
                socket.create_connection(("127.0.0.1", cls.port), timeout=0.2).close(); break
            except OSError:
                _WARTE(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(5)

    def post(self, pfad, token, wer=None, body=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, pfad), method="POST",
                                     data=json.dumps(body or {}).encode())
        req.add_header("Authorization", "Bearer " + token)
        if wer: req.add_header("X-Wer", wer)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def updates(self):
        with urllib.request.urlopen("http://127.0.0.1:%d/updates" % self.port, timeout=30) as r:
            return {s["name"]: s for s in json.loads(r.read())["spiele"]}

    def warte_auf_ende(self, game, frist_s=10):
        ende = time.monotonic() + frist_s
        while time.monotonic() < ende:
            lauf = self.updates()[game]["update"]
            if lauf and not lauf["laeuft"]:
                return lauf
            _WARTE(0.2)
        self.fail("Lauf %s endete nicht" % game)

    def test_admin_token_darf_kein_update(self):
        code, _ = self.post("/update/tg", "admintok")
        self.assertEqual(code, 403)

    def test_falsches_token_401(self):
        code, _ = self.post("/update/tg", "falsch")
        self.assertEqual(code, 401)

    def test_ohne_automatischen_weg_409_mit_hinweis(self):
        code, a = self.post("/update/tm", "ownertok")
        self.assertEqual(code, 409)
        self.assertEqual(a.get("hinweis"), "von Hand")
        self.assertIsNone(self.updates()["tm"]["update"])

    def test_owner_startet_und_das_ergebnis_steht_in_updates(self):
        code, _ = self.post("/update/tg", "ownertok", wer="sami")
        self.assertEqual(code, 202)
        lauf = self.warte_auf_ende("tg")
        self.assertEqual(lauf["rc"], 0)
        self.assertEqual(lauf["wer"], "sami")
        self.assertIn("lauf tg --live", " ".join(lauf["log"]))

    def test_zweiter_klick_startet_keinen_zweiten_lauf(self):
        code, _ = self.post("/update/tl", "ownertok")
        self.assertEqual(code, 202)
        code, a = self.post("/update/tl", "ownertok")
        self.assertEqual(code, 409)
        self.assertEqual(a.get("error"), "laeuft bereits")
        self.warte_auf_ende("tl")

    def test_veraltet_verschwindet_nach_dem_update(self):
        u = self.updates()
        self.assertIs(u["tg"]["hinterher"], False)   # installiert 2 == gemessen aktuell 2
        self.assertIs(u["tl"]["hinterher"], True)    # unveraendert seit der Messung
        self.assertEqual(u["tl"]["mods_hinterher"], ["42"])
        # Ohne Live-Stand (manueller Weg) zaehlt die Messung des Waechters.
        self.assertEqual(u["tm"]["installiert"], "26.2-134")
        self.assertIs(u["tm"]["hinterher"], True)



class BridgeProgrammstaende(BridgeUpdate):
    """Zurueck, Halt loesen, Welt festlegen und hochziehen: nur der Owner, nur Gueltiges."""

    def test_zurueck_nur_der_owner(self):
        code, _ = self.post("/zurueck/tg", "admintok", body={"stand": "1"})
        self.assertEqual(code, 403)

    def test_zurueck_auf_vorhandenen_stand_laeuft_im_hintergrund(self):
        code, _ = self.post("/zurueck/tg", "ownertok", wer="sami", body={"stand": "1"})
        self.assertEqual(code, 202)
        lauf = self.warte_auf_ende("tg")
        self.assertIn("lauf tg --zurueck 1 --live", " ".join(lauf["log"]))

    def test_zurueck_auf_unbekannten_stand_409(self):
        code, a = self.post("/zurueck/tg", "ownertok", body={"stand": "9"})
        self.assertEqual(code, 409)

    def test_stand_mit_pfad_400(self):
        code, _ = self.post("/zurueck/tg", "ownertok", body={"stand": "../etc"})
        self.assertEqual(code, 400)

    def test_welt_stand_geht_an_den_arbiter(self):
        code, a = self.post("/welt-stand/tg", "ownertok", wer="sami",
                            body={"world": "alt-welt", "stand": "1"})
        self.assertEqual(code, 200)
        self.assertIn("--welt-stand tg alt-welt 1 --wer sami", " ".join(a["log"]))

    def test_welt_hochziehen_ungueltige_welt_400(self):
        code, _ = self.post("/welt-hochziehen/tg", "ownertok", body={"world": "; rm"})
        self.assertEqual(code, 400)

if __name__ == "__main__":
    unittest.main()
