"""Eigenleistungsdokumentation Stufe EL3c1 (07.12.2026): Mappen-Wurzel (gesalzener Hash-Baum in jedem Anker).
Laeuft auf SQLite und PostgreSQL (parallel: test_eigenleistung_el3c1_parallel_pg.py).

EL3c-Umsetzungsplan (freigegeben 07.12.2026, Variante A) mit den Praezisierungen:
- P1: alle unveraenderlichen Bausteine (auch Bewertungsversionen, Stundensaetze, Stufen-Vorgaenge, Fundstellen);
  spaetere Aenderungen = neue Blaetter, bestehende Blaetter aendern sich nie;
- P2: Blattinhalte einzeln freigabefaehig geschnitten (keine DB-IDs, keine Benutzernamen, keine Namen);
- P4: Verankerungsstatus nicht verankert / serverseitig / versandt getrennt, nie „extern bestaetigt“;
- P5: Verfahren festgeschrieben (Testvektor), historische Wurzeln reproduzierbar, Pruefen aus Ursprungsdaten + Salz;
- Antwort 5: keine rueckwirkende Datierung -- gesichert erst ab dem ersten Anker mit Wurzel.
"""
import ast
import hashlib
import json
import os
from datetime import date, timedelta

import pytest
from conftest import eingeloggt
from test_eigenleistung_el1a import PDF, _entwurf, _fest, _nachweis
from test_eigenleistung_el3a import EXTERN_SHA, _bw, _einfrieren, _jahr_2025, _kopie, _ohne_schutz

from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_blatt as BL
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_verknuepfung as VK
from omn import finanz_wiederherstellung as W
from omn import buchhaltung as B
from omn import mappen_baum as MB
from omn import sporist
from omn.extensions import db
from omn.models import ElAnker, ElBlatt, ElNachweis

HEUTE = date(2026, 12, 6)
BENUTZER_FELDER = {'erfasst_von', 'festgeschrieben_von', 'hochgeladen_von', 'angelegt_von', 'gesetzt_von',
                   'erstellt_von'}
ALTE_ANKER_FELDER = {'datum', 'eintrag_nr', 'eintrag_pruefsumme', 'ergebnis_nr', 'ergebnis_pruefsumme', 'bw_nr',
                     'bw_pruefsumme', 'stand_nr', 'stand_pruefsumme', 'nachweis_bis', 'nachweis_anzahl',
                     'nachweis_liste', 'stufe_bis', 'stufe_anzahl', 'stufe_liste'}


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


def _voll(rt):
    """_jahr_2025 + Stand 1 + nachgereichter Nachweis + Stufen-Vorgang + Rueckfrage mit Begruendung."""
    d = _jahr_2025(rt)
    _einfrieren(rt)
    n2 = _nachweis(d['e2'], inhalt=PDF + b'n', name='nach.pdf', nachgereicht=True)
    n1 = ElNachweis.query.filter_by(eintrag_id=d['e1'].id).first()
    EL.stufe_aendern(n1, 'vertraulich', 'enthält Kundendaten', 'test')
    db.session.commit()
    a = _entwurf(rt, von=date(2025, 7, 1), bis=date(2025, 7, 1), erfassungsart='dokumentiert', umfang_belegt=True,
                 schaetzgrundlage=None, taetigkeit='Messung A')
    _nachweis(a, inhalt=PDF + b'gemeinsam', name='gemeinsam.pdf')
    _fest(a)
    b = _entwurf(rt, von=date(2025, 7, 1), bis=date(2025, 7, 1), erfassungsart='dokumentiert', umfang_belegt=True,
                 schaetzgrundlage=None, taetigkeit='Messung B', art_schluessel='forschung')
    _nachweis(b, inhalt=PDF + b'gemeinsam', name='gemeinsam.pdf')
    r = EL.vorschau(rt, [b])[0]['rueckfragen']
    _fest(b, begruendungen={r[0].schluessel: 'Eine Zeiterfassung belegt beide Messungen.'})
    return {**d, 'n1': n1, 'n2': n2, 'a': a, 'b': b}


def _inhalte(rt):
    q = BL.Quelle(rt)
    return {b.schluessel: (b.art, q.baustein(b.art, b.bezug_id)[1]) for b in BL.blaetter(rt)}


# --------------------------------------------------------------------------------------------------------------
# Verfahren (P5)
# --------------------------------------------------------------------------------------------------------------

