"""Finanzverwaltung B1 -- Nachweise fuer die technische Pruefung (03.12.2026) und Robbys Nachtrag:
Zahlungsdatum/unbezahlte Rechnungen, Doppel-Hinweis bei Belegen, Pruefung Integritaet vs. Vollstaendigkeit,
Sammelerfassung behaelt alle Eingaben; dazu Trigger je Tabelle, atomare Korrektur, jahresuebergreifende
Erstattungen, Belegintegritaet und Zugriffsschutz. Laeuft auf SQLite und PostgreSQL.
"""
import io
import os
from datetime import date, timedelta

import pytest
from conftest import eingeloggt
from sqlalchemy.exc import DatabaseError

from omn import buchhaltung as B
from omn import sporist
from omn.extensions import db
from omn.models import Beleg, Buchung, ErstattungZuordnung, FinKategorie, FinKonto

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'
PDF2 = b'%PDF-1.4\n% zweite Rechnung\ntrailer<<>>\n%%EOF\n'


@pytest.fixture()
def admin(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.get('/admin/buchhaltung').status_code == 200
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


def _buchen(client, vorgang, aktion='fest', bezahlt=True, **felder):
    daten = {'vorgang': vorgang, 'aktion': aktion, 'belegdatum': _heute().isoformat(), 'betrag': '10,00',
             'beschreibung': 'Test'}
    daten.update({k: v if isinstance(v, (list, tuple)) else str(v) for k, v in felder.items()})
    if bezahlt:
        daten.setdefault('zahlungsdatum', daten['belegdatum'])
    return client.post(f'/admin/buchhaltung/neu?vorgang={vorgang}', data=daten, content_type='multipart/form-data')


def _letzte():
    return Buchung.query.order_by(Buchung.id.desc()).first()


def _rt():
    return B.rechtstraeger()


def _fehlschlag(sql, **werte):
    with pytest.raises(DatabaseError):
        db.session.execute(db.text(sql), werte)
        db.session.flush()
    db.session.rollback()


# --- Nachtrag 1+2: Zahlungsdatum, unbezahlte Rechnungen ------------------------------------------------------------

def test_unbezahlte_rechnung_kann_nicht_festgeschrieben_werden(admin, app):
    r = _buchen(admin, 'ausgabe', bezahlt=False, konto_id=_konto('bank'), kategorie_id=_kat('labor'))
    assert r.status_code == 400 and 'Noch nicht bezahlt' in r.get_data(as_text=True)
    assert Buchung.query.count() == 0
    # als Entwurf geht es -- ohne Zahlungsdatum, sichtbar als „unbezahlt“
    r = _buchen(admin, 'ausgabe', aktion='entwurf', bezahlt=False, konto_id=_konto('bank'),
                kategorie_id=_kat('labor'))
    assert r.status_code == 302
    b = _letzte()
    assert b.status == 'entwurf' and b.zahlungsdatum is None
    assert 'unbezahlt' in admin.get('/admin/buchhaltung/buchungen').get_data(as_text=True)
    assert 'noch unbezahlt' in admin.get('/admin/buchhaltung').get_data(as_text=True)
    # auch der Sammel-Knopf in der Liste schreibt sie nicht fest
    admin.post('/admin/buchhaltung/festschreiben', data={'ids': [b.id]})
    db.session.expire_all()
    assert db.session.get(Buchung, b.id).status == 'entwurf'
    # und direkt ueber die Kernfunktion ebenso
    with pytest.raises(B.BuchungsFehler, match='Noch nicht bezahlt'):
        B.festschreiben([db.session.get(Buchung, b.id)], 'test')
    db.session.rollback()
    # Zahlung erfolgt: Entwurf mit Zahlungsdatum ergaenzen -> jetzt festschreibbar
    r = admin.post(f'/admin/buchhaltung/{b.id}/bearbeiten', data={
        'vorgang': 'ausgabe', 'aktion': 'fest', 'belegdatum': _heute().isoformat(),
        'zahlungsdatum': _heute().isoformat(), 'betrag': '10', 'beschreibung': 'Test', 'konto_id': _konto('bank'),
        'kategorie_id': _kat('labor')}, content_type='multipart/form-data')
    assert r.status_code == 302
    db.session.expire_all()
    assert db.session.get(Buchung, b.id).status == 'fest'


def test_zahlungsdatum_getrennt_vom_belegdatum(admin, app):
    beleg = _heute() - timedelta(days=20)
    bezahlt = _heute() - timedelta(days=3)
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'), belegdatum=beleg.isoformat(),
            zahlungsdatum=bezahlt.isoformat())
    b = _letzte()
    assert b.belegdatum == beleg and b.zahlungsdatum == bezahlt and b.status == 'fest'
    # Zahlung in der Zukunft geht nicht
    r = _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'),
                zahlungsdatum=(_heute() + timedelta(days=1)).isoformat())
    assert r.status_code == 400


