"""Eigenleistungsdokumentation Stufe EL1b (06.12.2026). Laeuft auf SQLite und PostgreSQL.

Spezifikation V2.2 (Kontrollzentrum 03_Website_Backend/Buchhaltung/Arbeitsleistung), Abschnitte 7, 10, 16.2, 16.3:
- Satzversionen + Bewertungsversionen BW-n: nur neu anlegen (Trigger), eigene Pruefsummen-Kette;
- Wert = Eintrag x BW-n, nur deine Arbeitszeit (eigen + KI-unterstuetzt), Beitraege Dritter nie bewertet;
- eine neue Satzversion aendert keine bestehende BW;
- Monatsverlauf: „im Monat erfasst“ und „rechnerisch angenommen“ getrennt, nie zusammengezaehlt;
- Jahresuebersicht, „Seit Projektbeginn“, Vergleich, nachrichtlicher Kasten ausserhalb der Gegenueberstellung A-E;
- Pflichttest (Plan EL1b): viel Eigenleistung -> alle Finanzzahlen, Finanz-Exporte und Ketten byte-gleich.
"""
import json
import re
from datetime import date, timedelta

import pytest
from conftest import eingeloggt
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_buchhaltung_b3a import _alle, _jahr_2026
from test_eigenleistung_el1a import PDF, _art, _entwurf, _fest, _nachweis, _punkte

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_bewertung as BW
from omn import finanz_export as X
from omn import finanz_wiederherstellung as W
from omn import jahresabschluss as J
from omn import sporist
from omn.extensions import db
from omn.models import AdminAudit, ElBewertung, ElEintrag, ElStundensatz

HEUTE = date(2026, 12, 6)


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


def _satz(rt, euro, ab=date(2025, 1, 1), art=None):
    s = BW.satz_anlegen(rt, ab, euro, 'Vergleichssatz Entwicklung', 'test',
                        taetigkeitsart_id=_art(art).id if art else None)
    db.session.commit()
    return s


def _bw(rt, grund='Erste Bewertung'):
    bw = BW.bewertung_anlegen(rt, grund, 'test')
    db.session.commit()
    return bw


def _ohne_schutz(tabelle, sql):
    """Manipulation an den Triggern vorbei (Gegenprobe der BW-Kette)."""
    name = f'{tabelle}_schutz'
    if db.session.connection().dialect.name == 'postgresql':
        db.session.execute(text(f'ALTER TABLE {tabelle} DISABLE TRIGGER {name}'))
        db.session.execute(text(sql))
        db.session.execute(text(f'ALTER TABLE {tabelle} ENABLE TRIGGER {name}'))
    else:
        db.session.execute(text(f'DROP TRIGGER {name}'))
        db.session.execute(text(f'DROP TRIGGER {name}_loeschen'))
        db.session.execute(text(sql))
        from omn.eigenleistung_schutz import schutz_anlegen
        schutz_anlegen(db.session.connection())
    db.session.commit()


def _abgelehnt(sql):
    with pytest.raises(DBAPIError, match='unveraenderbar'):
        db.session.execute(text(sql))
        db.session.flush()
    db.session.rollback()


def _dritter(rt, **kw):
    p = EL.externe_person(rt, neuer_name=kw.pop('name', 'Werkstatt Beispiel'), von='test')
    return _entwurf(rt, herkunft='dritter', person_id=p.id, beitragsart='unentgeltlich', **kw)


# --------------------------------------------------------------------------------------------------------------
# Satzversionen + Bewertungsversionen
# --------------------------------------------------------------------------------------------------------------

def test_satz_eingaben_und_kein_vorgabewert(rt):
    assert BW.saetze(rt) == [] and BW.aktuelle_bewertung(rt) is None          # kein Vorgabewert
    for cent, grund, meldung in ((0, 'Grundlage x', 'größer als 0'), (100001, 'Grundlage x', 'höchstens 1.000'),
                                 (4500, 'kurz', 'Begründung')):
        with pytest.raises(BW.BewertungFehler, match=meldung):
            BW.satz_anlegen(rt, date(2026, 1, 1), cent, grund, 'test')
    with pytest.raises(BW.BewertungFehler, match='gültig ab'):
        BW.satz_anlegen(rt, None, 4500, 'Grundlage x', 'test')
    with pytest.raises(BW.BewertungFehler, match='noch keinen Stundensatz'):
        BW.bewertung_anlegen(rt, 'Erste Bewertung', 'test')
    db.session.rollback()
    _fest(_entwurf(rt, minuten=120))
    assert BW.bewertung_summe(EL.aktive(rt), None)['cent'] == 0                # ohne BW: nur dokumentiert