def test_verfahren_testvektor_und_baumregeln():
    """Verfahren 1 festgeschrieben: dieser Wert darf sich nie aendern (sonst sind alte Wurzeln nicht mehr
    reproduzierbar). Gegenrechnung von Hand mit hashlib, ohne mappen_baum."""
    salz = '00' * 31 + '01'
    inhalt = {'nummer': 'EL-2025-0001', 'minuten': 120, 'taetigkeit': 'Schaltplan „Rev 2“', 'leer': None, 'ja': True}
    roh = ('{"art":"eintrag","inhalt":{"ja":true,"leer":null,"minuten":120,"nummer":"EL-2025-0001",'
           '"taetigkeit":"Schaltplan „Rev 2“"},"schluessel":"EL-2025-0001","v":1}').encode('utf-8')
    assert MB.blatt_bytes('eintrag', 'EL-2025-0001', inhalt) == roh
    von_hand = hashlib.sha256(b'\x00' + bytes.fromhex(salz) + roh).hexdigest()
    assert MB.blatt(salz, 'eintrag', 'EL-2025-0001', inhalt) == von_hand
    # Baumregeln: leer, 1, ungerade (kein Verdoppeln), Knoten mit 0x01
    a, b, c = ('aa' * 32, 'bb' * 32, 'cc' * 32)
    assert MB.wurzel([]) == hashlib.sha256(b'').hexdigest()
    assert MB.wurzel([a]) == a
    k = hashlib.sha256(b'\x01' + bytes.fromhex(a) + bytes.fromhex(b)).hexdigest()
    assert MB.wurzel([a, b]) == k and MB.wurzel([a, b, c]) == MB.knoten(k, c) != MB.wurzel([a, b, c, c])
    with pytest.raises(ValueError):
        MB.blatt('00' * 16, 'eintrag', 'x', {})


def test_testvektor_fest():
    """Feste Zahlenwerte (so auch in der Verfahrensbeschreibung): duerfen sich nie aendern."""
    salz = '00' * 31 + '01'
    assert MB.blatt(salz, 'eintrag', 'EL-2025-0001', {'minuten': 120}) ==         '584077b00e4d20c4bd110c9d112849fa920789522e31b275c7d979403a87356c'
    assert MB.wurzel(['aa' * 32, 'bb' * 32, 'cc' * 32]) ==         '9633b0ce0937fab8c998ffa595193755199f36aa16faab36fc024c80a50531e7'
    # ungerade Blattzahl 5: links die volle Vierergruppe, rechts das fuenfte Blatt allein (kein Verdoppeln)
    fuenf = [c * 32 for c in ('aa', 'bb', 'cc', 'dd', 'ee')]
    assert MB.wurzel(fuenf) == 'f433ec2207251a02e753bf7917616375538ff39f79670b07fd8eac6b167b9db5'
    assert MB.pfad(fuenf, 4) == ['1057806dbe30ad5ab09fbfd55c5285bab45e2a9732dfc2ee0ce29fa417dc64a6']


@pytest.mark.parametrize('n', [1, 2, 3, 5, 7, 8, 9, 16, 17, 33])
def test_pfade_alle_positionen_und_gegenproben(n):
    b = [hashlib.sha256(bytes([i])).hexdigest() for i in range(n)]
    w = MB.wurzel(b)
    for m in range(n):
        p = MB.pfad(b, m)
        assert MB.pfad_pruefen(b[m], m, n, p, w)
        if n > 1:
            assert not MB.pfad_pruefen(b[(m + 1) % n], m, n, p, w)              # anderes Blatt
            q = list(p)
            q[-1] = '11' * 32
            assert not MB.pfad_pruefen(b[m], m, n, q, w)                         # Pfad-Knoten veraendert
            assert not MB.pfad_pruefen(b[m], (m + 1) % n, n, p, w)               # falsche Position
        assert not MB.pfad_pruefen(b[m], m, n, p, '00' * 32)                     # andere Wurzel
        if p:                                    # Pfad passt nicht zur Baumgroesse: keine Wurzel (kein Zwischenwert)
            assert MB.wurzel_aus_pfad(b[m], m, n, p[:-1]) is None
        assert MB.wurzel_aus_pfad(b[m], m, n, [*p, '22' * 32]) is None
    memo = {}
    assert [MB.wurzel(b[:k], memo=memo) for k in range(1, n + 1)] == [MB.wurzel(b[:k]) for k in range(1, n + 1)]


def test_baum_modul_nur_standardbibliothek():
    """Das Pruefprogramm der Mappe (EL3c2) uebernimmt mappen_baum.py: nur hashlib + json, kein App-Import."""
    pfad = os.path.join(os.path.dirname(MB.__file__), 'mappen_baum.py')
    with open(pfad, encoding='utf-8') as f:
        baum = ast.parse(f.read())
    importe = {a.name for k in ast.walk(baum) if isinstance(k, ast.Import) for a in k.names}
    importe |= {k.module for k in ast.walk(baum) if isinstance(k, ast.ImportFrom)}
    assert importe == {'hashlib', 'json'}


