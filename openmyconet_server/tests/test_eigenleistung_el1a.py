"""Eigenleistungsdokumentation Stufe EL1a (06.12.2026). Laeuft auf SQLite und PostgreSQL.

Spezifikation V2.2 (Kontrollzentrum 03_Website_Backend/Buchhaltung/Arbeitsleistung), Pflichttests (Abschnitt 12):
- Jahresteile ergeben exakt die Summe;
- echte Doppelzaehlungen werden gesperrt, erlaubte Ueberlappungen nicht (16.2: rechnerische Verteilung nur Hinweis);
- Festschreiben parallel sicher (PostgreSQL: test_eigenleistung_parallel_pg.py).
Dazu: Projektbeginn, Erfassungsarten (16.1.3), Herkunft, Trigger + eigene Kette, Storno/Berichtigung, versionierte
Taetigkeitsarten, Vertraulichkeitsstufen als Vorgaenge, Finanzen unberuehrt, Admin-Seiten.
"""
import io
import json
from datetime import date

import pytest
from conftest import eingeloggt
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import sporist
from omn.extensions import db
from omn.models import (AdminAudit, Buchung, ElEintrag, ElNachweis, ElPerson, ElRahmen, ElStufeVorgang,
                        ElTaetigkeitsart, FinKategorie, FinKonto)

HEUTE = date(2026, 12, 6)
PDF = b'%PDF-1.4\n% Zeiterfassung\n'


@pytest.fixture()
def rt(app, monkeypatch):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    r = B.rechtstraeger()
    EL.grunddaten_sicherstellen(r, 'test')
    EL.projektbeginn_setzen(r, date(2025, 1, 1), 'test')
    db.session.commit()
    return r


def _art(schluessel='firmware'):
    return ElTaetigkeitsart.query.filter_by(schluessel=schluessel).one()


def _entwurf(rt, **kw):
    werte = dict(rechtstraeger_id=rt.id, person_id=EL.interne_person(rt).id, status='entwurf', art='eintrag',
                 zeitraum_art='tag', von=date(2026, 3, 12), bis=date(2026, 3, 12), minuten=120,
                 taetigkeit='Firmware: Paketformat getestet', taetigkeitsart_id=_art().id, erfassungsart='geschaetzt',
                 schaetzgrundlage='nach Erinnerung', herkunft='eigen', erfasst_am=EL.jetzt(), erfasst_von='test')
    if 'art_schluessel' in kw:
        werte['taetigkeitsart_id'] = _art(kw.pop('art_schluessel')).id
    werte.update(kw)
    e = ElEintrag(**werte)
    EL.pruefen(e, zum_festschreiben=False)
    db.session.add(e)
    db.session.commit()
    return e


def _fest(*entwuerfe, begruendungen=None):
    neu = EL.festschreiben(list(entwuerfe), 'test', begruendungen)
    db.session.commit()
    return neu


def _fehler(*entwuerfe, begruendungen=None):
    with pytest.raises(EL.ElFehler) as f:
        EL.festschreiben(list(entwuerfe), 'test', begruendungen)
    db.session.rollback()
    return str(f.value)


class _Datei(io.BytesIO):
    def __init__(self, inhalt, name):
        super().__init__(inhalt)
        self.filename = name


def _nachweis(e, inhalt=PDF, name='zeiten.pdf', aus_der_zeit=True, **kw):
    n = EL.nachweis_datei_speichern(e, _Datei(inhalt, name), 'test', aus_der_zeit=aus_der_zeit, **kw)
    db.session.commit()
    return n


def _ohne_schutz(sql):
    """Gezielte Manipulation an den Triggern vorbei (Gegenprobe der Pruefsummen-Kette)."""
    verbindung = db.session.connection()
    if verbindung.dialect.name == 'postgresql':
        db.session.execute(text('ALTER TABLE el_eintrag DISABLE TRIGGER el_eintrag_fest_schutz'))
        db.session.execute(text(sql))
        db.session.execute(text('ALTER TABLE el_eintrag ENABLE TRIGGER el_eintrag_fest_schutz'))
    else:
        db.session.execute(text('DROP TRIGGER el_eintrag_fest_schutz'))
        db.session.execute(text(sql))
        from omn.eigenleistung_schutz import schutz_anlegen
        schutz_anlegen(db.session.connection())
    db.session.commit()


def _abgelehnt(sql, werte=None):
    """Der Datenbank-Trigger lehnt die Aenderung ab (SQLite RAISE(ABORT) / PostgreSQL RAISE EXCEPTION)."""
    with pytest.raises(DBAPIError, match=r'unveraenderbar|festgeschrieben'):
        db.session.execute(sql, werte or {})
        db.session.flush()
    db.session.rollback()


def _punkte(rt):
    # Ohne die Gruppe der Stufe EL3a: dort sind Hinweise im frischen Zustand gewollt (Jahr noch nicht eingefroren, noch
    # kein Anker, noch kein Wiederherstellungstest) -- eigene Tests in test_eigenleistung_el3a.py.
    return {titel: (zustand, meldungen) for gruppe, _, punkte in EL.pruefung(rt)
            if gruppe != 'Jahresstände und Kettenanker' for titel, zustand, meldungen in punkte}


# --------------------------------------------------------------------------------------------------------------
# Eingaben, Projektbeginn
# --------------------------------------------------------------------------------------------------------------

def test_stunden_eingabe_ganze_minuten():
    assert EL.minuten_lesen('1,25') == 75 == EL.minuten_lesen('1:15') == EL.minuten_lesen('1.25 h')
    assert EL.minuten_lesen('2') == 120 and EL.minuten_lesen('0,5') == 30
    assert EL.minuten_lesen('1:07') == 67 and EL.minuten_lesen('1,1') == 66            # ganze Minuten werden gelesen
    for falsch in ('1,33', '0', '0:00', 'zwei', '-1', '1:60'):                      # 1,33 h = 79,8 min: keine ganze Minute
        with pytest.raises(EL.ElFehler):
            EL.minuten_lesen(falsch)
    assert EL.stunden(75) == '1,25 h' and EL.stunden(120) == '2 h' and EL.stunden(None) == 'Umfang unbekannt'
    assert EL.stunden(67) == '1 h 7 min' and EL.stunden(7) == '7 min'                 # minutengenau nie gerundet


