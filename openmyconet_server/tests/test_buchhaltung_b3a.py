"""Finanzverwaltung Stufe B3a (05.12.2026): Kontenabgleich (V2.8), Jahresuebersicht (B9), Jahresabschluss + Uebertrag
(B7). Laeuft auf SQLite und PostgreSQL. „Heute“ wird je Test gesetzt (sporist.heute_berlin, einzige Quelle).
"""
import io
import json
from datetime import date, datetime, timezone

import pytest
from conftest import eingeloggt
from sqlalchemy.exc import DatabaseError
from werkzeug.datastructures import FileStorage

from omn import buchhaltung as B
from omn import jahresabschluss as J
from omn import kontenabgleich as K
from omn import sporist
from omn import zahlungseingang as Z
from omn.buchhaltung_schutz import TRIGGER, trigger_vorhanden
from omn.extensions import db
from omn.models import (AdminAudit, Beleg, Buchung, ErstattungZuordnung, FinAbgleich, FinBereich, FinJahresabschluss,
                        FinKategorie, FinKonto, Zahlungseingang)

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


@pytest.fixture()
def rt(app):
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    return B.rechtstraeger()


def _tag(monkeypatch, tag):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: tag)


def _konto(art):
    return FinKonto.query.filter_by(art=art).first()


def _kat(schluessel):
    return FinKategorie.query.filter_by(schluessel=schluessel).first().id


def _datei(name='auszug.pdf'):
    return FileStorage(io.BytesIO(PDF), filename=name)


def _fest(rt, vorgang, cent, tag, konto='bank', kat=None, beleg=True, **kw):
    """Buchung festschreiben (wie das Formular). Mit Beleg, damit die Vollstaendigkeit keinen Hinweis zeigt."""
    werte = dict(rechtstraeger_id=rt.id, status='entwurf', vorgang=vorgang, belegdatum=tag, zahlungsdatum=tag,
                 betrag_cent=cent, beschreibung=kw.pop('beschreibung', f'{vorgang} {cent}'), erfasst_am=B.jetzt(),
                 erfasst_von='test')
    if vorgang in ('einnahme', 'ausgabe'):
        werte.update(konto_id=_konto(konto).id, kategorie_id=_kat(kat or ('zuwendung' if vorgang == 'einnahme'
                                                                           else 'bauteile')))
    elif vorgang == 'privat':
        werte.update(konto_id=_konto('privat').id, kategorie_id=_kat(kat or 'bauteile'), erstattung=kw.pop('erstattung', 'offen'))
    elif vorgang in ('einlage', 'erstattung'):
        werte.update(konto_id=_konto(konto).id, gegenkonto_id=_konto('privat').id)
    werte.update(kw)
    b = Buchung(**werte)
    db.session.add(b)
    db.session.flush()
    if vorgang == 'erstattung':
        for auslage_id, teil in B.zuordnung_vorschlagen(rt, cent):
            db.session.add(ErstattungZuordnung(erstattung_id=b.id, auslage_id=auslage_id, betrag_cent=teil))
        db.session.flush()
    if beleg and vorgang in ('einnahme', 'ausgabe', 'privat'):
        B.beleg_speichern(b, _datei('rechnung.pdf'), 'eingangsrechnung', 'test')
    B.festschreiben([b], 'test')
    db.session.commit()
    return b


def _abgleichen(rt, art, stichtag, cent=None, datei=True):
    """Abgleich mit dem gebuchten Stand (oder cent) speichern + commit."""
    konto = _konto(art)
    stand = B.kontostaende(rt, stichtag).get(konto.id, 0) if cent is None else cent
    a = K.speichern(rt, konto.id, stichtag, stand, _datei() if datei else None, 'test')
    db.session.commit()
    return a


def _alle(rt, stichtag):
    """Alle drei Projektkonten zum Stichtag abgleichen (Auflage 05.12.2026: auch unbenutzte Konten)."""
    return [_abgleichen(rt, art, stichtag, datei=art != 'bar') for art in ('bank', 'paypal', 'bar')]


def _jahr_2026(rt, monkeypatch):
    """Ein typisches Jahr: Zuwendung, Ausgaben, Auslage, Einlage; danach heute = 10.01.2027."""
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'einnahme', 50000, date(2026, 3, 2))
    _fest(rt, 'ausgabe', 12000, date(2026, 5, 10), bereich_id=FinBereich.query.first().id)
    _fest(rt, 'privat', 3000, date(2026, 6, 1))
    _fest(rt, 'einlage', 10000, date(2026, 7, 1))
    _tag(monkeypatch, date(2027, 1, 10))


# --------------------------------------------------------------------------------------------------------------
# Kontenabgleich
# --------------------------------------------------------------------------------------------------------------

def test_abgleich_stimmt_oder_zeigt_differenz_mit_buchungen(rt, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    e = _fest(rt, 'einnahme', 10000, date(2026, 11, 3))
    _fest(rt, 'ausgabe', 3000, date(2026, 11, 20))
    a = _abgleichen(rt, 'bank', date(2026, 11, 30))
    assert a.ergebnis == 'abgestimmt' and a.stand_gebucht_cent == 7000 and a.art == 'auszug'
    assert K.gueltig(a) and [x.belegart for x in K.belege(a)] == ['kontoauszug']
    entwurf = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang='ausgabe', belegdatum=date(2026, 12, 5),
                      zahlungsdatum=date(2026, 12, 5), betrag_cent=990, konto_id=_konto('bank').id,
                      kategorie_id=_kat('gebuehren'), beschreibung='Kontoführung', erfasst_am=B.jetzt())
    db.session.add(entwurf)
    _fest(rt, 'einnahme', 2500, date(2026, 12, 10))
    d = _abgleichen(rt, 'bank', date(2026, 12, 15), cent=8510)               # Auszug: 9500 - 990 Gebuehr
    assert d.ergebnis == 'differenz' and d.stand_gebucht_cent == 9500
    assert K.vorheriger_abgestimmter(rt, d).id == a.id
    assert [(b.betrag_cent, delta) for b, delta in K.buchungen_seit(rt, d.konto_id, a.stichtag, d.stichtag)] == [(2500, 2500)]
    assert K.entwuerfe_bis(rt, d.konto_id, d.stichtag) == [entwurf]      # erklaert die Differenz
    assert e.id not in [b.id for b, _ in K.buchungen_seit(rt, d.konto_id, a.stichtag, d.stichtag)]


def test_bank_braucht_auszug_bargeld_zaehlung_ohne_beleg(rt, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'einnahme', 2000, date(2026, 12, 1), konto='bar')
    with pytest.raises(B.BuchungsFehler, match='Auszug'):
        K.speichern(rt, _konto('bank').id, date(2026, 12, 1), 0, None, 'test')
    with pytest.raises(B.BuchungsFehler, match='Auszug'):
        K.speichern(rt, _konto('paypal').id, date(2026, 12, 1), 0, FileStorage(io.BytesIO(b''), filename=''), 'test')
    db.session.rollback()
    a = _abgleichen(rt, 'bar', date(2026, 12, 19), datei=False)
    assert a.ergebnis == 'abgestimmt' and a.art == 'zaehlung' and K.belege(a) == []
    mit = _abgleichen(rt, 'bar', date(2026, 12, 20))
    assert [x.belegart for x in K.belege(mit)] == ['sonstiges']           # Zaehlzettel freiwillig
    with pytest.raises(B.BuchungsFehler, match='Projektkonto'):
        K.speichern(rt, _konto('privat').id, date(2026, 12, 1), 0, None, 'test')
    with pytest.raises(B.BuchungsFehler, match='Zukunft'):
        K.speichern(rt, _konto('bar').id, date(2026, 12, 21), 0, None, 'test')


