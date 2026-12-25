"""Texte der neuen Seiten (Website-Neuordnung 11/2026).

Je Seite eine Datei ``omn/daten/seiten/<name>.json`` mit ``{"texte": {key: {lang: text}}}``. Deutsch ist
maßgeblich; fehlt eine Übersetzung, erscheint der deutsche Text. Die alten Seiten nutzen weiter
``translations.json`` über ``t()``.

In Vorlagen::

    {% set T = seitentexte('startseite') %}
    <h2>{{ T('natur_titel') }}</h2>

Texte mit HTML (``<br>``, ``<em>``, Links) stehen so in der Datei und werden mit ``|safe`` ausgegeben;
die Dateien sind eigene, geprüfte Inhalte, nie Benutzereingaben.
"""
import json
from functools import lru_cache
from pathlib import Path

from flask import g

from omn import adressen

ORDNER = Path(__file__).resolve().parent / "daten" / "seiten"
SPRACHEN = ("de", "en", "nl", "fr", "es")


@lru_cache(maxsize=None)
def laden(name):
    """Textdatei einer Seite einmal laden (ändert sich nur mit einem Deploy)."""
    with open(ORDNER / f"{name}.json", encoding="utf-8") as f:
        return adressen.anpassen_alle(json.load(f)["texte"])


class Seitentexte:
    """Aufrufbar: ``T(key)`` → Text in der Sprache der Anfrage, sonst Deutsch."""

    def __init__(self, name, sprache=None):
        self.name = name
        self.texte = laden(name)
        self.sprache = sprache

    def __call__(self, key):
        eintrag = self.texte.get(key)
        if eintrag is None:
            raise KeyError(f"Text '{key}' fehlt in omn/daten/seiten/{self.name}.json")
        sprache = self.sprache or getattr(g, "lang", "de")
        return eintrag.get(sprache) or eintrag.get("de", "")


def seitentexte(name):
    return Seitentexte(name)


def verlinke(text, teil, href):
    """Einen Teil eines (übersetzten) Textes verlinken: ``{{ T('g6_text')|verlinke(T('g6_link'), '#aenderungen') }}``.
    Kommt der Teil im Text nicht vor, bleibt der Text ohne Link (nie ein kaputter Satz)."""
    from markupsafe import Markup, escape
    t, s = escape(text), escape(teil)
    if not teil or s not in t:
        return t
    # Text, Teil und Ziel sind oben maskiert; zusammengesetzt wird nur das <a>-Gerüst.
    return Markup(t.replace(s, Markup(f'<a href="{escape(href)}">{s}</a>'), 1))  # nosec B704


def platz(text, **werte):
    """Benannte Platzhalter ``{name}`` eines Textes füllen; Werte dürfen Auszeichnung sein (Makro-Ausgabe).
    ``{{ T('bcu_beob_2')|platz(F1=fk('F1'), F2=fk('F2')) }}`` – der Text selbst wird maskiert."""
    from markupsafe import Markup, escape
    aus = str(escape(text))
    for name, wert in werte.items():
        aus = aus.replace("{" + name + "}", str(escape(wert)))
    # Text und Werte maskiert (Markup-Werte aus Makros bleiben, was sie sind)
    return Markup(aus)  # nosec B704


def mitq(text, *marken):
    """Quellenziffern an die Stellen ``{q}`` eines Textes setzen (in jeder Sprache an der passenden Stelle).

    ``{{ T('www_2')|mitq(q(1), q(2)) }}`` – die Texte sind eigene, geprüfte Inhalte (dürfen <i> u. ä. enthalten).
    Stimmt die Zahl der Stellen nicht mit der Zahl der Ziffern überein, ist das ein Fehler in der Textdatei.
    """
    from markupsafe import Markup
    teile = str(text).split("{q}")
    if len(teile) - 1 != len(marken):
        raise ValueError(f"{len(teile) - 1} Stellen {{q}}, aber {len(marken)} Quellenziffern: {text[:60]}")
    aus = teile[0]
    for marke, teil in zip(marken, teile[1:], strict=True):
        aus += str(marke) + teil
    # nur eigene, geprüfte Seitentexte aus omn/daten/seiten/ (nie Eingaben) + Quellenziffern aus Makros
    return Markup(aus)  # nosec B704