# --------------------------------------------------------------------------------------------------------------
# Anker mit Wurzel, Bausteine (P1, P2)
# --------------------------------------------------------------------------------------------------------------

def test_anker_traegt_wurzel_ueber_alle_bausteine(rt):
    d = _voll(rt)
    assert BL.verankerung(rt)['ohne_blatt'] == BL.verankerung(rt)['bausteine'] > 0
    a = EA.anker_speichern(rt)
    blaetter = BL.blaetter(rt)
    assert a.wurzel_verfahren == 1 and a.blatt_anzahl == len(blaetter) == BL.verankerung(rt)['bausteine']
    assert a.wurzel == MB.wurzel([b.blatt for b in blaetter])
    assert [b.position for b in blaetter] == list(range(len(blaetter)))
    assert len({b.salz for b in blaetter}) == len(blaetter) and all(len(b.salz) == 64 for b in blaetter)
    arten = [b.art for b in blaetter]
    assert arten == sorted(arten, key=BL.ARTEN.index)                    # Verfahrensreihenfolge innerhalb des Laufs
    assert set(arten) == set(BL.ARTEN)                                   # P1: jede Art vertreten
    schl = {b.schluessel for b in blaetter}
    nr1, er = EL.nummer(d['e1']), ER.nummer(d['er'])
    assert {'SV-1', 'BW-1', nr1, f'{nr1}/N1', f'{nr1}/N1/S1', f'{er}/F1', f'{er}/F2', '2025/1', '2025/1/intern',
            'G1', f'{EL.nummer(d["b"])}/R', f'{EL.nummer(d["e2"])}/N1'} <= schl
    assert EA.anker_pruefen(rt) == [] and BL.pruefen(rt)[0] == []


def test_blattinhalte_ohne_ids_benutzernamen_und_namen(rt):
    """P2: kein Blattinhalt enthaelt Datenbank-IDs, Admin-Benutzernamen oder Personen-/Bereichsnamen; Rueckfrage-
    Begruendungen (nennen andere Eintraege) und interne Stand-Angaben liegen in eigenen Blaettern."""
    d = _voll(rt)
    EA.anker_speichern(rt)
    inhalte = _inhalte(rt)

    def schluessel_rekursiv(x):
        if isinstance(x, dict):
            for k, v in x.items():
                yield k
                yield from schluessel_rekursiv(v)
        elif isinstance(x, list):
            for v in x:
                yield from schluessel_rekursiv(v)

    for schl, (art, inhalt) in inhalte.items():
        text = MB.kanonisch(inhalt)
        assert '"test"' not in text, schl                                # Benutzername der Tests
        assert 'Werkstatt Beispiel' not in text, schl
        felder = set(schluessel_rekursiv(inhalt))
        if art != 'jahresstand_intern':
            assert not {f for f in felder if f == 'id' or f.endswith('_id') or f in BENUTZER_FELDER}, (schl, felder)
            assert not {'nachweis_bis', 'stufe_bis', 'grund_stand', 'veraenderung'} & felder, schl
    e1 = inhalte[EL.nummer(d['e1'])][1]
    assert 'nachweise' not in e1 and 'begruendungen' not in inhalte[EL.nummer(d['b'])][1]
    assert inhalte[f'{EL.nummer(d["b"])}/R'][1]['begruendungen'][0]['text'] == \
        'Eine Zeiterfassung belegt beide Messungen.'
    assert 'schluessel' not in inhalte[f'{EL.nummer(d["b"])}/R'][1]['begruendungen'][0]   # interne IDs entfernt
    assert set(inhalte['2025/1'][1]) >= {'jahr', 'stichtag', 'eintrag_kette_bis', 'schnappschuss_sha'}
    assert {'grund', 'veraenderung', 'nachweis_bis', 'stufe_bis'} <= set(inhalte['2025/1/intern'][1])
    e3 = inhalte[EL.nummer(d['e3'])][1]
    assert e3['person_art'] == 'extern' and e3['minuten'] is None          # Dritter: nur Art, kein Name
    fs = {s: i for s, (a, i) in inhalte.items() if a == 'fundstelle'}
    assert sorted(i['art'] for i in fs.values()) == ['datei', 'datei_extern']
    assert next(i for i in fs.values() if i['art'] == 'datei_extern')['sha256'] == EXTERN_SHA


