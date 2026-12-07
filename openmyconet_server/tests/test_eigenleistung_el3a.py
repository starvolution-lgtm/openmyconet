"""Eigenleistungsdokumentation Stufe EL3a (07.12.2026): Jahresstaende, externer Kettenanker, erweiterter
Wiederherstellungstest. Laeuft auf SQLite und PostgreSQL (parallel: test_eigenleistung_parallel_pg.py).

Umsetzungsplan EL3 (freigegeben 06.12.2026), Auflagen:
- A1: Restore-Check prueft Eintragskette, Bewertungskette, Jahresstaende, Nachweisdateien (SHA-256 der
  wiederhergestellten Kopie);
- A2: nachgereichte Nachweise (inkl. Zuordnung) + Stufen-Vorgaenge in der extern verankerten Pruefung;
- A4: Ergebnis-Kette samt Ereignissen und Fundstellen in Anker + Restore-Check;
- A5: datei_extern (nur SHA-256) getrennt von vorhandenen, geprueften Dateien;
- A6: ein konsistenter Zeitpunkt (Kettenpositionen), BW eindeutig, unbekannter Umfang nie 0 h;
- A7: „Stand am“/Jahresgrenze in Europe/Berlin;
- A8: Folgestaende aendern fruehere nie, Anker-Abweichung rot, Finanzen byte-gleich, parallel sicher.
"""
import io
import json
import os
import shutil
import stat
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from conftest import eingeloggt
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_eigenleistung_el1a import PDF, _Datei, _entwurf, _fest, _nachweis
from test_eigenleistung_el2a import ZIP, _er_fest, _ergebnis
from test_eigenleistung_el2b import _verknuepfen, _werkstatt

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_bewertung as BW
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_jahresstand as JS
from omn import eigenleistung_wiederherstellung as EW
from omn import finanz_wiederherstellung as W
from omn import sporist
from omn.extensions import db, mail
from omn.models import (AdminAudit, ElAnker, ElAnkerVersand, ElEintrag, ElJahresstand, ElNachweis,
                        ElStufeVorgang)

HEUTE = date(2026, 12, 6)
BERLIN = ZoneInfo('Europe/Berlin')
EXTERN_SHA = 'ab' * 32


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


def _ohne_schutz(tabelle, trigger, sql, **werte):
    """Manipulation an den Triggern vorbei (Gegenprobe), mit gebundenen Werten (JSON enthaelt Doppelpunkte)."""
    from sqlalchemy.sql import bindparam
    befehl = text(sql).bindparams(*[bindparam(k, v) for k, v in werte.items()]) if werte else text(sql)
    if db.session.connection().dialect.name == 'postgresql':
        db.session.execute(text(f'ALTER TABLE {tabelle} DISABLE TRIGGER {trigger}'))
        db.session.execute(befehl)
        db.session.execute(text(f'ALTER TABLE {tabelle} ENABLE TRIGGER {trigger}'))
    else:
        db.session.execute(text(f'DROP TRIGGER {trigger}'))
        db.session.execute(text(f'DROP TRIGGER IF EXISTS {trigger}_loeschen'))
        db.session.execute(befehl)
        from omn.eigenleistung_schutz import schutz_anlegen
        schutz_anlegen(db.session.connection())
    db.session.commit()


def _fehler(fn, *a, **kw):
    with pytest.raises(EL.ElFehler) as f:
        fn(*a, **kw)
    db.session.rollback()
    return str(f.value)


def _einfrieren(rt, jahr=2025, grund=None):
    js = JS.einfrieren(rt, jahr, grund, 'test')
    db.session.commit()
    return js


def _bw(rt, cent=4000, ab=date(2025, 1, 1), grund='Satz 2025'):
    BW.satz_anlegen(rt, ab, cent, 'Begründung des Satzes', 'test')
    bw = BW.bewertung_anlegen(rt, grund, 'test')
    db.session.commit()
    return bw


def _jahr_2025(rt):
    """Ein Jahr mit allem: drei Erfassungsarten, KI, Beitrag Dritter mit unbekanntem Umfang, Jahresteil ueber den
    Jahreswechsel, Nachweisdatei, Ergebnis mit gespeicherter und externer Datei, Verknuepfung, Bewertung."""
    e1 = _entwurf(rt, von=date(2025, 3, 10), bis=date(2025, 3, 10), minuten=120, taetigkeit='Schaltplan Rev 2')
    _nachweis(e1)
    e2 = _entwurf(rt, von=date(2025, 4, 2), bis=date(2025, 4, 2), minuten=90, taetigkeit='Firmware mit KI',
                  herkunft='ki', ki_werkzeug='Claude', ki_art='code', erfassungsart='rekonstruiert',
                  quelle='Git-Log', methode='Commits je Tag', schaetzgrundlage=None)
    e3 = _entwurf(rt, person_id=_werkstatt(rt).id, herkunft='dritter', beitragsart='unentgeltlich', minuten=None,
                  von=date(2025, 5, 6), bis=date(2025, 5, 6), taetigkeit='Werkstatt lötet Prototyp')
    e4 = _entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=600,
                  taetigkeit='Jahreswechsel')
    _fest(e1, e2, e3, e4)
    er = _ergebnis(rt, datum=date(2025, 6, 1), version='Rev 2')
    ER.fundstelle_entwurf(er, 'test', art='datei', datei=_Datei(ZIP, 'gerber_rev2.zip'))
    ER.fundstelle_entwurf(er, 'test', art='datei_extern', name='Messreihe.zip', sha256=EXTERN_SHA)
    db.session.commit()
    _er_fest(er)
    _verknuepfen(e1, er)
    bw = _bw(rt)
    return {'e1': e1, 'e2': e2, 'e3': e3, 'e4': e4, 'er': er, 'bw': bw}


# --------------------------------------------------------------------------------------------------------------
# Jahresstaende
# --------------------------------------------------------------------------------------------------------------

def test_stand1_erst_ab_folgejahr(rt):
    _fest(_entwurf(rt))                                                     # 12.03.2026
    assert 'erst ab dem 01.01.2027' in _fehler(JS.einfrieren, rt, 2026, None, 'test')
    assert 'keine Eigenleistungsdaten' in _fehler(JS.einfrieren, rt, 2024, None, 'test')
    assert 'nichts einzufrieren' in _fehler(JS.einfrieren, rt, 2025, None, 'test')      # 2025 ohne Daten
    assert ElJahresstand.query.count() == 0


def test_jahresgrenze_deutsche_zeit(rt, monkeypatch):
    """A7: Stand 1 fuer 2026 ab 01.01.2027 0:00 Uhr deutscher Zeit -- also schon am 31.12.2026 um 23:00 UTC."""
    _fest(_entwurf(rt))
    uhr = {'utc': datetime(2026, 12, 31, 22, 59, tzinfo=timezone.utc)}             # 23:59 Berlin
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: uhr['utc'].astimezone(BERLIN).date())
    assert 'erst ab dem 01.01.2027' in _fehler(JS.einfrieren, rt, 2026, None, 'test')
    uhr['utc'] = datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)                # 00:00 Berlin
    js = _einfrieren(rt, 2026)
    assert (js.jahr, js.nr, js.kette_nr) == (2026, 1, 1)