def test_spaeter_erfasste_buchung_macht_abgleich_ungueltig(rt, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'einnahme', 10000, date(2026, 11, 3))
    a = _abgleichen(rt, 'bank', date(2026, 11, 30))
    assert K.stand(rt)[0]['abgestimmt_bis'] == date(2026, 11, 30)
    _fest(rt, 'ausgabe', 1500, date(2026, 11, 28))                         # nachtraeglich, vor dem Stichtag
    assert not K.gueltig(a)
    z = next(x for x in K.stand(rt) if x['konto'].art == 'bank')
    assert z['abgestimmt'] is None and z['passt_nicht_mehr'].id == a.id
    assert any('passt nicht mehr' in t for _, t, _, _ in B.steht_an(rt))
    neu = _abgleichen(rt, 'bank', date(2026, 11, 30))
    assert K.gueltig(neu) and next(x for x in K.stand(rt) if x['konto'].art == 'bank')['passt_nicht_mehr'] is None


def test_unvollstaendiger_kontostand_wird_nicht_abgeglichen(rt, monkeypatch):
    """B2-Auflage weitergedacht: Fremdwaehrung ohne EUR-Betrag -> keine (scheinbare) Abstimmung."""
    _tag(monkeypatch, date(2026, 12, 20))
    db.session.add(Zahlungseingang(quelle='paypal', referenz='TXN-USD', zustand='ungeklaert', waehrung='USD',
                                   betrag_original_cent=5000, zahlungsdatum=date(2026, 12, 2), versuche=0,
                                   empfangen_am=B.jetzt()))
    db.session.commit()
    with pytest.raises(B.BuchungsFehler, match='unvollständig'):
        K.speichern(rt, _konto('paypal').id, date(2026, 12, 15), 0, _datei(), 'test')
    db.session.rollback()
    assert FinAbgleich.query.count() == 0
    a = _abgleichen(rt, 'paypal', date(2026, 12, 1))                       # vor dem Eingang: vollstaendig
    assert K.gueltig(a)


def test_abgleich_faellig_nach_45_tagen(rt, monkeypatch):
    _tag(monkeypatch, date(2026, 10, 1))
    _fest(rt, 'einnahme', 1000, date(2026, 10, 1))
    _abgleichen(rt, 'bank', date(2026, 10, 1))
    _tag(monkeypatch, date(2026, 11, 15))                                  # 45 Tage: noch nicht
    assert not [t for _, t, _, _ in B.steht_an(rt) if 'Abgleich' in t]
    _tag(monkeypatch, date(2026, 11, 16))
    assert [t for _, t, _, z in B.steht_an(rt) if z == 'abgleich'] == ['Bank: Abgleich mit dem Auszug fällig']
    assert not [z for z in K.stand(rt) if z['konto'].art == 'paypal' and z['faellig']]   # ohne Buchungen nie faellig


def test_abgleich_und_auszug_unveraenderbar(rt, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    a = _abgleichen(rt, 'bank', date(2026, 12, 1))
    beleg = K.belege(a)[0]
    assert set(TRIGGER) <= trigger_vorhanden(db.session.connection())
    for befehl in ('UPDATE fin_abgleich SET stand_auszug_cent = 1 WHERE id = :i', 'DELETE FROM fin_abgleich WHERE id = :i'):
        with pytest.raises(DatabaseError):
            db.session.execute(db.text(befehl), {'i': a.id})
        db.session.rollback()
    for befehl in ('UPDATE beleg SET sha256 = :x WHERE id = :i', 'UPDATE beleg SET abgleich_id = NULL WHERE id = :i',
                   'DELETE FROM beleg WHERE id = :i'):
        with pytest.raises(DatabaseError):
            db.session.execute(db.text(befehl), {'i': beleg.id, 'x': '0' * 64})
        db.session.rollback()


def test_stand_lesen():
    assert K.stand_lesen('1.234,56') == 123456
    assert K.stand_lesen('-12,50 €') == -1250 and K.stand_lesen('−3') == -300
    assert K.stand_lesen('0') == 0 and K.stand_lesen('0,00') == 0 and K.stand_lesen('') is None
    with pytest.raises(B.BuchungsFehler):
        K.stand_lesen('zwölf')


# --------------------------------------------------------------------------------------------------------------
# Jahresuebersicht
# --------------------------------------------------------------------------------------------------------------

def test_jahresuebersicht_verteilung_und_bestaende(rt, monkeypatch):
    _jahr_2026(rt, monkeypatch)
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'einnahme', 20000, date(2026, 3, 15), kat='foerdermittel')
    erst = _fest(rt, 'erstattung', 1000, date(2026, 8, 1))
    assert erst.status == 'fest'
    u = J.jahresuebersicht(rt, 2026)
    g, v = u['g'], u['verteilung']
    assert g['stimmt'] and g['einnahmen'] == 70000
    assert v['finanzierungsart'] == {'zuwendung': 50000, 'foerdermittel': 20000}
    assert v['monate'][2]['einnahmen'] == 70000 and v['monate'][4]['ausgaben'] == 12000
    assert v['monate'][5]['ausgaben'] == 3000 and v['monate'][6]['privat'] == 10000
    assert v['bereich'] == {FinBereich.query.first().id: 12000, None: 3000}
    a = u['bestaende']['auslagen']
    assert (a['anfang'], a['neu'], a['erstattet'], a['ende'], a['stimmt']) == (0, 3000, 1000, 2000, True)
    assert g['geldbestand'] == 50000 + 20000 - 12000 + 10000 - 1000 and g['frei'] == g['geldbestand'] - 2000


# --------------------------------------------------------------------------------------------------------------
# Jahresabschluss
# --------------------------------------------------------------------------------------------------------------

def _gruende(rt, jahr):
    return {t: m for t, z, m in J.voraussetzungen(rt, jahr) if z == 'fehler'}


def test_abschluss_voraussetzungen_und_ablauf(rt, monkeypatch):
    _jahr_2026(rt, monkeypatch)
    _tag(monkeypatch, date(2026, 12, 31))
    assert 'Das Jahr 2026 ist vorbei' in _gruende(rt, 2026)
    _tag(monkeypatch, date(2027, 1, 10))
    gruende = _gruende(rt, 2026)
    assert list(gruende) == ['Alle Konten abgestimmt zum 31.12.2026'] and len(gruende[next(iter(gruende))]) == 3
    assert any('PayPal' in m and 'auch ohne Buchungen' in m for m in gruende['Alle Konten abgestimmt zum 31.12.2026'])
    entwurf = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang='ausgabe', belegdatum=date(2026, 12, 30),
                      zahlungsdatum=date(2026, 12, 30), betrag_cent=500, konto_id=_konto('bank').id,
                      kategorie_id=_kat('versand'), beschreibung='Porto', erfasst_am=B.jetzt())
    db.session.add(entwurf)
    db.session.commit()
    _alle(rt, date(2026, 12, 31))
    assert list(_gruende(rt, 2026)) == ['Kein Entwurf mit Zahlungsdatum bis 31.12.2026']
    entwurf.zahlungsdatum = date(2027, 1, 5)                                 # erst im neuen Jahr bezahlt
    db.session.commit()
    assert _gruende(rt, 2026) == {}
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    assert (a.geldbestand_cent, a.offen_cent, a.ungeklaert_cent, a.frei_cent) == (48000, 3000, 0, 45000)
    konten = json.loads(a.kontostaende)
    assert konten[str(_konto('bank').id)]['cent'] == 48000 and konten[str(_konto('bank').id)]['abgleich_id']
    assert json.loads(a.kennzahlen)['meta']['letzte_nummer'] == 'B-2026-0004'
    g27 = B.gegenueberstellung(rt, 2027)
    assert g27['uebertrag'] == 48000 and g27['uebertrag_fest']
    assert J.bestaende(rt, 2027)['auslagen']['anfang'] == 3000             # offene Auslagen laufen weiter
    assert J.pruefen(rt) == [] and B.abschluss_von(rt, 2026).id == a.id
    assert '2026 ist noch nicht abgeschlossen' in _gruende(rt, 2026)
    with pytest.raises(B.BuchungsFehler, match='bereits abgeschlossen'):
        J.abschliessen(rt, 2026, 'test')


