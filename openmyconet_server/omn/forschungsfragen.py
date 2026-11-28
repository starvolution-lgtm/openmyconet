"""Forschungsfragen F1–F7 (zentrale Ablage).

Die Daten stehen in ``omn/daten/forschungsfragen.json``. Verbindlicher Wortlaut ist die Seite
„Was wir herausfinden möchten“ (``seite`` in der Ablage); Startseite, BioComm-Datenlabor und andere
Seiten lesen dieselben Einträge über :func:`forschungsfragen`.

Ausgabe wie in der lokalen Vorschau (``Startseite_Vorschau/vorschau_server.py``), damit die dort
freigegebenen Vorlagen unverändert übernommen werden können.
"""
import json
from functools import lru_cache
from pathlib import Path

PFAD = Path(__file__).resolve().parent / "daten" / "forschungsfragen.json"
SPRACHEN = ("de", "en", "nl", "fr", "es")


@lru_cache(maxsize=1)
def laden():
    """Ablage einmal laden (ändert sich nur mit einem Deploy)."""
    with open(PFAD, encoding="utf-8") as f:
        return json.load(f)


def _text(feld, sprache):
    """Text in der gewünschten Sprache, sonst Deutsch (maßgeblich), sonst leer."""
    feld = feld or {}
    return feld.get(sprache) or feld.get("de", "")


def forschungsfragen(sprache="de"):
    """F1–F7 für eine Sprache aufgelöst.

    Rückgabe: ``{"bereiche": [{"id", "titel", "fragen": [...]}], "nach_kennung": {"F1": {...}, ...}}``;
    jede Frage hat ``kennung, anker, kurz, frage, unterfrage, hinweis, weiterfuehrend, link``.
    """
    daten = laden()
    fragen = {
        q["kennung"]: {
            "kennung": q["kennung"],
            "anker": q["anker"],
            "kurz": _text(q.get("kurz"), sprache),
            "frage": _text(q["frage"], sprache),
            "unterfrage": _text(q["unterfrage"], sprache),
            "hinweis": _text(q.get("hinweis"), sprache),
            "weiterfuehrend": q.get("weiterfuehrend", False),
            "link": f"{daten['seite']}#{q['anker']}",
        }
        for q in daten["fragen"]
    }
    return {
        "bereiche": [{"id": b["id"], "titel": _text(b["titel"], sprache), "fragen": [fragen[k] for k in b["fragen"]]}
                     for b in daten["bereiche"]],
        "nach_kennung": fragen,
    }