def test_schnappschuss_inhalt(rt):
    d = _jahr_2025(rt)
    js = _einfrieren(rt)
    assert (js.nr, js.kette_nr, js.vorgaenger_id, js.veraenderung) == (1, 1, None, None)
    assert js.bw_nr == d['bw'].nr and js.eintrag_kette_bis == 5 and js.schnappschuss_sha == JS.sha(js.schnappschuss)
    daten = JS.daten(js)
    k = daten['kennzahlen']
    # nur 2025: Jahresteil 1 der Woche (3 von 7 Tagen = 257 min), ohne den Teil 2026
    teil = next(e for e in daten['eintraege'] if e['teil'])
    assert teil['teil'] == '1/2' and teil['minuten'] == 600 * 3 // 7
    assert k['summen']['gesamt'] == 120 + 90 + 257 and k['summen']['ki'] == 90 and k['summen']['dritter'] == 0
    assert k['summen']['geschaetzt'] == 120 + 257 and k['summen']['rekonstruiert'] == 90
    # unbekannter Umfang je EINTRAG ausgewiesen, nie als 0 h gezaehlt (A6)
    assert k['summen']['unbekannt_eintraege'] == 1
    dritter = next(e for e in daten['eintraege'] if e['herkunft'] == 'dritter')
    assert dritter['minuten'] is None and dritter['wert_cent'] is None
    # Wert nur deine Zeit, BW eindeutig
    assert k['wert']['cent'] == (120 * 4000 + 30) // 60 + (90 * 4000 + 30) // 60 + (257 * 4000 + 30) // 60
    assert daten['bewertung']['nr'] == d['bw'].nr and daten['bewertung']['pruefsumme'] == d['bw'].pruefsumme
    # Ergebnis als Sicht, Fundstellen datei vs. extern getrennt (A5)
    r = daten['ergebnisse'][0]
    assert r['nummer'] == ER.nummer(d['er']) and r['sicht']['summen']['gesamt'] == 120 and r['sicht']['teile'] == 1
    assert sorted(f['datei'] for f in r['fundstellen']) == ['extern', 'gespeichert']
    assert next(f for f in r['fundstellen'] if f['datei'] == 'extern')['sha256'] == EXTERN_SHA
    assert k['mit_ergebnis']['gesamt'] == 120 and k['mit_ergebnis']['gesamt'] + k['ohne_ergebnis']['gesamt'] == \
        k['summen']['gesamt']
    assert [v['zustand'] for v in daten['verknuepfungen']] == ['aktiv']
    # Nachweis mit Stufe damals; Anzeige mit Namen von damals
    e1 = next(e for e in daten['eintraege'] if e['nummer'] == EL.nummer(d['e1']))
    assert e1['nachweise'][0]['stufe'] == 'intern' and e1['nachweise'][0]['sha256']
    assert 'Werkstatt Beispiel' in JS.anzeige_von(js)['personen'].values()
    assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == []


def test_folgestand_veraenderung_und_frueherer_stand_unveraendert(rt):
    d = _jahr_2025(rt)
    s1 = _einfrieren(rt)
    s1_text, s1_summe = s1.schnappschuss, s1.pruefsumme
    assert 'nichts geändert' in _fehler(JS.einfrieren, rt, 2025, 'kein Anlass', 'test')
    # Aenderungen nach Stand 1: Nachweis nachgereicht, Stufe geaendert, neuer Eintrag 2025, Storno, Widerruf, neue BW
    _nachweis(d['e2'], inhalt=PDF + b'nachgereicht', name='log.pdf', nachgereicht=True)
    n = ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first()
    EL.stufe_aendern(n, 'vertraulich', 'enthält Kundendaten', 'test')
    db.session.commit()
    neu = _fest(_entwurf(rt, von=date(2025, 9, 1), bis=date(2025, 9, 1), minuten=60, taetigkeit='Nachtrag 2025'))[0]
    EL.stornieren(d['e2'], 'doppelt erfasst', 'test')
    db.session.commit()
    _bw(rt, cent=4500, ab=date(2025, 6, 1), grund='Satz ab Juni')
    assert 'braucht einen Grund' in _fehler(JS.einfrieren, rt, 2025, '', 'test')
    s2 = _einfrieren(rt, grund='Nachtrag + Korrektur EL-2025')
    assert (s2.nr, s2.kette_nr, s2.vorgaenger_id) == (2, 2, s1.id)
    v = JS.veraenderung_von(s2)
    assert v['hinzu'] == [EL.nummer(neu)] and v['weg'] == [EL.nummer(d['e2'])]
    assert v['umgestuft'] == [{'nummer': EL.nummer(d['e1']), 'alt': 'intern', 'neu': 'vertraulich',
                               'erfassungsart': 'geschaetzt'}]
    assert v['je_erfassungsart']['rekonstruiert']['weg'] == [EL.nummer(d['e2'])]
    assert v['minuten']['gesamt'] == 60 - 90 and v['bw'] == [d['bw'].nr, d['bw'].nr + 1] and v['anzahl'] == 4
    # Stand 1 unveraendert (Text + Pruefsumme), beide pruefbar
    db.session.expire_all()
    s1 = db.session.get(ElJahresstand, s1.id)
    assert (s1.schnappschuss, s1.pruefsumme) == (s1_text, s1_summe)
    assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == []
    # Stand 1 zeigt weiterhin den damaligen Zustand (e2 aktiv, Stufe intern) -- trotz heutigem Storno/Umstufung
    alt = JS.daten(s1)
    assert EL.nummer(d['e2']) in {e['nummer'] for e in alt['eintraege']}
    assert next(e for e in alt['eintraege'] if e['nummer'] == EL.nummer(d['e1']))['stufe'] == 'intern'


def test_verknuepfung_widerruf_und_ergebnis_vorgang_im_folgestand(rt):
    from omn import eigenleistung_verknuepfung as VK
    d = _jahr_2025(rt)
    _einfrieren(rt)
    VK.widerrufen(d['e1'], d['er'], 'gehört doch nicht dazu', 'test')
    ER.lizenz_aendern(d['er'], 'MIT', None, date(2025, 7, 1), 'Lizenz gewechselt', 'test')
    er2 = _er_fest(_ergebnis(rt, datum=date(2025, 8, 1), version='Rev 3'))
    _verknuepfen(d['e4'], er2)
    db.session.commit()
    s2 = _einfrieren(rt, grund='Verknüpfungen bereinigt')
    v = JS.veraenderung_von(s2)
    assert v['verknuepfungen_weg'] == [[EL.nummer(d['e1']), ER.nummer(d['er'])]]
    assert v['verknuepfungen_neu'] == [[EL.nummer(d['e4']), ER.nummer(er2)]]
    assert v['ergebnisse_geaendert'] == [ER.nummer(d['er'])] and v['ergebnisse_neu'] == [ER.nummer(er2)]
    r = JS.ergebnis_im_stand(JS.daten(s2), ER.nummer(d['er']))
    assert r['lizenz'] == 'MIT' and r['sicht']['teile'] == 0
    assert JS.rekonstruktion_pruefen(rt) == []


def test_vorgang_gueltig_erst_im_folgejahr_zaehlt_nicht(rt):
    """Angaben eines Ergebnisses = Stand zum 31.12. des Jahres (wie bis Glied y bekannt)."""
    d = _jahr_2025(rt)
    ER.lizenz_aendern(d['er'], 'MIT', None, date(2026, 2, 1), 'ab 2026 MIT', 'test')
    db.session.commit()
    js = _einfrieren(rt)
    assert JS.ergebnis_im_stand(JS.daten(js), ER.nummer(d['er']))['lizenz'] == 'CERN-OHL-S-2.0'


def test_trigger_jahresstand_anker_versand(rt):
    _jahr_2025(rt)
    js = _einfrieren(rt)
    a = EA.anker_speichern(rt)
    EA.versand_vermerken(a)
    db.session.commit()
    for tabelle in ('el_jahresstand', 'el_anker', 'el_anker_versand'):
        for sql in (f"UPDATE {tabelle} SET id = id", f"DELETE FROM {tabelle}"):
            with pytest.raises(DBAPIError, match='unveraenderbar'):
                db.session.execute(text(sql))
                db.session.flush()
            db.session.rollback()
    assert db.session.get(ElJahresstand, js.id) is not None