def test_bewertungsversion_friert_saetze_ein(rt):
    s1 = _satz(rt, 4500)
    with pytest.raises(BW.BewertungFehler, match='Grund'):
        BW.bewertung_anlegen(rt, 'x', 'test')
    db.session.rollback()
    bw1 = _bw(rt)
    assert (bw1.nr, [s['id'] for s in BW.bw_saetze(bw1)]) == (1, [s1.id])
    with pytest.raises(BW.BewertungFehler, match='keine neue Satzversion'):
        BW.bewertung_anlegen(rt, 'Nochmal dasselbe', 'test')                 # unveraendert -> abgelehnt
    db.session.rollback()
    s2 = _satz(rt, 5000, ab=date(2026, 7, 1))
    assert BW.neue_saetze_seit(rt, bw1) == [s2]                                 # noch nicht wirksam
    _fest(_entwurf(rt, minuten=60, von=date(2026, 8, 3), bis=date(2026, 8, 3)))
    assert BW.bewertung_summe(EL.aktive(rt), bw1)['cent'] == 4500              # BW-1 kennt s2 nicht
    bw2 = _bw(rt, 'Satz ab Juli angepasst')
    assert bw2.nr == 2 and BW.neue_saetze_seit(rt, bw2) == []
    assert BW.bewertung_summe(EL.aktive(rt), bw2)['cent'] == 5000
    assert BW.bewertung_summe(EL.aktive(rt), bw1)['cent'] == 4500              # alte BW bleibt, wie sie war
    assert BW.bw_kette_pruefen(rt) == []


def test_trigger_satz_und_bewertung_nie_aendern(rt):
    s = _satz(rt, 4500)
    bw = _bw(rt)
    _abgelehnt(f'UPDATE el_stundensatz SET cent_pro_stunde = 9900 WHERE id = {s.id}')
    _abgelehnt(f'DELETE FROM el_stundensatz WHERE id = {s.id}')
    _abgelehnt(f"UPDATE el_bewertung SET grund = 'anders' WHERE id = {bw.id}")
    _abgelehnt(f'DELETE FROM el_bewertung WHERE id = {bw.id}')
    assert db.session.get(ElStundensatz, s.id).cent_pro_stunde == 4500
    assert ElBewertung.query.count() == 1


def test_bw_kette_gegenprobe(rt):
    _satz(rt, 4500)
    bw1 = _bw(rt)
    _satz(rt, 5000, ab=date(2026, 1, 1))
    _bw(rt, 'Zweite Bewertung')
    assert _punkte(rt)['Bewertungsversionen BW-n vollständig und unverändert'][0] == 'ok'
    # Satz in BW-1 an den Triggern vorbei erhoeht -> Pruefsumme stimmt nicht mehr
    saetze = BW.bw_saetze(bw1)
    saetze[0]['cent_pro_stunde'] = 9900
    roh = json.dumps(saetze, ensure_ascii=False, sort_keys=True).replace("'", "''")
    _ohne_schutz('el_bewertung', f"UPDATE el_bewertung SET saetze = '{roh}' WHERE id = {bw1.id}")
    zustand, meldungen = _punkte(rt)['Bewertungsversionen BW-n vollständig und unverändert']
    assert zustand == 'fehler' and any('BW-1' in m and 'Prüfsumme' in m for m in meldungen)


def test_bw_kette_luecke_gegenprobe(rt):
    _satz(rt, 4500)
    bw1 = _bw(rt)
    _satz(rt, 5000, ab=date(2026, 1, 1))
    _bw(rt, 'Zweite Bewertung')
    _ohne_schutz('el_bewertung', f'DELETE FROM el_bewertung WHERE id = {bw1.id}')
    fehler = BW.bw_kette_pruefen(rt)
    assert any('an Stelle 1 steht BW-2' in f for f in fehler)


# --------------------------------------------------------------------------------------------------------------
# Wert: Eintrag x BW-n
# --------------------------------------------------------------------------------------------------------------

