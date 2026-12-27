#!/usr/bin/env python3
"""Naechtliche Beitrittsprobe je Spiel (seit 2026-12-25).

Ein offener Port beweist wenig: solange ein Spiel schlaeft, haelt ein Platzhalter (Greeter)
seinen Port und beantwortet sogar die Steam-Abfrage. Ein Server, der still kaputt ist
(Mod fehlt, Welt laedt nicht, Programmstand passt nicht), faellt so erst auf, wenn jemand
spielen will. Diese Probe weckt deshalb jede Nacht jedes Spiel einzeln ueber den Arbiter,
wartet, bis der ECHTE Server antwortet, und spricht ihn dann ueber sein eigenes Protokoll an:

  stufe beitritt  Terraria: Verbindungsanfrage (Nachricht 1), jede Antwort des Spiels
                  (2 Kick, 3 Platz zugewiesen, 37 Passwort) zaehlt. Danach sofort trennen.
  stufe abfrage   Steam-Spiele (Valheim, Zomboid, Avorion, DayZ): A2S_INFO. Ein echter
                  Beitritt braucht Steam-Anmeldung, das geht von hier nicht.
                  Minecraft: Server List Ping an den Proxy UND RCON am Backend (der Proxy
                  antwortet auch ohne Backend).
  stufe lokal     Factorio (RCON) und Astroneer (Konsole): nur die Probe des Arbiters.

Die Stufe steht im Ergebnis, damit ein Gruen nie mehr behauptet, als geprueft wurde.
Gesprochen wird die Adresse BEITRITT_ADRESSE (oeffentliche IP des Wirts): so faellt auch
ein Server auf, der nur noch an 127.0.0.1 bindet. ufw sieht dieser Weg nicht (lo).

Ein Spiel wird uebersprungen, wenn jemand spielt, es in Wartung ist oder seine aktive Welt
auf einen Programmstand festgelegt ist (ein Wecken taeuschte dann das Programm). Was die
Probe geweckt hat, legt sie wieder schlafen; was schon lief, bleibt laufen.

Seit 2026-12-27 klammert sie das Wecken fuer spielstand-verlauf (probe_vorher/probe_nachher):
hat nur sie die Welt geschrieben, gibt es keinen kalten Stand dafuer. Vorher bekam jede
geweckte Welt jede Nacht einen, und das schob das Rotationsfenster ruhender Welten nach vorn.
Bei DayZ wartet sie ueber probe.bereit_journal auf 'Player connect enabled', nicht auf A2S.

Ergebnis: BEITRITT_ERGEBNIS (JSON, liest der Arbiter fuer status.json) und
TEXTFILE_DIR/beitrittsprobe.prom (spiel_beitrittsprobe_ok, _zeitstempel).

  beitrittsprobe.py              alle Spiele, ohne --live nur ansehen (nichts wecken)
  beitrittsprobe.py --live       wirklich wecken und pruefen
  beitrittsprobe.py --nur NAME   nur dieses Spiel (mehrfach moeglich)
"""
import importlib.util, json, os, socket, struct, sys, time

HIER = os.path.dirname(os.path.abspath(__file__))
ERGEBNIS = os.environ.get("BEITRITT_ERGEBNIS", "/var/lib/game-arbiter/beitrittsprobe.json")
LAEUFT = os.environ.get("BEITRITT_LAEUFT", "/var/lib/game-arbiter/beitrittsprobe.laeuft")
TEXTFILE_DIR = os.environ.get("TEXTFILE_DIR", "")
ADRESSE = os.environ.get("BEITRITT_ADRESSE", "127.0.0.1")
MC_PORT = int(os.environ.get("BEITRITT_MC_PORT", "25565"))
WARTEN_S = int(os.environ.get("BEITRITT_WARTEN_S", "420"))
INTERVALL_S = 10
HANDSHAKE_VERSUCHE = 3
HANDSHAKE_PAUSE_S = 15
TIMEOUT_S = 8

TERRARIA_FASSUNG = "Terraria279"
TERRARIA_ANTWORTEN = {2: "kick", 3: "platz", 37: "passwort"}