def test_manipulierter_stand_wird_rot(rt):
    _jahr_2025(rt)
    _einfrieren(rt)
    # (1) Schnappschuss geaendert an Trigger vorbei -> SHA + Pruefsumme rot
    _ohne_schutz('el_jahresstand', 'el_jahresstand_schutz',
                 "UPDATE el_jahresstand SET schnappschuss = REPLACE(schnappschuss, 'Schaltplan Rev 2', "
                 "'Schaltplan Rev 9')")
    db.session.expire_all()
    assert any('Schnappschuss wurde verändert' in f for f in JS.kette_pruefen(rt))
    assert any('passt nicht zur Rekonstruktion' in f for f in JS.rekonstruktion_pruefen(rt))


def test_gefaelschter_stand_mit_neu_gerechneter_kette_wird_rot(rt):
    """Gegenprobe: wer Schnappschuss, SHA und Kettenpruefsumme konsistent neu rechnet, faellt an der Rekonstruktion
    aus den unveraenderbaren Vorgaengen auf."""
    _jahr_2025(rt)
    js = _einfrieren(rt)
    snap = json.loads(js.schnappschuss)
    snap['daten']['kennzahlen']['summen']['gesamt'] += 600                         # 10 h mehr
    text_neu = JS.kanonisch(snap)
    js.schnappschuss, js.schnappschuss_sha = text_neu, JS.sha(text_neu)
    neu_summe = JS.stand_pruefsumme(js, None)
    db.session.rollback()
    _ohne_schutz('el_jahresstand', 'el_jahresstand_schutz',
                 'UPDATE el_jahresstand SET schnappschuss = :t, schnappschuss_sha = :s, pruefsumme = :p',
                 t=text_neu, s=JS.sha(text_neu), p=neu_summe)
    db.session.expire_all()
    assert JS.kette_pruefen(rt) == []                                               # Kette allein merkt es nicht
    assert any('passt nicht zur Rekonstruktion' in f for f in JS.rekonstruktion_pruefen(rt))
    assert any('Prüfsumme' in f or 'passt nicht' in f for f in
               [*EA.anker_pruefen(rt), *JS.rekonstruktion_pruefen(rt)])


def test_hinweise_aenderung_seit_stand(rt):
    d = _jahr_2025(rt)
    assert any('2025: noch kein Jahresstand' in h for h in JS.hinweise(rt))
    _einfrieren(rt)
    assert JS.hinweise(rt) == []
    _nachweis(d['e2'], inhalt=PDF + b'x', name='nach.pdf', nachgereicht=True)
    assert JS.hinweise(rt) == ['2025: 1 Änderung(en) seit 2025 · Stand 1, noch nicht eingefroren.']


# --------------------------------------------------------------------------------------------------------------
# Kettenanker
# --------------------------------------------------------------------------------------------------------------

def test_anker_nur_mit_daten_und_einmal_je_tag(rt):
    assert EA.anker_speichern(rt) is None                                          # noch keine Eigenleistung
    _jahr_2025(rt)
    a = EA.anker_speichern(rt)
    assert a is not None and EA.anker_speichern(rt) is None and ElAnker.query.count() == 1
    assert (a.eintrag_nr, a.bw_nr, a.stand_nr, a.nachweis_anzahl) == (5, 1, 0, 0)
    assert a.ergebnis_pruefsumme == ER.kette(rt)[-1].pruefsumme and EA.anker_pruefen(rt) == []


@pytest.mark.parametrize('was', ['eintrag', 'ergebnis', 'bw', 'stand', 'nachweis', 'stufe'])
def test_gegenprobe_anker_abweichung_rot(rt, was):
    """A2/A4/A8: jede der vier Ketten und beide Listen -- eine Veraenderung nach dem Anker wird rot."""
    d = _jahr_2025(rt)
    _einfrieren(rt)
    _nachweis(d['e2'], inhalt=PDF + b'n', name='nach.pdf', nachgereicht=True)
    EL.stufe_aendern(ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first(), 'oeffentlich', 'veröffentlicht', 'test')
    db.session.commit()
    EA.anker_speichern(rt)
    assert EA.anker_pruefen(rt) == []
    nachgereicht = ElNachweis.query.filter_by(nachgereicht=True).first()
    vorgang = ElStufeVorgang.query.first()
    sql = {'eintrag': ('el_eintrag', 'el_eintrag_fest_schutz', "UPDATE el_eintrag SET pruefsumme = 'x' WHERE kette_nr = 5"),
           'ergebnis': ('el_ergebnis_kette', 'el_ergebnis_kette_schutz',
                        f"UPDATE el_ergebnis_kette SET pruefsumme = 'x' WHERE kette_nr = {len(ER.kette(rt))}"),
           'bw': ('el_bewertung', 'el_bewertung_schutz', "UPDATE el_bewertung SET pruefsumme = 'x'"),
           'stand': ('el_jahresstand', 'el_jahresstand_schutz', "UPDATE el_jahresstand SET pruefsumme = 'x'"),
           'nachweis': ('el_nachweis', 'el_nachweis_fest_schutz',
                        f"UPDATE el_nachweis SET eintrag_id = {d['e1'].id} WHERE id = {nachgereicht.id}"),
           'stufe': ('el_stufe_vorgang', 'el_stufe_vorgang_schutz',
                     f"UPDATE el_stufe_vorgang SET stufe = 'intern' WHERE id = {vorgang.id}")}[was]
    _ohne_schutz(*sql)
    db.session.expire_all()
    fehler = EA.anker_pruefen(rt)
    erwartet = {'eintrag': 'Eintragskette', 'ergebnis': 'Ergebnis-Kette', 'bw': 'Bewertungsversionen',
                'stand': 'Jahresstände', 'nachweis': 'nachgereichte Nachweise', 'stufe': 'Stufen-Vorgänge'}[was]
    # seit EL3c1 erkennt die Mappen-Wurzel Inhaltsaenderungen am Baustein zusaetzlich (Nachweis-Zuordnung, Stufe);
    # die EL3a-Meldung bleibt genau einmal da
    alt = [f for f in fehler if not f.startswith('Blatt ') and 'Mappen-Wurzel' not in f]
    assert len(alt) == 1 and erwartet in alt[0], fehler
    if was in ('nachweis', 'stufe'):
        assert any('Mappen-Wurzel passt nicht mehr' in f for f in fehler), fehler
    else:
        assert alt == fehler, fehler      # nur die Ketten-Pruefsumme veraendert, kein Blattinhalt
    punkte = {t: z for g, _, p in EL.pruefung(rt) if g == 'Jahresstände und Kettenanker' for t, z, _ in p}
    assert punkte[EA.INTERN_TITEL] == 'fehler'   # Titel seit EL3c1 inkl. Mappen-Wurzeln


def test_spaetere_daten_lassen_alte_anker_gueltig(rt, monkeypatch):
    d = _jahr_2025(rt)
    EA.anker_speichern(rt, date(2026, 12, 1))
    _nachweis(d['e2'], inhalt=PDF + b'y', name='y.pdf', nachgereicht=True)
    EL.stufe_aendern(ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first(), 'oeffentlich', 'veröffentlicht', 'test')
    db.session.commit()
    _fest(_entwurf(rt, von=date(2026, 11, 2), bis=date(2026, 11, 2)))
    _einfrieren(rt)
    EA.anker_speichern(rt, date(2026, 12, 2))
    assert ElAnker.query.count() == 2 and EA.anker_pruefen(rt) == []