def test_nur_deine_arbeitszeit_wird_bewertet(rt):
    _satz(rt, 4500)
    bw = _bw(rt)
    _fest(_entwurf(rt, minuten=90))                                                       # eigen
    _fest(_entwurf(rt, herkunft='ki', ki_werkzeug='Claude', ki_art='code', minuten=60, taetigkeit='Mit KI',
                   von=date(2026, 3, 13), bis=date(2026, 3, 13)))
    _fest(_dritter(rt, minuten=600, taetigkeit='Gehäuse gebaut', von=date(2026, 3, 14), bis=date(2026, 3, 14)))
    _fest(_dritter(rt, name='Platinenbüro', minuten=None, taetigkeit='Review', von=date(2026, 3, 15),
                   bis=date(2026, 3, 15)))
    w = BW.bewertung_summe(EL.aktive(rt), bw)
    assert w == {'cent': 6750 + 4500, 'bewertete_minuten': 150, 'ohne_satz_minuten': 0}   # Dritte: nie bewertet
    dritte = [e for e in EL.aktive(rt) if e.herkunft == 'dritter']
    assert all(BW.wert(e, bw) == (None, None) for e in dritte)


def test_stichtag_spezifisch_vor_einheitlich_und_rundung(rt):
    _satz(rt, 4000, ab=date(2026, 4, 1))
    _satz(rt, 6000, ab=date(2026, 1, 1), art='forschung')
    bw = _bw(rt)
    maerz = _fest(_entwurf(rt, minuten=120))[0]                                        # 12.03.: noch kein Satz
    april = _fest(_entwurf(rt, minuten=120, von=date(2026, 4, 2), bis=date(2026, 4, 2)))[0]
    forschung = _fest(_entwurf(rt, minuten=60, art_schluessel='forschung', taetigkeit='Messreihe',
                               von=date(2026, 4, 3), bis=date(2026, 4, 3)))[0]
    assert BW.wert(maerz, bw) == (None, None)
    assert BW.wert(april, bw)[0] == 8000 and BW.wert(forschung, bw)[0] == 6000        # spezifisch vor einheitlich
    w = BW.bewertung_summe(EL.aktive(rt), bw)
    assert (w['cent'], w['bewertete_minuten'], w['ohne_satz_minuten']) == (14000, 180, 120)
    # Rundung je Eintrag kaufmaennisch auf ganze Cent: 15 min x 0,02 €/h = 0,5 Cent -> 1 Cent
    assert BW.satz_fuer(bw, None, date(2026, 5, 1))['cent_pro_stunde'] == 4000
    klein = BW.satz_anlegen(rt, date(2026, 6, 1), 2, 'Rundungsprobe xx', 'test')
    db.session.commit()
    bw2 = _bw(rt, 'Rundungsprobe')
    juni = _fest(_entwurf(rt, minuten=15, von=date(2026, 6, 2), bis=date(2026, 6, 2)))[0]
    assert BW.wert(juni, bw2) == (1, BW.bw_saetze(bw2)[-1]) and klein.cent_pro_stunde == 2


def test_stichtag_erster_tag_auch_bei_jahresteilen(rt):
    _satz(rt, 5000, ab=date(2026, 1, 1))
    _satz(rt, 7000, ab=date(2026, 7, 1))
    bw = _bw(rt)
    woche = _entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=7 * 60,
                     taetigkeit='Jahreswechsel-Woche')
    teile = _fest(woche)
    assert [(t.jahr, t.minuten) for t in teile] == [(2025, 180), (2026, 240)]
    assert BW.bewertung_summe(BW.eintraege_jahr(rt, 2025), bw) == {'cent': 0, 'bewertete_minuten': 0,
                                                                   'ohne_satz_minuten': 180}
    assert BW.bewertung_summe(BW.eintraege_jahr(rt, 2026), bw)['cent'] == 20000      # Teil 2026: Satz am 01.01.
    # Satzwechsel mitten in der Woche (29.06.-05.07.): es gilt der Satz am ersten Tag, keine Aufteilung
    _fest(_entwurf(rt, zeitraum_art='woche', von=date(2026, 6, 29), bis=date(2026, 7, 5), minuten=7 * 60,
                   taetigkeit='Woche mit Satzwechsel'))
    assert BW.bewertung_summe(BW.eintraege_jahr(rt, 2026), bw)['cent'] == 20000 + 35000


# --------------------------------------------------------------------------------------------------------------
# Auswertungen
# --------------------------------------------------------------------------------------------------------------

