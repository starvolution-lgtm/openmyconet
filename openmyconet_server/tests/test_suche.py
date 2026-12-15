"""Suche und Projekte/Themen im fachlichen Austausch und in den Themenraeumen
(omn/suche.py, omn/schlagworte.py, 13.12.2026)."""
import re

import pytest

from conftest import eingeloggt
from omn import kollaboration, suche
from omn.extensions import db, mail
from omn.models import (
    AdminAudit, Aufgabe, Austausch, Beitrag, BeitragAnhang, Diskussion, Kommentar, KollaborationAnhang, Nutzer,
    Schlagwort, ThemenTeilnahme, Themengebiet, Uebersetzung,
)
from omn.themen import REGELN_FASSUNG, quelltext_hash


def _speichern(*eintraege):
    db.session.add_all(eintraege)
    db.session.commit()
    return eintraege[0] if len(eintraege) == 1 else eintraege


def _person(email='fach@example.com', titel='Elektrophysiologie an Myzel', **felder):
    n = _speichern(Nutzer(name='Fach', email=email, bestaetigt=True))
    _speichern(ThemenTeilnahme(nutzer_id=n.id, anzeigename='Dr. F.', regeln_fassung=REGELN_FASSUNG))
    a = _speichern(Austausch(titel=titel, name='Dr. Test', email=email, status='aktiv', nutzer_id=n.id, **felder))
    return n, a


def _anmelden(client, n):
    with client.session_transaction() as sess:
        sess['nutzer_logged_in'] = True
        sess['nutzer_id'] = n.id


def _nachricht(a, text, datei=None, worte=()):
    k = Kommentar(text=text, autor='partner', austausch_id=a.id)
    db.session.add(k)
    k.schlagworte = list(worte)
    if datei:
        k.anhaenge.append(KollaborationAnhang(dateiname='x.csv', originalname=datei, groesse=10))
    db.session.commit()
    return k


def _wort(name, art='thema', **felder):
    return _speichern(Schlagwort(name_de=name, art=art, **felder))


def _diskussion(titel='Signaturen bei Netzerneuerung', gebiet=None, worte=(), **felder):
    g = gebiet or _speichern(Themengebiet(titel='Mykologie', beschreibung='Pilzphysiologie'))
    d = Diskussion(themengebiet_id=g.id, titel=titel, beschreibung='Worum es geht', **felder)
    db.session.add(d)
    d.schlagworte = list(worte)
    db.session.commit()
    return d


def _html(client, pfad, **kw):
    resp = client.get(pfad, **kw)
    assert resp.status_code == 200, pfad
    return resp.get_data(as_text=True)


# --- Textlogik ------------------------------------------------------------------

@pytest.mark.parametrize('frage, text, treffer', [
    ('bodenfühler', 'Der Bodenfuehler misst', True),
    ('BODENFUEHLER', 'Der Bodenfühler misst', True),
    ('mycelium', 'Mycélium', True),
    ('maßstab', 'MASSSTAB', True),
    ('platine fertig', 'Fertigung der Platinen', True),       # UND, Wortteile, beliebige Reihenfolge
    ('platine sonde', 'Fertigung der Platinen', False),
])
def test_passt_schreibweisen(frage, text, treffer):
    assert suche.passt(suche.woerter(frage), [text]) is treffer


def test_umfeld_ergaenzt_aber_genuegt_nicht():
    w = suche.woerter('firmware schlaf')
    assert suche.passt(w, ['Schlafmodus'], umfeld='Firmware')
    assert not suche.passt(w, ['etwas anderes'], umfeld='Firmware Schlaf')


def test_dateiname_mit_beim_hochladen_gekuerzten_umlauten():
    assert suche.passt(suche.woerter('Bodenfühler'), [''], ['Bodenfuhler_Messung.csv'])


def test_markieren_escaped_und_trifft_die_richtige_stelle():
    assert str(suche.markieren('<b>Öl & Fühler</b>', ['fuehler'])) == '&lt;b&gt;Öl &amp; <mark>Fühler</mark>&lt;/b&gt;'
    assert str(suche.markieren('Maß 3', ['ss'])) == 'Ma<mark>ß</mark> 3'
    assert str(suche.markieren('aa <script>', ['<script>'])) == 'aa <mark>&lt;script&gt;</mark>'