def test_sammelerfassung_mit_eigenem_zahlungsdatum_und_unbezahlt(admin, app, monkeypatch):
    _tag(monkeypatch, date(2026, 6, 15))
    vorjahr = date(_heute().year - 1, 12, 20)
    daten = {'zeilen': '10', 'vorgang': 'privat', 'erstattung': 'offen', 'belegart': 'eingangsrechnung',
             'belegdatum_0': vorjahr.isoformat(), 'zahlungsdatum_0': date(_heute().year, 1, 5).isoformat(),
             'betrag_0': '40', 'gegenpartei_0': 'Mouser', 'beschreibung_0': 'Sensoren',
             'kategorie_id_0': _kat('bauteile'),
             'belegdatum_1': _heute().isoformat(), 'betrag_1': '15', 'gegenpartei_1': 'Conrad',
             'beschreibung_1': 'noch offen', 'kategorie_id_1': _kat('bauteile')}
    r = admin.post('/admin/buchhaltung/sammel', data=daten, content_type='multipart/form-data')
    assert r.status_code == 302
    bezahlt = Buchung.query.filter_by(betrag_cent=4000).one()
    offen = Buchung.query.filter_by(betrag_cent=1500).one()
    assert bezahlt.belegdatum == vorjahr and bezahlt.zahlungsdatum == date(_heute().year, 1, 5)
    assert offen.zahlungsdatum is None
    admin.post('/admin/buchhaltung/festschreiben', data={'ids': [bezahlt.id, offen.id]})
    db.session.expire_all()
    # alles oder nichts: wegen der unbezahlten Zeile wird keiner festgeschrieben
    assert {b.status for b in Buchung.query.all()} == {'entwurf'}
    admin.post('/admin/buchhaltung/festschreiben', data={'ids': [bezahlt.id]})
    db.session.expire_all()
    b = db.session.get(Buchung, bezahlt.id)
    assert b.status == 'fest' and b.jahr == _heute().year   # Jahr der Nummer = Jahr der Zahlung


# --- Nachtrag 5: Sammelerfassung behaelt alle Eingaben -------------------------------------------------------------

def test_sammelerfassung_fehler_behaelt_eingaben_und_dateien(admin, app):
    daten = {'zeilen': '10', 'vorgang': 'ausgabe', 'erstattung': 'keine', 'belegart': 'quittung',
             'konto_id': str(_konto('bar')),
             'belegdatum_0': _heute().isoformat(), 'zahlungsdatum_0': _heute().isoformat(), 'betrag_0': '12,34',
             'gegenpartei_0': 'Baumarkt', 'beschreibung_0': 'Schrauben', 'kategorie_id_0': str(_kat('labor')),
             'bereich_id_0': '', 'beleg_0': (io.BytesIO(PDF), 'quittung.pdf'),
             'belegdatum_1': _heute().isoformat(), 'zahlungsdatum_1': _heute().isoformat(), 'betrag_1': 'zwölf',
             'gegenpartei_1': 'Kiosk', 'beschreibung_1': 'Kabel', 'kategorie_id_1': str(_kat('labor')),
             'beleg_1': (io.BytesIO(PDF2), 'kiosk.pdf')}
    r = admin.post('/admin/buchhaltung/sammel', data=daten, content_type='multipart/form-data')
    seite = r.get_data(as_text=True)
    assert r.status_code == 400 and Buchung.query.count() == 0 and Beleg.query.count() == 0
    for wert in ('12,34', 'Baumarkt', 'Schrauben', 'zwölf', 'Kiosk', 'Kabel', 'quittung.pdf', 'kiosk.pdf',
                 'Alle Eingaben und ausgewählten Dateien sind erhalten'):
        assert wert in seite, wert
    assert 'value="quittung" selected' in seite and 'value="ausgabe" selected' in seite
    import re
    schluessel = dict(re.findall(r'name="zwischen_(\d+)" value="([0-9a-f]{32})"', seite))
    assert set(schluessel) == {'0', '1'}
    # zweiter Versuch: nur den Betrag korrigieren, KEINE Datei neu auswaehlen
    daten2 = {k: v for k, v in daten.items() if not k.startswith('beleg_')}
    daten2.update(betrag_1='12', zwischen_0=schluessel['0'], zwischen_1=schluessel['1'])
    r = admin.post('/admin/buchhaltung/sammel', data=daten2, content_type='multipart/form-data')
    assert r.status_code == 302
    belege = {x.original_name: x for x in Beleg.query.all()}
    assert set(belege) == {'quittung.pdf', 'kiosk.pdf'}
    with open(B.beleg_pfad_absolut(belege['kiosk.pdf']), 'rb') as f:
        assert f.read() == PDF2
    # Zwischenablage ist danach leer
    assert B.zwischen_laden(schluessel['0']) is None