def test_monatsverlauf_erfasst_und_rechnerisch_getrennt(rt):
    _fest(_entwurf(rt, minuten=120))                                                    # 12.03. -> erfasst
    _fest(_entwurf(rt, zeitraum_art='woche', von=date(2026, 3, 30), bis=date(2026, 4, 5), minuten=840,
                   taetigkeit='Woche über Monatsgrenze', art_schluessel='dokumentation'))
    _fest(_dritter(rt, minuten=600, von=date(2026, 3, 14), bis=date(2026, 3, 14)))  # Dritte: nicht deine Zeit
    m = BW.monatsverlauf(BW.eintraege_jahr(rt, 2026), 2026)
    assert m[2] == {'erfasst': 120, 'rechnerisch': 240} and m[3] == {'erfasst': 0, 'rechnerisch': 600}
    assert sum(x['erfasst'] for x in m) == 120 and sum(x['rechnerisch'] for x in m) == 840
    # Jahresteil (Woche ueber den Jahreswechsel): liegt zwar ganz im Januar, ist aber selbst schon verteilt
    _fest(_entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=420,
                   taetigkeit='Jahreswechsel', art_schluessel='organisation'))
    m = BW.monatsverlauf(BW.eintraege_jahr(rt, 2026), 2026)
    assert m[0] == {'erfasst': 0, 'rechnerisch': 240}


def test_jahresauswertung_getrennt_nach_art_und_bereich(rt):
    _fest(_entwurf(rt, minuten=120))
    _fest(_dritter(rt, minuten=600, von=date(2026, 3, 14), bis=date(2026, 3, 14)))
    a = BW.jahresauswertung(rt, 2026, None)
    assert a['summen']['gesamt'] == 120 and a['summen']['dritter'] == 600
    assert dict(a['je_art'])['Firmware'] == {'eigen': 120, 'dritter': 600}
    assert a['wert'] == {'cent': 0, 'bewertete_minuten': 0, 'ohne_satz_minuten': 120}
    zeilen, gesamt, _ = BW.seit_projektbeginn(rt, None)
    assert [z['jahr'] for z in zeilen] == [2026, 2025] and gesamt['summen']['gesamt'] == 120


# --------------------------------------------------------------------------------------------------------------
# Seiten, Audit, Rechte
# --------------------------------------------------------------------------------------------------------------

def test_seiten_formulare_und_audit(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    _fest(_entwurf(rt, minuten=120))
    _fest(_dritter(rt, minuten=600, von=date(2026, 3, 14), bis=date(2026, 3, 14)))
    for pfad in ('/admin/eigenleistung', '/admin/eigenleistung/bewertung', '/admin/eigenleistung/jahr',
                 '/admin/eigenleistung/jahr/2025', '/admin/eigenleistung/seit-projektbeginn'):
        seite = client.get(pfad).get_data(as_text=True)
        assert EL.HINWEIS in seite, pfad
        assert 'noch nicht bewertet' in seite, pfad
    assert client.get('/admin/eigenleistung/bewertung/vergleich').status_code == 302    # erst ab zwei BW
    assert client.get('/admin/eigenleistung/jahr/2019').status_code == 404
    antwort = client.post('/admin/eigenleistung/stundensatz', data={
        'gueltig_ab': '2025-01-01', 'satz': '45,00', 'begruendung': 'Vergleichssatz Entwicklung'})
    assert antwort.status_code == 302 and ElStundensatz.query.one().cent_pro_stunde == 4500
    client.post('/admin/eigenleistung/stundensatz', data={'gueltig_ab': '2025-01-01', 'satz': 'abc',
                                                         'begruendung': 'Vergleichssatz Entwicklung'})
    assert ElStundensatz.query.count() == 1
    assert 'noch nicht wirksam' in client.get('/admin/eigenleistung/bewertung').get_data(as_text=True)
    assert client.post('/admin/eigenleistung/bewertung/neu', data={'grund': 'Erste Bewertung'}).status_code == 302
    assert ElBewertung.query.one().angelegt_von == 'superadmin_test'
    aktionen = [a.aktion for a in AdminAudit.query.order_by(AdminAudit.id)]
    assert aktionen[-2:] == ['eigenleistung_stundensatz', 'eigenleistung_bewertung']
    seite = client.get('/admin/eigenleistung/jahr/2026').get_data(as_text=True)
    assert 'bewertet nach <b>BW-1</b>' in seite and '90,00' in seite                   # nur deine 2 h, nicht Dritte
    assert 'rechnerisch angenommen' in seite and BW.AUFWAND_HINWEIS in seite
    assert '90,00' in client.get('/admin/eigenleistung').get_data(as_text=True)
    assert client.get('/admin/eigenleistung/jahr/2026?bw=7').status_code == 404
    _satz(rt, 5000, ab=date(2026, 1, 1))
    _bw(rt, 'Zweite Bewertung')
    vergleich = client.get('/admin/eigenleistung/bewertung/vergleich').get_data(as_text=True)
    assert 'Vergleich BW-1 → BW-2' in vergleich and '100,00' in vergleich
    assert '90,00' in client.get('/admin/eigenleistung/seit-projektbeginn?bw=1').get_data(as_text=True)


def test_nur_superadmin(rt, client, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    for pfad in ('/admin/eigenleistung/bewertung', '/admin/eigenleistung/jahr', '/admin/eigenleistung/seit-projektbeginn'):
        assert client.get(pfad).status_code in (302, 403), pfad
    client.post('/admin/eigenleistung/stundensatz', data={'gueltig_ab': '2025-01-01', 'satz': '45',
                                                         'begruendung': 'Vergleichssatz Entwicklung'})
    client.post('/admin/eigenleistung/bewertung/neu', data={'grund': 'Erste Bewertung'})
    assert ElStundensatz.query.count() == 0 and ElBewertung.query.count() == 0


def _gegen_tabelle(seite):
    return re.search(r'<table class="e-gegen">.*?</table>', seite, re.S).group(0)


def test_nachrichtlicher_kasten_ausserhalb_der_gegenueberstellung(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    _fest(_entwurf(rt, minuten=120))
    seite = client.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)
    assert 'Nachrichtlich: Eigenleistung (kalkulatorisch) 2026' in seite and 'noch nicht bewertet' in seite
    gegen = _gegen_tabelle(seite)
    assert 'Nachrichtlich' not in gegen and '2 h' not in gegen                       # keine Vermischung mit A-E
    assert seite.index('id="el-nachrichtlich"') > seite.index(gegen) + len(gegen)
    assert 'C2 · Privat bezahlt ohne Erstattung (private Geldleistung)' in gegen       # Geld, nicht Arbeitszeit
    assert '/admin/eigenleistung/jahr/2026' in seite
    _satz(rt, 4500)
    _bw(rt)
    seite = client.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)
    assert '<b>90,00 €</b> nach BW-1' in seite.replace('\xa0', ' ')


def test_kein_kasten_ohne_eigenleistung(app, client, superadmin, monkeypatch):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert 'el-nachrichtlich' not in client.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)