def test_auszug_zeigt_den_treffer():
    text = 'wort ' * 200 + 'Platinenfertigung ' + 'ende ' * 200
    teil = str(suche.auszug(text, ['platine']))
    assert '<mark>Platine</mark>nfertigung' in teil and len(teil) < 320
    assert teil.startswith('… ') and teil.endswith(' …')
    assert '<mark>' in str(suche.auszug('x' * 1000 + 'ziel', ['ziel']))      # ohne Leerzeichen


# --- Fachlicher Austausch --------------------------------------------------------

def test_austausch_suche_nur_im_eigenen_aktiven_bereich(client, app):
    n, a = _person()
    _, fremd = _person('andere@example.com', titel='Fremder Austausch')
    gesperrt = _speichern(Austausch(titel='Alt', name='X', email=n.email, status='gesperrt', nutzer_id=n.id))
    _nachricht(a, 'Meine Sonde im Boden')
    _nachricht(fremd, 'Geheime Sonde der anderen')
    _nachricht(gesperrt, 'Gesperrte Sonde')
    koop = _speichern(Kommentar(text='Sonde ohne Austausch', autor='team'))
    _anmelden(client, n)
    html = _html(client, '/austausch?q=sonde')
    assert 'Meine <mark>Sonde</mark> im Boden' in html and '1 Treffer' in html
    for verboten in ('Geheime', 'Gesperrte', 'Fremder Austausch', koop.text):
        assert verboten not in html
    assert client.get('/austausch?q=sonde&austausch_id=%d' % fremd.id).get_data(as_text=True).count('Geheime') == 0


def test_austausch_suche_titel_dateiname_und_nichts_gefunden(client, app):
    n, a = _person()
    _nachricht(a, 'Hier die Daten', datei='Platine_Rev4.csv')
    _anmelden(client, n)
    assert '<mark>Platine</mark>_Rev4.csv' in _html(client, '/austausch?q=platine')
    assert 'an <mark>Myzel</mark>' in _html(client, '/austausch?q=myzel')
    assert 'Nichts gefunden' in _html(client, '/austausch?q=gibtesnicht')
    assert 'name="text"' in _html(client, '/austausch')                  # ohne Suche unveraendert
    assert '<script>x' not in _html(client, '/austausch?q=<script>x')


def test_austausch_aufgaben_nur_wenn_eingeschaltet(client, app):
    n, a = _person()
    _speichern(Aufgabe(titel='Platine bestellen', austausch_id=a.id))
    _anmelden(client, n)
    assert 'Nichts gefunden' in _html(client, '/austausch?q=platine')
    a.aufgaben_aktiv = True
    db.session.commit()
    assert '<mark>Platine</mark> bestellen' in _html(client, '/austausch?q=platine')


def test_austausch_filter_nach_projekt_und_thema(client, app):
    n, a = _person()
    firmware, sonden, projekt = _wort('Firmware'), _wort('Bodensonden'), _wort('BioComm', 'projekt')
    _nachricht(a, 'Nachricht eins', worte=[firmware, projekt])
    _nachricht(a, 'Nachricht zwei', worte=[sonden])
    _nachricht(a, 'Nachricht drei', worte=[firmware])
    _anmelden(client, n)
    html = _html(client, f'/austausch?thema={firmware.id}')
    assert 'Nachricht eins' in html and 'Nachricht drei' in html and 'Nachricht zwei' not in html
    html = _html(client, f'/austausch?thema={firmware.id}&projekt={projekt.id}')
    assert 'Nachricht eins' in html and 'Nachricht drei' not in html
    html = _html(client, f'/austausch?thema={firmware.id}&q=drei')
    assert '1 Treffer' in html and 'Nachricht eins' not in html
    # unbekannter Wert oder falsche Art = kein Filter
    assert 'name="text"' in _html(client, f'/austausch?thema={projekt.id}&projekt=abc')


