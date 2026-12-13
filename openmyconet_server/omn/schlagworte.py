"""
schlagworte.py -- Projekte & Themen zum Ordnen und Filtern (13.12.2026).

Eine vom Team gepflegte Liste (/admin/schlagworte, omn/admin/schlagworte.py). Zugeordnet werden
Nachrichten im fachlichen Austausch (Kommentar.schlagworte) und Diskussionen der Themenraeume
(Diskussion.schlagworte). Die Bezeichnungen sind fuer alle sichtbar, die Zuordnungen nur dort,
wo auch der Inhalt sichtbar ist.
"""
from omn.models import Schlagwort

ARTEN = ('projekt', 'thema')


def alle():
    return (Schlagwort.query.order_by(Schlagwort.art, Schlagwort.reihenfolge, Schlagwort.name_de).all())


def waehlbar(zusaetzlich=()):
    """{'projekt': [...], 'thema': [...]}: aktive Eintraege, dazu die schon zugeordneten
    (sonst ginge ein stillgelegtes beim Aendern der Zuordnung verloren)."""
    ids = {s.id for s in zusaetzlich}
    liste = [s for s in alle() if s.aktiv or s.id in ids]
    return {art: [s for s in liste if s.art == art] for art in ARTEN}


def aus_formular(form, bisher=()):
    """Angekreuzte Eintraege (Feld 'schlagwort', mehrfach); Unbekanntes wird ignoriert."""
    gewaehlt = {int(x) for x in form.getlist('schlagwort') if x.isascii() and x.isdigit()}
    if not gewaehlt:
        return []
    return [s for liste in waehlbar(bisher).values() for s in liste if s.id in gewaehlt]


def filter_lesen(args):
    """{'projekt': Schlagwort, 'thema': Schlagwort} -- nur gesetzte, gueltige, aktive."""
    auswahl = {}
    for art, liste in waehlbar().items():
        nummer = args.get(art, type=int)
        treffer = next((s for s in liste if s.id == nummer), None)
        if treffer is not None:
            auswahl[art] = treffer
    return auswahl


def eingrenzen(abfrage, modell, auswahl):
    """Abfrage auf Inhalte einschraenken, die ALLE gewaehlten Zuordnungen tragen."""
    for s in auswahl.values():
        abfrage = abfrage.filter(modell.schlagworte.any(Schlagwort.id == s.id))
    return abfrage
