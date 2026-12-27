#!/usr/bin/env python3
"""Kein Skript dieses Repos schaltet die SSH-Hostkey-Pruefung ab.

deploy.sh schreibt als root Units und Programme auf den Node. Mit
StrictHostKeyChecking=no nimmt ssh dabei jeden Rechner an, der unter der Adresse
antwortet. Die Pruefung bleibt deshalb an, und ein unbekannter oder geaenderter
Schluessel bricht den Lauf ab.

Laeuft ohne Wirt:  python3 tests/test_deploy_hostkey.py
"""
import os
import re
import unittest

WURZEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
VERBOTEN = re.compile(
    r"StrictHostKeyChecking[= ]+(no|off|accept-new)\b|UserKnownHostsFile[= ]+/dev/null", re.I)


def skripte():
    for ordner, unter, dateien in os.walk(WURZEL):
        unter[:] = [u for u in unter if u not in (".git", "__pycache__", "tests")]
        for name in dateien:
            if name.endswith((".sh", ".py", ".service", ".timer", ".env")):
                yield os.path.join(ordner, name)


class HostkeyPruefungBleibtAn(unittest.TestCase):
    def test_keine_abgeschaltete_pruefung(self):
        funde = []
        for pfad in skripte():
            with open(pfad, encoding="utf-8", errors="replace") as f:
                for nr, zeile in enumerate(f, 1):
                    if VERBOTEN.search(zeile):
                        funde.append(f"{os.path.relpath(pfad, WURZEL)}:{nr}")
        self.assertEqual(funde, [])

    def test_muster_findet_die_alte_zeile(self):
        alt = 'SSH="ssh -i key -o IdentitiesOnly=yes -o StrictHostKeyChecking=no root@node"'
        self.assertTrue(VERBOTEN.search(alt))
        self.assertTrue(VERBOTEN.search("-o UserKnownHostsFile=/dev/null"))
        self.assertFalse(VERBOTEN.search("-o StrictHostKeyChecking=yes"))


if __name__ == "__main__":
    unittest.main()