def test_minutengenau_nur_bei_zeitlich_dokumentiert(rt):
    """Viertelstunden als Eingabehilfe; minutengenau nur mit exaktem Zeitnachweis (Robby 06.12.2026)."""
    for art, extra in (('geschaetzt', {}), ('rekonstruiert', {'schaetzgrundlage': None, 'quelle': 'Commits 12.03.',
                                                              'methode': 'Zeitstempel erster/letzter Commit'})):
        with pytest.raises(EL.ElFehler, match='minutengenau'):
            _entwurf(rt, erfassungsart=art, minuten=67, **extra)
    e = _entwurf(rt, erfassungsart='dokumentiert', umfang_belegt=True, schaetzgrundlage=None, minuten=67,
                 uhr_von=9 * 60 + 3, uhr_bis=10 * 60 + 10)
    assert 'Nachweis aus der Zeit' in _fehler(e)                         # ohne exakten Nachweis nicht festschreibbar
    _nachweis(e)
    _fest(e)
    assert e.minuten == 67 and EL.summen(EL.aktive(rt))['dokumentiert'] == 67


def test_zeitraeume():
    assert EL.zeitraum_bestimmen('woche', '2026-03-12') == (date(2026, 3, 9), date(2026, 3, 15))
    assert EL.zeitraum_bestimmen('monat', monat_roh='2024-02') == (date(2024, 2, 1), date(2024, 2, 29))
    assert EL.zeitraum_bestimmen('tag', '12.03.2026') == (date(2026, 3, 12), date(2026, 3, 12))


def test_projektbeginn_ohne_vorgabe_und_verlegung(app, monkeypatch):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    B.grunddaten_sicherstellen('test')
    r = B.rechtstraeger()
    EL.grunddaten_sicherstellen(r, 'test')
    db.session.commit()
    assert EL.projektbeginn(r) is None
    e = ElEintrag(rechtstraeger_id=r.id, person_id=EL.interne_person(r).id, zeitraum_art='tag', von=date(2026, 3, 1),
                  bis=date(2026, 3, 1), minuten=60, taetigkeit='Test', taetigkeitsart_id=_art().id,
                  erfassungsart='geschaetzt', schaetzgrundlage='x' * 5, herkunft='eigen', erfasst_am=EL.jetzt())
    with pytest.raises(EL.ElFehler, match='Projektbeginn'):
        EL.pruefen(e, False)
    EL.projektbeginn_setzen(r, date(2026, 1, 1), 'test')
    db.session.commit()
    with pytest.raises(EL.ElFehler, match='vor dem Projektbeginn'):
        EL.pruefen(ElEintrag(**{**{c: getattr(e, c) for c in ('rechtstraeger_id', 'person_id', 'zeitraum_art', 'minuten',
                                                              'taetigkeit', 'taetigkeitsart_id', 'erfassungsart',
                                                              'schaetzgrundlage', 'herkunft', 'erfasst_am')},
                                'von': date(2025, 12, 31), 'bis': date(2025, 12, 31)}), False)
    db.session.add(e)
    db.session.commit()
    _fest(e)
    # nach hinten verlegen: nur mit Bestaetigung, Eintrag bleibt gueltig und wird gemeldet
    with pytest.raises(EL.ElFehler, match='bestätigen'):
        EL.projektbeginn_setzen(r, date(2026, 6, 1), 'test')
    db.session.rollback()
    EL.projektbeginn_setzen(r, date(2026, 6, 1), 'test', bestaetigt=True)
    db.session.commit()
    assert EL.aktive(r) == [e]
    zustand, meldungen = _punkte(r)['Alle Einträge ab dem Projektbeginn']
    assert zustand == 'hinweis' and 'bleibt gültig' in meldungen[0]
    with pytest.raises(EL.ElFehler, match='Zukunft'):
        EL.projektbeginn_setzen(r, date(2027, 1, 1), 'test')


def test_keine_zukunft_und_zeitraum_regeln(rt):
    with pytest.raises(EL.ElFehler, match='Zukunft'):
        _entwurf(rt, von=date(2026, 12, 7), bis=date(2026, 12, 7))
    with pytest.raises(EL.ElFehler, match='Montag bis Sonntag'):
        _entwurf(rt, zeitraum_art='woche', von=date(2026, 3, 10), bis=date(2026, 3, 16))
    with pytest.raises(EL.ElFehler, match='passen nicht'):
        _entwurf(rt, minuten=25 * 60)
    with pytest.raises(EL.ElFehler, match='passen nicht'):
        _entwurf(rt, uhr_von=9 * 60, uhr_bis=10 * 60, minuten=120)