def test_nach_abschluss_kein_buchen_im_alten_jahr(rt, monkeypatch):
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    with pytest.raises(B.BuchungsFehler, match='2026 ist abgeschlossen'):
        _fest(rt, 'ausgabe', 700, date(2026, 12, 30))
    db.session.rollback()
    with pytest.raises(B.BuchungsFehler, match='abgeschlossen'):              # schon beim Entwurf (Formular)
        B.pruefen(Buchung(rechtstraeger_id=rt.id, vorgang='ausgabe', belegdatum=date(2026, 6, 1),
                          zahlungsdatum=date(2026, 6, 1), betrag_cent=5, konto_id=_konto('bank').id,
                          kategorie_id=_kat('versand')), zum_festschreiben=False)
    with pytest.raises(B.BuchungsFehler, match='abgeschlossen'):              # auch Jahre davor (Uebertrag!)
        _fest(rt, 'ausgabe', 700, date(2025, 12, 30))
    db.session.rollback()
    b = _fest(rt, 'ausgabe', 700, date(2027, 1, 2), beleg=True)              # Belegdatum alt, gezahlt neu: geht
    assert b.jahr == 2027 and J.pruefen(rt) == []


def _kopie(o, **aenderung):
    """Berichtigte Buchung wie das Korrektur-Formular: Entwurf mit den Werten des Originals + Aenderungen."""
    felder = ('rechtstraeger_id', 'vorgang', 'belegdatum', 'zahlungsdatum', 'betrag_cent', 'konto_id', 'gegenkonto_id',
              'kategorie_id', 'bereich_id', 'gegenpartei', 'beschreibung', 'erstattung')
    werte = {f: getattr(o, f) for f in felder}
    werte.update(aenderung)
    return Buchung(status='entwurf', erfasst_am=B.jetzt(), erfasst_von='test', **werte)


def test_korrektur_nach_abschluss_ohne_fiktiven_geldfluss(rt, monkeypatch):
    """Auflage 05.12.2026, Punkt 1 + 2: die Zuwendung (Bank, durch den Abgleich zum 31.12. bestaetigt) war in
    Wahrheit Foerdermittel. „Nur stornieren“ wuerde +500 € auf der Bank vortaeuschen -> verweigert; eine Berichtigung
    mit anderem Betrag auch. Saldoneutrale Berichtigung -> Storno + berichtigte Buchung in 2027, Bankstand
    unveraendert, tatsaechliches Zahlungsdatum + Ursprungsjahr dokumentiert, 2026 unveraendert."""
    _jahr_2026(rt, monkeypatch)
    einnahme = Buchung.query.filter_by(vorgang='einnahme').one()
    auslage = Buchung.query.filter_by(vorgang='privat').one()
    _alle(rt, date(2026, 12, 31))
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    bank_vorher = B.kontostaende(rt)[_konto('bank').id]
    assert [x.stichtag for x in K.bestaetigt_durch(einnahme)] == [date(2026, 12, 31)]
    with pytest.raises(B.BuchungsFehler, match=r'bestätigt.*Geldfluss vortäuschen'):
        B.stornieren(einnahme, 'Zuwendung war doppelt erfasst', 'test')
    db.session.rollback()
    with pytest.raises(B.BuchungsFehler, match='Betrag, Konto und Zahlungsdatum müssen gleich bleiben'):
        B.stornieren(einnahme, 'Betrag falsch', 'test', berichtigung=_kopie(einnahme, betrag_cent=45000))
    db.session.rollback()
    assert Buchung.query.filter_by(vorgang='storno').count() == 0
    s, n = B.stornieren(einnahme, 'Kategorie: es waren Fördermittel', 'test',
                        berichtigung=_kopie(einnahme, kategorie_id=_kat('foerdermittel')))
    db.session.commit()
    for x in (s, n):
        assert (x.zahlungsdatum, x.jahr, x.tatsaechlich_am, x.betrifft_jahr) == (
            date(2027, 1, 10), 2027, date(2026, 3, 2), 2026)
    assert 'Korrektur nach Jahresabschluss 2026' in s.beschreibung
    assert B.kontostaende(rt)[_konto('bank').id] == bank_vorher            # kein fiktiver Geldzufluss
    g27 = B.gegenueberstellung(rt, 2027)
    assert g27['einnahmen'] == 0 and g27['stimmt']
    assert g27['einnahmen_je_kategorie'][_kat('zuwendung')] == -50000
    assert g27['einnahmen_je_kategorie'][_kat('foerdermittel')] == 50000
    assert J.pruefen(rt) == [] and J.reproduziert(rt, a)
    assert [b.id for b in J.korrekturen(rt, 2027)] == [s.id, n.id]
    assert J.korrekturen(rt, 2026) == []
    # privat vorgestreckt (kein Projektkonto, steht auf keinem Auszug) -> Storno erlaubt, ebenfalls in 2027
    s2 = B.stornieren(auslage, 'Auslage gehörte nicht zum Projekt', 'test')[0]
    db.session.commit()
    assert (s2.zahlungsdatum, s2.tatsaechlich_am, s2.betrifft_jahr) == (date(2027, 1, 10), date(2026, 6, 1), 2026)
    g26 = B.gegenueberstellung(rt, 2026)
    assert (g26['geldbestand'], g26['offen'], g26['einnahmen']) == (a.geldbestand_cent, 3000, 50000)
    best = J.bestaende(rt, 2027)['auslagen']
    assert (best['anfang'], best['neu'], best['ende'], best['stimmt']) == (3000, -3000, 0, True)
    assert J.pruefen(rt) == []