def test_taeglich_eine_wochenmail_fuer_beide_bereiche(rt, monkeypatch):
    from omn import zahlungseingang as Z
    _jahr_2025(rt)
    with mail.record_messages() as post:
        zahlen = Z.taeglich()
    assert zahlen['el_anker'] is True and zahlen['anker'] is False and zahlen['anker_mail'] is True
    m = [x for x in post if 'Kettenanker' in x.subject]
    assert len(m) == 1 and m[0].subject.startswith('Kettenanker Eigenleistung')
    a = ElAnker.query.one()
    assert a.eintrag_pruefsumme in m[0].body and a.nachweis_liste in m[0].body
    assert ElAnkerVersand.query.count() == 1 and EA.zuletzt_versendet(rt)[0].id == a.id
    with mail.record_messages() as post:
        zahlen = Z.taeglich()
    assert zahlen['el_anker'] is False and zahlen['anker_mail'] is False and not post


def test_fehler_im_eigenleistungs_anker_stoppt_finanzen_nicht(rt, monkeypatch):
    from omn import zahlungseingang as Z

    def kaputt(*a, **k):
        raise RuntimeError('Testfehler')
    monkeypatch.setattr(EA, 'anker_speichern', kaputt)
    zahlen = Z.taeglich()
    assert zahlen['el_anker'] == 'Fehler: Testfehler' and 'pruefung' in zahlen and 'anker_mail' in zahlen


def test_anker_ausgabe_fuer_mcc(rt, app):
    _jahr_2025(rt)
    EA.anker_speichern(rt)
    antwort = app.test_cli_runner().invoke(args=['anker-ausgeben'])
    daten = json.loads(antwort.output)
    a = daten['eigenleistung'][rt.kurz][0]
    assert a['eintrag_nr'] == 5 and daten['finanzen'][rt.kurz] == []
    assert daten['pruefung'] == {'finanzen': [], 'eigenleistung': []}


# --------------------------------------------------------------------------------------------------------------
# Wiederherstellungstest (A1, A4, A5)
# --------------------------------------------------------------------------------------------------------------

def _kopie(app, ziel):
    shutil.copytree(os.path.join(app.instance_path, 'eigenleistung'), ziel)
    for wurzel, _, dateien in os.walk(ziel):
        for d in dateien:
            os.chmod(os.path.join(wurzel, d), stat.S_IWRITE | stat.S_IREAD)
    return ziel


def _restore_daten(rt, monkeypatch):
    d = _jahr_2025(rt)
    _nachweis(d['e2'], inhalt=PDF + b'z', name='z.pdf', nachgereicht=True)
    _einfrieren(rt)
    from omn import zahlungseingang as Z
    monkeypatch.setattr(Z, '_admin_mail_direkt', lambda *x, **k: None)
    Z.taeglich()
    return d


def test_wiederherstellung_ok_und_gegenproben(rt, monkeypatch, app, tmp_path):
    _restore_daten(rt, monkeypatch)
    kenn = W.kennzahlen_schreiben(str(tmp_path / 'k.json'))
    k = kenn['eigenleistung']['rechtstraeger'][rt.kurz]
    assert (k['eintrag_nr'], k['bw_nr'], k['stand_nr'], k['nachweis_anzahl']) == (5, 1, 1, 1)
    assert k['staende'] == {'2025/1': ElJahresstand.query.one().pruefsumme} and k['anker_versendet']
    assert len(kenn['eigenleistung']['dateien']) == 3 and len(kenn['eigenleistung']['extern']) == 1
    wurzel = _kopie(app, str(tmp_path / 'el'))
    e = W.pruefen(kenn, None, el_wurzel=wurzel)
    el = e['eigenleistung']
    assert e['ok'] and el['ok'], e['fehler']
    assert el['zahlen']['nachweisdateien_ok'] == 2 and el['zahlen']['fundstellendateien_ok'] == 1
    assert el['zahlen']['extern_nur_pruefsumme'] == 1                                # A5: gezaehlt, kein Fehler
    assert any('externe Fundstelle' in h and 'nicht geprüft' in h for h in el['hinweise'])

    def fehler(kenn_neu, w=wurzel):
        return W.pruefen(kenn_neu, None, el_wurzel=w)['fehler']

    def mit(**aenderung):
        k2 = json.loads(json.dumps(kenn))
        k2['eigenleistung']['rechtstraeger'][rt.kurz].update(aenderung)
        return k2
    assert any('Eintragskette: Ende Nr. 5' in f for f in fehler(mit(eintrag_pruefsumme='0' * 64)))
    assert any('Ergebnis-Kette' in f for f in fehler(mit(ergebnis_pruefsumme='0' * 64)))
    assert any('Bewertungsversionen' in f for f in fehler(mit(bw_pruefsumme='0' * 64)))
    assert any('Jahresstand 2025 · Stand 1' in f for f in fehler(mit(staende={'2025/1': '0' * 64})))
    assert any('Nachgereichte Nachweise' in f for f in fehler(mit(nachweis_liste='0' * 64)))
    assert any('Stufen-Vorgänge' in f for f in fehler(mit(stufe_anzahl=3)))
    assert any('Zuletzt per Mail versandter Anker' in f
               for f in fehler(mit(anker_versendet={**k['anker_versendet'], 'eintrag_pruefsumme': '1' * 64})))
    # Dateien: fehlt / veraendert / Ordner nicht angegeben
    n = ElNachweis.query.filter_by(art='datei').order_by(ElNachweis.id).first()
    os.remove(os.path.join(wurzel, n.pfad))
    assert any(f'Nachweis {n.id}' in f and 'Datei fehlt' in f for f in fehler(kenn))
    w2 = _kopie(app, str(tmp_path / 'el2'))
    fs = ER.fundstellen(ER.feste(rt)[0])
    datei = next(f for f in fs if f.art == 'datei')
    with open(os.path.join(w2, datei.pfad), 'ab') as f:
        f.write(b'!')
    assert any(f'Fundstelle {datei.id}' in f and 'andere Prüfsumme' in f for f in fehler(kenn, w2))
    assert any('nicht angegeben' in f for f in fehler(kenn, None))
    # Kennzahl-Datei ohne Abschnitt (alte Sicherung) -> nur Hinweis
    alt = json.loads(json.dumps(kenn))
    alt.pop('eigenleistung')
    w3 = _kopie(app, str(tmp_path / 'el3'))
    e = W.pruefen(alt, None, el_wurzel=w3)
    assert e['ok'] and any('ohne Abschnitt Eigenleistung' in h for h in e['hinweise'])


def test_wiederherstellung_erkennt_manipulierte_daten(rt, monkeypatch, app, tmp_path):
    """Wiederhergestellte DB beschaedigt (an den Triggern vorbei): Eintrag, Jahresstand, Fundstelle -> rot."""
    _restore_daten(rt, monkeypatch)
    kenn = W.kennzahlen()
    wurzel = _kopie(app, str(tmp_path / 'el'))
    _ohne_schutz('el_jahresstand', 'el_jahresstand_schutz',
                 "UPDATE el_jahresstand SET schnappschuss = REPLACE(schnappschuss, 'Schaltplan', 'Schaltplxn')")
    db.session.expire_all()
    f = W.pruefen(kenn, None, el_wurzel=wurzel)['fehler']
    assert any('Eigenleistung' in x and 'Schnappschuss' in x for x in f)


