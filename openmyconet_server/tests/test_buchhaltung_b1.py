"""Finanzverwaltung Stufe B1 (03.12.2026): Buchungen, Festschreiben, Korrektur, Erstattungen, Belege, Kategorien.

Spezifikation: Kontrollzentrum 03_Website_Backend/Buchhaltung (Teil B + V2). Laeuft auf SQLite und PostgreSQL.
"""
import io
import json
import os
import stat
from datetime import date, timedelta

import pytest
from conftest import eingeloggt
from sqlalchemy.exc import DatabaseError

from omn import buchhaltung as B
from omn import einstellungen as E
from omn import sporist
from omn.buchhaltung_schutz import trigger_vorhanden
from omn.extensions import db
from omn.models import (AdminAudit, Beleg, Buchung, FinKategorie, FinKategorieVersion, FinKonto)

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'
PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89'
       b'\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x35\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82')


@pytest.fixture()
def admin(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.get('/admin/buchhaltung').status_code == 200   # legt die Grunddaten an
    return client


def _konto(art):
    return FinKonto.query.filter_by(art=art).first().id


def _kat(schluessel):
    return FinKategorie.query.filter_by(schluessel=schluessel).first().id


def _heute():
    return B.heute()


def _tag(monkeypatch, tag):
    """Stellt „heute“ fest ein: Tests mit anderen Tagen im selben Jahr scheitern sonst Anfang Januar."""
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: tag)


def _buchen(client, vorgang, aktion='fest', **felder):
    daten = {'vorgang': vorgang, 'aktion': aktion, 'belegdatum': _heute().isoformat(), 'betrag': '10,00',
             'beschreibung': 'Test'}
    daten.update({k: str(v) for k, v in felder.items()})
    daten.setdefault('zahlungsdatum', daten['belegdatum'])  # bezahlt am selben Tag (leer = unbezahlt)
    return client.post(f'/admin/buchhaltung/neu?vorgang={vorgang}', data=daten, content_type='multipart/form-data')


def _letzte():
    return Buchung.query.order_by(Buchung.id.desc()).first()


def _rt():
    return B.rechtstraeger()


# --- Grunddaten + Zugriff -------------------------------------------------------------------------------------

def test_grunddaten_beim_ersten_aufruf(admin, app):
    rt = _rt()
    assert rt.name == 'Robert Jank – Projekt OpenMycoNet (privat)'
    assert [k.art for k in B.konten(rt)] == ['bank', 'paypal', 'bar', 'privat']
    assert len(B.kategorien('einnahme')) == 4 and len(B.kategorien('ausgabe')) == 10
    assert B.kategorie_name(db.session.get(FinKategorie, _kat('zuwendung')), 'en') == 'Voluntary contributions'
    assert AdminAudit.query.filter_by(aktion='buchhaltung_eingerichtet').count() == 1
    admin.get('/admin/buchhaltung')
    assert AdminAudit.query.filter_by(aktion='buchhaltung_eingerichtet').count() == 1   # nur einmal


def test_nur_superadmin(client, app, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    for pfad in ('/admin/buchhaltung', '/admin/buchhaltung/buchungen', '/admin/buchhaltung/neu'):
        assert client.get(pfad).status_code in (302, 403)


def test_alle_seiten_laden(admin, app):
    for pfad in ('/admin/buchhaltung', '/admin/buchhaltung/buchungen', '/admin/buchhaltung/neu',
                 '/admin/buchhaltung/sammel', '/admin/buchhaltung/belege', '/admin/buchhaltung/pruefung',
                 '/admin/buchhaltung/stammdaten', '/admin/buchhaltung/kategorie/neu?art=einnahme',
                 f'/admin/buchhaltung/kategorie/{_kat("bauteile")}'):
        assert admin.get(pfad).status_code == 200, pfad
    for v in B.VORGAENGE:
        assert admin.get(f'/admin/buchhaltung/neu?vorgang={v}').status_code == 200, v


# --- Festschreiben, Nummern, Kette, Schutz --------------------------------------------------------------------

def test_ausgabe_festschreiben_nummer_und_kontostand(admin, app):
    r = _buchen(admin, 'einnahme', konto_id=_konto('bank'), kategorie_id=_kat('zuwendung'), betrag='100,00')
    assert r.status_code == 302
    r = _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('bauteile'), betrag='23,40',
                gegenpartei='Reichelt')
    b = _letzte()
    jahr = _heute().year
    assert b.status == 'fest' and B.nummer(b) == f'B-{jahr}-0002' and b.kette_nr == 2
    assert b.kategorie_version_id is not None
    assert B.kontostaende(_rt())[_konto('bank')] == 7660
    assert B.kette_pruefen(_rt()) == [] and B.nummern_pruefen(_rt()) == []
    seite = admin.get(f'/admin/buchhaltung/{b.id}').get_data(as_text=True)
    assert f'B-{jahr}-0002' in seite and 'Prüfsumme ok' in seite