def test_tatsaechliche_rueckerstattung_ist_echter_geldfluss(rt, monkeypatch):
    """Punkt 1, dritter Fall: Geld kam wirklich zurueck (Partner erstattet 50 € der Ausgabe) -> Rueckerstattung mit
    ihrem echten Datum 2027; der Bankstand steigt um genau diesen Betrag, 2026 bleibt."""
    _jahr_2026(rt, monkeypatch)
    ausgabe = Buchung.query.filter_by(vorgang='ausgabe').one()
    _alle(rt, date(2026, 12, 31))
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    bank_vorher = B.kontostaende(rt)[_konto('bank').id]
    r = Buchung(rechtstraeger_id=rt.id, status='entwurf', vorgang='rueckerstattung', belegdatum=date(2027, 1, 8),
                zahlungsdatum=date(2027, 1, 8), betrag_cent=5000, konto_id=_konto('bank').id, bezug_id=ausgabe.id,
                kategorie_id=ausgabe.kategorie_id, beschreibung='Partner zahlt Anteil zurück', erfasst_am=B.jetzt(),
                erfasst_von='test')
    db.session.add(r)
    db.session.flush()
    B.festschreiben([r], 'test')
    db.session.commit()
    assert r.betrifft_jahr is None and r.tatsaechlich_am is None            # echter, neuer Vorgang in 2027
    assert B.kontostaende(rt)[_konto('bank').id] == bank_vorher + 5000
    assert B.gegenueberstellung(rt, 2027)['ausgaben'] == -5000
    assert J.reproduziert(rt, a) and J.pruefen(rt) == []


def test_erstattung_einer_vorjahres_auslage(rt, monkeypatch):
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    _fest(rt, 'erstattung', 3000, date(2027, 1, 8))
    best = J.bestaende(rt, 2027)['auslagen']
    assert (best['anfang'], best['erstattet'], best['ende'], best['stimmt']) == (3000, 3000, 0, True)
    assert J.pruefen(rt) == [] and B.gegenueberstellung(rt, 2027)['stimmt']


def test_ungeklaerter_eingang_sperrt_den_abschluss(rt, monkeypatch):
    """Punkt 4: ein ungeklaerter Eingang vom 28.12. sperrt den Abschluss 2026. Wird er (im Januar) geklaert, gehoert
    die Klaerung ins Jahr des Eingangs (2026 ist noch offen) -- danach geht der Abschluss."""
    _tag(monkeypatch, date(2026, 12, 28))
    db.session.add(Zahlungseingang(quelle='ueberweisung', referenz='u-test', zustand='empfangen', waehrung='EUR',
                                   betrag_original_cent=15000, betrag_eur_cent=15000, zahlungsdatum=date(2026, 12, 28),
                                   zahler='Unbekannt', versuche=0, empfangen_am=B.jetzt()))
    db.session.commit()
    e = Zahlungseingang.query.one()
    assert Z.verarbeiten(e.id) == 'ungeklaert'
    _tag(monkeypatch, date(2027, 1, 10))
    _alle(rt, date(2026, 12, 31))
    gruende = _gruende(rt, 2026)
    assert list(gruende) == ['Keine ungeklärten Zahlungseingänge bis 31.12.2026']
    with pytest.raises(B.BuchungsFehler, match='noch ungeklärt'):
        J.abschliessen(rt, 2026, 'test', kenntnis=True)
    db.session.rollback()
    k = Z.klaeren_zuordnen(db.session.get(Zahlungseingang, e.id), _kat('zuwendung'), 15000, 'Zuwendung bestätigt', 'test')
    assert k.zahlungsdatum == date(2026, 12, 28) and k.jahr == 2026 and k.betrifft_jahr is None
    assert _gruende(rt, 2026) == {}                                          # Klaerung bewegt kein Konto: Abgleich gilt
    a = J.abschliessen(rt, 2026, 'test', kenntnis=True)
    db.session.commit()
    assert (a.ungeklaert_cent, B.gegenueberstellung(rt, 2026)['einnahmen']) == (0, 15000)


def test_zahlungsprobleme_sperren_fehlende_belege_nicht(rt, monkeypatch):
    """Punkt 4: unbewertete Fremdwaehrung, fehlgeschlagener/unverarbeiteter Eingang, offene Rechnungs-Nacharbeit und
    offene Berichtigung sperren; ein fehlender Beleg bleibt Hinweis (Kenntnisnahme)."""
    from omn.models import FinNacharbeit
    _jahr_2026(rt, monkeypatch)
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'ausgabe', 2000, date(2026, 9, 1), beleg=False)
    _tag(monkeypatch, date(2027, 1, 10))
    _alle(rt, date(2026, 12, 31))
    ok, _, kenntnis = J.moeglich(rt, 2026)
    assert ok and kenntnis                                                  # nur Hinweis
    db.session.add(Zahlungseingang(quelle='paypal', referenz='TXN-USD', zustand='ungeklaert', waehrung='USD',
                                   betrag_original_cent=5000, zahlungsdatum=date(2026, 12, 2), versuche=0,
                                   empfangen_am=B.jetzt()))
    db.session.add(Zahlungseingang(quelle='paypal', referenz='TXN-KAPUTT', zustand='fehler', waehrung='EUR',
                                   betrag_original_cent=100, betrag_eur_cent=100, zahlungsdatum=date(2026, 12, 3),
                                   versuche=3, letzter_fehler='RuntimeError: x', empfangen_am=B.jetzt()))
    db.session.add(FinNacharbeit(art='rechnung', bezug='sporist_zahlung:99', zustand='fehler', versuche=3,
                                 erstellt_am=datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)))
    db.session.add(FinNacharbeit(art='mail_sporist', bezug='sporist_zahlung:99', zustand='fehler', versuche=3,
                                 erstellt_am=datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)))
    db.session.add(FinNacharbeit(art='rechnung', bezug='sporist_zahlung:100', zustand='offen', versuche=0,
                                 erstellt_am=datetime(2027, 1, 5, 10, 0, tzinfo=timezone.utc)))   # gehoert zu 2027
    db.session.commit()
    auslage = Buchung.query.filter_by(vorgang='privat').one()                # privat: steht auf keinem Auszug
    B.stornieren(auslage, 'falscher Betrag, Beleg kommt', 'test', berichtigung_folgt=True)
    db.session.commit()
    gruende = _gruende(rt, 2026)
    assert set(gruende) >= {'Keine Fremdwährung ohne EUR-Betrag', 'Alle Zahlungseingänge verarbeitet',
                            'Rechnungen zu Zahlungen erstellt', 'Keine offene Berichtigung'}
    assert gruende['Rechnungen zu Zahlungen erstellt'] == ['Rechnung sporist_zahlung:99: gescheitert – „Jetzt versuchen“']
    assert [m for m in gruende['Alle Zahlungseingänge verarbeitet'] if 'TXN-KAPUTT' in m]
    assert not any('Mail' in m for ms in gruende.values() for m in ms)      # Mails sind nicht zahlungsrelevant


def test_jahre_werden_der_reihe_nach_abgeschlossen(rt, monkeypatch):
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'einnahme', 1000, date(2025, 6, 1))
    _fest(rt, 'einnahme', 2000, date(2026, 6, 1))
    _tag(monkeypatch, date(2027, 1, 10))
    _alle(rt, date(2025, 12, 31))
    _alle(rt, date(2026, 12, 31))
    assert J.offene_jahre(rt) == [2025, 2026]
    assert _gruende(rt, 2026)['Alle Vorjahre sind abgeschlossen'] == ['Zuerst 2025 abschließen (die Jahre werden der '
                                                                      'Reihe nach abgeschlossen).']
    assert any(z == 'jahr:2025' for _, _, _, z in B.steht_an(rt))
    J.abschliessen(rt, 2025, 'test')
    J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    assert J.offene_jahre(rt) == [] and B.gegenueberstellung(rt, 2026)['uebertrag'] == 1000
    assert 'Vor dem ersten Jahr' in ' '.join(_gruende(rt, 2024).get('2024 hat Buchungen', []))


