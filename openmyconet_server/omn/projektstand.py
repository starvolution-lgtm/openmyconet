"""Projektstand (sechs Bereiche, zentrale Ablage).

Die Daten stehen in ``omn/daten/projektstand.json``. Maßgeblich ist die Seite „Wo wir stehen“
(``seite`` in der Ablage); Startseite und BioComm-Datenlabor lesen dieselben Einträge über
:func:`projektstand`. Bei jedem wesentlichen Schritt die Ablage ändern und ``stand`` nachziehen.

Ausgabe wie in der lokalen Vorschau (``Startseite_Vorschau/vorschau_server.py``).
"""
import json
from functools import lru_cache
from pathlib import Path

PFAD = Path(__file__).resolve().parent / "daten" / "projektstand.json"
SPRACHEN = ("de", "en", "nl", "fr", "es")
# da = erreicht/läuft, arbeit = in Vorbereitung, geplant = noch nicht begonnen
ZUSTAENDE = frozenset({"da", "arbeit", "geplant"})


@lru_cache(maxsize=1)
def laden():
    """Ablage einmal laden (ändert sich nur mit einem Deploy)."""
    with open(PFAD, encoding="utf-8") as f:
        return json.load(f)


def _text(feld, sprache):
    """Text in der gewünschten Sprache, sonst Deutsch (maßgeblich), sonst leer."""
    feld = feld or {}
    return feld.get(sprache) or feld.get("de", "")


def projektstand(sprache="de"):
    """Projektstand für eine Sprache aufgelöst.

    Rückgabe: ``{"stand", "seite", "bereiche": [{"id", "zustand", "titel", "status", "kurz", "steckbrief", "link"}]}``;
    ``steckbrief`` = kürzere Fassung für die Tabelle im Projektsteckbrief (fehlt sie, gilt ``kurz``);
    ``link`` ist leer, wenn der Bereich keinen Anker auf der Seite hat.
    """
    daten = laden()
    return {
        "stand": _text(daten["stand"], sprache),
        "seite": daten["seite"],
        "bereiche": [
            {
                "id": b["id"],
                "zustand": b["zustand"],
                "titel": _text(b["titel"], sprache),
                "status": _text(b["status"], sprache),
                "kurz": _text(b["kurz"], sprache),
                "steckbrief": _text(b.get("steckbrief"), sprache) or _text(b["kurz"], sprache),
                "link": f"{daten['seite']}#{b['anker']}" if b.get("anker") else "",
            }
            for b in daten["bereiche"]
        ],
    }
