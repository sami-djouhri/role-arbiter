#!/usr/bin/env python3
"""wake-bridge: Autosave-Verlauf im Dashboard (GET /verlauf/<game>, POST /verlauf/<game>/zurueck).

Startet die echte Bridge gegen Stellvertreter fuer Arbiter, spiel-aktualisieren und
spielstand-verlauf. Geprueft wird, was still falsch sein kann: dass nur ein vorhandener Stand
eingespielt wird, dass der Rollback immer --laufend und --live bekommt (sonst liefe nur ein
Trockenlauf und das Dashboard meldete trotzdem Erfolg), dass --nur-charaktere nur auf
ausdruecklichen Wunsch dazukommt und dass ein zweiter Klick keinen zweiten Rollback startet.
"""
import json, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error

_WARTE = time.sleep

BRIDGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "wake-bridge.py")

ARBITER = r'''#!/usr/bin/env python3
import json, sys
if "--list-games" in sys.argv:
    print(json.dumps([{"name": "tg"}, {"name": "tl"}])); sys.exit(0)
'''

WERKZEUG = r'''#!/usr/bin/env python3
import json, sys
if "--json" in sys.argv:
    print(json.dumps([{"name": "tg", "automatisch": False, "hinweis": ""},
                      {"name": "tl", "automatisch": False, "hinweis": ""}])); sys.exit(0)
'''

VERLAUF = r'''#!/usr/bin/env python3
import json, sys, time
a = sys.argv[1:]
if a[0] == "--liste":
    st = [{"id": "aaaa1111", "voll": "aaaa1111" + "0" * 56, "zeit": "2026-12-23T10:20:00+01:00",
           "spiel": a[1], "welt": "greenleaf", "art": "live", "luecke": "4"},
          {"id": "bbbb2222", "voll": "bbbb2222" + "0" * 56, "zeit": "2026-12-23T09:00:00+01:00",
           "spiel": a[1], "welt": "zweite", "art": "kalt", "luecke": None}]
    if "--welt" in a:
        st = [s for s in st if s["welt"] == a[a.index("--welt") + 1]]
    print(json.dumps({"spiel": a[1], "staende": st, "hinweis": "x"})); sys.exit(0)
print("ARGS " + " ".join(a), flush=True)
if a[1] == "tl":
    time.sleep(3)
'''


def freier_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class BridgeVerlauf(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        for name, inhalt in (("arbiter.py", ARBITER), ("werkzeug.py", WERKZEUG),
                             ("verlauf.py", VERLAUF)):
            pfad = os.path.join(cls.tmp, name)
            with open(pfad, "w") as f: f.write(inhalt)
            os.chmod(pfad, 0o755)
        with open(os.path.join(cls.tmp, "wake.token"), "w") as f: f.write("admintok")
        with open(os.path.join(cls.tmp, "wake.owner.token"), "w") as f: f.write("ownertok")
        cls.port = freier_port()
        env = dict(os.environ, ARBITER=os.path.join(cls.tmp, "arbiter.py"),
                   WAKE_PORT=str(cls.port), WAKE_BIND="127.0.0.1",
                   UPDATE_TOOL=os.path.join(cls.tmp, "werkzeug.py"),
                   UPDATE_STATE_DIR=os.path.join(cls.tmp, "lauf"),
                   VERLAUF_BIN=os.path.join(cls.tmp, "verlauf.py"),
                   ROLLBACK_STATE_DIR=os.path.join(cls.tmp, "rollback"),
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

    def post(self, pfad, token, body=None, wer=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, pfad), method="POST",
                                     data=json.dumps(body or {}).encode())
        req.add_header("Authorization", "Bearer " + token)
        if wer: req.add_header("X-Wer", wer)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def get(self, pfad):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.port, pfad), timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def warte_auf_ende(self, game, frist_s=10):
        ende = time.monotonic() + frist_s
        while time.monotonic() < ende:
            _, d = self.get("/verlauf/" + game)
            lauf = d.get("rollback")
            if lauf and not lauf["laeuft"]:
                return lauf
            _WARTE(0.2)
        self.fail("Rollback %s endete nicht" % game)

    def test_liste_mit_und_ohne_welt(self):
        code, d = self.get("/verlauf/tg")
        self.assertEqual(code, 200)
        self.assertEqual([s["id"] for s in d["staende"]], ["aaaa1111", "bbbb2222"])
        _, d = self.get("/verlauf/tg?world=zweite")
        self.assertEqual([s["id"] for s in d["staende"]], ["bbbb2222"])

    def test_unbekanntes_spiel_und_falsche_welt(self):
        self.assertEqual(self.get("/verlauf/xx")[0], 400)
        self.assertEqual(self.get("/verlauf/tg?world=A;B")[0], 400)

    def test_ohne_token_401(self):
        self.assertEqual(self.post("/verlauf/tg/zurueck", "falsch", {"stand": "aaaa1111"})[0], 401)

    def test_ungueltiger_oder_fehlender_stand(self):
        self.assertEqual(self.post("/verlauf/tg/zurueck", "admintok", {"stand": "../x"})[0], 400)
        code, a = self.post("/verlauf/tg/zurueck", "admintok", {"stand": "cccc3333"})
        self.assertEqual(code, 409)
        self.assertEqual(a["error"], "Stand liegt nicht vor")

    def test_admin_spielt_zurueck_laufend_und_live(self):
        code, a = self.post("/verlauf/tg/zurueck", "admintok", {"stand": "aaaa1111"}, wer="sami")
        self.assertEqual(code, 202, a)
        lauf = self.warte_auf_ende("tg")
        self.assertEqual(lauf["rc"], 0)
        self.assertEqual(lauf["wer"], "sami")
        self.assertEqual(lauf["stand"], "aaaa1111")
        zeile = " ".join(lauf["log"])
        self.assertIn("--zurueckspielen tg aaaa1111 --laufend --live", zeile)
        self.assertNotIn("--nur-charaktere", zeile)

    def test_nur_charaktere_nur_auf_wunsch(self):
        # Ein Text "ja" ist kein Wunsch: nur echtes true zaehlt.
        code, _ = self.post("/verlauf/tg/zurueck", "admintok",
                            {"stand": "bbbb2222", "nur_charaktere": "ja"})
        self.assertEqual(code, 202)
        self.assertNotIn("--nur-charaktere", " ".join(self.warte_auf_ende("tg")["log"]))
        code, _ = self.post("/verlauf/tg/zurueck", "admintok",
                            {"stand": "bbbb2222", "nur_charaktere": True})
        self.assertEqual(code, 202)
        lauf = self.warte_auf_ende("tg")
        self.assertIn("--nur-charaktere", " ".join(lauf["log"]))
        self.assertIs(lauf["nur_charaktere"], True)

    def test_zweiter_klick_startet_keinen_zweiten_rollback(self):
        code, _ = self.post("/verlauf/tl/zurueck", "admintok", {"stand": "aaaa1111"})
        self.assertEqual(code, 202)
        code, a = self.post("/verlauf/tl/zurueck", "admintok", {"stand": "aaaa1111"})
        self.assertEqual(code, 409)
        self.assertEqual(a["error"], "laeuft bereits")
        self.warte_auf_ende("tl")


if __name__ == "__main__":
    unittest.main()