def test_entwurf_zaehlt_nicht_mit_und_mehrere_festschreiben(admin, app):
    _buchen(admin, 'einnahme', aktion='entwurf', konto_id=_konto('bank'), kategorie_id=_kat('zuwendung'), betrag='50')
    _buchen(admin, 'ausgabe', aktion='entwurf', konto_id=_konto('bank'), kategorie_id=_kat('labor'), betrag='20')
    rt = _rt()
    assert B.kontostaende(rt)[_konto('bank')] == 0
    assert B.gegenueberstellung(rt, _heute().year)['einnahmen'] == 0
    seite = admin.get('/admin/buchhaltung').get_data(as_text=True)
    assert '2 Entwürfe über 70,00 € – nicht eingerechnet' in seite
    ids = [b.id for b in B.entwuerfe(rt)]
    r = admin.post('/admin/buchhaltung/festschreiben', data={'ids': ids})
    assert r.status_code == 302
    assert B.entwuerfe(rt) == [] and B.kontostaende(rt)[_konto('bank')] == 3000
    assert sorted(b.nr for b in Buchung.query.all()) == [1, 2]


def test_festschreiben_alles_oder_nichts(admin, app):
    _buchen(admin, 'einnahme', aktion='entwurf', konto_id=_konto('bank'), kategorie_id=_kat('zuwendung'), betrag='50')
    _buchen(admin, 'ausgabe', aktion='entwurf', konto_id=_konto('bank'), kategorie_id=_kat('labor'), betrag='20')
    kaputt = _letzte()
    kat = db.session.get(FinKategorie, _kat('labor'))
    kat.aktiv = False
    db.session.commit()
    admin.post('/admin/buchhaltung/festschreiben', data={'ids': [b.id for b in B.entwuerfe(_rt())]})
    db.session.expire_all()
    assert Buchung.query.filter_by(status='fest').count() == 0
    assert db.session.get(Buchung, kaputt.id).status == 'entwurf'


def test_trigger_schuetzen_festgeschriebene_buchung(admin, app):
    _buchen(admin, 'einnahme', konto_id=_konto('bank'), kategorie_id=_kat('zuwendung'), betrag='100')
    b = _letzte()
    assert trigger_vorhanden(db.session.connection()) == {'buchung_fest_schutz', 'beleg_fest_schutz',
                                                          'zuordnung_fest_schutz', 'abgleich_schutz',
                                                          'jahresabschluss_schutz',
                                                          'abgleich_widerruf_schutz',   # B3a: drei neue
                                                          'fin_veroeffentlichung_schutz',  # B4a: drei neue
                                                          'veroeffentlichung_datei_schutz',
                                                          'veroeffentlichung_rueckzug_schutz',
                                                          'veroeffentlichung_wiederfreigabe_schutz'}  # B4b
    with pytest.raises(DatabaseError):
        db.session.execute(db.text('UPDATE buchung SET betrag_cent = 1 WHERE id = :i'), {'i': b.id})
        db.session.flush()
    db.session.rollback()
    with pytest.raises(DatabaseError):
        db.session.execute(db.text('DELETE FROM buchung WHERE id = :i'), {'i': b.id})
        db.session.flush()
    db.session.rollback()
    assert db.session.get(Buchung, b.id).betrag_cent == 10000