def test_offene_hinweise_brauchen_kenntnisnahme(rt, monkeypatch):
    _jahr_2026(rt, monkeypatch)
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'ausgabe', 2000, date(2026, 9, 1), beleg=False)                # Beleg fehlt -> Hinweis
    _tag(monkeypatch, date(2027, 1, 10))
    _alle(rt, date(2026, 12, 31))
    ok, _, kenntnis = J.moeglich(rt, 2026)
    assert ok and kenntnis
    with pytest.raises(B.BuchungsFehler, match='Hinweise'):
        J.abschliessen(rt, 2026, 'test')
    a = J.abschliessen(rt, 2026, 'test', kenntnis=True)
    assert any('ohne Beleg' in h or 'Beleg' in h for h in json.loads(a.kennzahlen)['hinweise_zur_kenntnis'])


def test_fehler_in_der_pruefung_sperrt_den_abschluss(rt, monkeypatch):
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    monkeypatch.setattr(B, 'kette_pruefen', lambda rt: ['Kette gebrochen bei B-2026-0002.'])
    assert 'Prüfung ohne Fehler (Integrität)' in _gruende(rt, 2026)
    with pytest.raises(B.BuchungsFehler, match='Kette gebrochen'):
        J.abschliessen(rt, 2026, 'test')


def test_abschluss_unveraenderbar_gegenproben_manipulation(rt, monkeypatch):
    """Trigger schuetzen den Abschluss; wer sie umgeht, faellt in der Pruefung auf (Pruefsumme bzw. Neuberechnung)."""
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    with pytest.raises(DatabaseError):
        db.session.execute(db.text('UPDATE fin_jahresabschluss SET geldbestand_cent = 1 WHERE id = :i'), {'i': a.id})
    db.session.rollback()
    with pytest.raises(DatabaseError):
        db.session.execute(db.text('DELETE FROM fin_jahresabschluss WHERE id = :i'), {'i': a.id})
    db.session.rollback()
    pg = db.engine.dialect.name == 'postgresql'
    db.session.execute(db.text('DROP TRIGGER jahresabschluss_schutz ON fin_jahresabschluss' if pg
                               else 'DROP TRIGGER jahresabschluss_schutz'))
    db.session.execute(db.text('UPDATE fin_jahresabschluss SET frei_cent = frei_cent + 100 WHERE id = :i'), {'i': a.id})
    db.session.commit()
    db.session.expire_all()
    assert J.pruefen(rt) == ['Abschluss 2026: Prüfsumme stimmt nicht – gespeicherte Werte wurden verändert.']
    pruef = dict((t, (z, m)) for _, _, punkte in B.pruefung(rt) for t, z, m in punkte)
    assert pruef['Jahresabschlüsse unverändert (gespeicherte Werte = Buchungen)'][0] == 'fehler'
    assert pruef['Schutz in der Datenbank (Trigger) aktiv'] == ('fehler', ['Trigger jahresabschluss_schutz fehlt.'])


def test_gegenprobe_buchung_im_abgeschlossenen_jahr_veraendert(rt, monkeypatch):
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    pg = db.engine.dialect.name == 'postgresql'
    db.session.execute(db.text('DROP TRIGGER buchung_fest_schutz ON buchung' if pg else 'DROP TRIGGER buchung_fest_schutz'))
    db.session.execute(db.text("UPDATE buchung SET betrag_cent = 40000 WHERE vorgang = 'einnahme'"))
    db.session.commit()
    db.session.expire_all()
    fehler = J.pruefen(rt)
    assert len(fehler) == 1 and fehler[0].startswith('Abschluss 2026: die Buchungen ergeben heute andere Werte')
    assert 'geldbestand' in fehler[0] and 'Kontostände' in fehler[0]


def test_eingang_mit_datum_im_abgeschlossenen_jahr(rt, monkeypatch, zahlungen_frei):
    """Verspaetete PayPal-Meldung vom 30.12.2026 nach dem Abschluss: nie automatisch Umsatz und nie dauerhaft
    „Fehler“, sondern ungeklaert mit heutigem Zahlungsdatum (wie jede Korrektur). Ueberweisung mit altem Datum:
    schon beim Erfassen abgelehnt."""
    from omn.models import Foerderer, SporistZahlung
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    eintrag = Foerderer(token='tok-b3', status='angenommen', typ='foerderer', firma='Pilzwerk GmbH', beschreibung='B',
                        email='pilzwerk@example.com', betrag=100.0, land='DE', rechnungsanschrift='Weg 1\n63477 Maintal',
                        zahlung_schluessel='zs-b3')
    db.session.add(eintrag)
    db.session.commit()
    e, neu = Z.paypal_meldung_speichern({
        'payment_status': 'Completed', 'txn_id': 'TXN-ALT', 'mc_gross': '100.00', 'mc_fee': '2.10',
        'mc_currency': 'EUR', 'custom': 'tok-b3', 'payment_date': '12:00:00 Dec 30, 2026 PST',
        'first_name': 'Erika', 'last_name': 'Muster', 'payer_email': 'erika@example.com'})
    assert neu and e.zahlungsdatum == date(2026, 12, 30)
    assert Z.verarbeiten(e.id) == 'ungeklaert'
    e = db.session.get(Zahlungseingang, e.id)
    assert 'abgeschlossenen Jahr 2026' in e.grund and SporistZahlung.query.count() == 0
    gebucht = Buchung.query.filter_by(zahlungseingang_id=e.id).order_by(Buchung.id).all()
    assert [(b.vorgang, b.betrag_cent, b.zahlungsdatum, b.belegdatum, b.tatsaechlich_am, b.betrifft_jahr)
            for b in gebucht] == [
        ('ungeklaert', 10000, date(2027, 1, 10), date(2026, 12, 30), date(2026, 12, 30), 2026),
        ('ausgabe', 210, date(2027, 1, 10), date(2026, 12, 30), date(2026, 12, 30), 2026)]
    k = Z.klaeren_zuordnen(e, _kat('zuwendung'), 10000, 'Zuwendung, kein Sporist-Beitrag', 'test')
    assert (k.zahlungsdatum, k.tatsaechlich_am, k.betrifft_jahr) == (date(2027, 1, 10), date(2026, 12, 30), 2026)
    assert [b.id for b in J.korrekturen(rt, 2027)] == [gebucht[0].id, gebucht[1].id, k.id]
    e = db.session.get(Zahlungseingang, e.id)
    assert J.pruefen(rt) == [] and B.abschluss_von(rt, 2026).id == a.id
    g27 = B.gegenueberstellung(rt, 2027)
    assert g27['ungeklaert'] == 0 and g27['einnahmen'] == 10000 and g27['stimmt']
    with pytest.raises(Z.EingangFehler, match='2026 ist abgeschlossen'):
        Z.ueberweisung_erfassen(eintrag, 5000, date(2026, 12, 30), 'test')
    assert Zahlungseingang.query.filter_by(quelle='ueberweisung').count() == 0
    neu_e = Z.ueberweisung_erfassen(eintrag, 5000, date(2027, 1, 5), 'test')
    assert neu_e.zustand != 'fehler' and Z.haupt_buchung(neu_e).zahlungsdatum == date(2027, 1, 5)