def test_sammelerfassung_mehr_zeilen_behaelt_eingaben(admin, app):
    r = admin.post('/admin/buchhaltung/sammel', data={
        'zeilen': '10', 'aktion': 'mehr', 'vorgang': 'privat', 'erstattung': 'offen', 'belegart': 'eingangsrechnung',
        'belegdatum_0': _heute().isoformat(), 'betrag_0': '7,50', 'beschreibung_0': 'Porto',
        'beleg_0': (io.BytesIO(PDF), 'porto.pdf')}, content_type='multipart/form-data')
    seite = r.get_data(as_text=True)
    assert r.status_code == 200 and Buchung.query.count() == 0
    assert 'name="betrag_19"' in seite and '7,50' in seite and 'porto.pdf' in seite
    assert 'value="offen" selected' in seite


def test_zwischenablage_nimmt_nur_eigene_schluessel(app):
    with app.test_request_context():
        assert B.zwischen_laden('../../omn/config.py') is None
        assert B.zwischen_laden('a' * 31) is None
        B.zwischen_entfernen('../x')   # darf nichts ausserhalb anfassen


# --- Nachtrag 3: Hinweis bei bekannter Pruefsumme, keine Sperre ------------------------------------------------------

def test_doppelter_beleg_gibt_hinweis_speichert_aber(admin, app):
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'), betrag='84',
            belege=[(io.BytesIO(PDF), 'Rechnung.pdf')], belegart='eingangsrechnung')
    erste = _letzte()
    r = _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'), betrag='84',
                belege=[(io.BytesIO(PDF), 'Rechnung_nochmal.pdf')], belegart='eingangsrechnung')
    assert r.status_code == 302
    zweite = _letzte()
    assert zweite.status == 'fest' and Beleg.query.count() == 2    # keine Sperre
    seite = admin.get(r.headers['Location']).get_data(as_text=True)
    assert 'inhaltsgleich' in seite and B.nummer(erste) in seite
    # andere Datei: kein Hinweis
    r = _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'),
                belege=[(io.BytesIO(PDF2), 'andere.pdf')], belegart='eingangsrechnung')
    assert 'inhaltsgleich' not in admin.get(r.headers['Location']).get_data(as_text=True)
    # Nachreichen an derselben Buchung ebenfalls mit Hinweis
    r = admin.post(f'/admin/buchhaltung/{zweite.id}/beleg', data={
        'belegart': 'eingangsrechnung', 'belege': [(io.BytesIO(PDF2), 'x.pdf')]}, content_type='multipart/form-data')
    assert 'inhaltsgleich' in admin.get(r.headers['Location']).get_data(as_text=True)


# --- Nachtrag 4: Integritaet und Vollstaendigkeit getrennt ---------------------------------------------------------

