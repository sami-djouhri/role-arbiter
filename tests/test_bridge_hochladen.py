#!/usr/bin/env python3
"""wake-bridge /upload/<game>: Annahme, Grenzen, Aufraeumen.

Echte Bridge gegen einen Stellvertreter-Arbiter, der meldet, was er bekommt, und ob die
Datei da ist. Was IM Archiv steht, prueft der Arbiter (test_hochladen.py), nicht die Bridge.
"""
import json, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error

_WARTE = time.sleep
BRIDGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "wake-bridge.py")

STUB = r'''#!/usr/bin/env python3
import json, os, sys
if "--list-games" in sys.argv:
    print(json.dumps([{"name": "tg"}])); sys.exit(0)
i = sys.argv.index("--upload-import")
pfad = sys.argv[i + 2]
print("ARGS " + " ".join(sys.argv[1:]))
print(json.dumps({"file": "hochgeladen/tg/greenleaf-20261213-000000.tar.gz", "pfad": pfad,
                  "groesse": os.path.getsize(pfad), "inhalt": open(pfad, "rb").read(8).decode("latin-1")}))
sys.exit(0)
'''


def freier_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class BridgeHochladen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        stub = os.path.join(cls.tmp, "arbiter.py")
        with open(stub, "w") as f: f.write(STUB)
        with open(os.path.join(cls.tmp, "wake.token"), "w") as f: f.write("admintok")
        with open(os.path.join(cls.tmp, "wake.owner.token"), "w") as f: f.write("ownertok")
        cls.eingang = os.path.join(cls.tmp, "eingang")
        cls.port = freier_port()
        env = dict(os.environ, ARBITER=stub, WAKE_PORT=str(cls.port), WAKE_BIND="127.0.0.1",
                   UPLOAD_DIR=cls.eingang, UPLOAD_MAX_MB="1")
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

    def post(self, pfad, daten, token="admintok", laenge=None):
        conn = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        kopf = "POST %s HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer %s\r\nX-Wer: anna\r\n" % (pfad, token)
        if laenge is not False:
            kopf += "Content-Length: %d\r\n" % (len(daten) if laenge is None else laenge)
        conn.sendall((kopf + "\r\n").encode() + daten)
        antwort = b""
        while True:
            try:
                stueck = conn.recv(65536)
            except socket.timeout:
                break
            if not stueck:
                break
            antwort += stueck
        conn.close()
        status = int(antwort.split(b" ", 2)[1])
        rumpf = antwort.split(b"\r\n\r\n", 1)[1]
        return status, json.loads(rumpf or b"{}")

    def test_ohne_token(self):
        self.assertEqual(self.post("/upload/tg", b"x", token="falsch")[0], 401)

    def test_ohne_laenge(self):
        self.assertEqual(self.post("/upload/tg", b"", laenge=False)[0], 411)

    def test_zu_gross_wird_nicht_gelesen(self):
        self.assertEqual(self.post("/upload/tg", b"x", laenge=2 * 1024 * 1024)[0], 413)

    def test_unbekanntes_spiel_und_welt(self):
        self.assertEqual(self.post("/upload/gibtsnicht", b"x")[0], 400)
        self.assertEqual(self.post("/upload/tg?world=../etc", b"x")[0], 400)

    def test_annahme_und_aufraeumen(self):
        code, a = self.post("/upload/tg?world=greenleaf", b"\x1f\x8bINHALT")
        self.assertEqual(code, 200, a)
        self.assertEqual(a["rc"], 0)
        self.assertEqual(a["groesse"], 8)
        self.assertEqual(a["inhalt"][2:], "INHALT")
        self.assertTrue(a["pfad"].startswith(self.eingang + "/"))
        self.assertIn("--world greenleaf", " ".join(a["log"]))
        self.assertIn("--wer anna", " ".join(a["log"]))
        self.assertNotIn("--owner", " ".join(a["log"]))
        self.assertFalse(os.path.exists(a["pfad"]), "Eingang wurde nicht geleert")
        self.assertEqual(os.stat(self.eingang).st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main()