@pytest.mark.skipif(bool((os.getenv('DATABASE_URL') or '').strip()), reason='Ende-zu-Ende mit SQLite-Kopie')
def test_werkzeug_ende_zu_ende_mit_eigenleistung(rt, monkeypatch, app, tmp_path):
    """tools/buchhaltung_wiederherstellen_pruefen.py als eigener Prozess gegen eine KOPIE der DB + Kopie des
    Eigenleistungs-Ordners: Exit 0; fehlt eine Nachweisdatei in der Sicherung -> Exit 1 mit klarer Meldung."""
    import sqlite3
    import subprocess
    import sys
    from pathlib import Path
    _restore_daten(rt, monkeypatch)
    kenn = tmp_path / 'k.json'
    W.kennzahlen_schreiben(str(kenn))
    db.session.commit()
    kopie = tmp_path / 'wieder.db'
    quelle = sqlite3.connect(app.config['SQLALCHEMY_DATABASE_URI'].removeprefix('sqlite:///'))
    ziel = sqlite3.connect(kopie)
    quelle.backup(ziel)
    quelle.close()
    ziel.close()
    wurzel = _kopie(app, str(tmp_path / 'el'))
    os.makedirs(tmp_path / 'belege')
    ergebnis = tmp_path / 'ergebnis.json'
    root = Path(__file__).resolve().parent.parent

    def laufen():
        return subprocess.run([sys.executable, str(root / 'tools' / 'buchhaltung_wiederherstellen_pruefen.py'),
                               '--db', f'sqlite:///{kopie.as_posix()}', '--belege', str(tmp_path / 'belege'),
                               '--kennzahlen', str(kenn), '--eigenleistung', wurzel, '--ergebnis', str(ergebnis)],
                              capture_output=True, text=True, encoding='utf-8', cwd=str(tmp_path), timeout=120,
                              env={**os.environ, 'SECRET_KEY': 'x' * 32})
    r = laufen()
    assert r.returncode == 0, r.stdout + r.stderr
    e = json.loads(ergebnis.read_text(encoding='utf-8'))
    assert e['ok'] and e['eigenleistung']['zahlen']['nachweisdateien_ok'] == 2 and 'Eigenleistung: ok' in r.stdout
    n = ElNachweis.query.filter_by(nachgereicht=True).one()
    os.remove(os.path.join(wurzel, n.pfad))
    r = laufen()
    assert r.returncode == 1 and f'Nachweis {n.id}' in r.stdout and 'Datei fehlt' in r.stdout


def test_pruefseite_zeigt_wiederherstellung_eigenleistung(rt, app):
    _jahr_2025(rt)
    pfad = os.path.join(app.instance_path, W.ERGEBNIS_DATEI)
    with open(pfad, 'w', encoding='utf-8') as f:
        json.dump({'ok': False, 'fehler': ['Eigenleistung: X'], 'hinweise': [], 'zeitpunkt': '2026-12-08T03:30:00',
                   'eigenleistung': {'ok': False, 'fehler': ['Nachweis 1 „a.pdf“: Datei fehlt in der Sicherung.'],
                                     'hinweise': [], 'zahlen': {}}}, f)
    punkte = {t: (z, m) for g, _, p in EL.pruefung(rt) if g == 'Jahresstände und Kettenanker' for t, z, m in p}
    z, m = next(v for t, v in punkte.items() if t.startswith('Wiederherstellungstest vom 2026-12-08'))
    assert z == 'fehler' and 'Datei fehlt' in m[0]


# --------------------------------------------------------------------------------------------------------------
# Oberflaeche
# --------------------------------------------------------------------------------------------------------------

def test_admin_jahresstaende_ablauf(rt, client, superadmin):
    d = _jahr_2025(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get('/admin/eigenleistung/jahresstaende').get_data(as_text=True)
    assert 'Jahresstände' in seite and 'noch nicht eingefroren' in seite and EL.HINWEIS in seite
    vorschau = client.get('/admin/eigenleistung/jahresstand/2025/vorschau').get_data(as_text=True)
    assert 'Stand 1' in vorschau and 'Umfang unbekannt' in vorschau
    assert client.get('/admin/eigenleistung/jahresstand/2026/vorschau').status_code == 200   # zeigt den Grund
    antwort = client.post('/admin/eigenleistung/jahresstand/2025/einfrieren', data={'grund': ''})
    assert antwort.status_code == 302
    js = ElJahresstand.query.one()
    assert AdminAudit.query.filter_by(aktion='eigenleistung_jahresstand').count() == 1
    seite = client.get(f'/admin/eigenleistung/jahresstand/{js.id}').get_data(as_text=True)
    assert 'Stand 1' in seite and js.pruefsumme in seite and 'nur Prüfsumme' in seite
    # Folgestand ohne Aenderung -> abgelehnt, mit Aenderung + Grund -> Stand 2
    antwort = client.post('/admin/eigenleistung/jahresstand/2025/einfrieren', data={'grund': 'Nachtrag'},
                          follow_redirects=True)
    assert 'nichts geändert' in antwort.get_data(as_text=True) and ElJahresstand.query.count() == 1
    _nachweis(d['e2'], inhalt=PDF + b'q', name='q.pdf', nachgereicht=True)
    seite = client.get('/admin/eigenleistung/jahresstaende').get_data(as_text=True)
    assert '1 Änderung' in seite
    client.post('/admin/eigenleistung/jahresstand/2025/einfrieren', data={'grund': 'Nachweis nachgereicht'})
    assert ElJahresstand.query.count() == 2
    seite = client.get(f'/admin/eigenleistung/jahresstand/{ElJahresstand.query.filter_by(nr=2).one().id}')
    assert 'Veränderung zu Stand 1' in seite.get_data(as_text=True)
    assert client.get('/admin/eigenleistung/jahresstand/999').status_code == 404
    assert client.get('/admin/eigenleistung/pruefung').status_code == 200


def test_einfrieren_nur_superadmin_und_post(rt, client, editor):
    _jahr_2025(rt)
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    assert client.post('/admin/eigenleistung/jahresstand/2025/einfrieren', data={}).status_code in (302, 403)
    assert ElJahresstand.query.count() == 0


# --------------------------------------------------------------------------------------------------------------
# Pflichttest: Finanzen und alle bisherigen Eigenleistungsdaten byte-gleich
# --------------------------------------------------------------------------------------------------------------

def test_pflicht_jahresstaende_und_anker_lassen_finanzen_und_el_daten_byte_gleich(app, client, superadmin,
                                                                                monkeypatch):
    from test_buchhaltung_b3a import _alle, _jahr_2026
    from test_eigenleistung_el1b import _finanzstand, _viel_eigenleistung

    from omn import jahresabschluss as J
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(2027, 1, 20))
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    rt = B.rechtstraeger()
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    _jahr_2026(rt, monkeypatch)
    _alle(rt, date(2026, 12, 31))
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: date(2027, 1, 20))
    J.abschliessen(rt, 2026, 'test')
    db.session.commit()
    EL.grunddaten_sicherstellen(rt, 'test')
    EL.projektbeginn_setzen(rt, date(2025, 1, 1), 'test')
    db.session.commit()
    _viel_eigenleistung(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    neue = ('el_jahresstand', 'el_anker', 'el_anker_versand', 'el_blatt')   # el_blatt: Stufe EL3c1

    def stand():
        erg = _finanzstand(client, rt)
        for t in db.metadata.sorted_tables:
            if t.name.startswith('el_') and t.name not in neue:
                zeilen = db.session.execute(t.select().order_by(*t.primary_key.columns)).all()
                erg[f'tabelle_{t.name}'] = repr([tuple(z) for z in zeilen])
        erg['el_kette'] = repr(EL.kette_pruefen(rt))
        erg['er_kette'] = repr(ER.kette_pruefen(rt))
        erg['bw_kette'] = repr(BW.bw_kette_pruefen(rt))
        for bw in BW.bewertungen(rt):
            erg[f'seit_bw{bw.nr}'] = repr(BW.seit_projektbeginn(rt, bw))
        return erg

    vorher = stand()
    for jahr in (2025, 2026):
        JS.einfrieren(rt, jahr, None, 'test')
    db.session.commit()
    EA.anker_speichern(rt)
    from omn import zahlungseingang as Z
    monkeypatch.setattr(Z, '_admin_mail_direkt', lambda *x, **k: None)
    Z.kettenanker_mailen(rt)
    for pfad in ('/admin/eigenleistung/jahresstaende', '/admin/eigenleistung/pruefung'):
        assert client.get(pfad).status_code == 200
    js = ElJahresstand.query.order_by(ElJahresstand.id).first()
    assert client.get(f'/admin/eigenleistung/jahresstand/{js.id}').status_code == 200
    nachher = stand()
    assert nachher.keys() == vorher.keys()
    for schluessel in vorher:
        assert nachher[schluessel] == vorher[schluessel], schluessel
    assert ElJahresstand.query.count() == 2 and JS.rekonstruktion_pruefen(rt) == []


def test_kein_eintrag_in_einer_finanztabelle(rt):
    """Statisch: die neuen Module schreiben nie in Finanztabellen (nur lesen/sperren)."""
    import inspect
    for modul in (JS, EA, EW):
        quelle = inspect.getsource(modul)
        for verboten in ('Buchung(', 'Beleg(', 'FinAbgleich(', 'FinJahresabschluss(', 'FinKettenanker('):
            assert verboten not in quelle, (modul.__name__, verboten)
    assert ElEintrag  # genutzt


_ = (io, AdminAudit)


# --------------------------------------------------------------------------------------------------------------
# Nachtrag nach Robbys Durchsicht (07.12.2026), Punkte 1-6
# --------------------------------------------------------------------------------------------------------------

def _uhr(monkeypatch, start=HEUTE):
    tag = {'d': start}
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: tag['d'])
    return tag