# --------------------------------------------------------------------------------------------------------------
# Pflichttest: viel Eigenleistung -> Finanzzahlen, Exporte und Ketten byte-gleich
# --------------------------------------------------------------------------------------------------------------

def _finanzstand(client, rt):
    """Alles, was die Finanzverwaltung zeigt, exportiert oder prueft -- als Bytes/Text zum exakten Vergleich."""
    erg = {}
    k = W.kennzahlen()
    k.pop('zeitpunkt')
    k.pop('eigenleistung', None)       # seit EL3a: eigener Abschnitt der Kennzahl-Datei, aendert sich gewollt mit
    erg['kennzahlen'] = json.dumps(k, sort_keys=True, ensure_ascii=False, default=str)
    erg['kette'] = repr(B.kette_pruefen(rt))
    for jahr in (2025, 2026, 2027):
        erg[f'gegen{jahr}'] = repr(sorted(B.gegenueberstellung(rt, jahr).items()))
        st = X.stand(rt, jahr)
        for art, fn in (('buchungen', X.buchungen_csv), ('uebersicht', X.uebersicht_csv),
                        ('abgleiche', X.abgleiche_csv), ('belege', X.belege_csv)):
            erg[f'{art}{jahr}'] = fn(st)
        erg[f'seite{jahr}'] = _gegen_tabelle(client.get(f'/admin/buchhaltung/jahr/{jahr}').get_data(as_text=True))
    # jede Zeile jeder Nicht-Eigenleistungs-Tabelle (ausser dem Audit-Log der Admin-Aktionen)
    for t in db.metadata.sorted_tables:
        if t.name.startswith('el_') or t.name == 'admin_audit':
            continue
        zeilen = db.session.execute(t.select().order_by(*t.primary_key.columns)).all()
        erg[f'tabelle_{t.name}'] = repr([tuple(z) for z in zeilen])
    return erg


