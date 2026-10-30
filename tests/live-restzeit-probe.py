"""Probe am AUSGEROLLTEN Arbiter, ohne einen Spielserver anzufassen.

Laedt /opt/game-arbiter/arbiter.py samt der echten games.json des Wirts und ruft
`_aus_in_s` mit kuenstlichen Uhren auf. Beantwortet die Frage, die ein gruener Test
im Repo nicht beantwortet: traegt der Code, der dort wirklich liegt, das Feld, und
rechnet er mit den Grenzen DIESES Hosts?

Aufruf auf dem Wirt:
    python3 /opt/game-arbiter/live-restzeit-probe.py
"""
import importlib.util
import sys
import time

spec = importlib.util.spec_from_file_location("arb_live", "/opt/game-arbiter/arbiter.py")
m = importlib.util.module_from_spec(spec)
sys.argv = ["arbiter.py"]
spec.loader.exec_module(m)

if not hasattr(m, "_aus_in_s"):
    sys.exit("FEHLT: _aus_in_s steht nicht im ausgerollten Arbiter")

print("Spiele in der Registry dieses Wirts: %d" % len(m.GAMES))
print()
print("%-22s %10s %10s   %s" % ("Spiel", "idle_s", "unused_s", "Restzeit nach 300 s leer"))
print("-" * 78)
for g in m.GAMES:
    n = g["name"]
    ito = g.get("idle_timeout_s", 0)
    uto = g.get("unused_timeout_s", m.DEFAULT_UNUSED_TIMEOUT_S)
    # Fall "jemand war da und ist weg, seit 300 s"
    rest = m._aus_in_s(n, {"idle_since": time.time() - 300, "was_used": True}, False)
    print("%-22s %10s %10s   %s" % (n, ito, uto, rest if rest is not None else "keine (laeuft durch)"))

print()
print("Gegenprobe reserviert (muss ueberall None sein):")
for g in m.GAMES[:3]:
    n = g["name"]
    rest = m._aus_in_s(n, {"idle_since": time.time() - 300, "was_used": True}, True)
    print("  %-20s %s" % (n, rest))

print()
print("Gegenprobe 'jemand spielt' (keine Uhr laeuft, muss None sein):")
for g in m.GAMES[:3]:
    print("  %-20s %s" % (g["name"], m._aus_in_s(g["name"], {"was_used": True}, False)))