def test_saldoneutrale_nachbuchung_verlangt_neuen_abgleich(rt, monkeypatch):
    """Zusatzfrage 05.12.2026: nach dem Abgleich zum 30.11. werden +50 € und −50 € mit Datum 20.11. gebucht. Der
    Endbetrag bleibt gleich, aber diese Bewegungen hat der Auszug nicht bestaetigt -> neuer Abgleich noetig. Eine
    reine Berichtigung (Storno + berichtigte Buchung, Konto/Betrag/Datum gleich) braucht keinen neuen Abgleich."""
    _tag(monkeypatch, date(2026, 12, 20))
    ausgabe = _fest(rt, 'ausgabe', 3000, date(2026, 11, 10))
    _fest(rt, 'einnahme', 10000, date(2026, 11, 3))
    a = _abgleichen(rt, 'bank', date(2026, 11, 30))
    assert K.gueltig(a) and a.kette_bis == 2
    # 1. reine Berichtigung (Kategorie): Abgleich gilt weiter
    B.stornieren(ausgabe, 'Kategorie: war Laborbedarf', 'test', berichtigung=_kopie(ausgabe, kategorie_id=_kat('labor')))
    db.session.commit()
    assert K.nachtraegliche(a) == [] and K.gueltig(a)
    # 2. saldoneutrale, aber neue Bewegungen bis zum Stichtag: Abgleich gilt nicht mehr
    plus = _fest(rt, 'einnahme', 5000, date(2026, 11, 20))
    minus = _fest(rt, 'ausgabe', 5000, date(2026, 11, 20))
    assert B.kontostaende(rt, date(2026, 11, 30))[_konto('bank').id] == a.stand_auszug_cent   # Endbetrag gleich
    assert [b.id for b in K.nachtraegliche(a)] == [plus.id, minus.id] and not K.gueltig(a)
    assert 'nachträglich gebucht' in K.ungueltig_grund(a)
    assert any('passt nicht mehr' in t for _, t, _, _ in B.steht_an(rt))
    # 3. Buchungen NACH dem Stichtag beruehren den Abgleich nicht; neuer Abgleich gilt wieder
    neu = _abgleichen(rt, 'bank', date(2026, 11, 30))
    _fest(rt, 'ausgabe', 700, date(2026, 12, 5))
    assert K.gueltig(neu)


def test_bestaetigte_zahlung_im_offenen_jahr(rt, monkeypatch, admin):
    """Punkt 1 auch im laufenden Jahr: durch den Abgleich bestaetigt -> kein „Nur stornieren“ (Server + Seite ohne
    Knopf, mit den drei Wegen); nicht bestaetigte Buchung -> Storno wie bisher."""
    _tag(monkeypatch, date(2026, 12, 20))
    labor = _fest(rt, 'ausgabe', 14800, date(2026, 11, 10), kat='labor')
    _abgleichen(rt, 'bank', date(2026, 11, 30))
    spaeter = _fest(rt, 'ausgabe', 990, date(2026, 12, 2))                  # nach dem Stichtag: nicht bestaetigt
    seite = admin.get(f'/admin/buchhaltung/{labor.id}/korrigieren').get_data(as_text=True)
    assert 'durch den Kontenabgleich Bank zum' in seite and 'Rückerstattung erfassen' in seite
    assert 'value="nur_storno"' not in seite
    r = admin.post(f'/admin/buchhaltung/{labor.id}/korrigieren', data={'aktion': 'nur_storno',
                                                                      'grund': 'gehörte zum Partnerprojekt'})
    assert r.status_code == 400 and 'Geldfluss vortäuschen' in r.get_data(as_text=True)
    assert Buchung.query.filter_by(vorgang='storno').count() == 0
    rueck = admin.get(f'/admin/buchhaltung/neu?vorgang=rueckerstattung&bezug_id={labor.id}').get_data(as_text=True)
    assert f'value="{labor.id}" selected' in rueck
    seite = admin.get(f'/admin/buchhaltung/{spaeter.id}/korrigieren').get_data(as_text=True)
    assert 'value="nur_storno"' in seite
    B.stornieren(spaeter, 'doppelt erfasst', 'test')
    db.session.commit()


def test_konto_ohne_buchungen_mit_anfangsbestand_muss_abgeglichen_werden(rt, monkeypatch):
    """Punkt 3: Bargeld bekommt 2025 einen Anfangsbestand (Einlage), 2026 keine einzige Buchung. Fuer den Abschluss
    2026 muss die Kasse trotzdem zum 31.12.2026 gezaehlt sein; ebenso das nie benutzte PayPal-Konto."""
    _tag(monkeypatch, date(2025, 12, 20))
    _fest(rt, 'einlage', 4000, date(2025, 3, 1), konto='bar')
    _fest(rt, 'einnahme', 1000, date(2025, 6, 1))
    _tag(monkeypatch, date(2026, 12, 20))
    _fest(rt, 'einnahme', 2000, date(2026, 6, 1))                            # nur Bank bewegt sich 2026
    _tag(monkeypatch, date(2027, 1, 10))
    _alle(rt, date(2025, 12, 31))
    J.abschliessen(rt, 2025, 'test')
    db.session.commit()
    _abgleichen(rt, 'bank', date(2026, 12, 31))
    fehlt = _gruende(rt, 2026)['Alle Konten abgestimmt zum 31.12.2026']
    assert [m.split(':')[0] for m in fehlt] == ['PayPal', 'Bargeld'] and 'gebucht 40,00 €' in fehlt[1]
    _abgleichen(rt, 'bar', date(2026, 12, 31), cent=3500, datei=False)       # Kasse: 5 € fehlen -> Differenz
    assert 'Bargeld' in ' '.join(_gruende(rt, 2026)['Alle Konten abgestimmt zum 31.12.2026'])
    _abgleichen(rt, 'bar', date(2026, 12, 31), datei=False)
    _abgleichen(rt, 'paypal', date(2026, 12, 31))
    assert _gruende(rt, 2026) == {}


def test_abgeschlossene_uebersicht_bleibt_unveraendert(rt, monkeypatch):
    """Punkt 5: Jahresuebersicht 2026 nach dem Abschluss = eingefrorene Werte inkl. Kategorien, Bereiche, Monate und
    Namen -- auch nach Umbenennungen und einer Korrektur in 2027; die Neuberechnung bestaetigt sie (reproduziert)."""
    from omn.models import FinKategorieVersion
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    vorher = J.jahresuebersicht(rt, 2026)
    assert vorher['eingefroren'] and vorher['reproduziert']

    def bild(u):
        return (u['g']['geldbestand'], u['g']['frei'], u['g']['ausgaben_je_kategorie'], u['g']['einnahmen_je_kategorie'],
                u['verteilung'], u['bestaende'], [(k['konto'].name, k['cent']) for k in u['konten']],
                {k: u['kategorie_name'][k] for k in u['g']['ausgaben_je_kategorie']},
                {k: u['bereich_name'][k] for k in u['verteilung']['bereich']})
    bild_vorher = bild(vorher)
    assert 'Hardware BioComm' in bild_vorher[-1].values() and 'Bank' in [n for n, _ in bild_vorher[6]]
    # Umbenennen: Bereich, Konto, Kategorie (neue Version)
    bereich = FinBereich.query.filter_by(name='Hardware BioComm').one()
    bereich.name = 'Hardware (umbenannt)'
    _konto('bank').name = 'Girokonto neu'
    kat = FinKategorie.query.filter_by(schluessel='bauteile').one()
    alt = B.aktuelle_version(kat)
    kat.version += 1
    db.session.add(FinKategorieVersion(kategorie_id=kat.id, version=kat.version, namen=json.dumps({'de': 'Teile NEU'}),
                                       finanzierungsart=alt.finanzierungsart, umsatz=alt.umsatz, balken=alt.balken,
                                       gueltig_ab=B.jetzt(), von='test'))
    db.session.commit()
    # spaetere Korrektur (2027) zu einer 2026-Buchung
    ausgabe = Buchung.query.filter_by(vorgang='ausgabe').one()
    B.stornieren(ausgabe, 'Bereich falsch', 'test', berichtigung=_kopie(ausgabe, bereich_id=None))
    db.session.commit()
    nachher = J.jahresuebersicht(rt, 2026)
    assert bild(nachher) == bild_vorher and nachher['reproduziert'] and nachher['abschluss'].id == a.id
    assert J.pruefen(rt) == []
    # die laufende Uebersicht 2027 zeigt die neuen Namen und die Korrektur
    jetzt = J.jahresuebersicht(rt, 2027)
    assert not jetzt['eingefroren'] and len(jetzt['korrekturen']) == 2


