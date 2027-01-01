#!/usr/bin/env python3
"""spielstand-verlauf: feinkoernige Spielstaende in einem lokalen restic-Repo (seit 2026-11-11).

Wozu, wo es doch den Nachtlauf gibt
-----------------------------------
Der Nachtlauf des Arbiters (welten-schnappschuss, 04:15) sichert je Welt EINEN Stand am Tag.
Eine Sitzung von 13:35 bis 14:49 lag damit bis zur naechsten Nacht nur in tModLoaders eigener
.bak und im Tageszip (gemessen 2026-11-11, Calamity). Dieses Werkzeug legt die Zeitachse
dazwischen an, ohne den Nachtlauf, die Toepfe oder die Off-Site-Linien anzufassen:

  ein Stand je Autosave     bei Spielern direkt nach dem naechsten Welt-Autosave (art=live);
                            der Timer prueft alle 5 min, LIVE_MIN_ABSTAND_S haelt 10 min Abstand,
                            so faellt auf jeden 10-min-Autosave ein Stand (bis 2026-12-08: 15 min,
                            und ein Rollback "auf vor 5 Minuten" fand nur einen 20 min alten Stand)
  nach Sitzungsende         ein Stand bei gestopptem Server (art=kalt, exakt konsistent)
  vor jedem Rollback        ein Stand des Ist-Zustands (art=vor-rollback, nie rotiert)
  nach jedem Rollback       ein Stand des eingespielten Zustands (art=nach-rollback, seit
                            2026-12-09; Ziel fuer "zurueck an den Anfang dieser Sitzung")

Rotation (restic forget je Welt, relativ zum juengsten Stand der Welt, nicht zu "jetzt":
eine ruhende Welt verliert so keine Staende):
  24 h alles, 7 Tage stuendlich, 60 Tage taeglich, 12 Wochen woechentlich, 12 Monate monatlich.

Speicher: restic dedupliziert in Bloecken und komprimiert (Repo-Version 2, zstd). In den Stand
gehen nur Welt, Charaktere und zwei kleine Mod-Listen. Die Mod-Binaries (107 MB beim
Thorium-Satz) stecken bereits im Nachtlauf und im Off-Site-restic, ein drittes Mal braucht es
sie nicht. Zugangsdaten auch nicht: was eine `save.geheim`-Regel nennt, bleibt draussen.

Konsistenz von Welt und SSC-Charakteren (Entscheid 2026-11-11: "nach Autosave,
Luecke messen")
-------------------------------------------------------------------------------------------
Welt (.wld/.twld) und SSC-Charaktere (.plr/.tplr) werden zu verschiedenen Zeitpunkten
geschrieben: die Welt vom 10-Minuten-Autosave (gemessen 13:45:48, 13:55:48, Dauer ~0,7 s auf
einem ThreadPool-Worker), die Charaktere vom SSC-Mod (Einstellung AutoSave, laut Mod
"default 1 minute"; unsere SSC_ServerConfig.json setzt sie nicht). Wer in der Spanne dazwischen
ein Item aus einer Truhe nimmt, hat es im zurueckgespielten Stand entweder doppelt oder gar
nicht. Ganz schliessen laesst sich die Spanne nur bei gestopptem Server.
Deshalb:
  * der Live-Stand wird im Moment NACH einem Autosave gezogen (Welt frisch, Charaktere im
    selben Augenblick kopiert). Ein erzwungenes `save` ueber die Konsole gibt es bewusst
    nicht, das waere eine zusaetzliche Speicherung je Viertelstunde.
  * die Luecke wird je Stand GEMESSEN (Abstand zwischen Welt-mtime und den Charakteren, die in
    dieser Sitzung geschrieben wurden) und als Tag `luecke=<s>` und Metrik festgehalten.
  * nach Sitzungsende folgt ein kalter Stand ohne Luecke. Fuer Rollbacks ist er der erste
    Kandidat, `--liste` stellt ihn deshalb heraus.
Auf den beiden Thorium-Instanzen liegen die Charaktere beim Spieler, nicht auf dem Server.
Dort kann KEIN serverseitiger Stand zu den Charakteren passen; ein Rollback der Welt
dupliziert, was die Spieler seit dem Stand aus Truhen genommen haben. Das ist eine
Eigenschaft von Terraria ohne SSC, keine dieses Werkzeugs, und `--zurueckspielen` sagt es.

Aufrufe (ohne --live ist alles ein Trockenlauf, wie beim Arbiter):
  spielstand-verlauf --lauf [--live]                   Timer, alle 5 min (Stand je Autosave)
  spielstand-verlauf --pflege [--live]                 Timer, taeglich: forget, prune, check
  spielstand-verlauf --probe [--live]                  Timer, woechentlich: Rueckspielprobe
  spielstand-verlauf --liste <spiel> [--welt <w>]      Staende als JSON
  spielstand-verlauf --zurueckspielen <spiel> <id> [--laufend] [--starten] [--live]
                     [--nur-charaktere]   nur SSC/ aus dem Stand, die Welt bleibt (Inventare
                                          zurueck, ohne den Weltfortschritt zu verlieren)

Ein Rollback laeuft NUR ueber dieses Werkzeug, nie ueber tar aus dem Nacht-Topf
(2026-12-07: ein Hand-Rollback holte die Welt von 19:59 und die Charaktere aus dem Nacht-Tar,
obwohl hier ein Stand von 19:39 mit beiden Inventaren lag; --liste zuerst).
"""
import fcntl, fnmatch, glob, hashlib, importlib.util, json, os, shutil, subprocess, sys
import signal, tempfile, time, zlib
from datetime import datetime

BASE = os.environ.get("ARBITER_BASE", "/opt/game-arbiter")
ARBITER_PY = os.environ.get("ARBITER_PY", BASE + "/arbiter.py")
REPO = os.environ.get("VERLAUF_REPO", "/var/backups/spielstand-verlauf")
PASSWORT = os.environ.get("VERLAUF_PASSWORT", "/etc/spielstand-verlauf/repo.passwort")
ARBEIT = os.environ.get("VERLAUF_ARBEIT", "/var/lib/spielstand-verlauf")
CACHE = os.environ.get("VERLAUF_CACHE", "/var/cache/spielstand-verlauf")
TEXTFILE = os.environ.get("VERLAUF_TEXTFILE", "/var/lib/prometheus/node-exporter")
RESTIC = os.environ.get("VERLAUF_RESTIC", "restic")

# Rotation. keep-within-* zaehlt vom juengsten Stand der Gruppe aus, nicht von heute.
BEHALTEN = ["--keep-within", "24h", "--keep-within-hourly", "7d", "--keep-within-daily", "60d",
            "--keep-within-weekly", "84d", "--keep-within-monthly", "365d",
            "--keep-tag", "art=vor-rollback"]
# Ein Live-Stand wartet hoechstens so lange auf den naechsten Autosave (Takt 600 s).
AUTOSAVE_WARTEN_S = int(os.environ.get("VERLAUF_AUTOSAVE_WARTEN_S", "660"))
# Ein Speichervorgang gilt als abgeschlossen, wenn die Kerndateien so lange still liegen.
RUHE_S = float(os.environ.get("VERLAUF_RUHE_S", "3"))
POLL_S = float(os.environ.get("VERLAUF_POLL_S", "1"))
# Kein neuer Live-Stand, wenn der letzte juenger ist (der Timer laeuft alle 15 min, ein
# Autosave-Warten kann ihn bis zu 11 min hinausschieben).
LIVE_MIN_ABSTAND_S = 600
SITZUNG_S = 900
# Ein Rollback kuendigt sich so lange vorher an (wie arbiter --restore --laufend).
VORWARNUNG_S = int(os.environ.get("VERLAUF_VORWARNUNG_S", "60"))

LIVE = False
arb = None              # das geladene arbiter.py-Modul, siehe lade_arbiter()


def log(msg):
    print("[spielstand-verlauf %s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg),
          flush=True)