def sagen(*teile):
    print(time.strftime("%H:%M:%S"), *teile, flush=True)


def _lade(datei, modname):
    alt = sys.argv
    sys.argv = [datei]
    try:
        spec = importlib.util.spec_from_file_location(modname, os.path.join(HIER, datei))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    finally:
        sys.argv = alt


# --------------------------------------------------------------------------- Protokolle

def _netstring(text):
    """Laenge als 7-Bit-Varint plus UTF-8 (BinaryWriter.Write(string) in .NET)."""
    roh = text.encode("utf-8")
    n, kopf = len(roh), b""
    while True:
        b = n & 0x7F
        n >>= 7
        kopf += bytes([b | (0x80 if n else 0)])
        if not n:
            return kopf + roh


def terraria_anfrage(fassung=TERRARIA_FASSUNG):
    rumpf = bytes([1]) + _netstring(fassung)
    return struct.pack("<H", len(rumpf) + 2) + rumpf


def terraria_antwort_lesen(daten):
    """Nachrichtentyp aus der ersten Antwort, None wenn das kein Terraria-Paket ist."""
    if not daten or len(daten) < 3:
        return None
    laenge = struct.unpack("<H", daten[:2])[0]
    if laenge < 3 or laenge > 65535:
        return None
    return daten[2] if daten[2] in TERRARIA_ANTWORTEN else None


def terraria_pruefen(ip, port, timeout=TIMEOUT_S):
    s = socket.create_connection((ip, port), timeout=timeout)
    try:
        s.settimeout(timeout)
        s.sendall(terraria_anfrage())
        daten = s.recv(64)
    finally:
        s.close()
    typ = terraria_antwort_lesen(daten)
    if typ is None:
        return False, "keine Terraria-Antwort (%d Bytes)" % len(daten or b"")
    return True, "Antwort %d (%s)" % (typ, TERRARIA_ANTWORTEN[typ])


def _varint(n):
    n &= 0xFFFFFFFF
    aus = b""
    while True:
        b = n & 0x7F
        n >>= 7
        aus += bytes([b | (0x80 if n else 0)])
        if not n:
            return aus


def _varint_lesen(daten, pos):
    wert, schieb = 0, 0
    while True:
        if pos >= len(daten) or schieb > 28:
            raise ValueError("varint")
        b = daten[pos]
        pos += 1
        wert |= (b & 0x7F) << schieb
        schieb += 7
        if not b & 0x80:
            return wert, pos


def mc_anfrage(host, port):
    rumpf = (_varint(0) + _varint(-1) + _varint(len(host.encode())) + host.encode()
             + struct.pack(">H", port) + _varint(1))
    return _varint(len(rumpf)) + rumpf + _varint(1) + _varint(0)


def mc_antwort_lesen(daten):
    """Status-JSON aus der Antwort, None wenn sie keins enthaelt."""
    try:
        _, pos = _varint_lesen(daten, 0)
        pid, pos = _varint_lesen(daten, pos)
        if pid != 0:
            return None
        n, pos = _varint_lesen(daten, pos)
        wert = json.loads(daten[pos:pos + n].decode("utf-8"))
        return wert if isinstance(wert, dict) and "version" in wert else None
    except (ValueError, UnicodeDecodeError):
        return None


def mc_pruefen(ip, port, timeout=TIMEOUT_S):
    s = socket.create_connection((ip, port), timeout=timeout)
    try:
        s.settimeout(timeout)
        s.sendall(mc_anfrage(ip, port))
        daten = b""
        while True:
            ch = s.recv(65536)
            if not ch:
                break
            daten += ch
            if mc_antwort_lesen(daten) is not None:
                break
    finally:
        s.close()
    st = mc_antwort_lesen(daten)
    if st is None:
        return False, "keine Statusantwort"
    return True, "Proxy %s" % str((st.get("version") or {}).get("name", "?"))[:40]


# --------------------------------------------------------------------------- Ablauf