def test_kette_erkennt_aenderung_direkt_in_der_datenbank(admin, app):
    for betrag in ('10', '20', '30'):
        _buchen(admin, 'einnahme', konto_id=_konto('bank'), kategorie_id=_kat('zuwendung'), betrag=betrag)
    mitte = Buchung.query.filter_by(kette_nr=2).one()
    verbindung = db.session.connection()
    if verbindung.dialect.name == 'postgresql':
        db.session.execute(db.text('ALTER TABLE buchung DISABLE TRIGGER buchung_fest_schutz'))
    else:
        db.session.execute(db.text('DROP TRIGGER buchung_fest_schutz'))
    db.session.execute(db.text('UPDATE buchung SET betrag_cent = 99999 WHERE id = :i'), {'i': mitte.id})
    db.session.commit()
    fehler = B.kette_pruefen(_rt())
    assert len(fehler) == 1 and B.nummer(mitte) in fehler[0]
    seite = admin.get('/admin/buchhaltung/pruefung').get_data(as_text=True)
    assert 'Prüfsumme stimmt nicht' in seite
    if verbindung.dialect.name != 'postgresql':
        assert 'Trigger buchung_fest_schutz fehlt' in seite
    else:
        db.session.execute(db.text('ALTER TABLE buchung ENABLE TRIGGER buchung_fest_schutz'))
        db.session.commit()


def test_datum_in_der_zukunft_und_betrag_pruefen(admin, app):
    morgen = (_heute() + timedelta(days=1)).isoformat()
    r = _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'), belegdatum=morgen)
    assert r.status_code == 400 and 'Zukunft' in r.get_data(as_text=True)
    r = _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'), betrag='12,345')
    assert r.status_code == 400
    assert Buchung.query.count() == 0
    assert B.betrag_lesen('1.234,56') == 123456 and B.betrag_lesen('84') == 8400 and B.betrag_lesen('0,5') == 50


def test_falsche_kategorie_art_abgelehnt(admin, app):
    r = _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('zuwendung'))
    assert r.status_code == 400 and Buchung.query.count() == 0


# --- Privat bezahlt, Erstattung, Gegenueberstellung ------------------------------------------------------------

def test_privat_bezahlt_erstattung_aelteste_zuerst_und_teilweise(admin, app, monkeypatch):
    _tag(monkeypatch, date(2026, 6, 15))
    _buchen(admin, 'privat', kategorie_id=_kat('platinen'), betrag='184,90', erstattung='offen',
            belegdatum=(_heute() - timedelta(days=5)).isoformat())
    a1 = _letzte()
    _buchen(admin, 'privat', kategorie_id=_kat('bauteile'), betrag='50', erstattung='offen')
    a2 = _letzte()
    _buchen(admin, 'privat', kategorie_id=_kat('literatur'), betrag='30', erstattung='keine')
    _buchen(admin, 'einlage', konto_id=_konto('bank'), betrag='500')
    rt = _rt()
    assert B.offen_summe(rt) == 23490
    # Erstattung 200 EUR ohne eigene Aufteilung: aelteste zuerst
    r = _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='200')
    assert r.status_code == 302
    offen = dict((a.id, rest) for a, rest in B.offene_auslagen(rt))
    assert a1.id not in offen and offen[a2.id] == 3490
    # mehr als offen geht nicht
    r = _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='40')
    assert r.status_code == 400 and 'nur' in r.get_data(as_text=True)
    g = B.gegenueberstellung(rt, _heute().year)
    assert g['ausgaben'] == 26490 and g['eigenleistung'] == 3000 and g['einlagen'] == 50000
    assert g['auslagen_neu'] == 23490 and g['erstattet'] == 20000 and g['e_veraenderung'] == 3490
    assert g['geldbestand'] == 30000 and g['stimmt'] and g['offen'] == 3490 and g['frei'] == 30000 - 3490