def test_nachricht_mit_zuordnung_senden_und_aendern(client, app):
    n, a = _person()
    _, fremd = _person('andere@example.com')
    fremde = _nachricht(fremd, 'fremd')
    firmware, sonden = _wort('Firmware'), _wort('Bodensonden')
    _anmelden(client, n)
    client.post('/austausch', data={'action': 'kommentar_neu', 'austausch_id': a.id, 'text': 'Neu',
                                    'schlagwort': [firmware.id, 9999, 'x']})
    k = Kommentar.query.filter_by(text='Neu').one()
    assert k.schlagworte == [firmware]

    vorher = a.letzte_aktivitaet
    with mail.record_messages() as ausgehend:
        resp = client.post('/austausch', data={'action': 'zuordnung', 'austausch_id': a.id, 'kommentar_id': k.id,
                                               'schlagwort': [sonden.id]})
    assert resp.headers['Location'].endswith(f'/austausch#nachricht-{k.id}')
    assert k.schlagworte == [sonden] and ausgehend == []
    assert a.letzte_aktivitaet == vorher                      # verlaengert keine Loeschfrist
    # Nachricht eines anderen Austauschs: 403, unveraendert
    resp = client.post('/austausch', data={'action': 'zuordnung', 'austausch_id': a.id, 'kommentar_id': fremde.id,
                                           'schlagwort': [sonden.id]})
    assert resp.status_code == 403 and fremde.schlagworte == []


def test_stillgelegtes_bleibt_zugeordnet_aber_nicht_neu_waehlbar(client, app):
    n, a = _person()
    alt, neu = _wort('Altes Thema', aktiv=False), _wort('Firmware')
    k = _nachricht(a, 'Text', worte=[alt])
    andere = _nachricht(a, 'Andere')
    _anmelden(client, n)
    assert 'Altes Thema' in _html(client, '/austausch')
    for ziel in (k, andere):
        client.post('/austausch', data={'action': 'zuordnung', 'austausch_id': a.id, 'kommentar_id': ziel.id,
                                        'schlagwort': [alt.id, neu.id]})
    assert set(k.schlagworte) == {alt, neu} and andere.schlagworte == [neu]


def test_loeschen_raeumt_zuordnungen_ab(app):
    _, a = _person()
    w = _wort('Firmware')
    _nachricht(a, 'Text', worte=[w])
    db.session.delete(a)
    db.session.commit()
    assert db.session.execute(db.text('SELECT count(*) FROM kommentar_schlagwort')).scalar() == 0
    assert Schlagwort.query.count() == 1


# --- Themenraeume ------------------------------------------------------------------

def test_themen_suche_titel_beitrag_datei(client, app):
    n, _ = _person()
    d = _diskussion()
    b = _speichern(Beitrag(diskussion_id=d.id, text='Die Bodensonde liefert Werte', autor_nutzer_id=n.id))
    _speichern(BeitragAnhang(beitrag_id=b.id, dateiname='y.csv', originalname='Messreihe_7.csv', groesse=1))
    _anmelden(client, n)
    html = _html(client, '/themen/suche?q=bodensonde')
    assert f'#beitrag-{b.id}' in html and '<mark>Bodensonde</mark>' in html and '1 Treffer' in html
    assert '<mark>Messreihe</mark>_7.csv' in _html(client, '/themen/suche?q=messreihe')
    assert 'bei <mark>Netzerneuerung</mark>' in _html(client, '/themen/suche?q=netzerneuerung')
    assert 'Nichts gefunden' in _html(client, '/themen/suche?q=gibtesnicht')
    assert 'Treffer' not in re.sub(r'(?s)<style.*?</style>', '', _html(client, '/themen/suche'))


def test_themen_suche_zeigt_nie_verborgenes_oder_vertrauliches(client, app):
    n, a = _person()
    _nachricht(a, 'Geheimwort im Austausch')
    d = _diskussion()
    _speichern(Beitrag(diskussion_id=d.id, text='Geheimwort ausgeblendet', sichtbar=False))
    weg = _diskussion('Verborgene Diskussion Geheimwort', sichtbar=False)
    _speichern(Beitrag(diskussion_id=weg.id, text='Geheimwort drei'))
    g = _speichern(Themengebiet(titel='Geheimwort-Gebiet', beschreibung='x', sichtbar=False))
    _diskussion('Geheimwort im verborgenen Gebiet', gebiet=g)
    _anmelden(client, n)
    html = _html(client, '/themen/suche?q=geheimwort')
    assert 'Nichts gefunden' in html and 'Geheimwort' not in html
    assert 'Geheimwort' not in _html(client, f'/themen/suche?gebiet={g.id}')


def test_themen_suche_braucht_zugang(client, app):
    assert '/login' in client.get('/themen/suche?q=x').headers['Location']
    n = _speichern(Nutzer(name='N', email='ohne@example.com', bestaetigt=True))
    _anmelden(client, n)
    assert client.get('/themen/suche?q=x').status_code == 403