def _zwischen(rt, jahr=2026, grund=None):
    js = JS.einfrieren(rt, jahr, grund, 'test', 'zwischenstand')
    db.session.commit()
    return js


def test_punkt1_zwischenstaende_getrennt_nummeriert_ohne_doppelzaehlung(rt, monkeypatch):
    """Punkt 1: Zwischenstaende nur im laufenden Jahr, eigene Nummern + Vorgaenger-Kette, klar beschriftet; Stand 1
    bleibt nach dem Jahreswechsel Stand 1 (kein Vorgaenger, keine Veraenderung), nichts wird addiert."""
    tag = _uhr(monkeypatch)
    _fest(_entwurf(rt, von=date(2025, 3, 10), bis=date(2025, 3, 10), minuten=30, taetigkeit='Vorjahr'))
    s2025 = _einfrieren(rt, 2025)                                           # abgelaufenes Jahr MIT Daten + Stand 1
    _fest(_entwurf(rt))                                                     # 12.03.2026, 2 h
    _er_fest(_ergebnis(rt))                                                 # Ergebnis 20.11.2026
    assert 'erst ab dem 01.01.2027' in _fehler(JS.einfrieren, rt, 2026, None, 'test')
    z1 = _zwischen(rt, grund='Förderantrag')
    assert (z1.art, z1.nr, z1.stichtag, z1.vorgaenger_id, z1.veraenderung) == ('zwischenstand', 1, HEUTE, None, None)
    assert JS.stand_text(z1) == '2026 · Zwischenstand 1 (Stand 06.12.2026)'
    assert (JS.daten(z1)['art'], JS.daten(z1)['stichtag']) == ('zwischenstand', '2026-12-06')
    assert 'nichts geändert' in _fehler(JS.einfrieren, rt, 2026, None, 'test', 'zwischenstand')
    assert 'nur im laufenden Jahr' in _fehler(JS.einfrieren, rt, 2025, None, 'test', 'zwischenstand')
    assert 'nur im laufenden Jahr' in _fehler(JS.einfrieren, rt, 2027, None, 'test', 'zwischenstand')
    assert 'Unbekannte Art' in _fehler(JS.einfrieren, rt, 2026, None, 'test', 'quatsch')
    assert JS.hinweise(rt) == []                    # laufendes Jahr: kein „noch nicht eingefroren“, Z zaehlt nicht

    tag['d'] = date(2026, 12, 10)
    _fest(_entwurf(rt, von=date(2026, 12, 8), bis=date(2026, 12, 8), minuten=60, taetigkeit='Nachtrag Dezember'))
    z2 = _zwischen(rt)
    assert (z2.nr, z2.vorgaenger_id, z2.stichtag, z2.grund) == (2, z1.id, date(2026, 12, 10), None)
    assert JS.veraenderung_von(z2)['minuten']['gesamt'] == 60
    assert JS.stand_text(z2) == '2026 · Zwischenstand 2 (Stand 10.12.2026)'
    assert JS.veraenderung_von(z2)['ergebnisse_geaendert'] == []
    tag['d'] = date(2026, 12, 11)                   # anderer Tag, sonst nichts geaendert -> kein Zwischenstand 3
    assert 'nichts geändert' in _fehler(JS.einfrieren, rt, 2026, None, 'test', 'zwischenstand')

    # Jahreswechsel: kein Zwischenstand mehr, Stand 1 ist Stand 1 -- ohne Vorgaenger und ohne Veraenderung
    tag['d'] = date(2027, 1, 2)
    assert 'nur im laufenden Jahr' in _fehler(JS.einfrieren, rt, 2026, None, 'test', 'zwischenstand')
    assert '2026: noch kein Jahresstand eingefroren.' in JS.hinweise(rt)      # Zwischenstaende ersetzen ihn nicht
    s1 = _einfrieren(rt, 2026)
    assert (s1.art, s1.nr, s1.vorgaenger_id, s1.veraenderung) == ('jahresstand', 1, None, None)
    assert (s1.stichtag, s1.kette_nr, JS.stand_text(s1)) == (date(2026, 12, 31), 4, '2026 · Stand 1')
    assert 'nichts geändert' in _fehler(JS.einfrieren, rt, 2026, 'noch einmal', 'test')

    # keine Doppelzaehlung: die Jahreszahl kommt genau einmal aus den Eintraegen, Zwischenstaende stehen daneben
    z = next(j for j in JS.jahre_uebersicht(rt) if j['jahr'] == 2026)
    assert z['neuester'].id == s1.id and [s.id for s in z['staende']] == [s1.id]
    assert [s.id for s in z['zwischenstaende']] == [z1.id, z2.id] and not z['zwischenstand_moeglich']
    assert JS.daten(s1)['kennzahlen']['summen']['gesamt'] == 180 == z['jetzt']['kennzahlen']['summen']['gesamt']
    assert z['aenderungen']['anzahl'] == 0 and JS.hinweise(rt) == []
    assert [JS.schluessel(s) for s in JS.staende(rt)] == ['2025/1', '2026/Z1', '2026/Z2', '2026/1']
    assert JS.letzter_stand(rt, 2025).id == s2025.id and JS.staende(rt, 2025, 'zwischenstand') == []
    assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == []


def test_punkt1_gegenprobe_zwischenstand_als_jahresstand_ausgegeben_rot(rt):
    """Ein Zwischenstand, der an den Triggern vorbei zum Jahresstand umetikettiert wird, faellt auf."""
    _fest(_entwurf(rt))
    _zwischen(rt)
    assert JS.kette_pruefen(rt) == []
    _ohne_schutz('el_jahresstand', 'el_jahresstand_schutz', "UPDATE el_jahresstand SET art = 'jahresstand'")
    db.session.expire_all()
    fehler = JS.kette_pruefen(rt)
    assert any('Prüfsumme stimmt nicht' in f for f in fehler) and any('nicht der 31.12.' in f for f in fehler)