def test_dauer_hoechstens_uhrzeitspanne_kuerzer_erlaubt(rt, client, superadmin):
    """Robby 06.12.2026, Punkt 2: mit Uhrzeiten darf die Dauer die Spanne nie ueberschreiten; kuerzer (Pausen) geht."""
    doku = dict(erfassungsart='dokumentiert', umfang_belegt=True, schaetzgrundlage=None)
    with pytest.raises(EL.ElFehler, match='passen nicht in 09:00–10:07'):
        _entwurf(rt, uhr_von=9 * 60, uhr_bis=10 * 60 + 7, minuten=68, **doku)             # eine Minute zu viel
    genau = _entwurf(rt, uhr_von=9 * 60, uhr_bis=10 * 60 + 7, minuten=67, **doku)       # genau die Spanne
    pause = _entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13), uhr_von=8 * 60, uhr_bis=17 * 60,
                     minuten=7 * 60 + 30, taetigkeit='Ganzer Tag mit Pausen')            # 9 h Spanne, 7,5 h Arbeit
    _nachweis(genau)
    _fest(genau, pause)
    assert (genau.minuten, pause.minuten) == (67, 450)
    # auch ueber die Oberflaeche: Bearbeiten eines Entwurfs mit zu langer Dauer wird abgelehnt, nichts gespeichert
    e = _entwurf(rt, von=date(2026, 3, 16), bis=date(2026, 3, 16), uhr_von=10 * 60, uhr_bis=11 * 60, minuten=60,
                 taetigkeit='Kurz')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get(f'/admin/eigenleistung/{e.id}/bearbeiten').get_data(as_text=True)
    assert 'value="10:00"' in seite and 'value="11:00"' in seite
    from omn.admin.eigenleistung import _vorbelegung
    with client.application.test_request_context():
        daten = {k: v for k, v in _vorbelegung(e).items() if v not in (None, '')}
    daten.update(stunden='1:30')
    antwort = client.post(f'/admin/eigenleistung/{e.id}/bearbeiten', data=daten)
    assert 'passen nicht in 10:00–11:00' in antwort.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(ElEintrag, e.id).minuten == 60


# --------------------------------------------------------------------------------------------------------------
# Festschreiben, Kette, Trigger
# --------------------------------------------------------------------------------------------------------------

def test_festschreiben_nummern_kette_und_trigger(rt):
    a = _entwurf(rt)
    b = _entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13), taetigkeit='Doku geschrieben',
                 art_schluessel='dokumentation')
    _fest(a, b)
    assert [EL.nummer(x) for x in (a, b)] == ['EL-2026-0001', 'EL-2026-0002']
    assert (a.kette_nr, b.kette_nr) == (1, 2) and a.taetigkeitsart_version_id
    assert EL.kette_pruefen(rt) == [] and EL.nummern_pruefen(rt) == []
    _abgelehnt(text('UPDATE el_eintrag SET minuten = 999 WHERE id = :i'), {'i': a.id})
    _abgelehnt(text('DELETE FROM el_eintrag WHERE id = :i'), {'i': a.id})
    # Gegenprobe: an den Triggern vorbei veraendert -> Kette meldet es
    _ohne_schutz(f'UPDATE el_eintrag SET minuten = 999 WHERE id = {a.id}')
    assert any('EL-2026-0001' in f for f in EL.kette_pruefen(rt))
    assert _punkte(rt)['Kette der Einträge vollständig und unverändert'][0] == 'fehler'


def test_gleichnamige_personen_werden_nicht_zusammengefuehrt(rt, client, superadmin):
    """Robby 06.12.2026, Punkt 1: Vorhandene zur Auswahl, aber nie Zusammenfuehren nur wegen gleichen Namens."""
    a = EL.externe_person(rt, neuer_name='Anna Schmidt', von='test')
    b = EL.externe_person(rt, neuer_name='anna  schmidt', von='test')                   # andere Person, gleicher Name
    db.session.commit()
    assert a.id != b.id and {p.id for p in EL.gleichnamige(rt, 'Anna Schmidt')} == {a.id, b.id}   # Reihenfolge: Kollation
    assert EL.externe_person(rt, person_id=b.id) is b                                  # Auswahl trifft genau b
    for p in (a, b):
        _fest(_entwurf(rt, herkunft='dritter', person_id=p.id, beitragsart='unentgeltlich', minuten=60,
                       taetigkeit=f'Beitrag {p.id}'))
    assert {e.person_id for e in EL.aktive(rt)} == {a.id, b.id}                         # Beitraege bleiben getrennt
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get('/admin/eigenleistung/neu').get_data(as_text=True)
    assert f'Anna Schmidt (Nr. {a.id}, angelegt' in seite and f'anna schmidt (Nr. {b.id}, angelegt' in seite
    assert 'auch bei gleichem Namen wird nichts zusammengeführt' in seite


def test_nachtraege_und_stufen_gegen_aenderung_geschuetzt(rt):
    """Robby 06.12.2026, Punkt 3: nachgereichte Nachweise (inkl. Zuordnung) und Stufen-Vorgaenge sind gegen Aendern
    und Loeschen geschuetzt, obwohl sie die Pruefsumme des Eintrags nicht veraendern."""
    e = _entwurf(rt)
    anderer = _entwurf(rt, von=date(2026, 3, 13), bis=date(2026, 3, 13), taetigkeit='Anderer Entwurf')
    fremd = _nachweis(anderer, inhalt=PDF + b'fremd', name='fremd.pdf', aus_der_zeit=False)
    _fest(e)
    nach = EL.nachweis_verweis_anlegen(e, 'Kalender 12.03.2026', 'test', nachgereicht=True)
    datei = _nachweis(e, inhalt=PDF + b'spaeter', name='spaeter.pdf', aus_der_zeit=False, nachgereicht=True)
    db.session.commit()
    for n in (nach, datei):
        _abgelehnt(text('DELETE FROM el_nachweis WHERE id = :i'), {'i': n.id})                       # loeschen
        _abgelehnt(text("UPDATE el_nachweis SET verweis = 'x', sha256 = 'x' WHERE id = :i"), {'i': n.id})
        _abgelehnt(text('UPDATE el_nachweis SET eintrag_id = :a WHERE id = :i'), {'a': anderer.id, 'i': n.id})
        _abgelehnt(text('UPDATE el_nachweis SET nachgereicht = :f WHERE id = :i'), {'f': False, 'i': n.id})
    # Umhaengen eines Nachweises von einem Entwurf an den festen Eintrag ist ebenfalls gesperrt
    _abgelehnt(text('UPDATE el_nachweis SET eintrag_id = :e WHERE id = :i'), {'e': e.id, 'i': fremd.id})
    # Unterschieben eines „Nachweises von damals“ (nicht als Nachtrag gekennzeichnet) ist gesperrt
    _abgelehnt(text("INSERT INTO el_nachweis (eintrag_id, art, verweis, aus_der_zeit, stufe, nachgereicht, "
                    "hochgeladen_am, hochgeladen_von) VALUES (:e, 'verweis', 'damals', :w, 'intern', :f, "
                    "'2026-03-12 10:00:00', 'x')"), {'e': e.id, 'w': True, 'f': False})
    # Stufen-Vorgaenge: nur anhaengen, nie aendern oder loeschen
    v = EL.stufe_aendern(datei, 'vertraulich', 'enthält private Daten', 'test')
    db.session.commit()
    _abgelehnt(text("UPDATE el_stufe_vorgang SET stufe = 'oeffentlich'"))
    _abgelehnt(text('UPDATE el_stufe_vorgang SET nachweis_id = :n'), {'n': nach.id})
    _abgelehnt(text('DELETE FROM el_stufe_vorgang'))
    assert ElStufeVorgang.query.count() == 1 and EL.aktuelle_stufe(datei) == 'vertraulich' and v is not None
    # Verlauf zeigt die Nachtraege, Kette bleibt unveraendert, Datei wird geprueft
    texte = ' '.join(t for _, t, _, _ in EL.verlauf(e))
    assert 'nachgereicht' in texte.lower() and 'spaeter.pdf' in texte and EL.kette_pruefen(rt) == []
    assert EL.nachweise_pruefen() == []