def lade_arbiter(pfad=None):
    """arbiter.py als Modul laden. Spieler, Laufzustand, Welten und Registry kommen von dort,
    damit dieses Werkzeug nichts davon nachbaut (ein nachgebauter Pruefer driftet)."""
    global arb
    spec = importlib.util.spec_from_file_location("arbiter_mod", pfad or ARBITER_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    arb = m
    return m


# --------------------------------------------------------------------------- Registry

def verlauf_spiele():
    """Spiele mit einem 'verlauf'-Block in der Registry (opt-in je Spiel)."""
    return [g for g in arb.GAMES if isinstance(g.get("verlauf"), dict) and g.get("save")]


def welten(g):
    if arb.game_multi_world(g["name"]):
        return arb.world_info(g["name"])
    return None, [g["name"]]


def _geheim_muster(g, welt):
    return [arb._expand_world(str(r.get("datei") or ""), welt)
            for r in (g["save"].get("geheim") or []) if r.get("datei")]


def _ist_geheim(rel, muster):
    return any(fnmatch.fnmatch(rel, m) or fnmatch.fnmatch(os.path.basename(rel), m)
               for m in muster)


def dateien(g, welt):
    """Relative Pfade (zum save.parent) der Dateien, die in den Stand gehoeren.

    Grundlage ist save.world_items, also dieselben Muster wie beim Nachtlauf. Davon fallen
    weg: alles, was eine geheim-Regel nennt (serverconfig mit Beitritts-Passwort), und
    tModLoaders eigene Vorgaengerstaende *.bak*, die neben jeder Welt liegen. Dazu kommt
    verlauf.beiwerk (kleine Mod-Listen, damit ein Stand sagt, mit welchem Satz er entstand).
    Verzeichnisse (SSC) werden rekursiv aufgeloest."""
    parent = g["save"]["parent"]
    geheim = _geheim_muster(g, welt)
    muster = [arb._expand_world(p, welt) for p in (g["save"].get("world_items") or [])]
    muster += list(g["verlauf"].get("beiwerk") or [])
    gefunden = []
    for mu in muster:
        for voll in sorted(glob.glob(os.path.join(parent, mu))):
            rels = []
            if os.path.isdir(voll):
                for wurzel, _dirs, files in os.walk(voll):
                    for f in sorted(files):
                        rels.append(os.path.relpath(os.path.join(wurzel, f), parent))
            elif os.path.isfile(voll):
                rels.append(os.path.relpath(voll, parent))
            for rel in rels:
                if ".bak" in os.path.basename(rel) or _ist_geheim(rel, geheim):
                    continue
                if rel not in gefunden:
                    gefunden.append(rel)
    return gefunden


def kern(g, welt):
    """Die Kerndateien der Welt (save.validate), relativ zum parent. An ihnen erkennt der
    Live-Stand, dass ein Autosave durch ist.

    verlauf.kern (Muster) geht vor: Astroneer schreibt jeden Autosave in eine NEUE Datei
    mit Zeitstempel im Namen, ein fester Pfad trifft dort nie. Je Muster zaehlt die
    juengste Datei; ohne Treffer bleibt das Muster stehen (gilt dann als fehlend)."""
    muster = g.get("verlauf", {}).get("kern")
    if muster:
        parent = g["save"]["parent"]
        erg = []
        for mu in muster:
            mu = arb._expand_world(mu, welt)
            treffer = [t for t in glob.glob(os.path.join(parent, mu)) if os.path.isfile(t)]
            erg.append(os.path.relpath(max(treffer, key=os.path.getmtime), parent) if treffer else mu)
        return erg
    return [arb._expand_world(c["path"], welt) for c in (g["save"].get("validate") or [])
            if c.get("path")]


def ueberzaehlige(g, welt, behalten):
    """Dateien der Welt (save.world_items), die NICHT im eingespielten Stand stehen.
    Nur mit verlauf.ueberzaehlige_weg: Astroneer laedt die juengste Datei einer Welt, ein
    zurueckgespielter aelterer Stand neben einem neueren Autosave bliebe sonst wirkungslos.
    Geheim-Dateien und Verzeichnisse bleiben immer stehen."""
    wahl = g.get("verlauf", {}).get("ueberzaehlige_weg")
    if not wahl:
        return []
    # Eine Liste nennt die Muster selbst (Zomboid: nur Saves/Multiplayer/<welt>). Mit true gilt
    # save.world_items; dessen Saves/Multiplayer/{w}* traefe auch eine Welt greenleaf2, und deren
    # neuere Dateien gingen beim Rollback von greenleaf mit weg.
    muster_liste = wahl if isinstance(wahl, list) else (g["save"].get("world_items") or [])
    parent = g["save"]["parent"]
    geheim = _geheim_muster(g, welt)
    behalten = set(behalten)
    weg = []
    for mu in muster_liste:
        for voll in sorted(glob.glob(os.path.join(parent, arb._expand_world(mu, welt)))):
            # Verzeichnisse rekursiv (Zomboid: Saves/Multiplayer/<welt>/map/...): ein Kartenstueck,
            # das erst nach dem Stand entstand, bliebe sonst liegen, und was dort abgelegt wurde,
            # gaebe es nach dem Rollback doppelt (Inventar zurueck, Boden nicht).
            if os.path.isdir(voll):
                kandidaten = [os.path.join(w, f) for w, _d, fs in os.walk(voll) for f in sorted(fs)]
            else:
                kandidaten = [voll]
            for pfad in kandidaten:
                rel = os.path.relpath(pfad, parent)
                # .bak* nimmt dateien() nie in einen Stand auf; ohne diese Ausnahme ginge jede
                # von Hand abgelegte Sicherung beim ersten Rollback weg.
                if (os.path.isfile(pfad) and rel not in behalten and ".bak" not in os.path.basename(rel)
                        and not _ist_geheim(rel, geheim)):
                    weg.append(rel)
    return weg


def charaktere_dir(g):
    return g["verlauf"].get("charaktere")


def fingerabdruck(g, welt):
    """mtime + Groesse aller Dateien des Stands, ohne Beiwerk. Aendert er sich bei
    gestopptem Server, ist ein kalter Stand faellig."""
    parent = g["save"]["parent"]
    beiwerk = set(g["verlauf"].get("beiwerk") or [])
    h = hashlib.sha256()
    for rel in dateien(g, welt):
        if rel in beiwerk:
            continue
        try:
            st = os.stat(os.path.join(parent, rel))
        except OSError:
            continue
        h.update(("%s|%d|%d\n" % (rel, st.st_mtime_ns, st.st_size)).encode())
    return h.hexdigest()


# --------------------------------------------------------------------------- Zustand

def zustand_lesen():
    try:
        with open(os.path.join(ARBEIT, "zustand.json")) as fh:
            return json.load(fh)
    except Exception:
        return {}


def zustand_schreiben(z):
    os.makedirs(ARBEIT, exist_ok=True)
    p = os.path.join(ARBEIT, "zustand.json")
    with open(p + ".tmp", "w") as fh:
        json.dump(z, fh, indent=1, sort_keys=True)
    os.replace(p + ".tmp", p)


def schluessel(spiel, welt):
    return "%s/%s" % (spiel, welt)


# --------------------------------------------------------------------------- restic

def _env():
    e = dict(os.environ)
    e.update({"RESTIC_REPOSITORY": REPO, "RESTIC_PASSWORD_FILE": PASSWORT,
              "RESTIC_CACHE_DIR": CACHE, "HOME": e.get("HOME") or "/root"})
    return e


def restic(*args, timeout=1800, eingabe=None):
    r = subprocess.run([RESTIC] + list(args), env=_env(), capture_output=True, text=True,
                       timeout=timeout, input=eingabe)
    return r.returncode, r.stdout, r.stderr


def repo_bereit():
    """Repo anlegen, wenn es fehlt. Passwort entsteht einmalig hier und liegt in /etc,
    damit es mit dem Off-Site-restic des Wirts mitgeht (/etc ist in dessen Satz)."""
    if os.path.isfile(os.path.join(REPO, "config")):
        return True
    if not LIVE:
        log("DRY: Repo %s fehlt, wuerde angelegt" % REPO)
        return False
    os.makedirs(os.path.dirname(PASSWORT), mode=0o700, exist_ok=True)
    if not os.path.isfile(PASSWORT):
        fd = os.open(PASSWORT, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(hashlib.sha256(os.urandom(64)).hexdigest() + "\n")
    os.makedirs(REPO, mode=0o700, exist_ok=True)
    rc, out, err = restic("init", "--repository-version", "2", timeout=120)
    if rc != 0:
        log("FEHLER: restic init rc=%d %s" % (rc, err.strip()[-200:]))
        return False
    log("Repo %s angelegt (Version 2, komprimiert)" % REPO)
    return True


def staende(spiel=None, welt=None):
    """Alle Staende als Liste von dicts, aelteste zuerst."""
    args = ["snapshots", "--json"]
    if spiel:
        args += ["--tag", "spiel=%s" % spiel]
    rc, out, err = restic(*args, timeout=300)
    if rc != 0:
        raise RuntimeError("restic snapshots rc=%d: %s" % (rc, err.strip()[-200:]))
    liste = json.loads(out or "[]") or []
    erg = []
    for s in liste:
        tags = dict(t.split("=", 1) for t in (s.get("tags") or []) if "=" in t)
        if welt and tags.get("welt") != welt:
            continue
        erg.append({"id": s.get("short_id") or s["id"][:8], "voll": s["id"], "zeit": s["time"],
                    "spiel": tags.get("spiel"), "welt": tags.get("welt"),
                    "art": tags.get("art"), "luecke": tags.get("luecke"), "auf": tags.get("auf"),
                    "aufzeit": tags.get("aufzeit"),
                    "pfad": (s.get("paths") or [None])[0]})
    return sorted(erg, key=lambda x: x["zeit"])


# --------------------------------------------------------------------------- Stand anlegen

def _buehne(spiel, welt):
    """Feste Buehne je Welt. Fester Pfad = eine restic-Gruppe je Welt (--group-by paths)."""
    return os.path.join(ARBEIT, "buehne", spiel, welt)


def _sha(pfad):
    h = hashlib.sha256()
    with open(pfad, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _kopieren(g, welt, rels, ziel):
    """Charaktere ZUERST (klein, aendern sich am haeufigsten), dann der Rest."""
    parent = g["save"]["parent"]
    cdir = charaktere_dir(g)
    zuerst = [r for r in rels if cdir and (r == cdir or r.startswith(cdir + "/"))]
    for rel in zuerst + [r for r in rels if r not in zuerst]:
        dst = os.path.join(ziel, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(parent, rel), dst)


def _pruefen(g, welt, wurzel):
    """Gleiche Weltpruefung wie der Nachtlauf (arbiter._check_frag aus save.validate), dazu
    die Charaktere: .tplr ist gzip (CRC pruefbar), .plr ist AES-verschluesselt und muss ein
    Vielfaches von 16 Byte sein. Liefert eine Fehlerliste, leer = gut."""
    fehler = []
    # verlauf.validate geht vor save.validate: Zomboids save.validate nennt Server/<welt>.ini,
    # und die liegt als geheim-Datei nie im Stand; die Pruefung schlug dort sonst immer fehl.
    frag = arb._check_frag(g["verlauf"].get("validate") or g["save"].get("validate"), welt)
    if frag:
        r = subprocess.run(["sh", "-c", "cd %s || exit 1; %s" % (_q(wurzel), frag)],
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            fehler.append((r.stderr or "Weltpruefung rc=%d" % r.returncode).strip())
    cdir = charaktere_dir(g)
    if cdir and os.path.isdir(os.path.join(wurzel, cdir)):
        for w, _d, files in os.walk(os.path.join(wurzel, cdir)):
            for f in files:
                p = os.path.join(w, f)
                rel = os.path.relpath(p, wurzel)
                if f.endswith(".tplr"):
                    if not _gzip_strom_ganz(p):
                        fehler.append("CRC-Fehler: %s" % rel)
                elif f.endswith(".plr"):
                    n = os.path.getsize(p)
                    if n == 0 or n % 16:
                        fehler.append("Charakter abgeschnitten (%d Byte): %s" % (n, rel))
    return fehler


def _gzip_strom_ganz(pfad):
    """Ist der gzip-Strom bis zu seinem Ende lesbar und stimmt die CRC?

    Nicht `gzip -t`: der SSC-Mod schreibt hinter den Strom Fuellbytes (gemessen
    2026-11-11 an allen drei Charakteren). gzip meldet dann "decompression OK, trailing
    garbage ignored" mit rc=2, und der erste Lauf auf gamehost lehnte deshalb drei heile
    Charaktere ab. tModLoader liest mit GZipStream und ignoriert den Rest ebenso. Geprueft
    wird also, was zaehlt: der Strom endet regulaer (zlib prueft dabei CRC und Laenge);
    was danach kommt, ist egal."""
    try:
        d = zlib.decompressobj(31)
        with open(pfad, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 16), b""):
                d.decompress(block)
                if d.eof:
                    break
        return d.eof
    except (OSError, zlib.error):
        return False


def _q(s):
    import shlex
    return shlex.quote(s)


def luecke_messen(g, welt, wld_mtime):
    """Groesster Abstand zwischen Welt-Save und den Charakteren dieser Sitzung (Sekunden),
    None wenn die Instanz keine serverseitigen Charaktere hat oder keiner aktiv war."""
    cdir = charaktere_dir(g)
    if not cdir:
        return None
    wurzel = os.path.join(g["save"]["parent"], cdir)
    abst = []
    for p in glob.glob(os.path.join(wurzel, "*", "*.plr")):
        try:
            mt = os.path.getmtime(p)
        except OSError:
            continue
        if mt >= wld_mtime - SITZUNG_S:
            abst.append(abs(mt - wld_mtime))
    return round(max(abst), 1) if abst else None


def stand_anlegen(g, welt, art, luecke=None, zusatz=None):
    """Dateien auf die Buehne, pruefen, Manifest schreiben, restic backup, forget.
    Rueckgabe: kurze Stand-ID oder None."""
    spiel = g["name"]
    rels = dateien(g, welt)
    if not rels:
        log("[%s/%s] keine Dateien, kein Stand" % (spiel, welt))
        return None
    if not LIVE:
        log("DRY: [%s/%s] Stand art=%s aus %d Dateien" % (spiel, welt, art, len(rels)))
        return "dry"
    buehne = _buehne(spiel, welt)
    shutil.rmtree(buehne, ignore_errors=True)
    os.makedirs(buehne, mode=0o700)
    try:
        _kopieren(g, welt, rels, buehne)
    except OSError as e:
        # Platte voll oder Datei weg: kein Stand, aber auch kein Absturz. Ein Rollback bricht
        # dann ueber "Sicherheitsstand fehlt" sauber ab, statt mit einer Ausnahme.
        shutil.rmtree(buehne, ignore_errors=True)
        log("[%s/%s] FEHLER beim Kopieren auf die Buehne: %s" % (spiel, welt, e))
        return None
    fehler = _pruefen(g, welt, buehne)
    if fehler:
        log("[%s/%s] ABGELEHNT, Pruefung: %s" % (spiel, welt, "; ".join(fehler)))
        return None
    manifest = {"spiel": spiel, "welt": welt, "art": art, "zeit": time.time(),
                "luecke_s": luecke, "parent": g["save"]["parent"],
                "dateien": {r: {"sha256": _sha(os.path.join(buehne, r)),
                                "bytes": os.path.getsize(os.path.join(buehne, r)),
                                "mtime": os.path.getmtime(os.path.join(buehne, r))}
                            for r in rels}}
    manifest.update(zusatz or {})
    with open(os.path.join(buehne, "VERLAUF.json"), "w") as fh:
        json.dump(manifest, fh, indent=1, sort_keys=True)
    tags = ["spiel=%s" % spiel, "welt=%s" % welt, "art=%s" % art,
            "luecke=%s" % ("keine" if luecke is None else int(round(luecke)))]
    # Der Ziel-Stand eines Rollbacks auch als Tag: nur so sieht --liste, welche Staende
    # danach im verworfenen Zweig liegen (der Chat-Reset sprang sonst dorthin zurueck).
    # aufzeit dazu: rotiert forget das Ziel spaeter weg, kennt --liste dessen Zeit nicht
    # mehr, und der verworfene Zweig galt wieder als waehlbar.
    if (zusatz or {}).get("vor_rollback_auf"):
        tags.append("auf=%s" % zusatz["vor_rollback_auf"][:8])
        if zusatz.get("vor_rollback_aufzeit"):
            tags.append("aufzeit=%d" % int(zusatz["vor_rollback_aufzeit"]))
    targs = []
    for t in tags:
        targs += ["--tag", t]
    rc, out, err = restic("backup", "--json", "--quiet", "--host", "gamehost", *targs, buehne)
    if rc != 0:
        log("[%s/%s] FEHLER restic backup rc=%d %s" % (spiel, welt, rc, err.strip()[-200:]))
        return None
    sid = None
    for zeile in out.splitlines():
        try:
            d = json.loads(zeile)
        except ValueError:
            continue
        if d.get("message_type") == "summary":
            sid = (d.get("snapshot_id") or "")[:8]
            log("[%s/%s] Stand %s art=%s luecke=%s neu=%d Byte" % (
                spiel, welt, sid, art, tags[3].split("=")[1], d.get("data_added", 0)))
    rc, _o, err = restic("forget", "--quiet", "--group-by", "paths", "--path", buehne, *BEHALTEN)
    if rc != 0:
        log("[%s/%s] WARNUNG: forget rc=%d %s" % (spiel, welt, rc, err.strip()[-200:]))
    return sid


# --------------------------------------------------------------------------- --lauf

def _mt(pfad):
    try:
        st = os.stat(pfad)
        return (st.st_mtime, st.st_size)
    except OSError:
        return None


def _unit_zustand(g):
    r = subprocess.run(["systemctl", "is-active", g["service"]], capture_output=True, text=True)
    return r.stdout.strip()


def auf_autosave_warten(kandidaten):
    """kandidaten: [(g, welt)]. Wartet je Welt, bis alle Kerndateien juenger als der Start
    sind und RUHE_S lang still liegen, und legt dann SOFORT den Stand an. Alle Welten in
    einer Schleife, damit drei laufende Instanzen nicht 3 x 11 min hintereinander warten.
    Rueckgabe: {(spiel, welt): stand_id | None | False}. None = Fehler, False = der Server
    ging waehrend des Wartens aus (Auto-Off): kein Fehler, der naechste Lauf legt den kalten
    Stand an. Bis 2026-12-27 war das auch None, und die Unit endete als failed."""
    t0 = time.time()
    offen = {(g["name"], w): (g, w) for g, w in kandidaten}
    erg = {}
    for g, w in kandidaten:
        if not speichern_ausloesen(g, w):
            # Ohne Anstoss kaeme kein Autosave in die Kerndatei: nicht 11 min warten.
            erg[(g["name"], w)] = None
            del offen[(g["name"], w)]
    still_seit = {}
    letzte = {}
    while offen and time.time() - t0 < AUTOSAVE_WARTEN_S:
        for k, (g, w) in list(offen.items()):
            parent = g["save"]["parent"]
            mts = [_mt(os.path.join(parent, r)) for r in kern(g, w)]
            if not mts or any(m is None for m in mts):
                continue
            if not all(m[0] > t0 for m in mts):
                if _unit_zustand(g) != "active":
                    # Server ging waehrend des Wartens aus (Auto-Off): kein Live-Stand, der
                    # naechste Lauf legt den kalten an.
                    log("[%s/%s] Server ging waehrend des Wartens aus" % k)
                    erg[k] = False
                    del offen[k]
                continue
            if letzte.get(k) != mts:
                letzte[k] = mts
                still_seit[k] = time.time()
                continue
            # verlauf.ruhe_s je Spiel: Zomboid schreibt beim Speichern Dutzende Dateien
            # nacheinander, 3 s Stille an den Kerndateien heisst dort noch nicht "fertig".
            if time.time() - still_seit[k] < float(g["verlauf"].get("ruhe_s", RUHE_S)):
                continue
            wld = max(m[0] for m in mts)
            luecke = luecke_messen(g, w, wld)
            sid = stand_anlegen(g, w, "live", luecke)
            # Wurde waehrend des Kopierens schon wieder gespeichert, ist der Stand nicht
            # mehr sicher ein Zeitpunkt. Dann verwerfen wir nichts (die Pruefung hat ihn
            # durchgelassen), melden es aber.
            if [_mt(os.path.join(parent, r)) for r in kern(g, w)] != mts:
                log("[%s/%s] WARNUNG: Welt waehrend des Kopierens erneut geschrieben" % k)
            erg[k] = sid
            del offen[k]
        if offen:
            time.sleep(POLL_S)
    for k in offen:
        log("[%s/%s] FEHLER: kein Autosave binnen %d s" % (k[0], k[1], AUTOSAVE_WARTEN_S))
        erg[k] = None
    return erg


def speichern_ausloesen(g, welt):
    """verlauf.speichern: ein RCON-Befehl, der die Welt in ihre Kerndatei schreibt (Factorio
    '/server-save'). Factorio schreibt seine Autosaves in die geteilten _autosaveN.zip, die
    Welt-Datei saves/<welt>.zip nur beim Stoppen (gemessen 2026-12-22): ohne diesen Anstoss
    saehe der Live-Stand nie einen Autosave. Das Speichern ist non-blocking (Fork, ~0,5 s), die
    Spieler merken es nicht. True, wenn abgesetzt oder nicht noetig."""
    befehl = g["verlauf"].get("speichern")
    if not befehl:
        return True
    p = g.get("probe") or {}
    if p.get("type") != "rcon" and (g.get("ansage") or {}).get("art") in ("tmux", "fifo"):
        alt, arb.DRY = arb.DRY, not LIVE
        try:
            ok = arb.konsole(g, befehl)
        finally:
            arb.DRY = alt
        if not ok:
            log("[%s/%s] FEHLER: %s ueber die Konsole nicht abgesetzt" % (g["name"], welt, befehl))
            return False
        log("[%s/%s] %s ueber die Konsole abgesetzt" % (g["name"], welt, befehl))
        return True
    if p.get("type") != "rcon":
        log("[%s/%s] FEHLER: verlauf.speichern braucht eine rcon-Probe oder eine Konsole (ansage tmux/fifo)"
            % (g["name"], welt))
        return False
    antwort = arb._rcon_befehl(g, p.get("ip", "127.0.0.1"), p["port"], befehl)
    if antwort is None:
        log("[%s/%s] FEHLER: %s per RCON nicht abgesetzt" % (g["name"], welt, befehl))
        return False
    log("[%s/%s] %s abgesetzt%s" % (g["name"], welt, befehl, (": " + antwort.strip()[:80]) if antwort.strip() else ""))
    return True


def cmd_lauf():
    _rollback_heilen()
    if not repo_bereit() and LIVE:
        metrik_lauf({}, False)
        return 1
    z = zustand_lesen()
    live_kand, kalt_kand, spieler = [], [], {}
    geprobt = probe_spiel()
    for g in verlauf_spiele():
        if g["name"] == geprobt:
            log("[%s] Beitrittsprobe laeuft, naechstes Mal" % geprobt)
            continue
        aktiv_welt, ids = welten(g)
        unit = _unit_zustand(g)
        laeuft = unit == "active"
        n = arb.game_players(g) if laeuft else 0
        spieler[g["name"]] = n
        for w in ids:
            k = schluessel(g["name"], w)
            alt = z.get(k) or {}
            if laeuft and w == (aktiv_welt or w):
                if n and n > 0 and time.time() - alt.get("live_zeit", 0) >= LIVE_MIN_ABSTAND_S:
                    live_kand.append((g, w))
                continue
            if unit not in ("inactive", "failed"):
                continue                       # startet oder stoppt gerade: naechstes Mal
            fp = fingerabdruck(g, w)
            if fp != alt.get("fp"):
                kalt_kand.append((g, w, fp))
    ergebnis = {}
    for g, w, fp in kalt_kand:
        sid = stand_anlegen(g, w, "kalt")
        ergebnis[(g["name"], w)] = sid
        if sid and LIVE:
            z.setdefault(schluessel(g["name"], w), {}).update(
                {"fp": fp, "kalt_zeit": time.time(), "letzter": sid, "zeit": time.time()})
    if live_kand:
        if not LIVE:
            for g, w in live_kand:
                log("DRY: [%s/%s] %s Spieler, wuerde auf den naechsten Autosave warten"
                    % (g["name"], w, spieler[g["name"]]))
        else:
            for (sp, w), sid in auf_autosave_warten(live_kand).items():
                if sid is False:
                    continue                   # Auto-Off waehrend des Wartens, kein Fehler
                ergebnis[(sp, w)] = sid
                if sid:
                    z.setdefault(schluessel(sp, w), {}).update(
                        {"live_zeit": time.time(), "letzter": sid, "zeit": time.time()})
    if LIVE:
        zustand_schreiben(z)
    ok = all(v for v in ergebnis.values())
    metrik_lauf(spieler, ok, ergebnis)
    return 0 if ok else 1


def probe_spiel(jetzt=None):
    """Das Spiel, das die Beitrittsprobe gerade geweckt hat, oder None (Markierung aus arbiter.py)."""
    try:
        return (arb._beitrittsprobe(jetzt) or {}).get("laeuft")
    except Exception:
        return None


def probe_vorher(g):
    """Vor dem Wecken: {welt: fingerabdruck} der aktiven Welt, wenn ihr Verlauf aktuell ist
    (gespeicherter Fingerabdruck = jetziger). Sonst {}: dann steht ein kalter Stand noch aus,
    und den darf die Probe nicht wegnehmen."""
    if not (isinstance(g.get("verlauf"), dict) and g.get("save")):
        return {}
    aktiv, ids = welten(g)
    w = aktiv or (ids[0] if ids else None)
    if not w:
        return {}
    fp = fingerabdruck(g, w)
    alt = zustand_lesen().get(schluessel(g["name"], w)) or {}
    return {w: fp} if alt.get("fp") == fp else {}


def probe_nachher(g, vorher, warten_s=900):
    """Nach dem Schlafenlegen: Welten, die seit probe_vorher nur die Probe geschrieben hat,
    bekommen den neuen Fingerabdruck ohne Stand. Rueckgabe: Liste der uebernommenen Welten.

    Unter der Laufsperre, sonst schriebe ein gleichzeitiger Lauf seinen alten Zustand drueber.
    Nichts uebernommen wird, wenn der Server noch laeuft (dann spielt jemand) oder der
    gespeicherte Fingerabdruck inzwischen ein anderer ist (ein Lauf hat dazwischen gearbeitet)."""
    if not vorher:
        return []
    if _unit_zustand(g) not in ("inactive", "failed"):
        log("[%s] Beitrittsprobe: Server laeuft noch, Fingerabdruck bleibt" % g["name"])
        return []
    os.makedirs(ARBEIT, mode=0o700, exist_ok=True)
    with open(os.path.join(ARBEIT, "lauf.lock"), "w") as lock:
        ende = time.time() + warten_s
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() >= ende:
                    log("[%s] Beitrittsprobe: Laufsperre nach %d s nicht frei, der naechste Lauf "
                        "legt einen kalten Stand an" % (g["name"], warten_s))
                    return []
                time.sleep(2)
        z = zustand_lesen()
        uebernommen = []
        for w, fp_vor in vorher.items():
            k = schluessel(g["name"], w)
            alt = z.get(k) or {}
            if alt.get("fp") != fp_vor:
                continue
            neu = fingerabdruck(g, w)
            if neu == fp_vor:
                continue
            alt.update({"fp": neu, "probe_zeit": time.time()})
            z[k] = alt
            uebernommen.append(w)
            log("[%s/%s] nur die Beitrittsprobe hat die Welt geschrieben: Fingerabdruck "
                "uebernommen, kein Stand%s" % (g["name"], w, "" if LIVE else " (DRY)"))
        if uebernommen and LIVE:
            zustand_schreiben(z)
        return uebernommen


# --------------------------------------------------------------------------- Metriken

def _prom_schreiben(name, zeilen):
    if not LIVE or not os.path.isdir(TEXTFILE):
        return
    p = os.path.join(TEXTFILE, name)
    with open(p + ".tmp", "w") as fh:
        fh.write("\n".join(zeilen) + "\n")
    os.replace(p + ".tmp", p)


def metrik_lauf(spieler, ok, ergebnis=None):
    """spielstand-verlauf.prom: nur der Lauf schreibt diese Datei. Pflege und Probe haben je
    eine eigene, damit keiner das Aggregat des anderen ueberschreibt."""
    z = zustand_lesen() if LIVE else {}
    jetzt = time.time()
    zl = ["# HELP spielstand_verlauf_stand_zeit Unixzeit des juengsten Verlauf-Stands je Welt",
          "# TYPE spielstand_verlauf_stand_zeit gauge"]
    for k, v in sorted(z.items()):
        sp, w = k.split("/", 1)
        zl.append('spielstand_verlauf_stand_zeit{spiel="%s",welt="%s"} %d'
                  % (sp, w, int(v.get("zeit", 0))))
    zl += ["# HELP spielstand_verlauf_ohne_stand_sekunden Sekunden mit Spielern seit dem letzten Live-Stand (0 = niemand da)",
           "# TYPE spielstand_verlauf_ohne_stand_sekunden gauge"]
    for g in verlauf_spiele():
        n = spieler.get(g["name"], 0) or 0
        aktiv, _ids = welten(g)
        v = z.get(schluessel(g["name"], aktiv or g["name"])) or {}
        seit = max(v.get("live_zeit", 0), v.get("kalt_zeit", 0))
        zl.append('spielstand_verlauf_ohne_stand_sekunden{spiel="%s"} %d'
                  % (g["name"], int(jetzt - seit) if (n > 0 and seit) else (0 if n <= 0 else 999999)))
    zl += ["# HELP spielstand_verlauf_fehler Der letzte Lauf konnte diesen Stand nicht anlegen",
           "# TYPE spielstand_verlauf_fehler gauge"]
    for (sp, w), sid in sorted((ergebnis or {}).items()):
        zl.append('spielstand_verlauf_fehler{spiel="%s",welt="%s"} %d' % (sp, w, 0 if sid else 1))
    zl += ["# HELP spielstand_verlauf_lauf_ok 1 wenn der letzte Lauf alle faelligen Staende angelegt hat",
           "# TYPE spielstand_verlauf_lauf_ok gauge", "spielstand_verlauf_lauf_ok %d" % (1 if ok else 0),
           "# HELP spielstand_verlauf_lauf_zeitstempel Unixzeit des letzten Laufs",
           "# TYPE spielstand_verlauf_lauf_zeitstempel gauge",
           "spielstand_verlauf_lauf_zeitstempel %d" % int(jetzt)]
    _prom_schreiben("spielstand-verlauf.prom", zl)


def _luecken_metrik(liste):
    zl = ["# HELP spielstand_verlauf_luecke_sekunden Gemessene Luecke Welt/Charaktere des juengsten Live-Stands",
          "# TYPE spielstand_verlauf_luecke_sekunden gauge"]
    letzte = {}
    for s in liste:
        if s["art"] == "live" and s["luecke"] not in (None, "keine"):
            letzte[(s["spiel"], s["welt"])] = s["luecke"]
    for (sp, w), l in sorted(letzte.items()):
        zl.append('spielstand_verlauf_luecke_sekunden{spiel="%s",welt="%s"} %s' % (sp, w, l))
    return zl


# --------------------------------------------------------------------------- --pflege

def cmd_pflege():
    """Taeglich: forget ueber alle Gruppen (faengt Welten, die seit Tagen keinen Stand
    bekamen), prune, check. Sonntags liest check alle Daten (das Repo ist lokal und klein)."""
    if not repo_bereit():
        return 1 if LIVE else 0
    if not LIVE:
        log("DRY: forget --group-by paths %s; prune; check" % " ".join(BEHALTEN))
        return 0
    ok = True
    tief = datetime.now().weekday() == 6
    check_ok = False
    for schritt, args, frist in (
            ("forget", ["forget", "--quiet", "--group-by", "paths"] + BEHALTEN, 1800),
            ("prune", ["prune", "--max-unused", "5%"], 3600),
            ("check", ["check"] + (["--read-data"] if tief else []), 3600)):
        rc, _o, err = restic(*args, timeout=frist)
        if rc != 0:
            ok = False
            log("FEHLER %s rc=%d %s" % (schritt, rc, err.strip()[-300:]))
        elif schritt == "check":
            check_ok = True
    rc, out, _e = restic("stats", "--json", "--mode", "raw-data", timeout=600)
    groesse = (json.loads(out or "{}") or {}).get("total_size", 0) if rc == 0 else 0
    try:
        liste = staende()
    except RuntimeError:
        liste = []
    zl = ["# HELP spielstand_verlauf_pflege_ok 1 wenn forget, prune und check sauber liefen",
          "# TYPE spielstand_verlauf_pflege_ok gauge", "spielstand_verlauf_pflege_ok %d" % ok,
          "# HELP spielstand_verlauf_check_ok 1 wenn restic check sauber war",
          "# TYPE spielstand_verlauf_check_ok gauge", "spielstand_verlauf_check_ok %d" % check_ok,
          "# HELP spielstand_verlauf_check_tief 1 wenn dieser check alle Daten gelesen hat",
          "# TYPE spielstand_verlauf_check_tief gauge", "spielstand_verlauf_check_tief %d" % tief,
          "# HELP spielstand_verlauf_repo_bytes Belegter Platz des Repos (komprimiert, dedupliziert)",
          "# TYPE spielstand_verlauf_repo_bytes gauge", "spielstand_verlauf_repo_bytes %d" % groesse,
          "# HELP spielstand_verlauf_staende Anzahl Staende im Repo",
          "# TYPE spielstand_verlauf_staende gauge", "spielstand_verlauf_staende %d" % len(liste),
          "# HELP spielstand_verlauf_pflege_zeitstempel Unixzeit der letzten Pflege",
          "# TYPE spielstand_verlauf_pflege_zeitstempel gauge",
          "spielstand_verlauf_pflege_zeitstempel %d" % int(time.time())]
    _prom_schreiben("spielstand-verlauf-pflege.prom", zl + _luecken_metrik(liste))
    log("Pflege %s: %d Staende, %.1f MiB" % ("ok" if ok else "MIT FEHLERN", len(liste),
                                             groesse / 1048576.0))
    return 0 if ok else 1


# --------------------------------------------------------------------------- --probe

def _zurueckholen(stand, ziel):
    """Stand nach ziel/ holen. Rueckgabe: Wurzel, unter der die Spiel-Pfade liegen."""
    rc, _o, err = restic("restore", stand["voll"], "--target", ziel, timeout=1800)
    if rc != 0:
        raise RuntimeError("restore rc=%d %s" % (rc, err.strip()[-200:]))
    return os.path.join(ziel, stand["pfad"].lstrip("/"))


def _manifest_vergleich(wurzel):
    """Jede Datei gegen die sha256 aus VERLAUF.json, die beim Anlegen geschrieben wurde."""
    with open(os.path.join(wurzel, "VERLAUF.json")) as fh:
        man = json.load(fh)
    fehler = []
    for rel, info in man["dateien"].items():
        p = os.path.join(wurzel, rel)
        if not os.path.isfile(p):
            fehler.append("fehlt: %s" % rel)
        elif _sha(p) != info["sha256"]:
            fehler.append("Pruefsumme weicht ab: %s" % rel)
    return man, fehler


def cmd_probe():
    """Woechentlich: den juengsten Stand JEDER Welt zurueckholen und pruefen (Weltformat,
    Charaktere, Pruefsummen gegen das Manifest). Startet keinen Server; das tut
    terraria-server/scripts/restore-verify.sh, der braucht ~1,6 GiB und laeuft von Hand."""
    if not os.path.isfile(os.path.join(REPO, "config")):
        log("kein Repo, keine Probe")
        return 1 if LIVE else 0
    liste = staende()
    juengste = {}
    for s in liste:
        juengste[(s["spiel"], s["welt"])] = s
    if not LIVE:
        log("DRY: wuerde %d Staende zurueckholen und pruefen" % len(juengste))
        return 0
    zl = ["# HELP spielstand_verlauf_probe_ok 1 wenn der juengste Stand dieser Welt zurueckgeholt und geprueft wurde",
          "# TYPE spielstand_verlauf_probe_ok gauge"]
    alles = True
    for (sp, w), s in sorted(juengste.items()):
        g = arb.game_by_name(sp)
        tmp = tempfile.mkdtemp(prefix="verlauf-probe-", dir="/var/tmp")
        try:
            wurzel = _zurueckholen(s, tmp)
            _man, fehler = _manifest_vergleich(wurzel)
            if g:
                fehler += _pruefen(g, w, wurzel)
            else:
                fehler.append("Spiel steht nicht mehr in der Registry")
        except Exception as e:
            fehler = [str(e)]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ok = not fehler
        alles &= ok
        log("[%s/%s] Probe %s: %s" % (sp, w, s["id"], "ok" if ok else "; ".join(fehler)))
        zl.append('spielstand_verlauf_probe_ok{spiel="%s",welt="%s"} %d' % (sp, w, ok))
    zl += ["# HELP spielstand_verlauf_probe_zeitstempel Unixzeit der letzten Rueckspielprobe",
           "# TYPE spielstand_verlauf_probe_zeitstempel gauge",
           "spielstand_verlauf_probe_zeitstempel %d" % int(time.time())]
    _prom_schreiben("spielstand-verlauf-probe.prom", zl)
    return 0 if alles else 1


# --------------------------------------------------------------------------- --liste

def cmd_liste(spiel, welt=None):
    liste = staende(spiel, welt)
    g = arb.game_by_name(spiel) or {}
    # charaktere: es gibt serverseitige Charaktere, --nur-charaktere hat ein Ziel (Dashboard).
    # Fuer einen Rollback zuerst kalte Staende: dort ist die Luecke Welt/Charaktere null.
    print(json.dumps({"spiel": spiel, "staende": list(reversed(liste)),
                      "charaktere": bool(isinstance(g.get("verlauf"), dict) and charaktere_dir(g)),
                      "inventare_in_welt": bool((g.get("verlauf") or {}).get("inventare_in_welt")),
                      "hinweis": "art=kalt ist exakt konsistent; art=live hat die genannte "
                                 "Luecke in Sekunden zwischen Welt und Charakteren"},
                     indent=1, ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- --zurueckspielen

def _arbiter_cli(*args, timeout=900):
    cmd = [sys.executable, ARBITER_PY] + (["--live"] if LIVE else []) + list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def _modsatz_gleich(g, wurzel):
    """Stimmt die Mod-Liste des Stands mit der heutigen ueberein? Eine Welt, die mit einem
    anderen Satz geschrieben wurde, laedt womoeglich ohne die Inhalte eines Mods."""
    parent = g["save"]["parent"]
    for rel in (g["verlauf"].get("beiwerk") or []):
        if not rel.endswith(("enabled.json", "mod-list.json")):
            continue
        try:
            with open(os.path.join(wurzel, rel)) as a, open(os.path.join(parent, rel)) as b:
                return _mods_an(json.load(a)) == _mods_an(json.load(b))
        except (OSError, ValueError, TypeError, AttributeError):
            return False
    return True


def _mods_an(daten):
    """Eingeschaltete Mods als sortierte Liste. tModLoader: enabled.json ist eine Namensliste.
    Factorio: mod-list.json ist {"mods": [{"name", "enabled"}]}; nur die eingeschalteten zaehlen."""
    if isinstance(daten, dict):
        return sorted(m["name"] for m in daten.get("mods", []) if m.get("enabled"))
    return sorted(daten)


def cmd_zurueckspielen(spiel, sid, laufend=False, starten=False, trotz_modsatz=False,
                       nur_charaktere=False):
    """Rollback auf einen Verlauf-Stand. rc: 0 ok, 1 Fehler, 4 laeuft/Spieler, 5 unbekannt.

    Reihenfolge, und keine darf fehlen (Vorgabe 2026-11-11):
      1. Server laeuft? Ohne --laufend Abbruch. Mit --laufend: Ansage, 10-s-Ansage, sauber
         stoppen ueber den Arbiter (SIGINT = Welt gespeichert).
      2. Wartung an: kein Weckweg (auch kein Greeter) darf den Server mitten im Einspielen
         hochziehen.
      3. ZWEI Sicherheitsstaende des Ist-Zustands: einer im Arbiter-Topf vor-einspielen
         (der bekannte Rueckweg ueber Dashboard und --restore) und einer hier mit
         art=vor-rollback (wird nie rotiert). Scheitert einer, wird NICHT eingespielt.
      4. Stand zurueckholen, gegen Manifest und Weltformat pruefen, Mod-Satz vergleichen.
      5. Dateien einzeln ersetzen (temporaere Datei + rename). Charaktere, die es im Stand
         nicht gab, bleiben liegen: wer seither neu dazukam, verliert nichts.
         Mit nur_charaktere kommen ausschliesslich die Dateien unter verlauf.charaktere
         zurueck; Welt und Begleitdateien bleiben, wie sie sind (Inventar-Rollback).
      6. Wartung aus, und mit --starten oder wenn er vorher lief: Neustart ueber den Arbiter.
    """
    g = arb.game_by_name(spiel)
    if not g or not isinstance(g.get("verlauf"), dict):
        log("ABGELEHNT: '%s' hat keinen Verlauf" % spiel)
        return 5
    try:
        stand = next((s for s in staende(spiel) if s["id"] == sid or s["voll"].startswith(sid)), None)
    except RuntimeError as e:
        log("FEHLER: %s" % e)
        return 1
    if not stand:
        log("ABGELEHNT: Stand '%s' gehoert nicht zu '%s'" % (sid, spiel))
        return 5
    welt = stand["welt"]
    cdir = charaktere_dir(g)
    if nur_charaktere and not cdir:
        log("ABGELEHNT: '%s' hat keine serverseitigen Charaktere, --nur-charaktere geht ins Leere" % spiel)
        return 5
    if not cdir and not g["verlauf"].get("inventare_in_welt"):
        log("HINWEIS: auf '%s' liegen die Charaktere bei den Spielern. Was seit dem Stand aus "
            "Truhen genommen wurde, haben sie danach doppelt." % spiel)
    if stand["art"] == "live":
        log("HINWEIS: Live-Stand, Luecke Welt/Charaktere %s s" % stand["luecke"])
    lief = _unit_zustand(g) == "active"
    if lief:
        n = arb.game_players(g)
        if not laufend:
            log("ABGELEHNT: Server laeuft (%s Spieler). Erst stoppen oder --laufend" % n)
            return 4
        # Ein Stand einer anderen Welt: der Neustart danach liefe in DIESER Welt und
        # stellte die aktive Welt still um (cmd_restore verhindert das mit welt_vorher).
        if arb.game_multi_world(spiel):
            aktiv, _alle = arb.world_info(spiel)
            if aktiv and aktiv != welt:
                log("ABGELEHNT: Stand gehoert zur Welt '%s', aktiv ist '%s'. Erst stoppen." % (welt, aktiv))
                return 4
    if not LIVE:
        log("DRY: wuerde %s/%s auf %s (%s, %s) zuruecksetzen%s%s" % (
            spiel, welt, stand["id"], stand["art"], stand["zeit"][:19],
            " (nur Charaktere, Welt bleibt)" if nur_charaktere else "",
            ", vorher ansagen und stoppen" if lief else ""))
        return 0

    arb.DRY = False
    # Merkdatei fuer die Selbstheilung: stirbt dieser Prozess mitten im Rollback (SIGKILL,
    # Absturz, Stromausfall), hebt der naechste --lauf Wartung und Reste auf (_rollback_heilen).
    _merker_schreiben(spiel, {"pid": os.getpid(), "start": time.time(), "welt": welt,
                              "lief": lief, "starten": starten, "stand": stand["id"]})
    # Wartung VOR dem Stoppen: sonst startet nach dem Stopp der Greeter, und ein Spieler,
    # der sofort neu verbindet, weckt den Server mitten ins Einspielen.
    rc, out = _arbiter_cli("--wartung-an", spiel, "--reparatur", "--grund", "Rollback auf Verlauf-Stand %s" % sid)
    if rc != 0:
        log("ABGEBROCHEN: Wartung liess sich nicht setzen (%s)" % out[-200:])
        _merker_weg(spiel)
        return 1
    erfolg, sid3 = False, None
    try:
        if lief:
            arb.ankuendigen(g, "Die Welt wird in %d Sekunden auf einen frueheren Stand zurueckgesetzt" % VORWARNUNG_S)
            time.sleep(max(0, VORWARNUNG_S - 10))
            arb.ankuendigen(g, "Zuruecksetzen in 10 Sekunden, bitte gleich neu verbinden")
            time.sleep(10)
            rc, out = _arbiter_cli("--sleep", spiel)
            if rc != 0 or _unit_zustand(g) == "active":
                log("ABGEBROCHEN: Server liess sich nicht stoppen (%s)" % out[-200:])
                return 1
        rc1, out1 = _arbiter_cli("--snapshot", spiel, *(["--world", welt] if arb.game_multi_world(spiel) else []),
                                 "--topf", "vor-einspielen", "--owner")
        sid2 = stand_anlegen(g, welt, "vor-rollback", zusatz={
            "vor_rollback_auf": stand["voll"], "vor_rollback_aufzeit": _epoch(stand["zeit"])})
        if rc1 != 0 or not sid2:
            log("ABGEBROCHEN: Sicherheitsstand fehlt (Topf rc=%d, Verlauf=%s). Nichts eingespielt."
                % (rc1, sid2))
            return 1
        log("Sicherheitsstaende: Topf vor-einspielen + Verlauf %s" % sid2)
        tmp = tempfile.mkdtemp(prefix="verlauf-rollback-", dir="/var/tmp")
        try:
            wurzel = _zurueckholen(stand, tmp)
            man, fehler = _manifest_vergleich(wurzel)
            fehler += _pruefen(g, welt, wurzel)
            if not trotz_modsatz and not _modsatz_gleich(g, wurzel):
                fehler.append("Mod-Satz des Stands weicht vom heutigen ab (--trotz-modsatz, wenn gewollt)")
            if fehler:
                log("ABGEBROCHEN, nichts eingespielt: %s" % "; ".join(fehler))
                return 1
            parent = g["save"]["parent"]
            st = os.stat(parent)
            beiwerk = set(g["verlauf"].get("beiwerk") or [])
            rels = [rel for rel in man["dateien"]
                    if rel not in beiwerk                  # Mod-Listen sind Zustand des Wirts
                    and (not nur_charaktere or rel.startswith(cdir + "/"))]  # Welt bleibt
            # Zwei Schritte: erst ALLE Dateien als .verlauf-tmp neben das Ziel legen, dann
            # umbenennen. Scheitert das Kopieren (Platte voll, Lesefehler), ist noch nichts
            # ersetzt und die Reste gehen weg. Vorher wurde Datei fuer Datei ersetzt, und ein
            # Fehler in der Mitte hinterliess Welt und Charaktere aus zwei Staenden.
            bereit = []
            try:
                for rel in rels:
                    ziel = os.path.join(parent, rel)
                    os.makedirs(os.path.dirname(ziel), exist_ok=True)
                    shutil.copy2(os.path.join(wurzel, rel), ziel + ".verlauf-tmp")
                    os.chown(ziel + ".verlauf-tmp", st.st_uid, st.st_gid)
                    bereit.append(ziel)
            except OSError as e:
                for ziel in bereit:
                    _weg(ziel + ".verlauf-tmp")
                _weg(os.path.join(parent, rel) + ".verlauf-tmp")
                log("ABGEBROCHEN, nichts eingespielt: Bereitlegen scheiterte bei %s (%s)" % (rel, e))
                return 1
            for ziel in bereit:
                os.replace(ziel + ".verlauf-tmp", ziel)
            if not nur_charaktere:
                for rel in ueberzaehlige(g, welt, rels):
                    _weg(os.path.join(parent, rel))
                    log("entfernt (neuer als der Stand): %s" % rel)
            n = len(bereit)
            if n == 0:
                log("ABGEBROCHEN, nichts eingespielt: Stand %s enthaelt keine Dateien unter %s/"
                    % (stand["id"], cdir))
                return 1
            log("%d Dateien von Stand %s eingespielt (%s/%s%s)" % (
                n, stand["id"], spiel, welt, ", nur Charaktere" if nur_charaktere else ""))
            erfolg = True
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        sid3 = stand_anlegen(g, welt, "nach-rollback", zusatz={
            "vor_rollback_auf": stand["voll"], "vor_rollback_aufzeit": _epoch(stand["zeit"])}) if erfolg else None
        if erfolg and not sid3:
            log("WARNUNG: Stand nach-rollback fehlt, der naechste Lauf legt einen kalten an")
    finally:
        _arbiter_cli("--wartung-aus", spiel)
        if erfolg and sid3:
            # Ein kalter Stand des eingespielten Zustands waere eine Kopie von nach-rollback;
            # der naechste Lauf soll ihn nicht anlegen. Fehlt nach-rollback, bleibt der alte
            # Fingerabdruck stehen und der Lauf holt den Stand nach (sobald der Server ruht).
            z = zustand_lesen()
            z.setdefault(schluessel(spiel, welt), {})["fp"] = fingerabdruck(g, welt)
            zustand_schreiben(z)
        # Auch bei Abbruch: lief der Server vorher, laeuft er danach wieder, dann eben
        # mit dem unveraenderten Stand. Ein abgebrochener Rollback darf keinen Ausfall
        # hinterlassen.
        if (lief and _unit_zustand(g) != "active") or (erfolg and starten):
            _neu_starten(g, welt)
        _merker_weg(spiel)
    return 0 if erfolg else 1


# --------------------------------------------------------------------------- Selbstheilung

def _epoch(iso):
    """restic-Zeit (Nanosekunden, Zeitzone) als Epoche; None, wenn unlesbar."""
    import datetime, re
    try:
        return datetime.datetime.fromisoformat(re.sub(r"\.\d+", "", iso)).timestamp()
    except (TypeError, ValueError):
        return None


def _weg(pfad):
    try:
        os.remove(pfad)
    except OSError:
        pass


def _merker(spiel):
    return os.path.join(ARBEIT, "rollback-%s.json" % spiel)


def _merker_schreiben(spiel, daten):
    with open(_merker(spiel) + ".tmp", "w") as fh:
        json.dump(daten, fh)
    os.replace(_merker(spiel) + ".tmp", _merker(spiel))


def _merker_weg(spiel):
    _weg(_merker(spiel))


def _rollback_heilen():
    """Reste eines abgebrochenen Rollbacks aufraeumen. Laeuft am Anfang von --lauf, also mit
    der Sperre: haelt dieser Prozess sie, lebt kein Rollback mehr. Rueckgabe: geheilte Spiele.

    Liegt ein Merker, starb der Rollback zwischen Wartung-an und Ende. Dann: .verlauf-tmp-Reste
    weg (ersetzt wurde mit ihnen noch nichts), Wartung aus (sonst bleibt das Spiel gegen jeden
    Weckweg gesperrt, bis SpielWartungVergessen nach 6 h meldet), und lief der Server vorher,
    wird er wieder gestartet. Die Dateien selbst bleiben, wie sie sind: entweder noch ganz der
    alte Stand oder schon ganz der neue (das Umbenennen ist der einzige Schritt dazwischen),
    und beide liegen als Stand vor (vor-rollback, Ziel)."""
    geheilt = []
    for p in sorted(glob.glob(os.path.join(ARBEIT, "rollback-*.json"))):
        spiel = os.path.basename(p)[len("rollback-"):-len(".json")]
        try:
            with open(p) as fh:
                m = json.load(fh)
        except (OSError, ValueError):
            m = {}
        g = arb.game_by_name(spiel)
        if not g:
            _weg(p)
            continue
        log("SELBSTHEILUNG: Rollback %s auf %s (seit %s) wurde nicht beendet" % (
            spiel, m.get("stand"), time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("start", 0)))))
        if not LIVE:
            log("DRY: wuerde Reste entfernen, Wartung aufheben%s" % (", neu starten" if m.get("lief") else ""))
            continue
        parent = g["save"]["parent"]
        for rest in glob.glob(os.path.join(parent, "**", "*.verlauf-tmp"), recursive=True):
            _weg(rest)
        rc, out = _arbiter_cli("--wartung-aus", spiel)
        if rc != 0:
            log("SELBSTHEILUNG unvollstaendig: Wartung liess sich nicht aufheben (%s)" % out[-200:])
            continue
        if m.get("lief") and _unit_zustand(g) != "active":
            _neu_starten(g, m.get("welt"))
        _weg(p)
        geheilt.append(spiel)
    return geheilt


def _neu_starten(g, welt):
    """Kontrollierter Start ueber den Arbiter (Greeter weg, Weltskript, Modsatz-Pruefung im
    Startskript), dann warten, bis der Dienst aktiv ist und der Port antwortet."""
    spiel = g["name"]
    args = ["--wake", spiel] + (["--world", welt] if arb.game_multi_world(spiel) else [])
    rc, out = _arbiter_cli(*args)
    for _ in range(90):
        if _unit_zustand(g) == "active" and arb.game_players(g) >= 0:
            log("Neustart ok (%s/%s)" % (spiel, welt))
            return True
        time.sleep(2)
    log("Neustart NICHT bestaetigt (%s/%s, rc=%s): %s" % (spiel, welt, rc, out[-200:]))
    return False


# --------------------------------------------------------------------------- main

def main(argv):
    global LIVE
    LIVE = "--live" in argv
    a = [x for x in argv if x != "--live"]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    lade_arbiter()
    os.makedirs(ARBEIT, mode=0o700, exist_ok=True)
    # --liste liest nur (restic snapshots) und wartet nicht auf die Sperre: ein Lauf, der
    # auf den Autosave wartet, haelt sie bis zu 11 min, und der Chat-Reset lief dann in sein
    # Timeout, ohne im Spiel zu antworten.
    if a[0] == "--liste" and len(a) > 1:
        return cmd_liste(a[1], a[a.index("--welt") + 1] if "--welt" in a[:-1] else None)
    # SIGTERM (systemctl stop/restart des Chat-Dienstes, der den Rollback als Kind startet)
    # beendete Python ohne finally: Wartung blieb an, der Server aus. Als SystemExit laufen
    # die finally-Bloecke (Wartung aus, Neustart). Fuer SIGKILL bleibt _rollback_heilen.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    lock = open(os.path.join(ARBEIT, "lauf.lock"), "w")
    # Lauf, Pflege, Probe und Rollback schliessen sich aus. Ein Lauf, der auf einen
    # Autosave wartet, haelt die Sperre bis zu 11 min; die anderen warten dann.
    fcntl.flock(lock, fcntl.LOCK_EX)
    def wert(flag):
        return a[a.index(flag) + 1] if flag in a and a.index(flag) + 1 < len(a) else None
    if a[0] == "--lauf":
        return cmd_lauf()
    if a[0] == "--pflege":
        return cmd_pflege()
    if a[0] == "--probe":
        return cmd_probe()
    if a[0] == "--liste" and len(a) > 1:
        return cmd_liste(a[1], wert("--welt"))
    if a[0] == "--zurueckspielen" and len(a) > 2:
        return cmd_zurueckspielen(a[1], a[2], laufend="--laufend" in a, starten="--starten" in a,
                                  trotz_modsatz="--trotz-modsatz" in a,
                                  nur_charaktere="--nur-charaktere" in a)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