def test_erstattung_mit_eigener_aufteilung(admin, app):
    _buchen(admin, 'privat', kategorie_id=_kat('platinen'), betrag='100', erstattung='offen')
    a1 = _letzte()
    _buchen(admin, 'privat', kategorie_id=_kat('bauteile'), betrag='50', erstattung='offen')
    a2 = _letzte()
    _buchen(admin, 'einlage', konto_id=_konto('bank'), betrag='500')
    r = _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='60',
                **{f'zuordnung_{a1.id}': '10', f'zuordnung_{a2.id}': '50'})
    assert r.status_code == 302
    offen = dict((a.id, rest) for a, rest in B.offene_auslagen(_rt()))
    assert offen == {a1.id: 9000}
    r = _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='20', **{f'zuordnung_{a1.id}': '10'})
    assert r.status_code == 400 and 'ergeben nicht' in r.get_data(as_text=True)


def test_mittelübertrag_aus_dem_vorjahr(admin, app):
    vorjahr = date(_heute().year - 1, 6, 1).isoformat()
    _buchen(admin, 'einnahme', konto_id=_konto('bank'), kategorie_id=_kat('zuwendung'), betrag='80', belegdatum=vorjahr)
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('server'), betrag='30')
    rt = _rt()
    g = B.gegenueberstellung(rt, _heute().year)
    assert g['uebertrag'] == 8000 and g['ausgaben'] == 3000 and g['geldbestand'] == 5000 and g['stimmt']
    assert B.nummer(Buchung.query.filter_by(jahr=_heute().year - 1).one()) == f'B-{_heute().year - 1}-0001'


# --- Korrektur --------------------------------------------------------------------------------------------------

def test_korrektur_in_einem_schritt(admin, app):
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('bauteile'), betrag='48',
            gegenpartei='Reichelt')
    alt = _letzte()
    assert admin.get(f'/admin/buchhaltung/{alt.id}/korrigieren').status_code == 200
    # ohne Grund: nichts entsteht
    r = admin.post(f'/admin/buchhaltung/{alt.id}/korrigieren', data={
        'aktion': 'fest', 'belegdatum': alt.belegdatum.isoformat(), 'zahlungsdatum': alt.belegdatum.isoformat(), 'betrag': '84', 'beschreibung': 'Steckverbinder',
        'konto_id': _konto('bank'), 'kategorie_id': _kat('bauteile')})
    assert r.status_code == 400 and Buchung.query.count() == 1
    r = admin.post(f'/admin/buchhaltung/{alt.id}/korrigieren', data={
        'aktion': 'fest', 'grund': 'Betrag falsch abgetippt', 'belegdatum': alt.belegdatum.isoformat(),
        'zahlungsdatum': alt.belegdatum.isoformat(), 'betrag': '84', 'beschreibung': 'Steckverbinder', 'konto_id': _konto('bank'),
        'kategorie_id': _kat('bauteile')})
    assert r.status_code == 302
    storno = Buchung.query.filter_by(vorgang='storno').one()
    neu = Buchung.query.filter_by(ersetzt_id=alt.id).one()
    assert (storno.nr, neu.nr) == (2, 3) and storno.bezug_id == alt.id
    assert storno.korrektur_grund == neu.korrektur_grund == 'Betrag falsch abgetippt'
    rt = _rt()
    assert B.ist_storniert(alt) and B.kontostaende(rt)[_konto('bank')] == -8400
    assert B.gegenueberstellung(rt, _heute().year)['ausgaben'] == 8400
    assert B.kette_pruefen(rt) == []
    seite = admin.get(f'/admin/buchhaltung/{alt.id}').get_data(as_text=True)
    assert 'storniert' in seite and 'Betrag falsch abgetippt' in seite and B.nummer(neu) in seite
    # zweimal korrigieren geht nicht
    assert B.korrigierbar(alt)[0] is False