def stufe(g):
    t = (g.get("probe") or {}).get("type")
    if t == "tcp-conn":
        return "beitritt"
    if t in ("a2s", "rcon-cli"):
        return "abfrage"
    return "lokal"


def handshake(arb, g, adresse=None):
    """(ok, text) gegen den laufenden, erreichbaren Server."""
    adresse = adresse or ADRESSE
    p = g.get("probe") or {}
    t = p.get("type")
    try:
        if t == "tcp-conn":
            return terraria_pruefen(adresse, p["port"])
        if t == "a2s":
            n = arb._a2s_players(adresse, p["port"])
            return (n >= 0), ("A2S %d Spieler" % n if n >= 0 else "keine A2S-Antwort")
        if t == "rcon-cli":
            ok, text = mc_pruefen(adresse, MC_PORT)
            if not ok:
                return ok, text
            n = arb.game_players(g)
            return (n >= 0), ("%s, Backend %s" % (text, "antwortet" if n >= 0 else "stumm"))
        n = arb.game_players(g)
        return (n >= 0), ("Probe %d Spieler" % n if n >= 0 else "Probe ohne Antwort")
    except (OSError, KeyError) as e:
        return False, "%s: %s" % (type(e).__name__, e)


def ueberspringen(sa, name, z, wartung):
    """Grund oder None."""
    if (z.get("players") or 0) > 0:
        return "es spielt jemand"
    if name in wartung:
        return "Wartung"
    aktiv = sa.aktive_welt(name)
    if aktiv and aktiv in sa.festgelegte(name):
        return "aktive Welt auf einen Stand festgelegt"
    return None


def markieren(name):
    try:
        os.makedirs(os.path.dirname(LAEUFT), exist_ok=True)
        if name:
            with open(LAEUFT, "w") as fh:
                json.dump({"spiel": name, "seit": int(time.time())}, fh)
        elif os.path.exists(LAEUFT):
            os.remove(LAEUFT)
    except OSError:
        pass


def _klammer(verlauf, was, *args):
    """probe_vorher/probe_nachher in spielstand-verlauf. Ein Fehler dort darf die Probe nie
    kippen: dann bekommt die Welt eben wie vor 2026-12-27 einen kalten Stand."""
    if verlauf is None:
        return None
    try:
        return getattr(verlauf, was)(*args)
    except Exception as e:
        sagen("   Verlauf %s: %s: %s" % (was, type(e).__name__, e))
        return None


def ein_spiel(arb, sa, g, wartung, live, warten_s=WARTEN_S, schlaf=time.sleep, verlauf=None):
    name = g["name"]
    beginn = time.time()
    erg = {"zeit": int(beginn), "stufe": stufe(g)}
    z = sa.zustand(name)
    if z.get("error"):
        erg.update(ergebnis="fehler", grund="Zustand unlesbar (%s)" % z["error"])
        return erg
    grund = ueberspringen(sa, name, z, wartung)
    if grund:
        erg.update(ergebnis="uebersprungen", grund=grund)
        return erg
    lief = bool(z.get("service_active"))
    if not live:
        erg.update(ergebnis="uebersprungen", grund="Ansicht ohne --live (%s)" % ("laeuft" if lief else "schlaeft"))
        return erg
    markieren(name)
    vorher = {}
    try:
        if not lief:
            # Fingerabdruck VOR dem Wecken: nur wenn der Verlauf aktuell ist, darf die
            # Aenderung durch die Probe spaeter ohne Stand uebernommen werden.
            vorher = _klammer(verlauf, "probe_vorher", g) or {}
            rc, out = sa.arbiter("--wake", name, live=True)
            if rc != 0:
                letzte = (out.strip().splitlines() or ["ohne Ausgabe"])[-1][:200]
                knapp = any(w in letzte.lower() for w in ("speicher", "ram", "free"))
                erg.update(ergebnis="uebersprungen" if knapp else "fehler",
                           grund=("Start abgelehnt: %s" % letzte))
                return erg
        erreichbar = bool(z.get("reachable"))
        while not erreichbar and time.time() - beginn < warten_s:
            schlaf(INTERVALL_S)
            z = sa.zustand(name)
            if z.get("reachable"):
                erreichbar = True
            elif not z.get("service_active") and time.time() - beginn > 60:
                break
        if not erreichbar:
            erg.update(ergebnis="fehler", grund="nicht erreichbar nach %d s" % int(time.time() - beginn))
        else:
            for versuch in range(1, HANDSHAKE_VERSUCHE + 1):
                ok, text = handshake(arb, g)
                if ok or versuch == HANDSHAKE_VERSUCHE:
                    break
                schlaf(HANDSHAKE_PAUSE_S)
            if versuch > 1:
                text = "%s (Versuch %d)" % (text, versuch)
            erg.update(ergebnis="ok" if ok else "fehler", grund=text)
    finally:
        if not lief:
            if sa.schlafen_wenn_leer(name) and vorher:
                ohne = _klammer(verlauf, "probe_nachher", g, vorher)
                if ohne:
                    erg["ohne_stand"] = ohne
        markieren(None)
        erg["dauer_s"] = int(time.time() - beginn)
    return erg


