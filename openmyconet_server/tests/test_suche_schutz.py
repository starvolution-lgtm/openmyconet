"""Schutzpruefungen der Suche (Abnahme 13.12.2026): manipulierte Anfragen liefern nichts Fremdes,
Verborgenes bleibt verborgen, ein Schlagwort erweitert nie die Zugriffsrechte.

Kern ist der Vergleich ganzer Antworten: dieselbe Anfrage einmal OHNE und einmal MIT fremden bzw.
verborgenen Inhalten in der Datenbank muss Zeichen fuer Zeichen dieselbe Seite ergeben. Damit fallen
auch indirekte Hinweise auf (Trefferzahl, Dateiname, Titel, Anzahl der Karten)."""
import re

import pytest

from omn.extensions import db
from omn.models import (
    Aufgabe, Austausch, Beitrag, BeitragAnhang, Kommentar, KollaborationAnhang, Nutzer, Schlagwort, Themengebiet,
)
from test_suche import _anmelden, _diskussion, _nachricht, _person, _speichern, _wort
from omn.themen import jetzt

WORT = 'Geheimsonde'


def _seite(client, pfad):
    resp = client.get(pfad)
    assert resp.status_code == 200, pfad
    # je Antwort neu: CSP-Nonce; CSRF-Token bleibt je Sitzung gleich
    return re.sub(r'nonce="[^"]*"', '', resp.get_data(as_text=True))


def _fremde_inhalte(status='aktiv', nutzer_id=None, worte=()):
    a = _speichern(Austausch(titel=f'{WORT} Titel', themenueberblick=WORT, name='Fremd', email='x@example.com',
                             status=status, nutzer_id=nutzer_id, aufgaben_aktiv=True))
    k = _nachricht(a, f'{WORT} Nachricht', datei=f'{WORT}_Daten.csv', worte=worte)
    _speichern(Aufgabe(titel=f'{WORT} Aufgabe', austausch_id=a.id))
    return a, k


AUSTAUSCH_ANFRAGEN = [
    'q=geheimsonde', 'q=Geheimsonde_Daten.csv', 'q=csv', 'q=aufgabe', 'thema={wort}', 'q=geheimsonde&thema={wort}',
    # untergeschobene oder kaputte Parameter
    'q=geheimsonde&austausch_id=2', 'q=geheimsonde&austausch_id=2&nutzer_id=2&id=2&a=2', 'q=geheimsonde&status=gesperrt',
    'q=geheimsonde&thema={wort}&thema=999&projekt={wort}', 'thema={wort}%20OR%201=1', 'thema=-1&q=geheimsonde',
    'q=%25', 'q=_', 'q=%25geheim%25', "q='%20OR%20'1'='1", "q=geheimsonde')%20OR%201=1--", 'q=%00geheimsonde',
    'q[]=geheimsonde', 'q=geheimsonde&q=x', 'q=' + 'geheimsonde+' * 50,
]


@pytest.mark.parametrize('anfrage', AUSTAUSCH_ANFRAGEN)
def test_austausch_antwort_identisch_mit_und_ohne_fremde_inhalte(client, app, anfrage):
    n, eigener = _person()
    wort = _wort('Firmware')
    _nachricht(eigener, 'Eigene Nachricht', worte=[wort])
    fremd = _speichern(Nutzer(name='Andere', email='andere@example.com', bestaetigt=True))
    _anmelden(client, n)
    pfad = '/austausch?' + anfrage.format(wort=wort.id)
    _seite(client, pfad)
    vorher = _seite(client, pfad)
    _fremde_inhalte(nutzer_id=fremd.id, worte=[wort])                     # Austausch einer anderen Person
    _fremde_inhalte(worte=[wort])                                         # noch keinem Konto zugeordnet
    for status in ('gesperrt', 'beendet', 'eingeladen', 'vorbereitet'):   # eigene, aber nicht aktive
        _fremde_inhalte(status=status, nutzer_id=n.id, worte=[wort])
    k = _speichern(Kommentar(text=f'{WORT} ohne Austausch', autor='team'))  # anderer Bereich (Kooperation/Knoten)
    k.schlagworte = [wort]
    db.session.commit()
    assert _seite(client, pfad) == vorher


@pytest.mark.parametrize('status', ['gesperrt', 'beendet'])
def test_sperren_nimmt_suche_und_datei_sofort(client, app, status):
    n, a = _person()
    k = _nachricht(a, f'{WORT} Nachricht', datei=f'{WORT}_Daten.csv')
    _anmelden(client, n)
    assert '1 Treffer' in _seite(client, '/austausch?q=geheimsonde')
    a.status = status
    db.session.commit()
    html = _seite(client, '/austausch?q=geheimsonde')
    assert 'Nachricht</' not in html and WORT not in html and 'Treffer' not in html
    anhang = KollaborationAnhang.query.filter_by(kommentar_id=k.id).one()
    assert client.get(f'/dashboard/kollaboration/datei/{anhang.id}').status_code in (403, 404)