def test_p1_spaetere_aenderungen_neue_blaetter_bestehende_unveraendert(rt):
    d = _voll(rt)
    a1 = EA.anker_speichern(rt)
    vorher = [(b.position, b.art, b.bezug_id, b.schluessel, b.salz, b.blatt) for b in BL.blaetter(rt)]
    # Aenderungen nach dem ersten Anker: Stufe, Nachtrag, Satz + BW, Ergebnis-Vorgaenge, Fundstelle, Widerruf,
    # Storno, Folgestand
    EL.stufe_aendern(d['n2'], 'oeffentlich', 'freigegeben', 'test')
    db.session.commit()
    _nachweis(d['e1'], inhalt=PDF + b'spaet', name='spaet.pdf', nachgereicht=True)
    _bw(rt, cent=4500, ab=date(2025, 6, 1), grund='Satz ab Juni')
    ER.stufe_aendern(d['er'], 'oeffentlich', date(2026, 12, 6), 'veröffentlicht', 'test')
    ER.fundstelle_nachtragen(d['er'], date(2026, 12, 6), 'Release ergänzt', 'test', art='tag', wert='v2.0')
    VK.widerrufen(d['e1'], d['er'], 'falsch zugeordnet', 'test')
    EL.stornieren(d['e2'], 'doppelt erfasst', 'test')
    db.session.commit()
    _einfrieren(rt, grund='Korrekturen nach Stand 1')
    a2 = EA.anker_speichern(rt, HEUTE + timedelta(days=1))
    nachher = [(b.position, b.art, b.bezug_id, b.schluessel, b.salz, b.blatt) for b in BL.blaetter(rt)]
    assert nachher[:len(vorher)] == vorher                                 # bestehende Blaetter byte-gleich
    neu = {x[1] for x in nachher[len(vorher):]}
    assert neu == {'stufe', 'nachweis', 'stundensatz', 'bewertung', 'glied', 'fundstelle', 'eintrag',
                   'jahresstand', 'jahresstand_intern'}
    assert a2.blatt_anzahl == len(nachher) > a1.blatt_anzahl
    # historische Wurzel bleibt reproduzierbar
    neu_gerechnet = BL.pruefen(rt)[1]
    assert BL.wurzel_aus(neu_gerechnet, a1.blatt_anzahl) == a1.wurzel
    assert BL.wurzel_aus(neu_gerechnet, a2.blatt_anzahl) == a2.wurzel
    assert EA.anker_pruefen(rt) == []
    # die alte Stufe steht im alten Blatt, die neue nur im neuen Stufen-Vorgang
    inhalte = _inhalte(rt)
    n2 = f'{EL.nummer(d["e2"])}/N1'                                       # einziger Nachweis von e2 (nachgereicht)
    assert inhalte[n2][1]['stufe_anfang'] == 'intern' and inhalte[f'{n2}/S1'][1]['stufe'] == 'oeffentlich'


def test_trigger_el_blatt_nie_aendern_nie_loeschen(rt):
    _voll(rt)
    EA.anker_speichern(rt)
    from sqlalchemy.exc import DBAPIError
    for sql in ("UPDATE el_blatt SET salz = '00' WHERE position = 0", 'DELETE FROM el_blatt WHERE position = 0'):
        with pytest.raises(DBAPIError):
            db.session.execute(db.text(sql))
            db.session.flush()
        db.session.rollback()


def _manipulation(rt, d, was):
    sql = {
        'eintrag': ('el_eintrag', 'el_eintrag_fest_schutz',
                    f"UPDATE el_eintrag SET taetigkeit = 'anders' WHERE id = {d['e1'].id}"),
        'rueckfrage': ('el_eintrag', 'el_eintrag_fest_schutz',
                       "UPDATE el_eintrag SET begruendungen = REPLACE(begruendungen, 'beide', 'zwei') "
                       f"WHERE id = {d['b'].id}"),
        'nachweis': ('el_nachweis', 'el_nachweis_fest_schutz',
                     f"UPDATE el_nachweis SET original_name = 'x.pdf' WHERE id = {d['n2'].id}"),
        'stufe': ('el_stufe_vorgang', 'el_stufe_vorgang_schutz', "UPDATE el_stufe_vorgang SET grund = 'anders'"),
        'glied': ('el_ergebnis', 'el_ergebnis_fest_schutz',
                  f"UPDATE el_ergebnis SET bezeichnung = 'anders' WHERE id = {d['er'].id}"),
        'fundstelle': ('el_fundstelle', 'el_fundstelle_fest_schutz',
                       "UPDATE el_fundstelle SET sha256 = '" + 'cd' * 32 + "' WHERE art = 'datei_extern'"),
        'stundensatz': ('el_stundensatz', 'el_stundensatz_schutz', "UPDATE el_stundensatz SET cent_pro_stunde = 1"),
        'bewertung': ('el_bewertung', 'el_bewertung_schutz', "UPDATE el_bewertung SET grund = 'anders'"),
        'jahresstand': ('el_jahresstand', 'el_jahresstand_schutz', "UPDATE el_jahresstand SET stichtag = '2025-12-30'"),
        'jahresstand_intern': ('el_jahresstand', 'el_jahresstand_schutz', "UPDATE el_jahresstand SET stufe_bis = 99"),
        'salz': ('el_blatt', 'el_blatt_schutz', "UPDATE el_blatt SET salz = '" + 'ee' * 32 + "' WHERE position = 3"),
        'blatt_luecke': ('el_blatt', 'el_blatt_schutz', 'DELETE FROM el_blatt WHERE position = 4'),
    }[was]
    _ohne_schutz(*sql)
    db.session.expire_all()