def test_nachweise_nur_nachreichen(rt):
    e = _entwurf(rt, erfassungsart='dokumentiert', umfang_belegt=True, schaetzgrundlage=None)
    n = _nachweis(e)
    _fest(e)
    _abgelehnt(text('DELETE FROM el_nachweis WHERE id = :i'), {'i': n.id})
    _abgelehnt(text("UPDATE el_nachweis SET sha256 = 'x' WHERE id = :i"), {'i': n.id})
    spaeter = EL.nachweis_verweis_anlegen(e, 'Kalender 12.03.2026 09:00–11:00', 'test', nachgereicht=True)
    db.session.commit()
    assert spaeter.nachgereicht and EL.kette_pruefen(rt) == []          # Nachreichen aendert die Kette nicht
    assert _punkte(rt)['Nachweisdateien vorhanden, Prüfsummen stimmen'][0] == 'ok'
    # Stufe nur als Vorgang mit Grund; der alte Wert bleibt
    EL.stufe_aendern(n, 'vertraulich', 'enthält private Kalendereinträge', 'test')
    db.session.commit()
    assert n.stufe == 'intern' and EL.aktuelle_stufe(n) == 'vertraulich' and EL.eintrag_stufe(e) == 'vertraulich'
    _abgelehnt(text("UPDATE el_stufe_vorgang SET stufe = 'oeffentlich'"))
    assert ElStufeVorgang.query.count() == 1


# --------------------------------------------------------------------------------------------------------------
# Erfassungsarten (4.2 + 16.1.3) und Herkunft (5)
# --------------------------------------------------------------------------------------------------------------

def test_zeitlich_dokumentiert_braucht_nachweis_mit_umfang(rt):
    with pytest.raises(EL.ElFehler, match='Umfang'):
        _entwurf(rt, erfassungsart='dokumentiert', umfang_belegt=False, schaetzgrundlage=None)
    e = _entwurf(rt, erfassungsart='dokumentiert', umfang_belegt=True, schaetzgrundlage=None)
    assert 'Nachweis aus der Zeit' in _fehler(e)
    _nachweis(e, aus_der_zeit=False)                       # z. B. ein Commit: zeigt nur, DASS gearbeitet wurde
    assert 'Nachweis aus der Zeit' in _fehler(e)
    _nachweis(e, inhalt=PDF + b'Protokoll', name='protokoll.pdf', aus_der_zeit=True)
    _fest(e)
    assert e.status == 'fest' and e.umfang_belegt


def test_rekonstruiert_und_geschaetzt_pflichtangaben(rt):
    with pytest.raises(EL.ElFehler, match='Quelle'):
        _entwurf(rt, erfassungsart='rekonstruiert', schaetzgrundlage=None, quelle='Git')
    with pytest.raises(EL.ElFehler, match='Schätzgrundlage'):
        _entwurf(rt, schaetzgrundlage='')
    e = _entwurf(rt, erfassungsart='rekonstruiert', schaetzgrundlage=None, quelle='Git-Commits 12.03.',
                 methode='Commits je Tag × 1,5 h, geprüft gegen Mailverlauf')
    _fest(e)


def test_herkunft_ki_und_dritte(rt):
    with pytest.raises(EL.ElFehler, match='Werkzeug'):
        _entwurf(rt, herkunft='ki')
    ki = _entwurf(rt, herkunft='ki', ki_werkzeug='Claude', ki_art='code')
    p = EL.externe_person(rt, neuer_name='Platinenbüro Muster', von='test')
    assert EL.externe_person(rt, person_id=p.id) is p                                   # Auswahl = dieselbe Person
    assert p.art == 'extern' and p.einwilligung_veroeffentlichung is False
    with pytest.raises(EL.ElFehler, match='internen Person'):
        _entwurf(rt, person_id=p.id)
    dritter = _entwurf(rt, herkunft='dritter', person_id=p.id, beitragsart='unentgeltlich', minuten=None,
                       taetigkeit='Layout-Review')                                   # Umfang unbekannt erlaubt
    with pytest.raises(EL.ElFehler, match='Beitrag Dritter'):
        _entwurf(rt, herkunft='dritter', person_id=EL.interne_person(rt).id, beitragsart='unentgeltlich')
    _fest(ki, dritter)
    s = EL.summen(EL.aktive(rt))
    assert s['gesamt'] == 120 and s['ki'] == 120 and s['dritter'] == 0 and s['unbekannt'] == 1   # Dritte nie „deine“
    p2 = EL.externe_person(rt, neuer_name='Werkstatt', von='test')
    _fest(_entwurf(rt, herkunft='dritter', person_id=p2.id, beitragsart='kooperation', minuten=300,
                   von=date(2026, 3, 13), bis=date(2026, 3, 13)))
    s = EL.summen(EL.aktive(rt))
    assert (s['gesamt'], s['geschaetzt'], s['dritter']) == (120, 120, 300)          # Dritte nie in „deinen“ Summen