def test_pruefung_trennt_integritaet_und_vollstaendigkeit(admin, app):
    _buchen(admin, 'einnahme', konto_id=_konto('paypal'), kategorie_id=_kat('zuwendung'), betrag='50')
    _buchen(admin, 'ausgabe', konto_id=_konto('paypal'), kategorie_id=_kat('labor'), betrag='5',
            belege=[(io.BytesIO(PDF), 'r.pdf')], belegart='eingangsrechnung')
    gruppen = {name: punkte for name, _erkl, punkte in B.pruefung(_rt())}
    assert set(gruppen) == {'Integrität', 'Vollständigkeit'}
    assert all(zustand == 'ok' for _t, zustand, _m in gruppen['Integrität'])
    vollst = {t: (zustand, m) for t, zustand, m in gruppen['Vollständigkeit']}
    zustand, meldungen = vollst['Jede festgeschriebene Einnahme/Ausgabe hat einen Beleg']
    assert zustand == 'hinweis' and len(meldungen) == 1        # fehlender Beleg = Hinweis, kein Fehler
    # Integritaetsfehler: Belegdatei veraendert -> Integritaet rot, Vollstaendigkeit unveraendert
    beleg = Beleg.query.one()
    pfad = B.beleg_pfad_absolut(beleg)
    os.chmod(pfad, 0o644)
    with open(pfad, 'ab') as f:
        f.write(b'manipuliert')
    gruppen = {name: punkte for name, _erkl, punkte in B.pruefung(_rt())}
    beleg_punkt = next(p for p in gruppen['Integrität'] if p[0].startswith('Vorhandene Belegdateien'))
    assert beleg_punkt[1] == 'fehler' and 'Prüfsumme' in beleg_punkt[2][0]
    seite = admin.get('/admin/buchhaltung/pruefung').get_data(as_text=True)
    assert seite.index('Integrität') < seite.index('Vollständigkeit') and '✗' in seite and '⚠' in seite


def test_fehlende_belegdatei_ist_integritaetsfehler(admin, app):
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'),
            belege=[(io.BytesIO(PDF), 'weg.pdf')], belegart='eingangsrechnung')
    pfad = B.beleg_pfad_absolut(Beleg.query.one())
    os.chmod(pfad, 0o644)
    os.remove(pfad)
    fehler = B.belege_pruefen()
    assert len(fehler) == 1 and 'Datei fehlt' in fehler[0]


# --- Unveraenderbarkeit auf Datenbankebene, alle drei Tabellen ----------------------------------------------------

def test_trigger_beleg_und_zuordnung(admin, app):
    _buchen(admin, 'einlage', konto_id=_konto('bank'), betrag='500')
    _buchen(admin, 'privat', kategorie_id=_kat('platinen'), betrag='100', erstattung='offen',
            belege=[(io.BytesIO(PDF), 'jlc.pdf')], belegart='eingangsrechnung')
    auslage = _letzte()
    _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='60')
    z = ErstattungZuordnung.query.one()
    beleg = Beleg.query.one()
    _fehlschlag('UPDATE beleg SET sha256 = :x WHERE id = :i', x='0' * 64, i=beleg.id)
    _fehlschlag('UPDATE beleg SET buchung_id = NULL WHERE id = :i', i=beleg.id)
    _fehlschlag('DELETE FROM beleg WHERE id = :i', i=beleg.id)
    _fehlschlag('UPDATE erstattung_zuordnung SET betrag_cent = 1 WHERE id = :i', i=z.id)
    _fehlschlag('DELETE FROM erstattung_zuordnung WHERE id = :i', i=z.id)
    _fehlschlag('UPDATE buchung SET status = :s WHERE id = :i', s='entwurf', i=auslage.id)
    _fehlschlag('UPDATE buchung SET pruefsumme = :p WHERE id = :i', p='x', i=auslage.id)
    assert B.kette_pruefen(_rt()) == [] and B.belege_pruefen() == []


def test_entwurf_bleibt_frei_aenderbar(admin, app):
    _buchen(admin, 'ausgabe', aktion='entwurf', konto_id=_konto('bank'), kategorie_id=_kat('labor'))
    b = _letzte()
    db.session.execute(db.text('UPDATE buchung SET betrag_cent = 777 WHERE id = :i'), {'i': b.id})
    db.session.commit()
    db.session.expire_all()
    assert db.session.get(Buchung, b.id).betrag_cent == 777


# --- Atomare Korrektur -----------------------------------------------------------------------------------------