@pytest.mark.parametrize('was', ['eintrag', 'rueckfrage', 'nachweis', 'stufe', 'glied', 'fundstelle', 'stundensatz',
                                 'bewertung', 'jahresstand', 'jahresstand_intern', 'salz', 'blatt_luecke'])
def test_gegenprobe_jeder_baustein_und_salz_wird_rot(rt, was):
    d = _voll(rt)
    EA.anker_speichern(rt)
    assert EA.anker_pruefen(rt) == []
    _manipulation(rt, d, was)
    fehler = EA.anker_pruefen(rt)
    assert any('Mappen-Wurzel' in f for f in fehler), fehler                       # Wurzel des Ankers rot
    if was == 'blatt_luecke':
        assert any('nicht lückenlos' in f for f in fehler), fehler
    else:
        art = {'salz': None}.get(was, was)
        assert any(f.startswith('Blatt ') and (art is None or BL.ART_TEXT[art] in f) for f in fehler), fehler


def test_gegenprobe_inhalt_und_blatt_konsistent_neu_gerechnet_wird_rot(rt):
    """Wer Inhalt UND gespeichertes Blatt konsistent aendert (an beiden Triggern vorbei), faellt an der Wurzel
    des Ankers auf -- die Pruefung rechnet aus den Ursprungsdaten, die Wurzel steht unveraendert im Anker."""
    d = _voll(rt)
    EA.anker_speichern(rt)
    _manipulation(rt, d, 'eintrag')
    b = ElBlatt.query.filter_by(schluessel=EL.nummer(d['e1'])).one()
    neu = MB.blatt(b.salz, b.art, b.schluessel, BL.Quelle(rt).baustein(b.art, b.bezug_id)[1])
    _ohne_schutz('el_blatt', 'el_blatt_schutz', f"UPDATE el_blatt SET blatt = '{neu}' WHERE id = {b.id}")
    fehler = EA.anker_pruefen(rt)
    assert not any(f.startswith('Blatt ') for f in fehler)                         # Blatt selbst „passt“
    assert any('Mappen-Wurzel passt nicht mehr' in f for f in fehler), fehler


def test_umbenennung_von_person_und_bereich_aendert_keine_wurzel(rt):
    """EL3a Punkt 4 gilt weiter: Namen sind Anzeigeangaben, nicht Teil der Blaetter."""
    from omn.models import ElPerson, FinBereich
    _voll(rt)
    EA.anker_speichern(rt)
    for p in ElPerson.query:
        p.name = p.name + ' (umbenannt)'
    for b in FinBereich.query:
        b.name = b.name + ' (umbenannt)'
    db.session.commit()
    assert EA.anker_pruefen(rt) == []


# --------------------------------------------------------------------------------------------------------------
# Alte Anker, Ausgabe, Mail (byte-gleich)
# --------------------------------------------------------------------------------------------------------------

def _alter_anker(rt, datum):
    """Anker, wie ihn EL3a gespeichert hat (ohne Wurzel) -- entstanden an seinem Tag, also VOR den ersten Blaettern."""
    a = ElAnker(rechtstraeger_id=rt.id, datum=datum, erstellt_am=EL.jetzt() - timedelta(days=max((HEUTE - datum).days, 1)),
                **EA.stand_jetzt(rt))
    db.session.add(a)
    db.session.commit()
    return a