def test_eigen_ki_und_dritte_getrennt_ausgewertet(rt, client, superadmin):
    """Robby 06.12.2026: eigene Arbeitsleistung, eigene KI-unterstuetzte Arbeitsleistung und Beitraege Dritter in den
    Auswertungen eindeutig getrennt; Dritte erhoehen die persoenliche Eigenleistung nie."""
    _fest(_entwurf(rt, minuten=180))
    _fest(_entwurf(rt, herkunft='ki', ki_werkzeug='Claude', ki_art='code', minuten=60, taetigkeit='Mit KI',
                   von=date(2026, 3, 13), bis=date(2026, 3, 13)))
    vorher = EL.summen(EL.aktive(rt))
    p = EL.externe_person(rt, neuer_name='Werkstatt Beispiel', von='test')
    _fest(_entwurf(rt, herkunft='dritter', person_id=p.id, beitragsart='unentgeltlich', minuten=40 * 60,
                   zeitraum_art='woche', von=date(2026, 3, 9), bis=date(2026, 3, 15), taetigkeit='Gehäuse gebaut'))
    s = EL.summen(EL.aktive(rt))
    assert (s['eigen'], s['ki'], s['dritter']) == (180, 60, 2400)
    assert s['gesamt'] == s['eigen'] + s['ki'] == vorher['gesamt'] == 240           # 40 h Dritter: Eigenleistung gleich
    assert sum(s[k] for k, _ in EL.ERFASSUNGSARTEN) == s['gesamt']                  # auch je Erfassungsart ohne Dritte
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get('/admin/eigenleistung').get_data(as_text=True)
    eigen = html.split('id="kachel-eigenleistung"')[1].split('id="kachel-dritte"')[0]
    dritte = html.split('id="kachel-dritte"')[1].split('</div></div>')[0]
    assert '<div class="e-zahl">4 h</div>' in eigen and '<b>3 h</b>' in eigen and '<b>1 h</b>' in eigen
    assert 'KI-Ausführungszeiten sind keine Arbeitszeit' in eigen
    assert '40 h' in dritte and 'erhöhen deine Eigenleistung nie' in dritte


def test_beauftragt_verweist_nur_auf_buchung(rt):
    bank = FinKonto.query.filter_by(art='bank').one()
    kat = FinKategorie.query.filter_by(art='ausgabe').first()
    b = Buchung(rechtstraeger_id=rt.id, vorgang='ausgabe', belegdatum=date(2026, 3, 1), zahlungsdatum=date(2026, 3, 1),
                betrag_cent=50000, konto_id=bank.id, kategorie_id=kat.id, beschreibung='Layout extern',
                erfasst_am=B.jetzt(), erfasst_von='test')
    db.session.add(b)
    db.session.commit()
    B.festschreiben([b], 'test')
    db.session.commit()
    vorher = (b.pruefsumme, Buchung.query.count())
    p = EL.externe_person(rt, neuer_name='Layoutbüro', von='test')
    e = _entwurf(rt, herkunft='dritter', person_id=p.id, beitragsart='beauftragt', buchung_id=b.id, minuten=600,
                 von=date(2026, 3, 2), bis=date(2026, 3, 8), zeitraum_art='woche', taetigkeit='Layout Rev 4')
    _fest(e)
    assert (db.session.get(Buchung, b.id).pruefsumme, Buchung.query.count()) == vorher
    assert B.kette_pruefen(rt) == []


# --------------------------------------------------------------------------------------------------------------
# Jahresteile (4.3)
# --------------------------------------------------------------------------------------------------------------

def test_jahresteile_nach_kalendertagen_exakt(rt):
    e = _entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=615)
    assert EL.teile_berechnen(e) == [(2025, date(2025, 12, 29), date(2025, 12, 31), 263),
                                     (2026, date(2026, 1, 1), date(2026, 1, 4), 352)]
    teile = _fest(e)
    assert [EL.nummer(t) for t in teile] == ['EL-2025-0001', 'EL-2026-0001']
    assert [(t.teil_nr, t.teil_anzahl) for t in teile] == [(1, 2), (2, 2)] and teile[1].teil_von_id == teile[0].id
    assert sum(t.minuten for t in teile) == 615 == teile[1].gesamt_minuten
    assert _punkte(rt)['Jahresteile ergeben exakt die Summe'][0] == 'ok'
    # Gegenprobe: ein Teil an den Triggern vorbei veraendert -> Pruefung rot
    _ohne_schutz(f'UPDATE el_eintrag SET minuten = 260 WHERE id = {teile[0].id}')
    assert _punkte(rt)['Jahresteile ergeben exakt die Summe'][0] == 'fehler'


@pytest.mark.parametrize('von,bis,minuten', [
    (date(2025, 12, 31), date(2026, 1, 1), 15), (date(2025, 12, 1), date(2026, 1, 31), 13 * 60 + 45),
    (date(2025, 12, 30), date(2026, 1, 2), 9 * 60 + 15), (date(2025, 2, 1), date(2026, 1, 31), 999 * 60 + 45)])