def _viel_eigenleistung(rt):
    """~270 festgeschriebene Eintraege 2025-2026: Tage (eigen/KI/Dritte, geschaetzt/rekonstruiert), Monate,
    eine Woche ueber den Jahreswechsel (Jahresteile), Nachweise, zwei Satzversionen + zwei BW."""
    werkstatt = EL.externe_person(rt, neuer_name='Werkstatt Beispiel', von='test')
    arten = ('firmware', 'software', 'forschung', 'hardware')
    entwuerfe, tag, i = [], date(2025, 1, 2), 0
    while tag <= date(2026, 12, 28):
        kw = dict(von=tag, bis=tag, minuten=60 + (i * 17 % 8) * 15, taetigkeit=f'Arbeitsschritt {i}',
                  art_schluessel=arten[i % 4])
        if i % 7 == 0:
            kw.update(erfassungsart='rekonstruiert', schaetzgrundlage=None, quelle='Git-Log', methode='Commits je Tag')
        if i % 5 == 3:
            kw.update(herkunft='dritter', person_id=werkstatt.id, beitragsart='kooperation')
        elif i % 5 == 4:
            kw.update(herkunft='ki', ki_werkzeug='Claude', ki_art='code')
        entwuerfe.append(_entwurf(rt, **kw))
        tag, i = tag + timedelta(days=3), i + 1
    for jahr in (2025, 2026):
        for monat in range(1, 13):
            von = date(jahr, monat, 1)
            entwuerfe.append(_entwurf(rt, zeitraum_art='monat', von=von, bis=EL.monatsende(von), minuten=10 * 60,
                                      taetigkeit=f'Doku {monat}/{jahr}', art_schluessel='dokumentation'))
    entwuerfe.append(_entwurf(rt, zeitraum_art='woche', von=date(2025, 12, 29), bis=date(2026, 1, 4), minuten=900,
                              taetigkeit='Jahreswechsel', art_schluessel='organisation'))
    _nachweis(entwuerfe[0])
    _nachweis(entwuerfe[1], inhalt=PDF + b'2', name='log.pdf', aus_der_zeit=False)
    for start in range(0, len(entwuerfe), 40):
        _fest(*entwuerfe[start:start + 40])
    _satz(rt, 4500)
    _bw(rt)
    _satz(rt, 5200, ab=date(2026, 1, 1))
    _satz(rt, 6000, ab=date(2025, 6, 1), art='forschung')
    _bw(rt, 'Satz 2026 + Forschung')
    return len(entwuerfe)


def test_pflicht_viel_eigenleistung_finanzen_byte_gleich(app, client, superadmin, monkeypatch):
    monkeypatch.setattr(sporist, 'heute_berlin', lambda: HEUTE)
    B.grunddaten_sicherstellen('test')
    db.session.commit()
    rt = B.rechtstraeger()
    _jahr_2026(rt, monkeypatch)                                # Zuwendung, Ausgabe, Auslage, Einlage; heute 10.01.2027
    _alle(rt, date(2026, 12, 31))
    J.abschliessen(rt, 2026, 'test')                           # 2026 eingefroren, 2027 laufend
    db.session.commit()
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    vorher = _finanzstand(client, rt)

    EL.grunddaten_sicherstellen(rt, 'test')
    EL.projektbeginn_setzen(rt, date(2025, 1, 1), 'test')
    db.session.commit()
    anzahl = _viel_eigenleistung(rt)
    # auch ueber die Oberflaeche: Satz + BW anlegen, alle Eigenleistungs-Seiten aufrufen
    client.post('/admin/eigenleistung/stundensatz', data={'gueltig_ab': '2027-01-01', 'satz': '55',
                                                         'begruendung': 'Satz 2027 Vergleich'})
    client.post('/admin/eigenleistung/bewertung/neu', data={'grund': 'Satz 2027'})
    for pfad in ('/admin/eigenleistung', '/admin/eigenleistung/jahr/2026', '/admin/eigenleistung/seit-projektbeginn',
                 '/admin/eigenleistung/bewertung', '/admin/eigenleistung/bewertung/vergleich',
                 '/admin/eigenleistung/pruefung'):
        assert client.get(pfad).status_code == 200, pfad

    assert anzahl > 250 and ElEintrag.query.filter_by(status='fest').count() > anzahl  # + Jahresteil
    assert BW.aktuelle_bewertung(rt).nr == 3 and BW.bw_kette_pruefen(rt) == []
    nachher = _finanzstand(client, rt)
    assert nachher.keys() == vorher.keys()
    for schluessel in vorher:
        assert nachher[schluessel] == vorher[schluessel], schluessel
    # der Kasten steht trotzdem da -- nur ausserhalb von A-E
    seite = client.get('/admin/buchhaltung/jahr/2026').get_data(as_text=True)
    assert 'id="el-nachrichtlich"' in seite and 'nach BW-3' in seite