def test_alte_anker_bleiben_byte_gleich_und_gueltig(rt, app):
    _voll(rt)
    alt = _alter_anker(rt, HEUTE - timedelta(days=1))
    ausgabe_alt = json.dumps(EA.ausgabe(alt), sort_keys=True)
    assert set(EA.ausgabe(alt)) == ALTE_ANKER_FELDER                               # genau die EL3a-Felder
    neu = EA.anker_speichern(rt)
    assert set(EA.ausgabe(neu)) == ALTE_ANKER_FELDER | {'blatt_anzahl', 'wurzel', 'wurzel_verfahren'}
    db.session.expire_all()
    assert json.dumps(EA.ausgabe(db.session.get(ElAnker, alt.id)), sort_keys=True) == ausgabe_alt
    assert EA.anker_pruefen(rt) == []
    daten = json.loads(app.test_cli_runner().invoke(args=['anker-ausgeben']).output)
    liste = daten['eigenleistung'][rt.kurz]
    assert 'wurzel' not in liste[0] and liste[1]['wurzel'] == neu.wurzel
    assert daten['pruefung']['eigenleistung'] == []
    zeilen = EA.mail_zeilen(rt, neu)
    assert any(z.strip() == f'Mappen-Wurzel (Verfahren 1, {neu.blatt_anzahl} Bausteine): {neu.wurzel}'
               for z in zeilen)
    assert any('vor Stufe EL3c1' in z for z in EA.mail_zeilen(rt, alt))


def test_anker_mit_teilweise_leerer_wurzel_wird_rot(rt):
    _voll(rt)
    EA.anker_speichern(rt)
    _ohne_schutz('el_anker', 'el_anker_schutz', 'UPDATE el_anker SET wurzel_verfahren = 2')
    assert any('unbekanntes Verfahren' in f for f in EA.anker_pruefen(rt))


# --------------------------------------------------------------------------------------------------------------
# Rueckfrage Robby 07.12.2026: fehlende Wurzelfelder neuer Anker + fehlende Bausteine im verankerten Bestand
# sind Integritaetsfehler
# --------------------------------------------------------------------------------------------------------------

LEEREN = 'UPDATE el_anker SET wurzel = NULL, blatt_anzahl = NULL, wurzel_verfahren = NULL'


def test_spaeterer_anker_ohne_wurzelfelder_ist_integritaetsfehler(rt):
    _voll(rt)
    EA.anker_speichern(rt)
    a2 = EA.anker_speichern(rt, HEUTE + timedelta(days=1))
    assert EA.anker_pruefen(rt) == []
    _ohne_schutz('el_anker', 'el_anker_schutz', f'{LEEREN} WHERE id = {a2.id}')
    db.session.expire_all()
    fehler = EA.anker_pruefen(rt)
    assert any(f.startswith('Anker vom 07.12.2026: Mappen-Wurzel fehlt') for f in fehler), fehler
    assert any('vor Stufe EL3c1' in z for z in EA.mail_zeilen(rt, db.session.get(ElAnker, a2.id)))  # Anzeige


def test_einziger_anker_mit_wurzel_geleert_ist_integritaetsfehler(rt):
    """Auch der erste (hier einzige) Anker mit Wurzel kann nicht unbemerkt zum „alten“ Anker werden: er entstand
    zusammen mit den ersten Blaettern."""
    _voll(rt)
    EA.anker_speichern(rt)
    _ohne_schutz('el_anker', 'el_anker_schutz', LEEREN)
    db.session.expire_all()
    fehler = EA.anker_pruefen(rt)
    assert any(f.startswith('Anker vom 06.12.2026: Mappen-Wurzel fehlt') for f in fehler), fehler
    assert any('aber kein Anker trägt eine Mappen-Wurzel' in f for f in fehler), fehler


def test_blattzahl_sinkt_ist_integritaetsfehler(rt):
    d = _voll(rt)
    a1 = EA.anker_speichern(rt)
    EL.stufe_aendern(d['n2'], 'oeffentlich', 'freigegeben', 'test')
    db.session.commit()
    a2 = EA.anker_speichern(rt, HEUTE + timedelta(days=1))
    assert a2.blatt_anzahl == a1.blatt_anzahl + 1 and EA.anker_pruefen(rt) == []
    _ohne_schutz('el_anker', 'el_anker_schutz',
                 f'UPDATE el_anker SET blatt_anzahl = {a1.blatt_anzahl - 1} WHERE id = {a2.id}')
    db.session.expire_all()
    assert any('weniger als beim vorigen Anker' in f for f in EA.anker_pruefen(rt))