THEMEN_ANFRAGEN = [
    'q=geheimsonde', 'q=geheimsonde_daten', 'thema={wort}', 'q=geheimsonde&thema={wort}', 'gebiet={g}',
    'gebiet={aus}', 'gebiet={aus}&q=geheimsonde', 'gebiet={aus}&thema={wort}', 'gebiet=999&q=geheimsonde',
    'q=geheimsonde&sichtbar=0&entfernt=1&diskussion=2&beitrag=1', 'q=%25', "q='%20OR%201=1--", 'thema={wort}&projekt={wort}',
]


@pytest.mark.parametrize('anfrage', THEMEN_ANFRAGEN)
def test_themen_antwort_identisch_mit_und_ohne_verborgenes(client, app, anfrage):
    n, eigener = _person()
    wort = _wort('Firmware')
    d = _diskussion('Offene Diskussion', worte=[wort])
    aus = _speichern(Themengebiet(titel='Platzhalter', beschreibung='x', sichtbar=False))
    _anmelden(client, n)
    pfad = '/themen/suche?' + anfrage.format(wort=wort.id, g=d.themengebiet_id, aus=aus.id)
    _seite(client, pfad)
    vorher = _seite(client, pfad)
    aus.titel = f'{WORT} Gebiet'
    _diskussion(f'{WORT} im verborgenen Gebiet', gebiet=aus, worte=[wort])
    weg = _diskussion(f'{WORT} ausgeblendet', gebiet=d.themengebiet, worte=[wort], sichtbar=False)
    for ziel, felder in ((weg, {}), (d, {'sichtbar': False}), (d, {'entfernt_am': jetzt()})):
        b = _speichern(Beitrag(diskussion_id=ziel.id, text=f'{WORT} Beitrag', **felder))
        _speichern(BeitragAnhang(beitrag_id=b.id, dateiname='z.csv', originalname=f'{WORT}_Daten.csv', groesse=1))
    _nachricht(eigener, f'{WORT} vertraulich', datei=f'{WORT}_Daten.csv', worte=[wort])   # selbst der eigene Austausch
    assert _seite(client, pfad) == vorher


def test_schlagwort_schraenkt_nur_ein(client, app):
    """Treffer mit Schlagwort sind immer eine Teilmenge der Treffer ohne Schlagwort."""
    from omn import kollaboration, schlagworte, suche
    n, a = _person()
    _fremd, b = _person('andere@example.com')
    w1, w2 = _wort('Firmware'), _wort('BioComm', 'projekt')
    for austausch in (a, b):
        for i, worte in enumerate(([], [w1], [w2], [w1, w2])):
            _nachricht(austausch, f'Sonde {i}', worte=worte)
    bereiche = kollaboration.austausch_bereiche_von(n)

    def ids(**args):
        from werkzeug.datastructures import MultiDict
        treffer = suche.austausch_suchen(bereiche, 'sonde', schlagworte.filter_lesen(MultiDict(args)))
        return {k.id for x in treffer for k in x['kommentare']}
    alle = ids()
    assert alle == {k.id for k in a.kommentare}
    assert len(ids(thema=w1.id)) == len(ids(projekt=w2.id)) == 2 and len(ids(thema=w1.id, projekt=w2.id)) == 1
    assert ids(thema=w1.id) | ids(projekt=w2.id) < alle
    assert suche.austausch_suchen([], 'sonde', {}) == []                  # ohne Bereich nie ein Treffer


def test_schlagwort_zuordnen_oeffnet_keinen_fremden_inhalt(client, app):
    n, a = _person()
    _fremd, b = _person('andere@example.com')
    w = _wort('Firmware')
    k = _nachricht(b, f'{WORT} Nachricht')
    _anmelden(client, n)
    for kontext in (a.id, b.id):
        assert client.post('/austausch', data={'action': 'zuordnung', 'austausch_id': kontext, 'kommentar_id': k.id,
                                               'schlagwort': w.id}).status_code == 403
    d = _diskussion(f'{WORT} verborgen', sichtbar=False, erstellt_von=n.id)
    assert client.post(f'/themen/diskussion/{d.id}/zuordnung', data={'schlagwort': w.id}).status_code == 404
    assert k.schlagworte == [] and d.schlagworte == [] and Schlagwort.query.count() == 1


@pytest.mark.parametrize('pfad', ['/austausch?q=geheimsonde', '/themen/suche?q=geheimsonde',
                                  '/admin/austausch?q=geheimsonde', '/admin/schlagworte'])
def test_ohne_anmeldung_und_als_mitglied_kein_fremder_zugriff(client, app, pfad):
    _, a = _person()
    _nachricht(a, f'{WORT} Nachricht')
    assert client.get(pfad).status_code in (302, 401, 403)
    ohne = _speichern(Nutzer(name='Ohne', email='ohne@example.com', bestaetigt=True))
    _anmelden(client, ohne)
    resp = client.get(pfad)
    html = resp.get_data(as_text=True)
    assert WORT not in html and 'Treffer' not in html
    if pfad.startswith('/admin'):
        assert resp.status_code in (302, 401, 403)


def test_editor_darf_admin_suche_nicht(client, app, editor):
    from conftest import eingeloggt
    _, a = _person()
    _nachricht(a, f'{WORT} Nachricht')
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    resp = client.get('/admin/austausch?q=geheimsonde')
    assert resp.status_code == 403 and WORT not in resp.get_data(as_text=True)