def test_punkt1_admin_zwischenstand(rt, client, superadmin):
    _fest(_entwurf(rt))
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get('/admin/eigenleistung/jahresstaende').get_data(as_text=True)
    assert 'Zwischenstand vorbereiten' in seite and 'zählen aber nie als Jahresstand' in seite
    v = client.get('/admin/eigenleistung/jahresstand/2026/vorschau?art=zwischenstand').get_data(as_text=True)
    assert 'Zwischenstand – kein Jahresstand' in v and '2026 · Zwischenstand 1 (Stand 06.12.2026)' in v
    assert 'Anlass (freiwillig)' in v and 'name="art" value="zwischenstand"' in v
    assert client.get('/admin/eigenleistung/jahresstand/2026/vorschau?art=quatsch').status_code == 404
    assert client.post('/admin/eigenleistung/jahresstand/2026/einfrieren', data={'art': 'quatsch'}).status_code == 404
    r = client.post('/admin/eigenleistung/jahresstand/2026/einfrieren', data={'art': 'zwischenstand', 'grund': ''})
    assert r.status_code == 302
    js = ElJahresstand.query.one()
    assert (js.art, js.nr, js.grund) == ('zwischenstand', 1, None)
    audit = AdminAudit.query.filter_by(aktion='eigenleistung_jahresstand').one()
    assert 'Zwischenstand 1' in audit.ziel
    seite = client.get(f'/admin/eigenleistung/jahresstand/{js.id}').get_data(as_text=True)
    assert 'Zwischenstand – kein Jahresstand' in seite and 'Stichtag 06.12.2026' in seite
    seite = client.get('/admin/eigenleistung/jahresstaende').get_data(as_text=True)
    assert '>Z1</a>' in seite
    # Stand 1 fuer 2026 bleibt im laufenden Jahr gesperrt -- auch ueber die Oberflaeche
    r = client.post('/admin/eigenleistung/jahresstand/2026/einfrieren', data={'grund': ''}, follow_redirects=True)
    assert 'erst ab dem 01.01.2027' in r.get_data(as_text=True) and ElJahresstand.query.count() == 1


def test_punkt2_spaeter_entstandenes_ergebnis_gekennzeichnet(rt, client, superadmin):
    """Punkt 2: Ein 2026 entstandenes Ergebnis, verknuepft mit Arbeit aus 2025, steht im Jahresstand 2025 -- aber mit
    'nach_stichtag' und Angaben zum Entstehungstag, nie als „zum 31.12.2025 vorhanden“."""
    e1 = _entwurf(rt, von=date(2025, 3, 10), bis=date(2025, 3, 10), minuten=120, taetigkeit='Schaltplan Rev 2')
    _fest(e1)
    alt = _er_fest(_ergebnis(rt, datum=date(2025, 6, 1), version='Rev 2'))
    neu = _er_fest(_ergebnis(rt, datum=date(2026, 2, 1), version='Rev 3'))
    _verknuepfen(e1, alt)
    _verknuepfen(e1, neu)
    js = _einfrieren(rt)
    d = JS.daten(js)
    r_alt, r_neu = JS.ergebnis_im_stand(d, ER.nummer(alt)), JS.ergebnis_im_stand(d, ER.nummer(neu))
    assert (r_alt['nach_stichtag'], r_alt['angaben_zum']) == (False, None)
    assert (r_neu['nach_stichtag'], r_neu['angaben_zum'], r_neu['datum']) == (True, '2026-02-01', '2026-02-01')
    assert r_neu['lizenz'] == 'CERN-OHL-S-2.0' and r_neu['sicht']['summen']['gesamt'] == 120
    assert JS.rekonstruktion_pruefen(rt) == [] and JS.kette_pruefen(rt) == []
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get(f'/admin/eigenleistung/jahresstand/{js.id}').get_data(as_text=True)
    assert 'Ergebnisse (Stand zum 31.12.2025)' in seite
    assert 'entstanden am 01.02.2026 – nach dem Stichtag; aufgeführt wegen verknüpfter Arbeit aus 2025' in seite
    assert 'erst nach dem 31.12.2025 entstanden' in seite
    assert seite.count('◇ entstanden am') == 1                              # das 2025er Ergebnis nicht


def test_punkt3_einfrieren_ohne_bewertung_spaeter_folgestand(rt, client, superadmin):
    """Punkt 3: Einfrieren ohne Bewertungsversion ist ausdruecklich moeglich; die Bewertung kommt spaeter ueber einen
    Folgestand, Stand 1 bleibt dabei unveraendert."""
    _fest(_entwurf(rt, von=date(2025, 3, 10), bis=date(2025, 3, 10), minuten=120))
    assert BW.aktuelle_bewertung(rt) is None
    s1 = _einfrieren(rt)
    d1 = JS.daten(s1)
    assert s1.bw_nr is None and d1['bewertung'] is None and d1['kennzahlen']['wert'] is None
    assert d1['eintraege'][0]['wert_cent'] is None and d1['positionen']['bw'] is None
    vorher = (s1.pruefsumme, s1.schnappschuss_sha, s1.schnappschuss)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get(f'/admin/eigenleistung/jahresstand/{s1.id}').get_data(as_text=True)
    assert 'noch nicht bewertet (keine Bewertungsversion)' in seite and 'ohne Bewertungsversion' in seite
    bw = _bw(rt)                                                            # 40 €/h ab 2025
    assert any('1 Änderung' in h for h in JS.hinweise(rt))
    assert 'braucht einen Grund' in _fehler(JS.einfrieren, rt, 2025, None, 'test')
    s2 = _einfrieren(rt, grund=f'Bewertung nach BW-{bw.nr}')
    v = JS.veraenderung_von(s2)
    assert v['bw'] == [None, bw.nr] and v['wert_cent'] == [None, 8000] and v['anzahl'] == 1
    assert v['hinzu'] == [] and v['weg'] == [] and v['minuten']['gesamt'] == 0
    assert JS.daten(s2)['kennzahlen']['wert']['cent'] == 8000
    db.session.expire_all()
    s1 = db.session.get(ElJahresstand, s1.id)
    assert (s1.pruefsumme, s1.schnappschuss_sha, s1.schnappschuss) == vorher and s1.bw_nr is None
    assert JS.kette_pruefen(rt) == [] and JS.rekonstruktion_pruefen(rt) == []
    seite = client.get(f'/admin/eigenleistung/jahresstand/{s2.id}').get_data(as_text=True)
    assert 'Veränderung zu Stand 1' in seite and f'BW-{bw.nr}' in seite