@pytest.mark.parametrize('art', BL.ARTEN)
def test_beim_verankern_ausgelassener_baustein_ist_integritaetsfehler(rt, monkeypatch, art):
    """Jede Art: ein Baustein, den es beim Anker nachweislich schon gab (lineare Ankerfelder), bekommt im Anker-
    Schritt kein Blatt -> rot; auch nachdem ein spaeterer Anker das Blatt nachholt (es liegt dann AUSSERHALB der
    ersten Wurzel)."""
    _voll(rt)
    original = BL.Quelle.kandidaten
    ziel = next(k for k in original(BL.Quelle(rt)) if k[0] == art)
    monkeypatch.setattr(BL.Quelle, 'kandidaten', lambda self: [k for k in original(self) if k != ziel])
    a1 = EA.anker_speichern(rt)
    monkeypatch.setattr(BL.Quelle, 'kandidaten', original)
    assert ziel not in {(b.art, b.bezug_id) for b in BL.blaetter(rt)}
    assert BL.pruefen(rt)[0] == []                                         # jedes vorhandene Blatt fuer sich gruen
    fehler = EA.anker_pruefen(rt)
    assert any(f.startswith('Anker vom 06.12.2026: ' + BL.ART_TEXT[art]) and 'hat kein Blatt' in f
               for f in fehler), fehler
    EA.anker_speichern(rt, HEUTE + timedelta(days=1))                        # holt das Blatt nach
    pos = ElBlatt.query.filter_by(art=ziel[0], bezug_id=ziel[1]).one().position
    assert pos >= a1.blatt_anzahl
    fehler = EA.anker_pruefen(rt)
    assert any(f.startswith('Anker vom 06.12.2026: ' + BL.ART_TEXT[art]) and f'hat erst Blatt {pos}' in f
               for f in fehler), fehler
    assert not any(f.startswith('Anker vom 07.12.2026') for f in fehler), fehler


def test_letztes_blatt_geloescht_ist_integritaetsfehler(rt):
    """Fehlt das letzte Blatt (keine Positionsluecke sichtbar), faellt es an Blattzahl und Abdeckung auf."""
    _voll(rt)
    a = EA.anker_speichern(rt)
    _ohne_schutz('el_blatt', 'el_blatt_schutz', f'DELETE FROM el_blatt WHERE position = {a.blatt_anzahl - 1}')
    db.session.expire_all()
    fehler = EA.anker_pruefen(rt)
    assert any('lässt sich nicht nachrechnen' in f for f in fehler), fehler
    assert any('hat kein Blatt' in f for f in fehler), fehler


def test_spaetere_bausteine_gelten_nicht_als_ausgelassen(rt):
    """Gegenstueck: was erst nach dem Anker entsteht, ist „noch nicht verankert“, kein Fehler."""
    d = _voll(rt)
    EA.anker_speichern(rt)
    EL.stufe_aendern(d['n2'], 'oeffentlich', 'freigegeben', 'test')
    _nachweis(d['e1'], inhalt=PDF + b'spaet', name='spaet.pdf', nachgereicht=True)
    ER.fundstelle_nachtragen(d['er'], date(2026, 12, 6), 'Release ergänzt', 'test', art='tag', wert='v2.0')
    _bw(rt, cent=4500, ab=date(2025, 6, 1), grund='Satz ab Juni')
    db.session.commit()
    _einfrieren(rt, grund='Korrekturen nach Stand 1')
    assert EA.anker_pruefen(rt) == []
    assert BL.verankerung(rt)['ohne_blatt'] > 0


# --------------------------------------------------------------------------------------------------------------
# Verankerungsstatus (P4) + keine Rueckdatierung (Antwort 5)
# --------------------------------------------------------------------------------------------------------------

def test_p4_status_nicht_server_versandt_nie_extern_bestaetigt(rt, monkeypatch):
    d = _voll(rt)
    e1 = ('eintrag', d['e1'].id)
    assert BL.status(rt, *e1)['status'] == BL.STATUS_NICHT
    _alter_anker(rt, HEUTE - timedelta(days=3))                          # Anker OHNE Wurzel: kein Status-Gewinn
    assert BL.status(rt, *e1)['status'] == BL.STATUS_NICHT
    punkt = EA.pruefpunkte(rt)[2]
    assert punkt[0] == 'Mappen-Wurzel' and 'keine rückwirkende Datierung' in punkt[1][0]
    EA.anker_speichern(rt)
    s = BL.status(rt, *e1)
    assert s == {'status': BL.STATUS_SERVER, 'seit': HEUTE, 'versandt_seit': None}   # nicht vom alten Anker
    from omn import zahlungseingang as Z
    monkeypatch.setattr(Z, '_admin_mail_direkt', lambda *x, **k: None)
    Z.kettenanker_mailen(rt)
    db.session.commit()
    assert BL.status(rt, *e1) == {'status': BL.STATUS_VERSANDT, 'seit': HEUTE, 'versandt_seit': HEUTE}
    # neuer Baustein nach dem Anker: nicht verankert, Hinweis auf der Pruefseite
    neu = _fest(_entwurf(rt, von=date(2025, 9, 1), bis=date(2025, 9, 1), taetigkeit='Nachtrag'))[0]
    assert BL.status(rt, 'eintrag', neu.id)['status'] == BL.STATUS_NICHT
    titel, hinweise, _ = EA.pruefpunkte(rt)[2]
    assert 'seit 06.12.2026' in titel and BL.EXTERN_TEXT in titel
    assert any('noch in keiner Mappen-Wurzel' in h for h in hinweise)
    for t in (titel, *hinweise, *BL.STATUS_TEXT.values()):
        assert 'extern bestätigt' not in t.replace('Unabhängig extern bestätigt ist ein Inhalt erst', '')