# --------------------------------------------------------------------------------------------------------------
# Oberflaeche, CLI, Migration
# --------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def admin(client, app, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.get('/admin/buchhaltung').status_code == 200
    return client


def test_seiten_und_formulare(admin, app, monkeypatch):
    rt = B.rechtstraeger()
    _jahr_2026(rt, monkeypatch)
    assert admin.get('/admin/buchhaltung/abgleich').status_code == 200
    r = admin.post('/admin/buchhaltung/abgleich', data={'konto_id': str(_konto('bank').id), 'stichtag': '2026-12-31',
                                                        'stand': '480,00'}, content_type='multipart/form-data')
    assert r.status_code == 400 and 'Auszug' in r.get_data(as_text=True)
    r = admin.post('/admin/buchhaltung/abgleich', data={'konto_id': str(_konto('bank').id), 'stichtag': '2026-12-31',
                                                        'stand': '470,00', 'auszug': (io.BytesIO(PDF), 'a.pdf')},
                   content_type='multipart/form-data')
    a = FinAbgleich.query.one()
    assert r.status_code == 302 and a.ergebnis == 'differenz'
    text = admin.get(f'/admin/buchhaltung/abgleich/{a.id}').get_data(as_text=True)
    assert 'Differenz −10,00 €' in text and 'B-2026-0001' in text
    admin.post('/admin/buchhaltung/abgleich', data={'konto_id': str(_konto('bank').id), 'stichtag': '2026-12-31',
                                                    'stand': '480,00', 'auszug': (io.BytesIO(PDF), 'b.pdf')},
               content_type='multipart/form-data')
    assert AdminAudit.query.filter_by(aktion='kontenabgleich').count() == 2
    assert 'Abgleich Bank 31.12.2026' in admin.get('/admin/buchhaltung/belege').get_data(as_text=True)
    seite = admin.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)
    assert 'Jahr 2026 abschließen' in seite and 'Jahreszahl' not in seite     # PayPal + Bargeld fehlen noch
    assert 'PayPal: kein gültiger Abgleich' in seite
    _abgleichen(rt, 'paypal', date(2026, 12, 31))
    _abgleichen(rt, 'bar', date(2026, 12, 31), datei=False)
    seite = admin.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)
    assert 'Jahr 2026 abschließen' in seite and 'Jahreszahl' in seite
    assert admin.get('/admin/buchhaltung/jahr').status_code == 200          # waehlt das offene Jahr
    r = admin.post('/admin/buchhaltung/jahr/2026/abschliessen', data={'bestaetigt': '2025'})
    assert r.status_code == 302 and FinJahresabschluss.query.count() == 0
    r = admin.post('/admin/buchhaltung/jahr/2026/abschliessen', data={'bestaetigt': '2026'})
    assert r.status_code == 302 and FinJahresabschluss.query.count() == 1
    assert AdminAudit.query.filter_by(aktion='jahr_abgeschlossen').count() == 1
    seite = admin.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)
    assert '2026 abgeschlossen' in seite and 'Jahr 2026 abschließen' not in seite
    assert '🔒' in admin.get('/admin/buchhaltung/jahr/2027').get_data(as_text=True)
    assert admin.get('/admin/buchhaltung/jahr/2030').status_code == 404
    assert admin.get('/admin/buchhaltung/pruefung').status_code == 200
    assert admin.get('/admin/buchhaltung').status_code == 200