def test_nur_stornieren_berichtigung_folgt(admin, app):
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('bauteile'), betrag='48')
    alt = _letzte()
    r = admin.post(f'/admin/buchhaltung/{alt.id}/korrigieren', data={
        'aktion': 'nur_storno', 'grund': 'Rechnung kommt neu', 'berichtigung_folgt': '1'})
    assert r.status_code == 302
    rt = _rt()
    assert len(B.berichtigung_offen(rt)) == 1
    assert 'Berichtigung zu' in admin.get('/admin/buchhaltung').get_data(as_text=True)
    r = admin.post(f'/admin/buchhaltung/{alt.id}/korrigieren', data={
        'aktion': 'fest', 'belegdatum': alt.belegdatum.isoformat(), 'zahlungsdatum': alt.belegdatum.isoformat(), 'betrag': '50', 'beschreibung': 'neu',
        'konto_id': _konto('bank'), 'kategorie_id': _kat('bauteile')})
    assert r.status_code == 302
    assert B.berichtigung_offen(rt) == []
    assert Buchung.query.filter_by(ersetzt_id=alt.id).one().korrektur_grund == 'Rechnung kommt neu'


def test_auslage_mit_erstattung_erst_erstattung_korrigieren(admin, app):
    _buchen(admin, 'privat', kategorie_id=_kat('platinen'), betrag='100', erstattung='offen')
    auslage = _letzte()
    _buchen(admin, 'einlage', konto_id=_konto('bank'), betrag='500')
    _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='100')
    ok, warum = B.korrigierbar(auslage)
    assert not ok and 'Erstattung' in warum


# --- Rueckerstattung + Umbuchung ------------------------------------------------------------------------------

def test_rueckerstattung_mindert_ursprung(admin, app):
    _buchen(admin, 'ausgabe', konto_id=_konto('paypal'), kategorie_id=_kat('bauteile'), betrag='40')
    ausgabe = _letzte()
    r = _buchen(admin, 'rueckerstattung', konto_id=_konto('paypal'), bezug_id=ausgabe.id, betrag='15',
                gegenpartei='Händler')
    assert r.status_code == 302
    rt = _rt()
    assert B.kontostaende(rt)[_konto('paypal')] == -2500
    g = B.gegenueberstellung(rt, _heute().year)
    assert g['ausgaben'] == 2500 and g['stimmt']
    r = _buchen(admin, 'rueckerstattung', konto_id=_konto('paypal'), bezug_id=ausgabe.id, betrag='30')
    assert r.status_code == 400 and 'höchstens 25,00' in r.get_data(as_text=True)


def test_umbuchung_neutral(admin, app):
    _buchen(admin, 'einnahme', konto_id=_konto('paypal'), kategorie_id=_kat('zuwendung'), betrag='100')
    r = _buchen(admin, 'umbuchung', konto_id=_konto('paypal'), gegenkonto_id=_konto('bank'), betrag='60')
    assert r.status_code == 302
    rt = _rt()
    s = B.kontostaende(rt)
    assert (s[_konto('paypal')], s[_konto('bank')]) == (4000, 6000)
    assert B.gegenueberstellung(rt, _heute().year)['einnahmen'] == 10000
    r = _buchen(admin, 'umbuchung', konto_id=_konto('bank'), gegenkonto_id=_konto('bank'), betrag='1')
    assert r.status_code == 400


# --- Belege ---------------------------------------------------------------------------------------------------

def test_beleg_original_unveraendert_schreibgeschuetzt(admin, app):
    r = admin.post('/admin/buchhaltung/neu?vorgang=ausgabe', data={
        'vorgang': 'ausgabe', 'aktion': 'fest', 'belegdatum': _heute().isoformat(), 'zahlungsdatum': _heute().isoformat(), 'betrag': '12',
        'beschreibung': 'Lötzinn', 'konto_id': _konto('bar'), 'kategorie_id': _kat('labor'),
        'belegart': 'quittung', 'belege': [(io.BytesIO(PDF), 'Quittung.pdf'), (io.BytesIO(PNG), 'foto.png')]},
        content_type='multipart/form-data')
    assert r.status_code == 302
    belege = Beleg.query.order_by(Beleg.id).all()
    assert [x.original_name for x in belege] == ['Quittung.pdf', 'foto.png']
    pdf = belege[0]
    pfad = B.beleg_pfad_absolut(pdf)
    with open(pfad, 'rb') as f:
        assert f.read() == PDF
    assert os.path.basename(pfad) == f'{pdf.sha256}.pdf'
    assert not os.stat(pfad).st_mode & stat.S_IWUSR
    assert pdf.aufbewahren_bis == date(_heute().year + 10, 12, 31)
    antwort = admin.get(f'/admin/buchhaltung/beleg/{pdf.id}')
    assert antwort.data == PDF and 'no-store' in antwort.headers['Cache-Control']
    assert B.belege_pruefen() == []
    # Beleg einer festgeschriebenen Buchung laesst sich nicht loeschen (Trigger)
    with pytest.raises(DatabaseError):
        db.session.execute(db.text('DELETE FROM beleg WHERE id = :i'), {'i': pdf.id})
        db.session.flush()
    db.session.rollback()