def test_korrektur_atomar_bei_fehler_mitten_drin(admin, app, monkeypatch):
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('bauteile'), betrag='48')
    alt = _letzte()
    vorher = (Buchung.query.count(), B.kette_pruefen(_rt()), alt.nr)
    echt = B._festschreiben_eine
    aufrufe = []

    def zweiter_scheitert(b, rt, von, zeitpunkt):
        aufrufe.append(b.vorgang)
        if len(aufrufe) == 2:          # Storno ist schon festgeschrieben, die Berichtigung scheitert
            raise B.BuchungsFehler('Testfehler mitten in der Korrektur')
        return echt(b, rt, von, zeitpunkt)

    monkeypatch.setattr(B, '_festschreiben_eine', zweiter_scheitert)
    r = admin.post(f'/admin/buchhaltung/{alt.id}/korrigieren', data={
        'aktion': 'fest', 'grund': 'Betrag falsch abgetippt', 'belegdatum': alt.belegdatum.isoformat(),
        'zahlungsdatum': alt.zahlungsdatum.isoformat(), 'betrag': '84', 'beschreibung': 'x',
        'konto_id': _konto('bank'), 'kategorie_id': _kat('bauteile')})
    assert r.status_code == 400 and aufrufe == ['storno', 'ausgabe']
    db.session.expire_all()
    assert (Buchung.query.count(), B.kette_pruefen(_rt()), alt.nr) == vorher
    assert not B.ist_storniert(alt) and Buchung.query.filter_by(vorgang='storno').count() == 0
    monkeypatch.setattr(B, '_festschreiben_eine', echt)
    # ohne Fehler: Storno und Berichtigung mit direkt aufeinanderfolgenden Nummern, gleicher Zeitpunkt
    r = admin.post(f'/admin/buchhaltung/{alt.id}/korrigieren', data={
        'aktion': 'fest', 'grund': 'Betrag falsch abgetippt', 'belegdatum': alt.belegdatum.isoformat(),
        'zahlungsdatum': alt.zahlungsdatum.isoformat(), 'betrag': '84', 'beschreibung': 'x',
        'konto_id': _konto('bank'), 'kategorie_id': _kat('bauteile')})
    assert r.status_code == 302
    storno = Buchung.query.filter_by(vorgang='storno').one()
    neu = Buchung.query.filter_by(ersetzt_id=alt.id).one()
    assert neu.nr == storno.nr + 1 and neu.kette_nr == storno.kette_nr + 1
    assert neu.festgeschrieben_am == storno.festgeschrieben_am
    assert B.kontostaende(_rt())[_konto('bank')] == -8400


def test_doppelte_korrektur_wird_abgelehnt(admin, app):
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('bauteile'), betrag='48')
    alt = _letzte()
    B.stornieren(alt, 'erste Korrektur', 'test')
    db.session.commit()
    with pytest.raises(B.BuchungsFehler, match='storniert'):
        B.stornieren(alt, 'zweite Korrektur', 'test')
    db.session.rollback()
    assert Buchung.query.filter_by(vorgang='storno').count() == 1


def test_bereits_festgeschriebener_entwurf_wird_sauber_abgelehnt(admin, app):
    _buchen(admin, 'ausgabe', aktion='entwurf', konto_id=_konto('bank'), kategorie_id=_kat('labor'))
    b = _letzte()
    B.festschreiben([b], 'test')
    db.session.commit()
    with pytest.raises(B.BuchungsFehler, match='bereits festgeschrieben'):
        B.festschreiben([b], 'test')
    db.session.rollback()


# --- Teilweise und jahresuebergreifende Erstattungen ------------------------------------------------------------

