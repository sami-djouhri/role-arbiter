#!/usr/bin/env python3
"""Hochgeladene Spielstaende (cmd_upload_import): pruefen, neu packen, ueber restore einspielen.

Zwei Zusagen, beide sicherheitsrelevant:
  1. Was aus einem Upload entsteht, kann beim Einspielen (root, tar xzf) nur Dateien
     unter dem Spielverzeichnis schreiben: kein Link, kein `..`, kein absoluter Pfad.
  2. Ein Upload bringt nie Konfiguration mit (Zugangsdaten), nur Dateien aus der
     Positivliste `upload.dateien`. Die heruntergeladenen Archive tragen genau diese
     Konfiguration mit GELEERTEN Passwoertern.
Laeuft ohne Wirt: echte Archive in einem Wegwerf-Verzeichnis.
"""
import importlib.util, io, json, os, sys, tarfile, tempfile, unittest, zipfile
from contextlib import redirect_stdout

ARBITER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arbiter", "arbiter.py")
REGISTRY = os.path.join(os.path.dirname(ARBITER_PY), "games.gamehost.json")

WLD = b"\x17\x01\x00\x00relogic\x02" + b"w" * 200


def lade():
    tmp = tempfile.mkdtemp()
    sys.argv = ["arbiter.py"]
    spec = importlib.util.spec_from_file_location("arb_hochladen_test", ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE = tmp
    m.GS_DIR = os.path.join(tmp, "gs")
    m.MANUAL_DIR = os.path.join(m.GS_DIR, "manual")
    m.WORLDS_FILE = os.path.join(tmp, "worlds.json")
    m.STATE_FILE = os.path.join(tmp, "state.json")
    m.LOG = []
    m.audit = lambda msg: m.LOG.append(msg)
    ort = os.path.join(tmp, "spiel")
    os.makedirs(os.path.join(ort, "Worlds"))
    m.SPIELORT = ort
    m.GAMES = [{"name": "tg", "kind": "systemd", "service": "tg-server", "multi_world": True,
                "save": {"parent": ort, "world_items": ["Worlds/{W}.*", "serverconfig-{w}.txt"], "items": []},
                "upload": {"dateien": ["Worlds/{W}.wld", "Worlds/{W}.twld"], "pflicht": ["Worlds/{W}.wld"],
                           "max_mb": 1}},
               {"name": "zb", "kind": "systemd", "service": "zb-server", "multi_world": True,
                "save": {"parent": ort, "world_items": ["Saves/{w}*", "db/{w}.db"], "items": []},
                "upload": {"dateien": ["Saves/{w}/**"], "pflicht": ["Saves/{w}/map_meta.bin"]}},
               {"name": "fa", "kind": "systemd", "service": "fa-server", "multi_world": True,
                "save": {"parent": ort, "world_items": ["saves/{w}.zip"], "items": []},
                "upload": {"dateien": ["saves/{w}.zip"], "pflicht": ["saves/{w}.zip"]}},
               {"name": "ohne", "kind": "systemd", "service": "o", "multi_world": True,
                "save": {"parent": ort, "world_items": ["{W}"], "items": []}}]
    m.save_worlds({n: {"active": "greenleaf", "worlds": [{"id": "greenleaf", "label": "G"}, {"id": "herbst", "label": "H"}]}
                   for n in ("tg", "zb", "fa", "ohne")})
    return m, tmp


def tgz(pfad, eintraege):
    """eintraege: Liste (name, bytes) oder (name, TarInfo-Anpassung)."""
    with tarfile.open(pfad, "w:gz") as t:
        for name, inhalt in eintraege:
            if callable(inhalt):
                ti = tarfile.TarInfo(name); inhalt(ti); t.addfile(ti)
            elif inhalt is None:
                ti = tarfile.TarInfo(name); ti.type = tarfile.DIRTYPE; t.addfile(ti)
            else:
                ti = tarfile.TarInfo(name); ti.size = len(inhalt); t.addfile(ti, io.BytesIO(inhalt))
    return pfad


def importiere(m, spiel, archiv, welt="greenleaf", owner=False):
    out = io.StringIO()
    with redirect_stdout(out):
        rc = m.cmd_upload_import(spiel, archiv, world=welt, owner=owner)
    return rc, json.loads(out.getvalue().strip().splitlines()[-1])


def inhalt(m, rel):
    with tarfile.open(os.path.join(m.GS_DIR, rel)) as t:
        return {x.name: x for x in t.getmembers()}


class Annehmen(unittest.TestCase):
    def setUp(self):
        self.m, self.tmp = lade()

    def test_heruntergeladenes_archiv_ohne_konfiguration(self):
        """Der Normalfall: das Archiv von der Clan-Seite, mit geleertem Passwort in der
        serverconfig. Die Welt kommt an, die Konfiguration nicht."""
        a = tgz(os.path.join(self.tmp, "a.tar.gz"), [
            ("Worlds/Greenleaf.wld", WLD), ("Worlds/Greenleaf.twld", b"\x1f\x8b" + b"t" * 30),
            ("Worlds/Greenleaf.wld.bak", WLD), ("serverconfig-greenleaf.txt", b"password=\n")])
        rc, aus = importiere(self.m, "tg", a)
        self.assertEqual(rc, 0, aus)
        self.assertEqual(set(inhalt(self.m, aus["file"])), {"Worlds/Greenleaf.wld", "Worlds/Greenleaf.twld"})
        self.assertEqual(aus["verworfen_zahl"], 2)
        self.assertTrue(aus["file"].startswith("hochgeladen/tg/greenleaf-"))

    def test_neu_gepackt_mit_sauberen_rechten(self):
        def boese(ti):
            ti.size = 0
        a = tgz(os.path.join(self.tmp, "a.tar.gz"), [("./Worlds/Greenleaf.wld", WLD)])
        rc, aus = importiere(self.m, "tg", a)
        self.assertEqual(rc, 0, aus)
        e = inhalt(self.m, aus["file"])["Worlds/Greenleaf.wld"]
        self.assertEqual((e.mode, e.uid, e.gid), (0o644, 0, 0))

    def test_zip_geht_auch(self):
        z = os.path.join(self.tmp, "a.zip")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("Worlds/Greenleaf.wld", WLD)
        rc, aus = importiere(self.m, "tg", z)
        self.assertEqual(rc, 0, aus)

    def test_zomboid_ordner_ohne_kontodatenbank(self):
        a = tgz(os.path.join(self.tmp, "z.tar.gz"), [
            ("Saves/greenleaf", None), ("Saves/greenleaf/map", None),
            ("Saves/greenleaf/map_meta.bin", b"m"), ("Saves/greenleaf/map/1_1.bin", b"c"),
            ("db/greenleaf.db", b"konten")])
        rc, aus = importiere(self.m, "zb", a)
        self.assertEqual(rc, 0, aus)
        namen = set(inhalt(self.m, aus["file"]))
        self.assertIn("Saves/greenleaf/map/1_1.bin", namen)
        self.assertNotIn("db/greenleaf.db", namen)

    def test_factorio_speicherstand_wird_geprueft(self):
        save = io.BytesIO()
        with zipfile.ZipFile(save, "w") as f:
            f.writestr("greenleaf/level.dat0", b"x")
        a = tgz(os.path.join(self.tmp, "f.tar.gz"), [("saves/greenleaf.zip", save.getvalue())])
        self.assertEqual(importiere(self.m, "fa", a)[0], 0)
        a = tgz(os.path.join(self.tmp, "f2.tar.gz"), [("saves/greenleaf.zip", b"PK\x03\x04kaputt")])
        rc, aus = importiere(self.m, "fa", a)
        self.assertEqual(rc, self.m.RC_UNGUELTIG, aus)

    def test_eingespielt_ueber_restore(self):
        """Der ganze Weg: hochladen, dann cmd_restore auf die neue Datei."""
        a = tgz(os.path.join(self.tmp, "a.tar.gz"), [("Worlds/Greenleaf.wld", WLD + b"NEU")])
        rc, aus = importiere(self.m, "tg", a)
        self.assertEqual(rc, 0, aus)
        self.m._game_running = lambda n: False
        self.m.game_reserved = lambda st, n: False
        self.m.cmd_snapshot = lambda *a, **k: 0
        self.assertEqual(self.m.cmd_restore({}, "tg", aus["file"]), 0, self.m.LOG)
        with open(os.path.join(self.m.SPIELORT, "Worlds", "Greenleaf.wld"), "rb") as f:
            self.assertTrue(f.read().endswith(b"NEU"))

    def test_defekte_gzip_pruefsumme_vor_stopp_abgelehnt(self):
        a = tgz(os.path.join(self.tmp, "a.tar.gz"), [("Worlds/Greenleaf.wld", WLD)])
        with open(a, "r+b") as f:
            f.seek(-8, os.SEEK_END)
            wert = f.read(1)[0]
            f.seek(-8, os.SEEK_END)
            f.write(bytes([wert ^ 1]))
        self.m._valid_snapfile = lambda *args: a
        self.m._game_running = lambda name: True
        self.m.ankuendigen = lambda *args: self.fail("Ansage trotz defektem Archiv")
        self.m.game_stop = lambda *args: self.fail("Stopp trotz defektem Archiv")
        self.assertEqual(self.m.cmd_restore({}, "tg", "greenleaf.tar.gz", laufend=True), 1)
        self.assertIn("Archiv nicht lesbar", self.m.LOG[-1])

    def test_liste_zeigt_den_topf(self):
        a = tgz(os.path.join(self.tmp, "a.tar.gz"), [("Worlds/Greenleaf.wld", WLD)])
        rc, aus = importiere(self.m, "tg", a)
        liste = self.m.cmd_list_snapshots("tg")
        self.assertIn(("hochgeladen", "greenleaf"), {(s["kind"], s["world"]) for s in liste["snapshots"]})
        self.assertEqual(liste["hochladen"]["erwartet"]["herbst"], ["Worlds/Herbst.wld"])
        self.assertEqual(liste["hochladen"]["heute_rest"]["greenleaf"], self.m.HOCHLADEN_JE_TAG - 1)
        self.assertIsNone(self.m.cmd_list_snapshots("ohne")["hochladen"])


class Ablehnen(unittest.TestCase):
    def setUp(self):
        self.m, self.tmp = lade()

    def abgelehnt(self, spiel, eintraege, welt="greenleaf"):
        a = tgz(os.path.join(self.tmp, "x.tar.gz"), eintraege)
        rc, aus = importiere(self.m, spiel, a, welt)
        self.assertEqual(rc, self.m.RC_UNGUELTIG, aus)
        self.assertFalse(os.path.isdir(os.path.join(self.m.GS_DIR, "hochgeladen", spiel))
                         and os.listdir(os.path.join(self.m.GS_DIR, "hochgeladen", spiel)),
                         "abgelehnter Upload hat eine Datei hinterlassen")
        return aus["fehler"]

    def test_symlink(self):
        def link(ti):
            ti.type = tarfile.SYMTYPE; ti.linkname = "/etc/shadow"
        self.abgelehnt("tg", [("Worlds/Greenleaf.wld", link)])

    def test_harter_link(self):
        def link(ti):
            ti.type = tarfile.LNKTYPE; ti.linkname = "../../etc/passwd"
        self.abgelehnt("tg", [("Worlds/Greenleaf.wld", WLD), ("Worlds/Greenleaf.twld", link)])

    def test_geraetedatei(self):
        def dev(ti):
            ti.type = tarfile.CHRTYPE
        self.abgelehnt("tg", [("Worlds/Greenleaf.wld", dev)])

    def test_ausbruch_per_punktpunkt(self):
        self.abgelehnt("tg", [("Worlds/../../root/.ssh/authorized_keys", b"k"), ("Worlds/Greenleaf.wld", WLD)])

    def test_absoluter_pfad(self):
        self.abgelehnt("tg", [("/etc/cron.d/x", b"* * * * * root sh"), ("Worlds/Greenleaf.wld", WLD)])

    def test_zip_symlink(self):
        z = os.path.join(self.tmp, "a.zip")
        with zipfile.ZipFile(z, "w") as f:
            i = zipfile.ZipInfo("Worlds/Greenleaf.wld"); i.external_attr = (0o120777 << 16)
            f.writestr(i, "/etc/shadow")
        rc, aus = importiere(self.m, "tg", z)
        self.assertEqual(rc, self.m.RC_UNGUELTIG, aus)

    def test_falsche_welt(self):
        """Archiv von Greenleaf, eingespielt in Herbst: Pflichtdatei fehlt."""
        self.assertIn("Herbst.wld", self.abgelehnt("tg", [("Worlds/Greenleaf.wld", WLD)], welt="herbst"))

    def test_keine_terraria_welt(self):
        self.abgelehnt("tg", [("Worlds/Greenleaf.wld", b"\x00" * 100)])

    def test_nur_konfiguration(self):
        self.abgelehnt("tg", [("serverconfig-greenleaf.txt", b"password=geheim\n")])

    def test_stern_greift_nicht_ueber_ordner(self):
        """`Saves/{w}/**` ja, aber `Worlds/{W}.wld` trifft keine tieferen Pfade."""
        self.assertFalse(self.m._upload_passt("Worlds/x/Greenleaf.wld", "Worlds/*.wld"))
        self.assertTrue(self.m._upload_passt("Saves/g/a/b", "Saves/g/**"))
        self.assertFalse(self.m._upload_passt("Saves/g", "Saves/g/**"))

    def test_zu_gross(self):
        a = tgz(os.path.join(self.tmp, "g.tar.gz"), [("Worlds/Greenleaf.wld", WLD + os.urandom(1300 * 1024))])
        rc, aus = importiere(self.m, "tg", a)
        self.assertEqual(rc, self.m.RC_UNGUELTIG, aus)

    def test_kaputtes_archiv(self):
        p = os.path.join(self.tmp, "k.tar.gz")
        with open(p, "wb") as f:
            f.write(b"\x1f\x8b\x08\x00" + b"kaputt" * 10)
        rc, aus = importiere(self.m, "tg", p)
        self.assertEqual(rc, self.m.RC_UNGUELTIG, aus)

    def test_unbekanntes_format(self):
        p = os.path.join(self.tmp, "k.rar")
        with open(p, "wb") as f:
            f.write(b"Rar!\x1a\x07")
        rc, aus = importiere(self.m, "tg", p)
        self.assertEqual(rc, self.m.RC_UNGUELTIG, aus)

    def test_spiel_ohne_upload(self):
        a = tgz(os.path.join(self.tmp, "a.tar.gz"), [("Greenleaf/x", b"x")])
        self.assertEqual(importiere(self.m, "ohne", a)[0], 5)

    def test_unbekannte_welt(self):
        a = tgz(os.path.join(self.tmp, "a.tar.gz"), [("Worlds/Gibtsnicht.wld", WLD)])
        self.assertEqual(importiere(self.m, "tg", a, welt="gibtsnicht")[0], 5)

    def test_tageslimit_und_owner(self):
        for _ in range(self.m.HOCHLADEN_JE_TAG):
            a = tgz(os.path.join(self.tmp, "a.tar.gz"), [("Worlds/Greenleaf.wld", WLD)])
            self.assertEqual(importiere(self.m, "tg", a)[0], 0)
            import time; time.sleep(1.05)   # Zeitstempel im Namen auf die Sekunde
        a = tgz(os.path.join(self.tmp, "a.tar.gz"), [("Worlds/Greenleaf.wld", WLD)])
        self.assertEqual(importiere(self.m, "tg", a)[0], self.m.RC_LIMIT)
        self.assertEqual(importiere(self.m, "tg", a, owner=True)[0], 0)

    def test_snapshot_kann_den_topf_nicht_fuellen(self):
        self.assertEqual(self.m.cmd_snapshot("tg", world="greenleaf", topf="hochgeladen"), 5)


class Registry(unittest.TestCase):
    """Die echte Registry: kein Upload-Muster darf Konfiguration oder Konten treffen."""

    def test_positivlisten_ohne_zugangsdaten(self):
        with open(REGISTRY) as f:
            spiele = json.load(f)["games"]
        verboten = ("serverconfig", "Server/", "db/", ".cfg", ".ini", "SSC", "server-settings")
        mit = {g["name"] for g in spiele if g.get("upload")}
        self.assertEqual(mit, {"terraria", "terraria-wildwuchs", "terraria-calamity", "valheim", "factorio", "zomboid"})
        for g in spiele:
            for muster in (g.get("upload") or {}).get("dateien", []):
                self.assertFalse(any(v in muster for v in verboten), (g["name"], muster))
            for muster in (g.get("upload") or {}).get("pflicht", []):
                self.assertTrue(any(muster == d or d.endswith("/**") and muster.startswith(d[:-2])
                                    for d in g["upload"]["dateien"]), (g["name"], muster))


if __name__ == "__main__":
    unittest.main()