def test_beleg_falscher_typ_abgelehnt(admin, app):
    r = admin.post('/admin/buchhaltung/neu?vorgang=ausgabe', data={
        'vorgang': 'ausgabe', 'aktion': 'fest', 'belegdatum': _heute().isoformat(), 'zahlungsdatum': _heute().isoformat(), 'betrag': '12',
        'beschreibung': 'x', 'konto_id': _konto('bar'), 'kategorie_id': _kat('labor'), 'belegart': 'quittung',
        'belege': [(io.BytesIO(b'MZ\x90\x00 kein pdf'), 'rechnung.pdf')]}, content_type='multipart/form-data')
    assert r.status_code == 400 and 'erlaubt sind PDF' in r.get_data(as_text=True)
    assert Buchung.query.count() == 0 and Beleg.query.count() == 0


def test_beleg_nachreichen_protokolliert_und_fehlender_beleg_steht_an(admin, app):
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('server'), betrag='9', gegenpartei='Hetzner')
    b = _letzte()
    assert '1 Beleg fehlt' in admin.get('/admin/buchhaltung').get_data(as_text=True)
    r = admin.post(f'/admin/buchhaltung/{b.id}/beleg', data={'belegart': 'eingangsrechnung',
                                                              'belege': [(io.BytesIO(PDF), 'rechnung.pdf')]},
                   content_type='multipart/form-data')
    assert r.status_code == 302
    assert Beleg.query.one().nachgereicht is True
    assert AdminAudit.query.filter_by(aktion='beleg_nachgereicht').count() == 1
    assert 'Beleg fehlt' not in admin.get('/admin/buchhaltung').get_data(as_text=True)
    assert 'Beleg nachgereicht' in admin.get(f'/admin/buchhaltung/{b.id}').get_data(as_text=True)


def test_beleg_loeschen_erst_nach_frist(admin, app):
    admin.post('/admin/buchhaltung/neu?vorgang=ausgabe', data={
        'vorgang': 'ausgabe', 'aktion': 'fest', 'belegdatum': _heute().isoformat(), 'zahlungsdatum': _heute().isoformat(), 'betrag': '12',
        'beschreibung': 'x', 'konto_id': _konto('bar'), 'kategorie_id': _kat('labor'), 'belegart': 'quittung',
        'belege': [(io.BytesIO(PDF), 'q.pdf')]}, content_type='multipart/form-data')
    beleg = Beleg.query.one()
    r = admin.post(f'/admin/buchhaltung/beleg/{beleg.id}/loeschen')
    assert r.status_code == 302 and db.session.get(Beleg, beleg.id).geloescht_am is None
    # Frist kuenstlich abgelaufen (die Spalte aufbewahren_bis ist nicht vom Trigger geschuetzt)
    db.session.execute(db.text('UPDATE beleg SET aufbewahren_bis = :d WHERE id = :i'),
                       {'d': _heute() - timedelta(days=1), 'i': beleg.id})
    db.session.commit()
    pfad = B.beleg_pfad_absolut(beleg)
    admin.post(f'/admin/buchhaltung/beleg/{beleg.id}/loeschen')
    db.session.expire_all()
    assert db.session.get(Beleg, beleg.id).geloescht_am is not None and not os.path.exists(pfad)
    assert AdminAudit.query.filter_by(aktion='beleg_geloescht').count() == 1
    assert B.belege_pruefen() == []