def test_jahresteile_summe_immer_exakt(rt, von, bis, minuten):
    e = _entwurf(rt, zeitraum_art='frei', von=von, bis=bis, minuten=minuten)
    teile = EL.teile_berechnen(e)
    assert sum(m for *_, m in teile) == minuten
    assert all(v.year == b.year == j for j, v, b, _ in teile)
    assert sum(t.minuten for t in _fest(e)) == minuten


def test_jahresteile_von_hand(rt):
    e = _entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=600)
    e.aufteilung = json.dumps({'2025': 500, '2026': 50})
    with pytest.raises(EL.ElFehler, match='Summe muss gleich bleiben'):
        EL.pruefen(e, False)
    e.aufteilung = json.dumps({'2025': 600, '2026': 0})            # „alles am 30.12.“
    EL.pruefen(e, False)
    db.session.commit()
    teile = _fest(e)
    assert len(teile) == 1 and teile[0].jahr == 2025 and teile[0].minuten == 600 and teile[0].gesamt_bis == date(2026, 1, 4)


# --------------------------------------------------------------------------------------------------------------
# Doppelzaehlung (4.4 + 16.2)
# --------------------------------------------------------------------------------------------------------------

def test_gleicher_eintrag_wird_gesperrt(rt):
    _fest(_entwurf(rt))
    zweit = _entwurf(rt)
    assert 'Gleicher Eintrag' in _fehler(zweit)
    # auch zwei gleiche Entwuerfe in einem Durchgang
    zweit.taetigkeit = 'anders'
    db.session.commit()
    a, b = _entwurf(rt, von=date(2026, 4, 1), bis=date(2026, 4, 1)), _entwurf(rt, von=date(2026, 4, 1), bis=date(2026, 4, 1))
    assert 'Gleicher Eintrag' in _fehler(a, b)
    assert ElEintrag.query.filter_by(status='fest').count() == 1             # alle oder keiner


def test_tagesgenau_ueber_24h_gesperrt(rt):
    _fest(_entwurf(rt, minuten=13 * 60))
    e = _entwurf(rt, minuten=12 * 60, taetigkeit='noch mehr', art_schluessel='software')
    assert 'mehr als 24 Stunden' in _fehler(e)
    e.minuten = 11 * 60
    db.session.commit()
    _fest(e)                                                             # genau 24 h geht


def test_rechnerische_verteilung_nur_hinweis(rt):
    monat = _entwurf(rt, zeitraum_art='monat', von=date(2026, 3, 1), bis=date(2026, 3, 31), minuten=31 * 20 * 60,
                     taetigkeit='Firmware-Monat')
    woche = _entwurf(rt, zeitraum_art='woche', von=date(2026, 3, 9), bis=date(2026, 3, 15), minuten=7 * 10 * 60,
                     taetigkeit='Doku-Woche', art_schluessel='dokumentation')
    v = EL.vorschau(rt, [monat, woche])
    assert v[1]['sperren'] == [] and any('Rechnerisch angenommen' in h for h in v[1]['hinweise'])
    _fest(monat, woche)                                                  # keine Sperre, nur Hinweis
    # Ein tagesgenauer Eintrag in diesem Zeitraum: die rechnerischen Anteile zaehlen nie zur 24-h-Sperre
    tag = _entwurf(rt, von=date(2026, 3, 10), bis=date(2026, 3, 10), minuten=8 * 60, taetigkeit='Messung am Tag',
                   art_schluessel='forschung')
    assert EL.vorschau(rt, [tag])[0]['sperren'] == []
    _fest(tag)
    assert _punkte(rt)['Doppelzählungs-Regeln eingehalten'][0] == 'ok'


def test_uhrzeiten_ueberlappend_gesperrt_angrenzend_erlaubt(rt):
    _fest(_entwurf(rt, uhr_von=9 * 60, uhr_bis=12 * 60, minuten=180))
    _fest(_entwurf(rt, uhr_von=12 * 60, uhr_bis=14 * 60, minuten=120, taetigkeit='Mittags weiter'))
    e = _entwurf(rt, uhr_von=11 * 60, uhr_bis=13 * 60, minuten=120, taetigkeit='Doku', art_schluessel='dokumentation')
    assert 'Uhrzeiten überschneiden sich' in _fehler(e)


def test_gleicher_nachweis_rueckfrage_mit_begruendung(rt):
    a = _entwurf(rt, erfassungsart='dokumentiert', umfang_belegt=True, schaetzgrundlage=None)
    _nachweis(a)
    _fest(a)
    b = _entwurf(rt, erfassungsart='dokumentiert', umfang_belegt=True, schaetzgrundlage=None, taetigkeit='Messung',
                 art_schluessel='forschung')
    _nachweis(b)                                                        # dieselbe Datei
    r = EL.vorschau(rt, [b])[0]['rueckfragen']
    assert [x.pruefung for x in r] == ['nachweis']
    assert 'Rückfrage ohne Begründung' in _fehler(b)
    _fest(b, begruendungen={r[0].schluessel: 'Eine Zeiterfassung belegt beide Tätigkeiten.'})
    assert json.loads(b.begruendungen)[0]['text'] == 'Eine Zeiterfassung belegt beide Tätigkeiten.'
    assert _punkte(rt)['Doppelzählungs-Regeln eingehalten'][0] == 'ok'
    # Gegenprobe: gespeicherte Begruendung an den Triggern vorbei entfernt -> Pruefung rot
    _ohne_schutz(f'UPDATE el_eintrag SET begruendungen = NULL WHERE id = {b.id}')
    assert _punkte(rt)['Doppelzählungs-Regeln eingehalten'][0] == 'fehler'


def test_gleicher_nachweis_ohne_ueberlappung_keine_rueckfrage(rt):
    a = _entwurf(rt)
    _nachweis(a, aus_der_zeit=False)
    _fest(a)
    b = _entwurf(rt, von=date(2026, 3, 20), bis=date(2026, 3, 20))
    _nachweis(b, aus_der_zeit=False)
    assert EL.vorschau(rt, [b])[0]['rueckfragen'] == []