def test_nur_superadmin_b3(client, app, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    for pfad in ('/admin/buchhaltung/abgleich', '/admin/buchhaltung/jahr', '/admin/buchhaltung/jahr/2026'):
        assert client.get(pfad).status_code in (302, 403)


def test_cli_meldet_uebersprungen(app):
    ausgabe = app.test_cli_runner().invoke(args=['finanzen-taeglich']).output
    assert ausgabe.strip() == 'Finanzen: übersprungen – Finanzverwaltung noch nicht eingerichtet'


def test_kontoauszug_beleg_ohne_buchung_wird_mitgeprueft(rt, monkeypatch, app):
    """Belege des Abgleichs zaehlen bei „Belegdateien unverändert“ mit (Datei weg -> Fehler)."""
    import os
    _tag(monkeypatch, date(2026, 12, 20))
    a = _abgleichen(rt, 'bank', date(2026, 12, 1))
    beleg = Beleg.query.filter_by(abgleich_id=a.id).one()
    assert beleg.buchung_id is None and B.belege_pruefen() == []
    pfad = B.beleg_pfad_absolut(beleg)
    os.chmod(pfad, 0o644)
    os.remove(pfad)
    assert B.belege_pruefen() == [f'Beleg {beleg.id} „auszug.pdf“: Datei fehlt.']


# --------------------------------------------------------------------------------------------------------------
# Auflage 05.12.2026 abends: dokumentierte Ungueltigerklaerung eines fehlerhaften Kontenabgleichs
# --------------------------------------------------------------------------------------------------------------

def _abgleich_zeile(a):
    return (a.konto_id, a.stichtag, a.stand_auszug_cent, a.stand_gebucht_cent, a.ergebnis, a.kette_bis, a.erfasst_am)


def test_abgleich_ungueltig_erklaeren_offenes_jahr(rt, monkeypatch):
    """Der Endbetrag stimmte, aber die Zuwendung war doppelt erfasst und eine Gebuehr fehlte (heben sich auf). Der
    Abgleich wird dokumentiert fuer ungueltig erklaert: er bleibt unveraendert, bestaetigt aber nichts mehr -- die
    doppelte Buchung kann dann storniert werden; der Jahresabschluss verlangt einen neuen Abgleich."""
    from omn.models import FinAbgleichWiderruf
    _jahr_2026(rt, monkeypatch)
    einnahme = Buchung.query.filter_by(vorgang='einnahme').one()
    bank, _paypal, _bar = _alle(rt, date(2026, 12, 31))
    vorher = _abgleich_zeile(bank)
    assert K.bestaetigt_durch(einnahme) == [bank]
    with pytest.raises(B.BuchungsFehler, match='Geldfluss vortäuschen'):
        B.stornieren(einnahme, 'doppelt erfasst', 'test')
    db.session.rollback()
    for falsch, meldung in (('zu kurz', 'konkret begründen'), (None, 'konkret begründen')):
        with pytest.raises(B.BuchungsFehler, match=meldung):
            K.ungueltig_erklaeren(rt, bank, falsch, 'test')
        db.session.rollback()
    with pytest.raises(B.BuchungsFehler, match='Differenz bestätigt ohnehin nichts'):
        K.ungueltig_erklaeren(rt, _abgleichen(rt, 'bank', date(2026, 12, 31), cent=1), 'Differenz-Abgleich', 'test')
    db.session.rollback()
    w = K.ungueltig_erklaeren(rt, bank, 'Zuwendung doppelt, Gebühr fehlte – heben sich auf', 'test',
                              _datei('notiz.pdf'))
    db.session.commit()
    assert w.abschluss_jahr is None and w.beleg_id is not None
    assert _abgleich_zeile(db.session.get(FinAbgleich, bank.id)) == vorher        # Abgleich unveraendert
    assert not K.gueltig(bank) and 'für ungültig erklärt' in K.ungueltig_grund(bank)
    assert [x.original_name for x in K.belege(bank)] == ['auszug.pdf']            # Nachweis getrennt vom Auszug
    assert K.bestaetigt_durch(einnahme) == []
    assert any('ist für ungültig erklärt' in t for _, t, _, _ in B.steht_an(rt))
    with pytest.raises(B.BuchungsFehler, match='bereits für ungültig erklärt'):
        K.ungueltig_erklaeren(rt, bank, 'noch einmal widerrufen', 'test')
    db.session.rollback()
    assert list(_gruende(rt, 2026)) == ['Alle Konten abgestimmt zum 31.12.2026']   # Abschluss braucht neuen Abgleich
    for aendern in ("UPDATE fin_abgleich_widerruf SET grund = 'x'", 'DELETE FROM fin_abgleich_widerruf'):
        with pytest.raises(DatabaseError):
            db.session.execute(db.text(aendern))
            db.session.flush()
        db.session.rollback()
    # jetzt darf die doppelte Zuwendung storniert werden (kein bestaetigter Geldfluss mehr), danach neuer Abgleich
    B.stornieren(einnahme, 'Zuwendung war doppelt erfasst', 'test')
    db.session.commit()
    neu = _abgleichen(rt, 'bank', date(2026, 12, 31))
    assert K.gueltig(neu) and _gruende(rt, 2026) == {}
    assert FinAbgleichWiderruf.query.count() == 1


def test_abgleich_ungueltig_nach_abschluss_aendert_den_abschluss_nicht(admin, app, monkeypatch):
    """Abgleich zum 31.12. eines abgeschlossenen Jahres: nur mit Bestaetigung der Jahreszahl. Der Abschluss bleibt
    Byte fuer Byte gleich (Pruefsumme, Zahlen), zeigt den Widerruf aber sichtbar an; „Steht an“ bleibt, bis das Konto
    wieder gueltig abgeglichen ist."""
    rt = B.rechtstraeger()
    _jahr_2026(rt, monkeypatch)
    bank = _alle(rt, date(2026, 12, 31))[0]
    a = J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    gespeichert = (a.pruefsumme, a.kennzahlen, a.kontostaende, a.geldbestand_cent)
    u_vorher = J.jahresuebersicht(rt, 2026)
    r = admin.post(f'/admin/buchhaltung/abgleich/{bank.id}/ungueltig', data={'grund': 'Gutschrift doppelt gebucht'})
    assert r.status_code == 302 and K.widerruf(bank) is None                      # ohne Jahreszahl: nichts passiert
    seite = admin.get(f'/admin/buchhaltung/abgleich/{bank.id}').get_data(as_text=True)
    assert 'abgeschlossenen Jahr 2026' in seite and 'Jahreszahl 2026 eintippen' in seite
    r = admin.post(f'/admin/buchhaltung/abgleich/{bank.id}/ungueltig',
                   data={'grund': 'Gutschrift doppelt gebucht, Gebühr fehlte', 'jahr_bestaetigt': '2026'})
    assert r.status_code == 302
    w = K.widerruf(bank)
    assert w.abschluss_jahr == 2026 and AdminAudit.query.filter_by(aktion='abgleich_ungueltig').count() == 1
    a = db.session.get(FinJahresabschluss, a.id)
    assert (a.pruefsumme, a.kennzahlen, a.kontostaende, a.geldbestand_cent) == gespeichert
    assert J.pruefen(rt) == [] and J.reproduziert(rt, a)
    u = J.jahresuebersicht(rt, 2026)
    assert u['g'] == u_vorher['g'] and u['verteilung'] == u_vorher['verteilung']
    assert [x['konto'] for x in u['widerrufen']] == ['Bank']
    assert [z['widerruf'] is not None for z in u['konten']] == [True, False, False]
    seite = admin.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)
    assert 'nach dem Abschluss für ungültig erklärt' in seite and 'bleibt unverändert eingefroren' in seite
    assert 'der Abschluss bleibt' in admin.get(f'/admin/buchhaltung/abgleich/{bank.id}').get_data(as_text=True)
    assert 'für ungültig erklärt' in admin.get('/admin/buchhaltung/abgleich').get_data(as_text=True)
    assert any('ist für ungültig erklärt' in t for _, t, _, _ in B.steht_an(rt))
    # Ein neuer Abgleich im laufenden Jahr ueberholt ihn -> „Steht an“ zeigt weiter den Abschluss-Hinweis, bis auch
    # der Stichtag passt (hier gleich: ein spaeterer gueltiger Abgleich bestaetigt den Kontostand wieder)
    _abgleichen(rt, 'bank', date(2027, 1, 10))
    assert not [t for _, t, _, _ in B.steht_an(rt) if 'ungültig' in t]
    assert K.widerrufen_nach_abschluss(rt) == []
    assert J.pruefen(rt) == []


def test_abschluss_hinweis_bleibt_solange_kein_neuer_abgleich(rt, monkeypatch):
    """Ist der widerrufene Abgleich nicht der juengste (ein spaeterer passt inzwischen nicht mehr), meldet „Steht an“
    den Widerruf zum abgeschlossenen Jahr eigens -- er geht nicht unter."""
    _jahr_2026(rt, monkeypatch)
    bank = _alle(rt, date(2026, 12, 31))[0]
    J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    _tag(monkeypatch, date(2027, 1, 8))
    spaeter = _abgleichen(rt, 'bank', date(2027, 1, 5))
    _tag(monkeypatch, date(2027, 1, 10))
    _fest(rt, 'ausgabe', 700, date(2027, 1, 3))                                   # macht den 05.01. ungueltig
    K.ungueltig_erklaeren(rt, bank, 'Gutschrift doppelt gebucht', 'test', jahr_bestaetigt=2026)
    db.session.commit()
    assert not K.gueltig(spaeter)
    titel = sorted(t for _, t, _, _ in B.steht_an(rt) if t.startswith('Abgleich Bank'))
    assert titel == ['Abgleich Bank zum 05.01.2027 passt nicht mehr',
                     'Abgleich Bank zum 31.12.2026 nach dem Abschluss 2026 für ungültig erklärt']
    assert [a.id for a, _ in K.widerrufen_nach_abschluss(rt)] == [bank.id]
    _abgleichen(rt, 'bank', date(2027, 1, 10))
    assert K.widerrufen_nach_abschluss(rt) == []
    assert not [t for _, t, _, _ in B.steht_an(rt) if t.startswith('Abgleich Bank')]