def test_punkt4_namensaenderung_beeintraechtigt_fruehere_staende_nicht(rt, client, superadmin, tmp_path):
    """Punkt 4: Personen- und Bereichsnamen sind Stammdaten und duerfen sich spaeter aendern. Fruehere Staende bleiben
    rekonstruierbar (Namen stehen nur in 'anzeige', nie in 'daten'), zeigen die Namen von damals, Kette + Anker +
    Wiederherstellungspruefung bleiben gruen, und die Umbenennung gilt nicht als inhaltliche Aenderung."""
    from omn.models import FinBereich
    bereich = FinBereich.query.order_by(FinBereich.id).first()
    alter_bereich = bereich.name
    werkstatt = _werkstatt(rt)
    db.session.commit()
    e1 = _entwurf(rt, von=date(2025, 3, 10), bis=date(2025, 3, 10), minuten=120, bereich_id=bereich.id)
    e3 = _entwurf(rt, person_id=werkstatt.id, herkunft='dritter', beitragsart='unentgeltlich', minuten=None,
                  von=date(2025, 5, 6), bis=date(2025, 5, 6), taetigkeit='Werkstatt lötet Prototyp',
                  bereich_id=bereich.id)
    _fest(e1, e3)
    s1 = _einfrieren(rt)
    EA.anker_speichern(rt)
    kenn = EW.kennzahlen()
    vorher = (s1.pruefsumme, s1.schnappschuss_sha, s1.schnappschuss)
    assert JS.anzeige_von(s1)['personen'][str(werkstatt.id)] == 'Werkstatt Beispiel'
    assert JS.anzeige_von(s1)['bereiche'][str(bereich.id)] == alter_bereich

    werkstatt.name = 'Werkstatt Umfirmiert GmbH'                            # zulaessige Stammdatenaenderung
    bereich.name = 'Umbenannter Bereich'
    db.session.commit()
    db.session.expire_all()

    s1 = db.session.get(ElJahresstand, s1.id)
    assert (s1.pruefsumme, s1.schnappschuss_sha, s1.schnappschuss) == vorher
    assert JS.rekonstruktion_pruefen(rt) == [] and JS.kette_pruefen(rt) == [] and EA.anker_pruefen(rt) == []
    assert EW.pruefen(kenn, None)['fehler'] == []
    assert JS.hinweise(rt) == []
    assert 'nichts geändert' in _fehler(JS.einfrieren, rt, 2025, 'Namen geändert', 'test')
    assert JS.anzeige_von(s1)['personen'][str(werkstatt.id)] == 'Werkstatt Beispiel'          # Name von damals
    assert JS.anzeige(rt, JS.daten(s1))['personen'][str(werkstatt.id)] == 'Werkstatt Umfirmiert GmbH'
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get(f'/admin/eigenleistung/jahresstand/{s1.id}').get_data(as_text=True)
    assert 'Werkstatt Beispiel' in seite and alter_bereich in seite
    assert 'Werkstatt Umfirmiert GmbH' not in seite and 'Umbenannter Bereich' not in seite


def test_punkt5_anker_taeglich_und_externe_erstverankerung(rt, monkeypatch, client, superadmin):
    """Punkt 5: ein Anker je Tag, auch ohne Aenderung. Ohne Anker ist die interne Pruefung nicht gruen; ohne
    versandten Anker heisst es „Erstverankerung ausstehend“ (gelb) -- nie „extern geprueft“."""
    tag = _uhr(monkeypatch)

    def punkte():
        return {t: (z, m) for g, _, p in EL.pruefung(rt) if g == 'Jahresstände und Kettenanker' for t, z, m in p}
    _fest(_entwurf(rt))
    p = punkte()
    assert p['Interne Prüfung der Kettenanker'][0] == 'hinweis'
    assert 'nichts zu prüfen' in p['Interne Prüfung der Kettenanker'][1][0]
    assert p['Externe Verankerung'][0] == 'hinweis' and 'Erstverankerung ausstehend' in p['Externe Verankerung'][1][0]
    a1 = EA.anker_speichern(rt)
    assert EA.anker_speichern(rt) is None                                  # einer je Tag
    tag['d'] = date(2026, 12, 7)
    a2 = EA.anker_speichern(rt)                                             # ohne jede Aenderung
    assert a1 is not None and a2 is not None and (a1.datum, a2.datum) == (HEUTE, date(2026, 12, 7))
    assert EA.ausgabe(a1) | {'datum': ''} == EA.ausgabe(a2) | {'datum': ''}
    p = punkte()
    intern = EA.INTERN_TITEL   # seit EL3c1 inkl. Mappen-Wurzeln
    assert p[intern][0] == 'ok' and p['Externe Verankerung'][0] == 'hinweis'
    assert not any(t.startswith('Externe Verankerung:') for t in p)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get('/admin/eigenleistung/jahresstaende').get_data(as_text=True)
    assert 'auch wenn sich nichts geändert hat' in seite and 'Erstverankerung ausstehend' in seite
    EA.versand_vermerken(a2)
    db.session.commit()
    p = punkte()
    titel = ('Externe Verankerung: Anker vom 07.12.2026 per Mail versandt (Abgleich mit der Ablage zeigt das MCC)')
    assert p[titel] == ('ok', [])
    assert 'Erstverankerung ausstehend' not in client.get('/admin/eigenleistung/jahresstaende').get_data(as_text=True)
    tag['d'] = date(2026, 12, 16)
    p = punkte()
    assert p['Externe Verankerung'][0] == 'hinweis' and 'älter als 8 Tage' in p['Externe Verankerung'][1][0]


def test_punkt6_wiederherstellungs_kennzeichnung_nur_fuer_gepruefte_dateien(rt, monkeypatch, app, client, superadmin,
                                                                          tmp_path):
    """Punkt 6: „im Wiederherstellungstest geprueft“ nur fuer Dateien, die im letzten Test tatsaechlich aus der
    wiederhergestellten Kopie gelesen wurden und deren SHA-256 passte."""
    _restore_daten(rt, monkeypatch)
    js = ElJahresstand.query.one()
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    url = f'/admin/eigenleistung/jahresstand/{js.id}'
    pfad = os.path.join(app.instance_path, W.ERGEBNIS_DATEI)

    def seite():
        return client.get(url).get_data(as_text=True)

    def speichern(ergebnis):
        with open(pfad, 'w', encoding='utf-8') as f:
            json.dump({**ergebnis, 'zeitpunkt': '2026-12-08T03:30:00+00:00'}, f)
    assert 'noch nicht im Wiederherstellungstest geprüft' in seite() and 'im Wiederherstellungstest vom' not in seite()
    kenn = W.kennzahlen()
    datei = next(f for f in ER.fundstellen(ER.feste(rt)[0]) if f.art == 'datei')

    # Kopie mit beschaedigter Fundstellendatei: diese Datei ist NICHT geprueft
    w1 = _kopie(app, str(tmp_path / 'el1'))
    with open(os.path.join(w1, datei.pfad), 'ab') as f:
        f.write(b'!')
    e = W.pruefen(kenn, None, el_wurzel=w1)
    assert e['eigenleistung']['geprueft']['fundstelle'] == [] and len(e['eigenleistung']['geprueft']['nachweis']) == 2
    speichern(e)
    assert 'noch nicht im Wiederherstellungstest geprüft' in seite() and 'im Wiederherstellungstest vom' not in seite()

    # Ohne Ordner: gar keine Datei geprueft
    e = W.pruefen(kenn, None, el_wurzel=None)
    assert e['eigenleistung']['geprueft'] == {'nachweis': [], 'fundstelle': []}

    # Intakte Kopie: genau die gelesenen Dateien, mit Pruefsumme
    w2 = _kopie(app, str(tmp_path / 'el2'))
    e = W.pruefen(kenn, None, el_wurzel=w2)
    assert e['ok'] and e['eigenleistung']['geprueft']['fundstelle'] == [[datei.id, datei.sha256]]
    speichern(e)
    s = seite()
    assert 'gerber_rev2.zip' in s and 'im Wiederherstellungstest vom 08.12.2026 geprüft' in s
    assert 'Messreihe.zip' in s and 'nur Prüfsumme – Datei liegt außerhalb, nicht geprüft' in s     # extern nie
    p = {t: z for g, _, pp in EL.pruefung(rt) if g == 'Jahresstände und Kettenanker' for t, z, _ in pp}
    assert p['Wiederherstellungstest vom 2026-12-08: Ketten und Jahresstände geprüft, 3 Datei(en) aus der Sicherung '
             'gelesen und mit Prüfsumme bestätigt'] == 'ok'

    # Ergebnis eines aelteren Tests ohne Liste (oder mit anderer Pruefsumme): nicht als geprueft kennzeichnen
    alt = json.loads(json.dumps(e))
    alt['eigenleistung'].pop('geprueft')
    speichern(alt)
    assert 'noch nicht im Wiederherstellungstest geprüft' in seite()
    anders = json.loads(json.dumps(e))
    anders['eigenleistung']['geprueft']['fundstelle'] = [[datei.id, '0' * 64]]
    speichern(anders)
    assert 'noch nicht im Wiederherstellungstest geprüft' in seite()