def test_pruefseite_und_ankerliste_zeigen_wurzel(rt, client, superadmin):
    _voll(rt)
    _alter_anker(rt, HEUTE - timedelta(days=1))
    a = EA.anker_speichern(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.get('/admin/eigenleistung/jahresstaende').get_data(as_text=True)
    assert 'Mappen-Wurzel' in seite and a.wurzel[:12] in seite and '– (vor EL3c1)' in seite
    pruef = client.get('/admin/eigenleistung/pruefung').get_data(as_text=True)
    assert 'Mappen-Wurzel seit 06.12.2026' in pruef and 'Der Server stellt das nie selbst fest' in pruef


# --------------------------------------------------------------------------------------------------------------
# Wiederherstellungstest
# --------------------------------------------------------------------------------------------------------------

def test_wiederherstellung_rechnet_blaetter_aus_ursprungsdaten(rt, monkeypatch, app, tmp_path):
    d = _voll(rt)
    from omn import zahlungseingang as Z
    monkeypatch.setattr(Z, '_admin_mail_direkt', lambda *x, **k: None)
    Z.taeglich()
    a = EA.neuester(rt)
    assert a.wurzel
    kenn = W.kennzahlen()
    k = kenn['eigenleistung']['rechtstraeger'][rt.kurz]
    assert k['blatt_anzahl'] == a.blatt_anzahl and k['blatt_wurzel'] == a.wurzel
    assert k['anker_versendet']['wurzel'] == a.wurzel
    wurzel = _kopie(app, str(tmp_path / 'el'))
    e = W.pruefen(kenn, None, el_wurzel=wurzel)
    assert e['ok'], e['fehler']
    assert e['eigenleistung']['zahlen'][rt.kurz]['blaetter'] == a.blatt_anzahl

    def fehler(**aenderung):
        k2 = json.loads(json.dumps(kenn))
        k2['eigenleistung']['rechtstraeger'][rt.kurz].update(aenderung)
        return W.pruefen(k2, None, el_wurzel=wurzel)['fehler']
    assert any('Mappen-Wurzel über' in f and 'weicht von der Sicherung ab' in f for f in fehler(blatt_wurzel='0' * 64))
    assert any('lassen sich aus der Wiederherstellung nicht' in f for f in fehler(blatt_anzahl=a.blatt_anzahl + 1))
    assert any('Zuletzt per Mail versandter' in f and 'Mappen-Wurzel' in f
               for f in fehler(anker_versendet={**k['anker_versendet'], 'wurzel': '1' * 64}))
    # wiederhergestellte DB mit veraendertem Salz / Inhalt -> rot (aus Ursprungsdaten + Salz neu gerechnet)
    _manipulation(rt, d, 'salz')
    f = W.pruefen(kenn, None, el_wurzel=wurzel)['fehler']
    assert any('Mappen-Wurzel über' in x for x in f) and any('Blatt 3' in x for x in f)


def test_viele_anker_alle_wurzeln_reproduzierbar(rt):
    """P5: jede historische Wurzel bleibt nachrechenbar -- auch ueber viele Tage mit wachsendem Baum."""
    _voll(rt)
    tag = HEUTE
    for i in range(12):
        if i % 3 == 0:
            _fest(_entwurf(rt, von=date(2025, 10, 1) + timedelta(days=i), bis=date(2025, 10, 1) + timedelta(days=i),
                           taetigkeit=f'Tag {i}'))
        EA.anker_speichern(rt, tag)
        tag += timedelta(days=1)
    anker = EA.anker(rt)
    assert len(anker) == 12 and len({a.wurzel for a in anker}) == 4
    neu_gerechnet = BL.pruefen(rt)[1]
    for a in anker:
        assert BL.wurzel_aus(neu_gerechnet, a.blatt_anzahl) == a.wurzel
    assert EA.anker_pruefen(rt) == []
