#!/usr/bin/env python3
"""Naechtliche Beitrittsprobe: Protokolle gegen Byte-Beispiele, Ablauf mit gestelltem Arbiter.

Geprueft wird, was still falsch sein kann: ein Platzhalter oder Fremdpaket gilt nie als
Beitritt, ein geweckter Server wird auch nach einem Fehler wieder schlafen gelegt, ein
schon laufender bleibt laufen, und wer spielt, wird nicht gestoert.
"""
import importlib.util, json, os, socket, struct, sys, tempfile, threading, unittest

PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "beitrittsprobe.py")


def lade():
    spec = importlib.util.spec_from_file_location("beitritt_test", PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Protokolle(unittest.TestCase):
    def setUp(self):
        self.m = lade()

    def test_terraria_anfrage(self):
        a = self.m.terraria_anfrage("Terraria279")
        self.assertEqual(a, struct.pack("<H", 15) + b"\x01\x0bTerraria279")

    def test_terraria_antworten(self):
        f = self.m.terraria_antwort_lesen
        self.assertEqual(f(struct.pack("<H", 4) + b"\x03\x00"), 3)
        self.assertEqual(f(struct.pack("<H", 3) + b"\x25"), 37)
        self.assertEqual(f(struct.pack("<H", 20) + b"\x02\x00Wrong version"), 2)
        self.assertIsNone(f(b""))
        self.assertIsNone(f(b"HTTP/1.1 400"))
        self.assertIsNone(f(struct.pack("<H", 5) + b"\x09abc"))

    def test_mc_anfrage_und_antwort(self):
        a = self.m.mc_anfrage("1.2.3.4", 25565)
        n, pos = self.m._varint_lesen(a, 0)
        self.assertEqual(a[pos], 0)                     # Handshake-Paket
        self.assertTrue(a.endswith(b"\x01\x00"))        # Status-Anfrage
        js = json.dumps({"version": {"name": "Velocity 3.4", "protocol": 774}}).encode()
        rumpf = self.m._varint(0) + self.m._varint(len(js)) + js
        antwort = self.m._varint(len(rumpf)) + rumpf
        self.assertEqual(self.m.mc_antwort_lesen(antwort)["version"]["name"], "Velocity 3.4")
        self.assertIsNone(self.m.mc_antwort_lesen(antwort[:6]))
        self.assertIsNone(self.m.mc_antwort_lesen(b"\x05\x01\x00"))

    def test_terraria_gegen_echten_socket(self):
        srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
        port = srv.getsockname()[1]
        empfangen = []

        def antworten():
            c, _ = srv.accept()
            empfangen.append(c.recv(64))
            c.sendall(struct.pack("<H", 4) + b"\x03\x00")
            c.close()
        t = threading.Thread(target=antworten); t.start()
        ok, text = self.m.terraria_pruefen("127.0.0.1", port, timeout=3)
        t.join(); srv.close()
        self.assertTrue(ok, text)
        self.assertEqual(empfangen[0][2], 1)

    def test_stufen(self):
        s = self.m.stufe
        self.assertEqual(s({"probe": {"type": "tcp-conn"}}), "beitritt")
        self.assertEqual(s({"probe": {"type": "a2s"}}), "abfrage")
        self.assertEqual(s({"probe": {"type": "rcon-cli"}}), "abfrage")
        self.assertEqual(s({"probe": {"type": "rcon"}}), "lokal")
        self.assertEqual(s({"probe": {"type": "cmd"}}), "lokal")


class GestellterArbiter:
    def __init__(self, zustaende, wake_rc=0, wake_out=""):
        self.zustaende = list(zustaende)
        self.aufrufe = []
        self.schlafen = []
        self.wake_rc, self.wake_out = wake_rc, wake_out
        self.fest = {}

    def zustand(self, name):
        return self.zustaende.pop(0) if len(self.zustaende) > 1 else self.zustaende[0]

    def arbiter(self, *args, live=False):
        self.aufrufe.append(args)
        return self.wake_rc, self.wake_out

    def schlafen_wenn_leer(self, name):
        self.schlafen.append(name)
        return True

    def aktive_welt(self, name):
        return "w1"

    def festgelegte(self, name):
        return self.fest


class GestellterVerlauf:
    def __init__(self, vorher=None, fehler=False):
        self.vorher = {"w1": "fp-vor"} if vorher is None else vorher
        self.fehler = fehler
        self.reihe = []
        self.nachher_mit = None

    def probe_vorher(self, g):
        self.reihe.append("vorher")
        if self.fehler:
            raise OSError("zustand.json unlesbar")
        return self.vorher

    def probe_nachher(self, g, vorher):
        self.reihe.append("nachher")
        self.nachher_mit = vorher
        return list(vorher)


class Ablauf(unittest.TestCase):
    def setUp(self):
        self.m = lade()
        self.tmp = tempfile.TemporaryDirectory()
        self.m.LAEUFT = os.path.join(self.tmp.name, "laeuft")
        self.g = {"name": "valheim", "probe": {"type": "a2s", "port": 2457}}
        self.handshake = (True, "A2S 0 Spieler")
        self.m.handshake = lambda arb, g, adresse=None: self.handshake

    def tearDown(self):
        self.tmp.cleanup()

    def lauf(self, sa, live=True, wartung=()):
        return self.m.ein_spiel(None, sa, self.g, set(wartung), live, warten_s=60, schlaf=lambda s: None)

    def test_geweckt_und_wieder_schlafen(self):
        sa = GestellterArbiter([{"service_active": False}, {"service_active": True},
                                {"service_active": True, "reachable": True}])
        e = self.lauf(sa)
        self.assertEqual(e["ergebnis"], "ok")
        self.assertEqual(sa.aufrufe[0][:2], ("--wake", "valheim"))
        self.assertEqual(sa.schlafen, ["valheim"])
        self.assertFalse(os.path.exists(self.m.LAEUFT))

    def test_fehler_legt_trotzdem_schlafen(self):
        self.handshake = (False, "keine A2S-Antwort")
        sa = GestellterArbiter([{"service_active": False}, {"service_active": True, "reachable": True}])
        e = self.lauf(sa)
        self.assertEqual(e["ergebnis"], "fehler")
        self.assertEqual(sa.schlafen, ["valheim"])

    def test_spaete_antwort_zaehlt(self):
        antworten = [(False, "TimeoutError"), (True, "Antwort 3 (platz)")]
        self.m.handshake = lambda arb, g, adresse=None: antworten.pop(0)
        sa = GestellterArbiter([{"service_active": True, "reachable": True, "players": 0}])
        e = self.lauf(sa)
        self.assertEqual(e["ergebnis"], "ok")
        self.assertIn("Versuch 2", e["grund"])

    def test_dreimal_schweigen_ist_fehler(self):
        aufrufe = []
        self.m.handshake = lambda arb, g, adresse=None: (aufrufe.append(1), (False, "TimeoutError"))[1]
        sa = GestellterArbiter([{"service_active": False}, {"service_active": True, "reachable": True}])
        e = self.lauf(sa)
        self.assertEqual((e["ergebnis"], len(aufrufe)), ("fehler", 3))
        self.assertEqual(sa.schlafen, ["valheim"])

    def test_nie_erreichbar(self):
        sa = GestellterArbiter([{"service_active": False}, {"service_active": True}])
        e = self.m.ein_spiel(None, sa, self.g, set(), True, warten_s=0, schlaf=lambda s: None)
        self.assertEqual(e["ergebnis"], "fehler")
        self.assertIn("nicht erreichbar", e["grund"])
        self.assertEqual(sa.schlafen, ["valheim"])

    def test_laufender_bleibt_laufen(self):
        sa = GestellterArbiter([{"service_active": True, "reachable": True, "players": 0}])
        e = self.lauf(sa)
        self.assertEqual(e["ergebnis"], "ok")
        self.assertEqual(sa.aufrufe, [])
        self.assertEqual(sa.schlafen, [])

    def test_wer_spielt_wird_nicht_gestoert(self):
        sa = GestellterArbiter([{"service_active": True, "reachable": True, "players": 2}])
        e = self.lauf(sa)
        self.assertEqual(e["ergebnis"], "uebersprungen")
        self.assertEqual(sa.aufrufe, [])

    def test_wartung_und_festlegung(self):
        sa = GestellterArbiter([{"service_active": False}])
        self.assertEqual(self.lauf(sa, wartung=["valheim"])["grund"], "Wartung")
        sa.fest = {"w1": "0.219"}
        self.assertIn("festgelegt", self.lauf(sa)["grund"])
        self.assertEqual(sa.aufrufe, [])

    def test_ohne_live_nichts_wecken(self):
        sa = GestellterArbiter([{"service_active": False}])
        e = self.lauf(sa, live=False)
        self.assertEqual(e["ergebnis"], "uebersprungen")
        self.assertEqual(sa.aufrufe, [])

    def test_speicher_knapp_ist_kein_fehler(self):
        sa = GestellterArbiter([{"service_active": False}], wake_rc=1,
                               wake_out="abgelehnt: zu wenig freier Speicher (RAM)")
        e = self.lauf(sa)
        self.assertEqual(e["ergebnis"], "uebersprungen")
        sa2 = GestellterArbiter([{"service_active": False}], wake_rc=1, wake_out="Unit fehlt")
        self.assertEqual(self.lauf(sa2)["ergebnis"], "fehler")

    def test_klammer_um_das_wecken(self):
        v = GestellterVerlauf()
        sa = GestellterArbiter([{"service_active": False}, {"service_active": True, "reachable": True}])
        e = self.m.ein_spiel(None, sa, self.g, set(), True, warten_s=60, schlaf=lambda s: None, verlauf=v)
        self.assertEqual(v.reihe, ["vorher", "nachher"])
        self.assertEqual(v.nachher_mit, {"w1": "fp-vor"})
        self.assertEqual(e["ohne_stand"], ["w1"])
        self.assertEqual(e["ergebnis"], "ok")

    def test_klammer_nicht_bei_laufendem_server(self):
        v = GestellterVerlauf()
        sa = GestellterArbiter([{"service_active": True, "reachable": True, "players": 0}])
        self.m.ein_spiel(None, sa, self.g, set(), True, warten_s=60, schlaf=lambda s: None, verlauf=v)
        self.assertEqual(v.reihe, [])

    def test_klammer_nicht_wenn_jemand_spielt(self):
        v = GestellterVerlauf()
        sa = GestellterArbiter([{"service_active": False}, {"service_active": True, "reachable": True}])
        sa.schlafen_wenn_leer = lambda name: False      # inzwischen ist jemand drauf
        e = self.m.ein_spiel(None, sa, self.g, set(), True, warten_s=60, schlaf=lambda s: None, verlauf=v)
        self.assertEqual(v.reihe, ["vorher"])
        self.assertNotIn("ohne_stand", e)

    def test_klammer_ohne_aktuellen_verlauf(self):
        v = GestellterVerlauf(vorher={})                  # kalter Stand steht noch aus
        sa = GestellterArbiter([{"service_active": False}, {"service_active": True, "reachable": True}])
        self.m.ein_spiel(None, sa, self.g, set(), True, warten_s=60, schlaf=lambda s: None, verlauf=v)
        self.assertEqual(v.reihe, ["vorher"])

    def test_klammer_fehler_kippt_die_probe_nicht(self):
        v = GestellterVerlauf(fehler=True)
        sa = GestellterArbiter([{"service_active": False}, {"service_active": True, "reachable": True}])
        e = self.m.ein_spiel(None, sa, self.g, set(), True, warten_s=60, schlaf=lambda s: None, verlauf=v)
        self.assertEqual(e["ergebnis"], "ok")
        self.assertEqual(sa.schlafen, ["valheim"])
        self.assertFalse(os.path.exists(self.m.LAEUFT))

    def test_prom(self):
        t = self.m.prom_text({"a": {"ergebnis": "ok", "stufe": "beitritt"},
                              "b": {"ergebnis": "fehler", "stufe": "abfrage"},
                              "c": {"ergebnis": "uebersprungen", "stufe": "lokal"}}, 123)
        self.assertIn('spiel_beitrittsprobe_ok{spiel="a",stufe="beitritt"} 1', t)
        self.assertIn('spiel_beitrittsprobe_ok{spiel="b",stufe="abfrage"} 0', t)
        self.assertNotIn('spiel="c"', t)
        self.assertIn("spiel_beitrittsprobe_zeitstempel 123", t)


class StatusFeld(unittest.TestCase):
    def test_arbiter_liest_ergebnis_und_markierung(self):
        sys.argv = ["arbiter.py"]
        spec = importlib.util.spec_from_file_location(
            "arb_beitritt_status", os.path.join(os.path.dirname(PY), "arbiter.py"))
        arb = importlib.util.module_from_spec(spec); spec.loader.exec_module(arb)
        with tempfile.TemporaryDirectory() as d:
            arb.BEITRITT_ERGEBNIS = os.path.join(d, "e.json")
            arb.BEITRITT_LAEUFT = os.path.join(d, "l.json")
            self.assertEqual(arb._beitrittsprobe(jetzt=1000), {})
            json.dump({"zeit": 900, "spiele": {"valheim": {"ergebnis": "ok"}}}, open(arb.BEITRITT_ERGEBNIS, "w"))
            json.dump({"spiel": "terraria", "seit": 990}, open(arb.BEITRITT_LAEUFT, "w"))
            e = arb._beitrittsprobe(jetzt=1000)
            self.assertEqual(e["spiele"]["valheim"]["ergebnis"], "ok")
            self.assertEqual(e["laeuft"], "terraria")
            self.assertNotIn("laeuft", arb._beitrittsprobe(jetzt=990 + 1801))


if __name__ == "__main__":
    unittest.main()