def test_grob_und_fein_rueckfrage(rt):
    monat = _entwurf(rt, zeitraum_art='monat', von=date(2026, 3, 1), bis=date(2026, 3, 31), minuten=40 * 60,
                     taetigkeit='März: Firmware')
    _fest(monat)
    tag = _entwurf(rt, minuten=6 * 60, taetigkeit='12.03.: Firmware')
    r = EL.vorschau(rt, [tag])[0]['rueckfragen']
    assert [x.pruefung for x in r] == ['grobfein'] and r[0].korrigieren is monat
    assert 'Rückfrage' in _fehler(tag)
    # andere Taetigkeitsart: keine Rueckfrage; mehrere Wochen-Eintraege derselben Art: erlaubt
    andere = _entwurf(rt, minuten=60, taetigkeit='Doku', art_schluessel='dokumentation')
    assert EL.vorschau(rt, [andere])[0]['rueckfragen'] == []
    w1 = _entwurf(rt, zeitraum_art='woche', von=date(2026, 4, 6), bis=date(2026, 4, 12), minuten=600, taetigkeit='Aufgabe A')
    w2 = _entwurf(rt, zeitraum_art='woche', von=date(2026, 4, 6), bis=date(2026, 4, 12), minuten=300, taetigkeit='Aufgabe B')
    assert all(not v['rueckfragen'] and not v['sperren'] for v in EL.vorschau(rt, [w1, w2]))
    _fest(tag, andere, w1, w2, begruendungen={r[0].schluessel: 'Der Tag ist im Monatswert nicht enthalten.'})


def test_plausibilitaet_nur_hinweis(rt):
    e = _entwurf(rt, minuten=14 * 60)
    v = EL.vorschau(rt, [e])[0]
    assert v['sperren'] == [] and any('mehr als 12 h am Tag' in h for h in v['hinweise'])
    _fest(e)


def test_andere_person_zaehlt_nicht_zur_tagessumme(rt):
    _fest(_entwurf(rt, minuten=20 * 60))
    p = EL.externe_person(rt, neuer_name='Helferin', von='test')
    _fest(_entwurf(rt, herkunft='dritter', person_id=p.id, beitragsart='kooperation', minuten=10 * 60))


# --------------------------------------------------------------------------------------------------------------
# Korrektur
# --------------------------------------------------------------------------------------------------------------

def test_storno_aller_jahresteile(rt):
    teile = _fest(_entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=600))
    with pytest.raises(EL.ElFehler, match='Grund'):
        EL.stornieren(teile[1], 'kurz', 'test')
    storni = EL.stornieren(teile[1], 'doppelt erfasst', 'test')
    db.session.commit()
    assert [EL.nummer(s) for s in storni] == ['EL-2025-0002', 'EL-2026-0002']
    assert EL.aktive(rt) == [] and all(EL.ist_storniert(t) for t in teile)
    assert not EL.korrigierbar(teile[0])[0]
    assert EL.kette_pruefen(rt) == [] and EL.nummern_pruefen(rt) == []


def test_berichtigung_storniert_in_derselben_transaktion(rt):
    alt = _entwurf(rt, minuten=8 * 60)
    _nachweis(alt, aus_der_zeit=False)
    _fest(alt)
    d = EL.berichtigung_anlegen(alt, 'Stunden zu hoch angesetzt', 'test')
    db.session.commit()
    assert len(EL.nachweise(d)) == 1 and d.ersetzt_id == alt.id and not EL.ist_storniert(alt)
    assert not EL.korrigierbar(alt)[0]                                   # nur ein Berichtigungs-Entwurf
    d.minuten = 5 * 60
    db.session.commit()
    neu = _fest(d)                                                       # gleicher Nachweis -> keine Rueckfrage
    assert [x.art for x in neu] == ['storno', 'eintrag'] and EL.ist_storniert(alt)
    assert EL.aktive(rt) == [d] and d.korrektur_grund == 'Stunden zu hoch angesetzt'
    assert EL.kette_pruefen(rt) == [] and not [t for t, (z, _) in _punkte(rt).items() if z == 'fehler']


def test_berichtigung_bereits_storniert_abgelehnt(rt):
    alt = _fest(_entwurf(rt))[0]
    d = EL.berichtigung_anlegen(alt, 'Tätigkeit falsch', 'test')
    db.session.commit()
    # dazwischen (z. B. zweiter Tab) storniert jemand den Eintrag direkt -- an korrigierbar() vorbei
    s = EL._storno_zeilen([alt], 'anders erledigt', 'test')
    EL._festschreiben_eine(s[0], rt, 'test', EL.jetzt())
    db.session.commit()
    assert 'bereits storniert' in _fehler(d)


def test_umbenennen_aendert_nichts_vergangenes(rt):
    e = _fest(_entwurf(rt))[0]
    art = _art()
    assert EL.taetigkeitsart_aendern(art, {'de': 'Firmware (ESP32)'}, 'test')
    db.session.commit()
    assert EL.eintrag_art_name(e) == 'Firmware' and EL.art_name(art) == 'Firmware (ESP32)'
    assert EL.kette_pruefen(rt) == []
    _abgelehnt(text("UPDATE el_taetigkeitsart_version SET namen = '{}'"))


def test_pruefung_sauber_gruen(rt):
    _fest(_entwurf(rt), _entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=600,
                                 taetigkeit='Jahreswechsel'))
    punkte = _punkte(rt)
    assert all(z == 'ok' for z, _ in punkte.values()), punkte


# --------------------------------------------------------------------------------------------------------------
# Oberflaeche
# --------------------------------------------------------------------------------------------------------------