def test_erstattung_jahresuebergreifend_in_teilen(admin, app):
    vorjahr = _heute().year - 1
    _buchen(admin, 'einlage', konto_id=_konto('bank'), betrag='300', belegdatum=date(vorjahr, 11, 1).isoformat())
    _buchen(admin, 'privat', kategorie_id=_kat('platinen'), betrag='184,90', erstattung='offen',
            belegdatum=date(vorjahr, 12, 10).isoformat())
    auslage = _letzte()
    assert auslage.jahr == vorjahr
    # Teil 1 noch im Vorjahr, Teil 2 im laufenden Jahr
    _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='100', belegdatum=date(vorjahr, 12, 28).isoformat())
    _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='50')
    rt = _rt()
    assert dict((a.id, rest) for a, rest in B.offene_auslagen(rt)) == {auslage.id: 3490}
    g_alt = B.gegenueberstellung(rt, vorjahr)
    g_neu = B.gegenueberstellung(rt, _heute().year)
    assert g_alt['auslagen_neu'] == 18490 and g_alt['erstattet'] == 10000 and g_alt['offen'] == 8490
    assert g_neu['auslagen_neu'] == 0 and g_neu['erstattet'] == 5000 and g_neu['offen'] == 3490
    assert g_alt['stimmt'] and g_neu['stimmt']
    assert g_neu['uebertrag'] == g_alt['geldbestand'] == 20000
    # Rest genau aufbrauchen geht, mehr nicht
    assert _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='34,91').status_code == 400
    assert _buchen(admin, 'erstattung', konto_id=_konto('bank'), betrag='34,90').status_code == 302
    assert B.offene_auslagen(_rt()) == []
    # Auslage mit Erstattungen ist gegen Korrektur gesperrt (erst die Erstattung korrigieren)
    assert B.korrigierbar(auslage)[0] is False


# --- Kategorieversionen historisch -------------------------------------------------------------------------------

def test_kategorie_version_bleibt_bei_mehreren_aenderungen(admin, app):
    kat = db.session.get(FinKategorie, _kat('reisen'))
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=kat.id)
    b1 = _letzte()
    for name in ('Reisekosten', 'Fahrtkosten'):
        admin.post(f'/admin/buchhaltung/kategorie/{kat.id}', data={
            'name_de': name, 'name_en': 'Travel', 'name_nl': 'Reizen', 'name_fr': 'Déplacements',
            'name_es': 'Viajes', 'oeffentlich': '1', 'aktiv': '1'})
    _buchen(admin, 'ausgabe', konto_id=_konto('bank'), kategorie_id=kat.id)
    b3 = _letzte()
    db.session.expire_all()
    kat = db.session.get(FinKategorie, kat.id)
    assert kat.version == 3
    assert b1.kategorie_version_id != b3.kategorie_version_id
    from omn.models import FinKategorieVersion
    v1 = db.session.get(FinKategorieVersion, b1.kategorie_version_id)
    assert v1.version == 1 and 'Reisen' in v1.namen
    assert db.session.get(FinKategorieVersion, b3.kategorie_version_id).version == 3
    _fehlschlag('UPDATE buchung SET kategorie_version_id = :v WHERE id = :i', v=b3.kategorie_version_id, i=b1.id)


# --- Zugriffsschutz auf Belege ---------------------------------------------------------------------------------

def test_belege_nur_fuer_superadmin(client, app, superadmin, editor):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    client.get('/admin/buchhaltung')
    _buchen(client, 'ausgabe', konto_id=_konto('bank'), kategorie_id=_kat('labor'),
            belege=[(io.BytesIO(PDF), 'geheim.pdf')], belegart='eingangsrechnung')
    beleg = Beleg.query.one()
    url = f'/admin/buchhaltung/beleg/{beleg.id}'
    ok = client.get(url)
    assert ok.status_code == 200 and ok.data == PDF
    assert 'no-store' in ok.headers['Cache-Control'] and 'attachment' in ok.headers['Content-Disposition']
    assert ok.headers.get('X-Content-Type-Options') == 'nosniff'
    client.get('/logout')
    with client.session_transaction() as s:
        s.clear()
    assert client.get(url).status_code in (302, 401, 403) and client.get(url).data != PDF   # anonym
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    antwort = client.get(url)
    assert antwort.status_code in (302, 403) and antwort.data != PDF                          # anderer Admin
    # nicht ueber statische Pfade erreichbar (Datei liegt im instance-Ordner, nicht unter app/static)
    assert os.path.commonpath([B.beleg_pfad_absolut(beleg), app.instance_path]) == app.instance_path
    assert client.get(f'/static/{beleg.pfad}').status_code == 404
    assert client.get(f'/admin/buchhaltung/beleg/{beleg.id + 999}').status_code in (302, 403, 404)