def test_themen_suche_in_vorhandener_uebersetzung_ohne_neue(client, app):
    n, _ = _person()
    d = _diskussion()
    b = _speichern(Beitrag(diskussion_id=d.id, text='Der Boden ist feucht', sprache_original='de'))
    _speichern(Uebersetzung(inhalt_typ='beitrag', inhalt_id=b.id, feld='text', ziel_sprache='en', anbieter='claude',
                            quelltext_hash=quelltext_hash(b.text), text='The soil is moist'))
    _anmelden(client, n)
    html = _html(client, '/themen/suche?q=moist&lang=en')
    assert 'is <mark>moist</mark>' in html and 'th-ue' not in html
    assert 'ist <mark>feucht</mark>' in _html(client, '/themen/suche?q=feucht&lang=en')
    assert 'Nichts gefunden' in _html(client, '/themen/suche?q=moist&lang=de')
    b.uebersetzen = False                                            # Widerspruch gilt auch hier
    db.session.commit()
    assert 'moist</mark>' not in _html(client, '/themen/suche?q=moist&lang=en')


def test_themen_filter_projekt_thema_gebiet(client, app):
    n, _ = _person()
    firmware = _wort('Firmware')
    d1 = _diskussion('Diskussion eins', worte=[firmware])
    _diskussion('Diskussion zwei')
    _anmelden(client, n)
    html = _html(client, f'/themen/suche?thema={firmware.id}')
    assert 'Diskussion eins' in html and 'Diskussion zwei' not in html
    html = _html(client, f'/themen/suche?gebiet={d1.themengebiet_id}')
    assert 'Diskussion eins' in html and 'Diskussion zwei' not in html
    assert 'Firmware' in _html(client, f'/themen/gebiet/{d1.themengebiet_id}')


def test_diskussion_anlegen_und_nur_eigene_zuordnen(client, app):
    n, _ = _person()
    firmware = _wort('Firmware')
    fremde = _diskussion()
    _anmelden(client, n)
    client.post(f'/themen/gebiet/{fremde.themengebiet_id}/diskussion/neu',
                data={'titel': 'Wachzyklen', 'beschreibung': 'Stromverbrauch', 'sprache': 'de', 'schlagwort': firmware.id})
    d = Diskussion.query.filter_by(titel='Wachzyklen').one()
    assert d.schlagworte == [firmware]
    assert client.post(f'/themen/diskussion/{d.id}/zuordnung', data={}).status_code == 302
    assert d.schlagworte == []
    assert client.post(f'/themen/diskussion/{fremde.id}/zuordnung', data={'schlagwort': firmware.id}).status_code == 403
    assert fremde.schlagworte == []


def test_aehnliche_diskussion_behaelt_die_auswahl(client, app):
    n, _ = _person()
    firmware = _wort('Firmware')
    d = _diskussion()
    _anmelden(client, n)
    html = client.post(f'/themen/gebiet/{d.themengebiet_id}/diskussion/neu',
                       data={'titel': 'Netzerneuerung', 'beschreibung': 'x', 'schlagwort': firmware.id}).get_data(as_text=True)
    assert 'name="trotzdem"' in html and f'value="{firmware.id}" checked' in html


# --- Admin ---------------------------------------------------------------------------

def test_admin_sucht_ueber_alle_austausche(client, app, superadmin):
    _, a = _person()
    _, b = _person('andere@example.com', titel='Zweiter')
    _nachricht(a, 'Sonde eins')
    k = _nachricht(b, 'Sonde zwei')
    assert client.get('/admin/austausch?q=sonde').status_code in (302, 401, 403)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = _html(client, '/admin/austausch?q=sonde')
    assert '</mark> eins' in html and '</mark> zwei' in html
    assert f'/admin/austausch/{b.id}#nachricht-{k.id}' in html
    w = _wort('Firmware')
    client.post(f'/admin/austausch/{b.id}', data={'action': 'zuordnung', 'kommentar_id': k.id, 'schlagwort': w.id})
    assert k.schlagworte == [w]
    assert 'Firmware' in _html(client, f'/admin/austausch/{b.id}')