def prom_text(ergebnisse, jetzt):
    zeilen = ["# HELP spiel_beitrittsprobe_ok 1 = Beitrittsprobe bestanden, 0 = gescheitert "
              "(uebersprungene Spiele fehlen)",
              "# TYPE spiel_beitrittsprobe_ok gauge"]
    for name in sorted(ergebnisse):
        e = ergebnisse[name]
        if e.get("ergebnis") in ("ok", "fehler"):
            zeilen.append('spiel_beitrittsprobe_ok{spiel="%s",stufe="%s"} %d'
                          % (name, e.get("stufe", "?"), 1 if e["ergebnis"] == "ok" else 0))
    zeilen += ["# HELP spiel_beitrittsprobe_zeitstempel Ende des letzten Laufs (Unix)",
               "# TYPE spiel_beitrittsprobe_zeitstempel gauge",
               "spiel_beitrittsprobe_zeitstempel %d" % jetzt]
    return "\n".join(zeilen) + "\n"


def _schreiben(pfad, text):
    os.makedirs(os.path.dirname(pfad), exist_ok=True)
    tmp = pfad + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(text)
    os.replace(tmp, pfad)


def main(argv):
    live = "--live" in argv
    nur = [argv[i + 1] for i, a in enumerate(argv) if a == "--nur" and i + 1 < len(argv)]
    arb = _lade("arbiter.py", "arb_beitritt")
    sa = _lade("spiel-aktualisieren.py", "sa_beitritt")
    try:
        verlauf = _lade("spielstand-verlauf.py", "verlauf_beitritt")
        verlauf.arb = arb             # dasselbe Modul, kein zweites Laden der Registry
        verlauf.LIVE = live
    except Exception as e:
        sagen("spielstand-verlauf nicht geladen (%s: %s), Probe-Staende wie bisher" % (type(e).__name__, e))
        verlauf = None
    try:
        wartung = set(arb.wartung_games(arb.load_state()))
    except Exception:
        wartung = set()
    spiele = [g for g in arb.GAMES if not nur or g["name"] in nur]
    try:
        alt = json.load(open(ERGEBNIS)).get("spiele") or {}
    except Exception:
        alt = {}
    ergebnisse = dict(alt) if nur else {}
    for g in spiele:
        e = ein_spiel(arb, sa, g, wartung, live, verlauf=verlauf)
        ergebnisse[g["name"]] = e
        sagen("%-20s %-13s %-8s %s" % (g["name"], e["ergebnis"], e["stufe"], e.get("grund", "")))
    if not live:
        return 0
    jetzt = int(time.time())
    _schreiben(ERGEBNIS, json.dumps({"zeit": jetzt, "spiele": ergebnisse}, ensure_ascii=False))
    if TEXTFILE_DIR:
        _schreiben(os.path.join(TEXTFILE_DIR, "beitrittsprobe.prom"), prom_text(ergebnisse, jetzt))
    return 1 if any(e.get("ergebnis") == "fehler" for e in ergebnisse.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