def test_admin_seiten_und_ablauf(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    for pfad in ('/admin/eigenleistung', '/admin/eigenleistung/eintraege', '/admin/eigenleistung/neu',
                 '/admin/eigenleistung/sammel', '/admin/eigenleistung/pruefung', '/admin/eigenleistung/taetigkeitsarten'):
        antwort = client.get(pfad)
        assert antwort.status_code == 200, pfad
        assert EL.HINWEIS in antwort.get_data(as_text=True)
    antwort = client.post('/admin/eigenleistung/neu', data={
        'zeitraum_art': 'woche', 'datum': '2026-03-11', 'stunden': '7:30', 'taetigkeit': 'Firmware-Tests Woche 11',
        'taetigkeitsart_id': str(_art().id), 'erfassungsart': 'rekonstruiert', 'quelle': 'Git-Commits',
        'methode': 'Commits je Tag × 1,5 h', 'herkunft': 'ki', 'ki_werkzeug': 'Claude', 'ki_art': 'code',
        'nachweis_verweis': 'git log 9.–15.03.2026', 'nachweis_stufe': 'intern',
        'nachweis_datei': (io.BytesIO(PDF), 'log.pdf')}, content_type='multipart/form-data')
    assert antwort.status_code == 302
    e = ElEintrag.query.one()
    assert (e.von, e.bis, e.minuten, e.herkunft) == (date(2026, 3, 9), date(2026, 3, 15), 450, 'ki')
    assert len(EL.nachweise(e)) == 2
    assert client.get(f'/admin/eigenleistung/{e.id}').status_code == 200
    assert client.get(f'/admin/eigenleistung/festschreiben/vorschau?ids={e.id}').status_code == 200
    assert client.post('/admin/eigenleistung/festschreiben', data={'ids': e.id}).status_code == 302
    assert db.session.get(ElEintrag, e.id).status == 'fest'
    seite = client.get(f'/admin/eigenleistung/{e.id}').get_data(as_text=True)
    assert 'EL-2026-0001' in seite and 'Prüfsumme ok' in seite
    # Dritte beim Erfassen anlegen, Einwilligung standardmaessig nein
    antwort = client.post('/admin/eigenleistung/neu', data={
        'zeitraum_art': 'tag', 'datum': '2026-03-20', 'stunden': '', 'taetigkeit': 'Gegenlesen Doku',
        'taetigkeitsart_id': str(_art('dokumentation').id), 'erfassungsart': 'geschaetzt',
        'schaetzgrundlage': 'Angabe der Person', 'herkunft': 'dritter', 'person_neu': 'Labor Beispiel',
        'beitragsart': 'unentgeltlich'})
    assert antwort.status_code == 302
    assert ElPerson.query.filter_by(name='Labor Beispiel').one().einwilligung_veroeffentlichung is False
    # Korrektur: nur stornieren
    assert client.post(f'/admin/eigenleistung/{e.id}/korrigieren', data={'aktion': 'stornieren',
                                                                       'grund': 'doppelt erfasst'}).status_code == 302
    assert EL.ist_storniert(db.session.get(ElEintrag, e.id))
    aktionen = {a.aktion for a in AdminAudit.query}
    assert {'eigenleistung_entwurf', 'eigenleistung_festgeschrieben',
            'eigenleistung_nachweis', 'eigenleistung_storniert'} <= aktionen


def test_sammelerfassung(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    daten = {'zeitraum_art': 'tag'}
    for i, (tag, h) in enumerate((('2026-03-02', '3'), ('2026-03-02', '2,5'), ('2026-03-03', '4'))):
        daten.update({f'datum_{i}': tag, f'stunden_{i}': h, f'taetigkeit_{i}': f'Zeile {i}',
                      f'art_{i}': str(_art().id), f'erfassungsart_{i}': 'geschaetzt', f'methode_{i}': 'Erinnerung',
                      f'herkunft_{i}': 'eigen'})
    daten['stunden_5'] = '1,1'                                   # fehlerhafte Zeile -> nichts gespeichert
    daten['taetigkeit_5'] = 'kaputt'
    assert 'Zeile 6' in client.post('/admin/eigenleistung/sammel', data=daten).get_data(as_text=True)
    assert ElEintrag.query.count() == 0
    del daten['stunden_5'], daten['taetigkeit_5']
    assert client.post('/admin/eigenleistung/sammel', data=daten).status_code == 302
    assert ElEintrag.query.filter_by(status='entwurf').count() == 3


def test_ohne_projektbeginn_keine_erfassung(app, client, superadmin, monkeypatch):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get('/admin/eigenleistung').get_data(as_text=True)
    assert 'Bitte zuerst den Projektbeginn festlegen' in seite
    assert client.get('/admin/eigenleistung/neu').status_code == 302
    assert client.post('/admin/eigenleistung/projektbeginn', data={'projektbeginn': '2025-01-01'}).status_code == 302
    assert ElRahmen.query.one().projektbeginn == date(2025, 1, 1)


def test_nur_superadmin(app, client, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    assert client.get('/admin/eigenleistung').status_code in (302, 403)


def test_keine_finanztabelle_kennt_die_eigenleistung(app):
    """Ebenen-Regel (2): kalkulatorisch heisst nie in den Finanzen -- keine Finanztabelle hat einen Fremdschluessel auf
    eine el_*-Tabelle, el_* verweist hoechstens lesend auf buchung/fin_bereich/rechtstraeger."""
    from sqlalchemy import inspect
    insp = inspect(db.engine)
    for tabelle in ('buchung', 'beleg', 'fin_abgleich', 'fin_jahresabschluss', 'erstattung_zuordnung', 'fin_konto'):
        assert not [f for f in insp.get_foreign_keys(tabelle) if f['referred_table'].startswith('el_')], tabelle
    assert ElNachweis.__table__.c.eintrag_id.foreign_keys