def test_admin_sucht_direkt_im_verlauf(client, app, superadmin):
    """Suchfeld in der Detailseite: nur Nachrichten DIESES Austauschs, markiert, mit Sprung in den Verlauf."""
    _, a = _person()
    _, b = _person('andere@example.com', titel='Anderes')
    w = _wort('Firmware')
    k1 = _nachricht(a, 'Die <b>Sonde</b> ist da', worte=[w])
    k2 = _nachricht(a, 'Guten Morgen', datei='Sonde_Rev4.csv')
    k3 = _nachricht(a, 'Etwas anderes')
    fremd = _nachricht(b, 'Sonde im fremden Austausch')
    pfad = f'/admin/austausch/{a.id}'
    assert client.get(pfad + '?q=sonde').status_code in (302, 401, 403)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')

    def ids(html):
        return re.findall(r'id="nachricht-([0-9]+)"', html)
    html = _html(client, pfad)
    assert ids(html) == [str(k.id) for k in (k1, k2, k3)] and f'action="{pfad}#nachrichten"' in html
    html = _html(client, pfad + '?q=sonde')
    assert ids(html) == [str(k1.id), str(k2.id)] and '2 Treffer' in html
    assert '&lt;b&gt;<mark>Sonde</mark>' in html and '<mark>Sonde</mark>_Rev4.csv' in html
    assert f'{pfad}#nachricht-{k1.id}' in html and fremd.text not in html
    assert ids(_html(client, f'{pfad}?thema={w.id}')) == [str(k1.id)]
    html = _html(client, pfad + '?q=gibtesnicht')
    assert ids(html) == [] and 'Noch keine Kommentare' not in html and 'name="text"' in html


def test_admin_detail_ohne_nachrichten_ohne_suchfeld(client, app, superadmin):
    _, a = _person()
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = _html(client, f'/admin/austausch/{a.id}')
    assert 'su-formular' not in html and 'Noch keine Kommentare' in html


def test_admin_verwaltet_projekte_und_themen(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    client.post('/admin/schlagworte/neu', data={'art': 'projekt', 'name_de': 'BioComm', 'reihenfolge': '5'})
    s = Schlagwort.query.one()
    assert (s.art, s.name('fr'), s.reihenfolge, s.aktiv) == ('projekt', 'BioComm', 5, True)
    client.post('/admin/schlagworte/neu', data={'art': 'projekt', 'name_de': 'biocomm'})      # doppelt
    client.post('/admin/schlagworte/neu', data={'art': 'projekt', 'name_de': ' '})
    assert Schlagwort.query.count() == 1
    client.post(f'/admin/schlagworte/{s.id}/speichern', data={'art': 'projekt', 'name_de': 'BioComm', 'name_fr': 'BC'})
    assert s.name('fr') == 'BC' and s.aktiv is False
    assert 'stillgelegt' in _html(client, '/admin/schlagworte')
    d = _diskussion(worte=[s])
    client.post(f'/admin/schlagworte/{s.id}/loeschen')
    assert Schlagwort.query.count() == 0 and Diskussion.query.one() is d and d.schlagworte == []
    assert {'schlagwort_angelegt', 'schlagwort_bearbeitet', 'schlagwort_geloescht'} <= {
        x.aktion for x in AdminAudit.query}


def test_admin_ordnet_diskussion_zu(client, app, superadmin):
    d, w = _diskussion(), _wort('Firmware')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    client.post(f'/admin/themen/diskussion/{d.id}/zuordnung', data={'schlagwort': w.id})
    assert d.schlagworte == [w]
    assert 'Firmware' in _html(client, f'/admin/themen/diskussion/{d.id}')


def test_andere_bereiche_ohne_zuordnung(app):
    """Kooperation/Knoten teilen die Nachrichten-Logik, kennen aber keine Zuordnung."""
    from werkzeug.datastructures import MultiDict

    from omn.models import Foerderer
    w = _wort('Firmware')
    f = _speichern(Foerderer(token='t', status='active', typ='kooperation', firma='K', beschreibung='B',
                             email='k@example.com', betrag=0))
    kollaboration.post_verarbeiten(f, 'team', MultiDict({'action': 'kommentar_neu', 'text': 'x', 'schlagwort': w.id}),
                                   MultiDict())
    assert Kommentar.query.one().schlagworte == []
    assert kollaboration.post_verarbeiten(f, 'team', MultiDict({'action': 'zuordnung'}), MultiDict())[1]