def test_belegfrist_aus_den_einstellungen(admin, app):
    E.setzen('beleg_frist_quittung', 6, 'test')
    db.session.commit()
    admin.post('/admin/buchhaltung/neu?vorgang=ausgabe', data={
        'vorgang': 'ausgabe', 'aktion': 'fest', 'belegdatum': _heute().isoformat(), 'zahlungsdatum': _heute().isoformat(), 'betrag': '12',
        'beschreibung': 'x', 'konto_id': _konto('bar'), 'kategorie_id': _kat('labor'), 'belegart': 'quittung',
        'belege': [(io.BytesIO(PDF), 'q.pdf')]}, content_type='multipart/form-data')
    assert Beleg.query.one().aufbewahren_bis == date(_heute().year + 6, 12, 31)


# --- Sammelerfassung -------------------------------------------------------------------------------------------

def test_sammelerfassung_als_entwuerfe(admin, app):
    alt = date(_heute().year - 1, 3, 14).isoformat()
    daten = {'zeilen': '10', 'vorgang': 'privat', 'erstattung': 'keine', 'belegart': 'eingangsrechnung',
             'belegdatum_0': alt, 'zahlungsdatum_0': alt, 'betrag_0': '19,99', 'gegenpartei_0': 'Amazon', 'beschreibung_0': 'Lötstation',
             'kategorie_id_0': _kat('labor'), 'beleg_0': (io.BytesIO(PDF), 'a.pdf'),
             'belegdatum_1': alt, 'zahlungsdatum_1': alt, 'betrag_1': '5', 'beschreibung_1': 'Porto', 'kategorie_id_1': _kat('versand')}
    r = admin.post('/admin/buchhaltung/sammel', data=daten, content_type='multipart/form-data')
    assert r.status_code == 302
    ent = B.entwuerfe(_rt())
    assert len(ent) == 2 and all(b.erstattung == 'keine' and b.zahlungsdatum == b.belegdatum for b in ent)
    assert Beleg.query.count() == 1
    admin.post('/admin/buchhaltung/festschreiben', data={'ids': [b.id for b in ent]})
    b = Buchung.query.filter_by(betrag_cent=1999).one()
    assert b.status == 'fest' and b.jahr == _heute().year - 1 and B.nachtraeglich(b)


def test_sammelerfassung_fehlerhafte_zeile_speichert_nichts(admin, app):
    daten = {'zeilen': '10', 'vorgang': 'privat', 'erstattung': 'keine',
             'belegdatum_0': _heute().isoformat(), 'zahlungsdatum_0': _heute().isoformat(), 'betrag_0': '10', 'beschreibung_0': 'gut',
             'kategorie_id_0': _kat('labor'),
             'belegdatum_1': _heute().isoformat(), 'zahlungsdatum_1': _heute().isoformat(), 'betrag_1': 'zehn', 'beschreibung_1': 'kaputt',
             'kategorie_id_1': _kat('labor')}
    r = admin.post('/admin/buchhaltung/sammel', data=daten, content_type='multipart/form-data')
    assert r.status_code == 400 and 'nicht lesbar' in r.get_data(as_text=True)
    assert Buchung.query.count() == 0


# --- Kategorien versioniert -------------------------------------------------------------------------------------

def test_kategorie_aendern_neue_version_alte_buchung_bleibt(admin, app):
    kat_id = _kat('reisen')
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=kat_id, betrag='70')
    b = _letzte()
    alte_version = b.kategorie_version_id
    namen = {f'name_{s}': n for s, n in zip(B.SPRACHEN, ('Reisekosten', 'Travel costs', 'Reiskosten', 'Frais de voyage',
                                                         'Gastos de viaje'), strict=True)}
    r = admin.post(f'/admin/buchhaltung/kategorie/{kat_id}', data={'aktion': 'speichern', 'oeffentlich': '1',
                                                                    'aktiv': '1', **namen})
    assert r.status_code == 302
    kat = db.session.get(FinKategorie, kat_id)
    assert kat.version == 2 and B.kategorie_name(kat) == 'Reisekosten'
    assert json.loads(db.session.get(FinKategorieVersion, alte_version).namen)['de'] == 'Reisen'
    assert B.kategorie_name(db.session.get(FinKategorieVersion, b.kategorie_version_id)) == 'Reisen'
    assert B.kette_pruefen(_rt()) == []
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=kat_id, betrag='5')
    assert _letzte().kategorie_version_id != alte_version
    # nur oeffentlich umschalten -> keine neue Version
    admin.post(f'/admin/buchhaltung/kategorie/{kat_id}', data={'aktion': 'speichern', 'aktiv': '1', **namen})
    assert db.session.get(FinKategorie, kat_id).version == 2
    assert db.session.get(FinKategorie, kat_id).oeffentlich is False


def test_uebersetzung_vorschlagen(admin, app, monkeypatch):
    from omn import uebersetzung
    monkeypatch.setitem(uebersetzung.ANBIETER, 'claude', lambda system, text: f'<text>{text} (übersetzt)</text>')
    r = admin.post('/admin/buchhaltung/kategorie/neu?art=ausgabe', data={'aktion': 'uebersetzen', 'name_de': 'Werkzeug'})
    seite = r.get_data(as_text=True)
    assert r.status_code == 200 and 'Werkzeug (übersetzt)' in seite and 'bitte prüfen' in seite
    assert FinKategorie.query.count() == 14          # Vorschlag speichert noch nichts
    app.config['UEBERSETZUNG_AKTIV'] = False
    r = admin.post('/admin/buchhaltung/kategorie/neu?art=ausgabe', data={'aktion': 'uebersetzen', 'name_de': 'Werkzeug'})
    assert 'ausgeschaltet' in r.get_data(as_text=True)


def test_konto_und_bereich_pflegen(admin, app):
    admin.post('/admin/buchhaltung/konto', data={'name': 'Tagesgeld', 'art': 'bank', 'hinweis': '…9911'})
    k = FinKonto.query.filter_by(name='Tagesgeld').one()
    admin.post('/admin/buchhaltung/konto', data={'konto_id': k.id, 'aktion': 'umschalten'})
    assert db.session.get(FinKonto, k.id).aktiv is False
    privat = FinKonto.query.filter_by(art='privat').one()
    admin.post('/admin/buchhaltung/konto', data={'konto_id': privat.id, 'aktion': 'umschalten'})
    assert db.session.get(FinKonto, privat.id).aktiv is True
    admin.post('/admin/buchhaltung/bereich', data={'name': 'Labor Hanau'})
    assert 'Labor Hanau' in [x.name for x in B.bereiche()]
    assert AdminAudit.query.filter(AdminAudit.aktion.in_(('konto_geaendert', 'bereich_geaendert'))).count() == 3


def test_pruefung_gruen(admin, app):
    _buchen(admin, 'einnahme', konto_id=_konto('bank'), kategorie_id=_kat('zuwendung'), betrag='10')
    seite = admin.get('/admin/buchhaltung/pruefung').get_data(as_text=True)
    assert '✗' not in seite and seite.count('✓') >= 6


def test_entwurf_loeschen_und_bearbeiten(admin, app):
    _buchen(admin, 'ausgabe', aktion='entwurf', konto_id=_konto('bank'), kategorie_id=_kat('labor'), betrag='7')
    b = _letzte()
    r = admin.post(f'/admin/buchhaltung/{b.id}/bearbeiten', data={
        'vorgang': 'ausgabe', 'aktion': 'entwurf', 'belegdatum': _heute().isoformat(), 'zahlungsdatum': _heute().isoformat(), 'betrag': '8',
        'beschreibung': 'geändert', 'konto_id': _konto('bank'), 'kategorie_id': _kat('labor')})
    assert r.status_code == 302 and db.session.get(Buchung, b.id).betrag_cent == 800
    admin.post(f'/admin/buchhaltung/{b.id}/loeschen')
    assert Buchung.query.count() == 0
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'), betrag='7')
    fest = _letzte()
    admin.post(f'/admin/buchhaltung/{fest.id}/loeschen')
    assert db.session.get(Buchung, fest.id) is not None
