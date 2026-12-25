"""Öffentliche Seite „Finanzen & Transparenz“, Stufe B4b/EL4b (12.12.2026), mit P7–P9.

Läuft auf SQLite und PostgreSQL. Schwerpunkte:
- die Seite zeigt genau die gespeicherte JSON-Datei, nie Live-Daten;
- Vorschau = Freigabe = Auslieferung, Byte für Byte, unabhängig von Uhrzeit und Prozess (P8);
- zurückgezogene und automatisch gesperrte Stände sind auf JEDEM Weg weg, ohne Zahl, Anlass oder Grund (P3/P9);
- öffentliche Hinweise werden in allen fünf Sprachen geprüft, Deutsch schon vor der Übersetzung (P7).
"""
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import eingeloggt
from sqlalchemy.exc import DatabaseError
from test_buchhaltung_b3a import _fest
from test_eigenleistung_el2a import _er_fest, _ergebnis
from test_eigenleistung_el3b import _pdf_klartext
from test_veroeffentlichung_b4a import (JETZT, SPAETER, _el, _el_jahr, _fin, _freigeben, _jahr, _ohne_trigger,
                                        _zuwendung, _zwischenstand)
from test_veroeffentlichung_b4a import rt as _rt_fixture

from omn import buchhaltung as B
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_wiederherstellung as EW
from omn import einstellungen as E
from omn import transparenz as TR
from omn import uebersetzung
from omn import veroeffentlichung as V
from omn import veroeffentlichung_dateien as VD
from omn import veroeffentlichung_el as VE
from omn import veroeffentlichung_hinweis as H
from omn.extensions import db
from omn.models import AdminAudit, ElVeroeffentlichung, FinVeroeffentlichung, VeroeffentlichungWiederfreigabe
from omn.rechtstexte import RECHTSTEXTE
from omn.seitentexte import laden

rt = _rt_fixture
SEITE = TR.PFAD
WURZEL = Path(__file__).resolve().parent.parent
HINWEIS = {'de': 'Korrektur zu Stand 1.', 'en': 'Correction of version 1.', 'nl': 'Correctie van versie 1.',
           'fr': 'Correction de la version 1.', 'es': 'Corrección de la versión 1.'}


def _an():
    E.setzen('transparenz_sichtbar', True, 'test')
    db.session.commit()


def _fin_stand(rt, jetzt=JETZT, hinweis=None):
    from omn import veroeffentlichung_fin as VF
    return _freigeben(rt, VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=jetzt, hinweis=hinweis), jetzt=jetzt)


def _el_stand(rt, jetzt=JETZT):
    """EL-Stand mit einem öffentlichen Ergebnis. -> (stand, ergebnis)"""
    er = _er_fest(_ergebnis(rt, stufe='oeffentlich'))
    _el_jahr(rt)
    js = _zwischenstand(rt)
    return _freigeben(rt, _el(rt, js, jetzt=jetzt, zeige_stunden=True), 'el', jetzt), er


def _stufe(er, stufe):
    ER.stufe_aendern(er, stufe, date(2026, 12, 20), 'Grund im Test', 'test')
    db.session.commit()


def _wege(bereich, stand):
    """Alle öffentlichen Adressen eines Stands: Seite, JSON, fünf PDFs."""
    a = TR.adresse(bereich, stand.jahr, stand.nr)
    return [a, f'{a}/daten.json', *(f'{a}/bericht-{s}.pdf' for s in V.SPRACHEN)]


def _html(client, pfad, sprache='de'):
    r = client.get(f'{pfad}?lang={sprache}')
    return r, r.get_data(as_text=True)


# --------------------------------------------------------------------------------------------------------------
# Texte, Zahlen- und Datumsformate
# --------------------------------------------------------------------------------------------------------------

def test_texte_fuenfsprachig_mit_gleichen_platzhaltern():
    for key, v in laden('finanzen').items():
        assert set(v) == set(V.SPRACHEN), key
        for s in V.SPRACHEN:
            assert v[s].strip() and '<' not in v[s], (key, s)
            assert sorted(re.findall(r'{\w+}', v[s])) == sorted(re.findall(r'{\w+}', v['de'])), (key, s)


def test_freigegebener_wortlaut_und_begriffe():
    """Robbys Freigabe vom 12.12.2026, wörtlich; öffentlich nie „Spende“ und kein Anonymitätsversprechen."""
    t = laden('finanzen')
    assert t['stunden_eigen']['de'] == 'Eigene Arbeitszeit ohne KI-Unterstützung'
    assert t['stunden_ki']['de'] == 'Eigene Arbeitszeit mit KI-Unterstützung'
    assert t['el_erlaeuterung']['de'] == (
        'Die dokumentierte Eigenleistung zeigt, wie viel unbezahlte menschliche Arbeit in das Projekt eingeflossen ist. '
        'Sie stellt weder einen Geldfluss noch eine Forderung dar und ist nicht Bestandteil der Finanzzahlen.')
    assert t['einleitung']['de'] == (
        'Alle verfügbaren Mittel dienen dem Aufbau, dem Betrieb und der Weiterentwicklung von OpenMycoNet sowie der '
        'Durchführung unserer Forschung. Hier zeigen wir, woher diese Mittel kommen und wofür wir sie verwenden.')
    alles = ' '.join(x for v in t.values() for x in v.values()).lower()
    for wort in ('spende', 'donation', 'donatie', 'donación', 'anonym', 'anónim', 'anoniem'):
        assert wort not in alles, wort


@pytest.mark.parametrize('sprache,geld,gross,stunden,tag', [
    ('de', '1.234 €', '−12.345 €', '1.840 h', '1. Oktober 2026'),
    ('en', '€1,234', '−€12,345', '1,840 h', '1 October 2026'),
    ('nl', '€ 1.234', '€ −12.345', '1.840 h', '1 oktober 2026'),
    ('fr', '1 234 €', '−12 345 €', '1 840 h', '1er octobre 2026'),
    ('es', '1234 €', '−12.345 €', '1840 h', '1 de octubre de 2026')])
def test_formate(sprache, geld, gross, stunden, tag):
    def glatt(t):
        return t.replace(TR.FEST, ' ')
    assert glatt(TR.euro(1234, sprache)) == geld and glatt(TR.euro(-12345, sprache)) == gross
    assert glatt(TR.stunden(1840, sprache)) == stunden and TR.datum('2026-10-01', sprache) == tag
    assert ' ' not in TR.euro(1234, sprache)                       # Betrag und Zeichen brechen nie um


# --------------------------------------------------------------------------------------------------------------
# Schalter und Adressen
# --------------------------------------------------------------------------------------------------------------

def test_ohne_schalter_alles_404_und_nirgends_verlinkt(rt, client):
    _jahr(rt)
    s = _fin_stand(rt)
    for pfad in (SEITE, *_wege('fin', s)):
        r = client.get(pfad)
        assert r.status_code == 404 and r.headers['Cache-Control'] == 'no-store', pfad
    for pfad in ('/', '/ueber-openmyconet', '/sitemap.xml', '/llms.txt', '/llms-full.txt'):
        assert SEITE not in client.get(pfad).get_data(as_text=True), pfad


def test_schalter_an_ohne_stand_404(rt, client):
    _an()
    assert client.get(SEITE).status_code == 404 and not TR.verlinkt()


def test_mit_schalter_sichtbar_und_verlinkt(rt, client):
    _jahr(rt)
    s = _fin_stand(rt)
    _an()
    for pfad in (SEITE, *_wege('fin', s)):
        r = client.get(pfad)
        assert r.status_code == 200 and r.headers['Cache-Control'] == 'no-store', pfad
        assert 'noarchive' in r.headers['X-Robots-Tag'] and ('noindex' in r.headers['X-Robots-Tag']) == (pfad != SEITE)
    _, html = _html(client, '/ueber-openmyconet')
    assert html.count(f'href="{SEITE}"') == 3                      # Menü, Fußzeile, Satz im Text
    assert laden('ueber_openmyconet')['uo_fin_4']['de'] not in html
    xml = client.get('/sitemap.xml').get_data(as_text=True)
    assert xml.count(f'<loc>https://www.openmyconet.de{SEITE}</loc>') == 1 and '/stand-' not in xml
    import xml.etree.ElementTree as ET
    ET.fromstring(xml)
    llms = client.get('/llms.txt').get_data(as_text=True)
    assert SEITE in llms and '/stand-' not in llms


def test_ohne_datenbank_fehlt_nur_der_link(rt, client, monkeypatch):
    """Der Menüeintrag fragt die Datenbank -- ein Ausfall darf Textseiten und Fehlerseiten nicht mitreißen."""
    from sqlalchemy.exc import OperationalError

    def weg():
        raise OperationalError('SELECT', {}, Exception('weg'))
    monkeypatch.setattr(TR, 'verlinkt', weg)
    r = client.get('/ueber-openmyconet')
    assert r.status_code == 200 and SEITE not in r.get_data(as_text=True)
    r = client.get('/gibt-es-nicht')
    assert r.status_code == 404 and '</html>' in r.get_data(as_text=True)


def test_sitemap_sonst_unveraendert(rt, client):
    statisch = (WURZEL / 'app/static/sitemap.xml').read_text(encoding='utf-8')
    assert client.get('/sitemap.xml').get_data(as_text=True) == statisch and 'transparenz' not in statisch


@pytest.mark.parametrize('pfad', ['/2026/stand-2', '/2025/stand-1', '/eigenleistung/2026/stand-1', '/2026/stand-0',
                                  '/99999999999999/stand-1', '/2026/stand-99999999999999', '/2026/stand-1/bericht-it.pdf',
                                  '/2026/stand-1/bericht-DE.pdf', '/2026/stand-1/intern.json', '/2026', '/-1/stand-1'])
def test_unbekannte_adressen_404(rt, client, pfad):
    _jahr(rt)
    _fin_stand(rt)
    _an()
    assert client.get(SEITE + pfad).status_code == 404


@pytest.mark.parametrize('sprache', V.SPRACHEN)
def test_seite_in_jeder_sprache(rt, client, sprache):
    _jahr(rt)
    _fin_stand(rt, hinweis=HINWEIS)
    _el_stand(rt)
    _an()
    r, html = _html(client, SEITE, sprache)
    t = laden('finanzen')
    assert r.status_code == 200 and f'<html lang="{sprache}"' in html
    for key in ('einleitung', 'el_erlaeuterung', 'methode_2', 'methode_3'):
        assert t[key][sprache].replace('&', '&amp;') in html, key
    assert HINWEIS[sprache] in html and not re.search(r'<[^>]+\sstyle=', html)
    assert html.index('id="finanzen"') < html.index('id="eigenleistung"')          # getrennte Abschnitte
    assert not re.search(r'{\w+}', re.sub(r'<(script|style).*?</\1>', '', html, flags=re.S))


# --------------------------------------------------------------------------------------------------------------
# Seite = JSON = PDF; nichts Internes
# --------------------------------------------------------------------------------------------------------------

def test_json_enthaelt_nur_vorgesehene_felder(rt, client):
    _jahr(rt)
    s = _fin_stand(rt)
    e, _ = _el_stand(rt)
    _an()
    fin = client.get(_wege('fin', s)[1]).get_json()
    el = client.get(_wege('el', e)[1]).get_json()
    gemeinsam = {'format', 'bereich', 'jahr', 'art', 'stichtag', 'zeilen', 'nr', 'freigegeben_am', 'hinweis'}
    assert set(fin) == gemeinsam | {'waehrung', 'kategorien'}
    assert set(el) == gemeinsam | {'kennzeichnung', 'einheiten', 'dritte_vorhanden', 'bewertung', 'ergebnisse'}
    assert all(set(r) == {'typ', 'bezeichnung', 'version', 'datum', 'lizenz'} for r in el['ergebnisse'])
    # keine Kategorie nennen, deren Zahl nicht gezeigt wird -- das Fehlen wäre schon ein Hinweis
    assert set(fin['kategorien']) == {k.split(':')[1] for k in fin['zeilen'] if k.startswith('ausgaben:')} - {'weitere'}


def test_ausgeblendete_zahl_wird_nirgends_genannt(rt, client):
    """Zwei Zuwendungen reichen nicht: die Einnahmen fehlen ersatzlos, ohne dass Seite, JSON oder PDF es sagen."""
    _jahr(rt)
    _zuwendung(rt, 4321, date(2026, 6, 1), 'Delta AG')
    e = _fin(rt, eigene_frei=True, aus=['einnahmen'])
    s = _freigeben(rt, e)
    _an()
    assert 'einnahmen' not in json.loads(s.oeffentlich)['zeilen']
    _, html = _html(client, SEITE)
    pdf = _pdf_klartext(client.get(_wege('fin', s)[2]).data)
    text = re.sub(r'<[^>]+>', '|', html)
    assert '|Einnahmen|' not in text and '(Einnahmen)' not in pdf
    for wort in ('ausgeblendet', 'zurückgehalten', 'Delta', 'Alpha'):
        assert wort not in html and wort not in pdf, wort


def test_seite_zeigt_die_gespeicherte_datei_nicht_die_live_daten(rt, client):
    _jahr(rt)
    _fin_stand(rt)
    _an()
    vorher = re.sub(r'nonce="[^"]+"', '', _html(client, SEITE)[1])
    for i in range(4):
        _zuwendung(rt, 99900 + i, date(2026, 7, 1 + i), f'Neu {i} GmbH')
    assert re.sub(r'nonce="[^"]+"', '', _html(client, SEITE)[1]) == vorher


def test_pdf_und_seite_zeigen_dieselben_zahlen(rt, client):
    _jahr(rt)
    s = _fin_stand(rt)
    _an()
    daten = client.get(_wege('fin', s)[1]).get_json()
    _, html = _html(client, SEITE)
    pdf = _pdf_klartext(client.get(_wege('fin', s)[2]).data)
    assert len(daten['zeilen']) >= 6
    for zeile, wert in daten['zeilen'].items():
        assert TR.euro(wert, 'de') in html, zeile
        assert f'({TR.zahl(wert, "de")} EUR)' in pdf, zeile
    assert V.sha(client.get(_wege('fin', s)[1]).data) in pdf                      # PDF nennt die Summe der JSON-Datei


def test_pruefsummen_auf_der_seite_stimmen_mit_den_dateien(rt, client):
    _jahr(rt)
    s = _fin_stand(rt)
    _an()
    _, html = _html(client, SEITE)
    for pfad in _wege('fin', s)[1:]:
        assert html.count(V.sha(client.get(pfad).data)) == 1, pfad


# --------------------------------------------------------------------------------------------------------------
# P8: reproduzierbar, Vorschau = Freigabe
# --------------------------------------------------------------------------------------------------------------

def test_gleiche_eingabe_gleiche_bytes_p8(rt, monkeypatch):
    _jahr(rt)
    import time
    a = _fin(rt, eigene_frei=True)['dateien']
    time.sleep(1.1)                                                # PDF-Datum hätte Sekundenauflösung
    b = _fin(rt, eigene_frei=True, jetzt=JETZT + timedelta(hours=3))['dateien']
    assert a == b and len(a) == 6


def test_anderer_prozess_gleiche_bytes_p8():
    """Neuer Prozess, andere Zeitzone, andere Hash-Reihenfolge: dieselben Prüfsummen."""
    code = ("import sys, runpy; sys.path.insert(0, '.')\n"
            "from datetime import date\n"
            "from omn import veroeffentlichung as V, veroeffentlichung_dateien as VD\n"
            "M = runpy.run_path('tools/transparenz_testdaten.py')\n"
            "for e in (M['entwurf_fin'](V, 2026), M['entwurf_el'](V, 2026, 1)):\n"
            "    e.update(nr=1, freigabedatum=date(2026, 12, 1), hinweis=M['HINWEIS'])\n"
            "    print([V.sha(i) for _, _, _, i in VD.erzeugen(e)])\n")
    laeufe = []
    for tz, keim in (('UTC', '1'), ('Pacific/Auckland', '77')):
        r = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], cwd=WURZEL, capture_output=True, text=True,
                           env={**os.environ, 'TZ': tz, 'PYTHONHASHSEED': keim, 'SECRET_KEY': 'test'}, timeout=120)
        assert r.returncode == 0, r.stderr
        laeufe.append(r.stdout)
    assert laeufe[0] == laeufe[1] and laeufe[0].count("'") == 24


def test_pdf_metadaten_nur_freigabedatum_p8(rt):
    _jahr(rt)
    dateien = _fin(rt, eigene_frei=True)['dateien']
    kennungen = set()
    for _, s, _, inhalt in dateien[1:]:
        assert b'/CreationDate (D:20270301000000' in inhalt, s
        assert b'/ModDate' not in inhalt
        kennungen.add(re.search(rb'/ID \[<([0-9A-F]{32})><\1>\]', inhalt).group(1))
    assert len(kennungen) == 5


def test_gegenprobe_ohne_festes_datum_waeren_die_bytes_verschieden(rt, monkeypatch):
    """Zeigt, dass der P8-Test wirklich etwas prüft: ohne festes Datum unterscheiden sich zwei Läufe."""
    _jahr(rt)
    import time

    from fpdf import FPDF
    monkeypatch.setattr(FPDF, 'set_creation_date', lambda self, d=None: None)
    a = _fin(rt, eigene_frei=True)['dateien']
    time.sleep(1.1)
    assert a != _fin(rt, eigene_frei=True)['dateien']


def test_gespeichert_wird_genau_die_vorschau(rt):
    _jahr(rt)
    e = _fin(rt, eigene_frei=True)
    s = _freigeben(rt, e)
    assert {(a, sp): i for a, sp, _, i in e['dateien']} == {(d.art, d.sprache): d.inhalt
                                                           for d in V.dateien_von('fin', s)}


def test_andere_datei_aendert_die_pruefsumme_der_vorschau(rt, monkeypatch):
    """Gleiche Zahlen, aber ein anderes PDF (z. B. geänderter Text nach einem Deploy): Freigabe abgelehnt."""
    _jahr(rt)
    alt = _fin(rt, eigene_frei=True)['vorschau_sha']
    original = V.DATEI_ERZEUGER['fin']
    monkeypatch.setitem(V.DATEI_ERZEUGER, 'fin',
                        lambda e, r: [(a, s, n, i + b' ' if s == 'nl' else i) for a, s, n, i in original(e, r)])
    e = _fin(rt, eigene_frei=True)
    with pytest.raises(V.VeroeffentlichungFehler, match=r'neu laden|geändert'):
        V.freigeben('fin', rt, e, alt, True, 'test', JETZT)
    db.session.rollback()
    assert FinVeroeffentlichung.query.count() == 0


def test_vorschau_von_gestern_abgelehnt(rt):
    _jahr(rt)
    e = _fin(rt, eigene_frei=True)
    with pytest.raises(V.VeroeffentlichungFehler, match='anderen Tag'):
        V.freigeben('fin', rt, e, e['vorschau_sha'], True, 'test', JETZT + timedelta(days=1))


@pytest.mark.parametrize('bereich', ['fin', 'el'])
def test_stichtag_nie_nach_dem_freigabedatum(rt, bereich):
    """Auflage aus der Freigabe B4b (12.12.2026). Die Uhr der Buchhaltung steht auf dem 20.12.2026."""
    vortag, tag = (datetime(2026, 12, t, 10, tzinfo=timezone.utc) for t in (19, 20))
    if bereich == 'fin':
        _jahr(rt)

        def entwurf(jetzt):
            return _fin(rt, eigene_frei=True, jetzt=jetzt)
    else:
        _el_jahr(rt)
        js = _zwischenstand(rt)

        def entwurf(jetzt):
            return _el(rt, js, jetzt=jetzt, zeige_stunden=True)
    e = entwurf(vortag)
    assert e['stichtag'] == date(2026, 12, 20) and e['freigabedatum'] == date(2026, 12, 19)
    with pytest.raises(V.VeroeffentlichungFehler, match='Stichtag liegt nach'):
        V.freigeben(bereich, rt, e, e['vorschau_sha'], True, 'test', vortag)
    db.session.rollback()
    assert V.staende(bereich, rt) == []
    s = _freigeben(rt, entwurf(tag), bereich, tag)                 # am selben Tag erlaubt
    assert s.stichtag == V._tag_berlin(s.freigegeben_am)


def test_nicht_darstellbares_zeichen_lehnt_ab(rt):
    """Die PDF-Schrift kann nur Latin-1: lieber ablehnen als still „?“ drucken."""
    _jahr(rt)
    e = _fin(rt, eigene_frei=True)
    daten = {**TR.oeffentliche_daten(e), 'hinweis': {s: 'Prüfung 試験' for s in V.SPRACHEN}}
    with pytest.raises(V.VeroeffentlichungFehler, match='nicht darstellen'):
        VD.bericht_pdf(daten, '0' * 64, 'de')
    from omn import veroeffentlichung_fin as VF
    e = VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=JETZT, hinweis=dict.fromkeys(V.SPRACHEN, 'Prüfung 試験'))
    assert e['dateien'] is None and any('nicht darstellen' in f for f in e['fehler'])


def test_hinweis_im_pdf_als_reiner_text(rt):
    _jahr(rt)
    from omn import veroeffentlichung_fin as VF
    texte = {s: '**Korrektur** <b>Text</b>' for s in V.SPRACHEN}
    e = VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=JETZT, hinweis=texte)
    assert '**Korrektur** <b>Text</b>' in _pdf_klartext(e['dateien'][1][3])


def test_hinweis_auf_der_seite_maskiert(rt, client):
    _jahr(rt)
    _fin_stand(rt, hinweis=dict.fromkeys(V.SPRACHEN, '<script>alert</script> Korrektur'))
    _an()
    _, html = _html(client, SEITE)
    assert '&lt;script&gt;alert' in html and '<script>alert' not in html


# --------------------------------------------------------------------------------------------------------------
# Rueckzug
# --------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('sprache', V.SPRACHEN)
def test_zurueckgezogen_auf_jedem_weg_410_ohne_zahlen(rt, client, sprache):
    _jahr(rt)
    s = _fin_stand(rt)
    _an()
    geld = [TR.euro(w, sprache) for w in json.loads(s.oeffentlich)['zeilen'].values() if w]
    assert any(g in _html(client, SEITE, sprache)[1] for g in geld)                 # Gegenrichtung: vorher sichtbar
    V.rueckziehen('fin', s, 'datenschutz', 'Interner Grund Müller', 'test', SPAETER)
    db.session.commit()
    for pfad in _wege('fin', s):
        r, text = _html(client, pfad, sprache)
        assert r.status_code == 410 and r.mimetype == 'text/html' and r.headers['Cache-Control'] == 'no-store', pfad
        assert TR.datum(V._tag_berlin(SPAETER), sprache) in text
        for geheim in (*geld, 'Müller', 'Interner Grund', 'atenschutz</b>', 'SHA-256'):
            assert geheim not in text, (pfad, geheim)
    r, text = _html(client, SEITE, sprache)
    assert r.status_code == 200 and not any(g in text for g in geld) and 'Müller' not in text
    assert TR.stand_name('fin', 2026, 1, sprache) in text
    assert not TR.verlinkt() and SEITE not in client.get('/sitemap.xml').get_data(as_text=True)


def test_rueckzug_laesst_keinen_aelteren_stand_nachruecken(rt, client):
    _jahr(rt)
    s1 = _fin_stand(rt)
    s2 = _fin_stand(rt, jetzt=SPAETER)
    _an()
    _, html = _html(client, _wege('fin', s1)[0])
    assert 'Er wurde durch Stand 2 ersetzt.' in html
    V.rueckziehen('fin', s2, 'fehler', 'ausreichend langer Grund', 'test', SPAETER)
    db.session.commit()
    _, html = _html(client, SEITE)
    assert 'Finanzen 2026, Stand 2 wurde am' in html and 'class="ft-kacheln' not in html
    assert client.get(_wege('fin', s1)[0]).status_code == 200                     # der alte bleibt an seiner Adresse
    assert TR.verlinkt()


def test_service_worker_und_caches():
    sw = (WURZEL / 'app/static/sw.js').read_text(encoding='utf-8')
    ausschluss = sw.index("if (reqPath.indexOf('/finanzen-und-transparenz') === 0) return;")
    assert ausschluss < sw.index('respondWith') and "'openmyconet-v35'" not in sw
    vorab = re.search(r'(?:ASSETS|PRECACHE\w*|SHELL\w*)\s*=\s*\[(.*?)\]', sw, re.S)
    assert vorab is None or 'transparenz' not in vorab.group(1)


# --------------------------------------------------------------------------------------------------------------
# P9: automatische Sperre
# --------------------------------------------------------------------------------------------------------------

def test_stufenwechsel_sperrt_sofort_und_bleibt_p9(rt, client):
    s, er = _el_stand(rt)
    _an()
    assert all(client.get(p).status_code == 200 for p in _wege('el', s))
    _stufe(er, 'intern')
    assert all(client.get(p).status_code == 410 for p in _wege('el', s))
    _stufe(er, 'oeffentlich')                                      # P9: der erneute Wechsel hebt nichts auf
    assert ER.stand(er)['stufe'] == 'oeffentlich'
    for p in _wege('el', s):
        r, text = _html(client, p)
        assert r.status_code == 410 and 'Eigenleistung 2026, Stand 1 ist derzeit nicht abrufbar.' in text
        assert 'BioComm Node' not in text and 'ertraulich' not in text
    _, html = _html(client, SEITE)
    assert 'BioComm Node' not in html and 'ist derzeit nicht abrufbar' in html and not TR.verlinkt()


def test_vertraulich_sperrt_ebenfalls(rt, client):
    s, er = _el_stand(rt)
    _an()
    _stufe(er, 'vertraulich')
    assert client.get(_wege('el', s)[0]).status_code == 410


def test_nichtoeffentliche_berichtigung_sperrt(rt):
    s, er = _el_stand(rt)
    neu = ER.berichtigung_anlegen(er, 'Bezeichnung falsch', 'test')
    neu.stufe = 'vertraulich'
    _er_fest(neu)
    assert VE.sperre_von(s) is not None


def test_wiederfreigabe_nur_ausdruecklich_mit_grund_und_oeffentlich_p9(rt, client):
    s, er = _el_stand(rt)
    _an()
    with pytest.raises(V.VeroeffentlichungFehler, match='nicht gesperrt'):
        VE.wiederfreigeben(rt, s, 'ausreichend langer Grund', 'test', SPAETER)
    _stufe(er, 'intern')
    with pytest.raises(V.VeroeffentlichungFehler, match='weiterhin nicht'):
        VE.wiederfreigeben(rt, s, 'ausreichend langer Grund', 'test', SPAETER)
    _stufe(er, 'oeffentlich')
    with pytest.raises(V.VeroeffentlichungFehler, match='Grund'):
        VE.wiederfreigeben(rt, s, 'kurz', 'test', SPAETER)
    vorher = client.get(_wege('el', s)[1])
    VE.wiederfreigeben(rt, s, 'Stufe war versehentlich geändert', 'test', SPAETER)
    db.session.commit()
    r = client.get(_wege('el', s)[1])
    assert vorher.status_code == 410 and r.status_code == 200
    assert V.sha(r.data) == TR.datei('el', s, 'json', '--').sha256                 # unverändert derselbe Stand
    _stufe(er, 'intern')                                           # eine neue Änderung sperrt erneut
    assert client.get(_wege('el', s)[0]).status_code == 410


def test_zurueckgezogen_nie_wieder_freigegeben(rt):
    s, er = _el_stand(rt)
    _stufe(er, 'intern')
    _stufe(er, 'oeffentlich')
    V.rueckziehen('el', s, 'vertraulichkeit', 'ausreichend langer Grund', 'test', SPAETER)
    with pytest.raises(V.VeroeffentlichungFehler, match='endgültig'):
        VE.wiederfreigeben(rt, s, 'ausreichend langer Grund', 'test', SPAETER)


def test_wiederfreigabe_unveraenderlich_und_in_der_sicherung(rt):
    s, er = _el_stand(rt)
    _stufe(er, 'intern')
    _stufe(er, 'oeffentlich')
    VE.wiederfreigeben(rt, s, 'ausreichend langer Grund', 'test', SPAETER)
    db.session.commit()
    for sql in ("UPDATE veroeffentlichung_wiederfreigabe SET grund = 'x'", 'DELETE FROM veroeffentlichung_wiederfreigabe'):
        with pytest.raises(DatabaseError):
            db.session.execute(db.text(sql))
        db.session.rollback()
    kenn = EW.kennzahlen()['rechtstraeger'][rt.kurz]['veroeffentlichung']
    soll = V.kennzahlen_rt('el', rt)
    assert soll['wiederfreigaben'] == 1 and kenn == soll
    _ohne_trigger('veroeffentlichung_wiederfreigabe', 'veroeffentlichung_wiederfreigabe_schutz',
                  'DELETE FROM veroeffentlichung_wiederfreigabe')
    assert any('Wiederfreigaben' in f for f in V.wiederherstellung_pruefen('el', rt, soll))


def test_admin_wiederfreigabe_protokolliert(rt, client, superadmin):
    s, er = _el_stand(rt)
    _stufe(er, 'intern')
    _stufe(er, 'oeffentlich')
    pfad = f'/admin/eigenleistung/veroeffentlichung/{s.id}/wiederfreigeben'
    client.post(pfad, data={'grund': 'ausreichend langer Grund'})
    assert VeroeffentlichungWiederfreigabe.query.count() == 0                     # ohne Anmeldung nichts
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get('/admin/eigenleistung/veroeffentlichung').get_data(as_text=True)
    assert 'Automatisch gesperrt' in html and pfad in html
    assert client.get(pfad).status_code in (404, 405) and VeroeffentlichungWiederfreigabe.query.count() == 0
    client.post(pfad, data={'grund': 'ausreichend langer Grund'})
    assert VeroeffentlichungWiederfreigabe.query.count() == 1
    a = AdminAudit.query.filter_by(aktion='veroeffentlichung_wieder_freigegeben').one()
    assert 'ausreichend langer Grund' in a.ziel


# --------------------------------------------------------------------------------------------------------------
# P7: oeffentliche Hinweise
# --------------------------------------------------------------------------------------------------------------

VERBOTEN = [
    ('de', 'Dank einer Zuwendung von 250 € möglich.'), ('de', 'Zweihundert Euro kamen dazu.'),
    ('de', 'Es waren zwölf Stunden mehr.'), ('de', 'Anteil 40 % höher.'), ('de', 'Insgesamt 37 Beiträge.'),
    ('de', 'Wert １２０ korrigiert.'), ('de', 'Wert ½ korrigiert.'), ('de', 'Fragen an a@b.de'),
    ('de', 'Al​pha GmbH'), ('en', 'Thanks to $300 more.'), ('en', 'Eleven additional hours: ten hours.'),
    ('en', 'About 20 percent.'), ('nl', 'Dankzij 80 euro meer.'), ('nl', 'Twintig uur extra.'),
    ('fr', 'Grâce à 45,50 euros.'), ('fr', 'Dix heures de plus.'), ('es', 'Gracias a 99 euros.'),
    ('es', 'Veinte horas más.'), ('de', '2027,50 mehr'), ('de', 'Im Jahr 2027 € 5')]
ERLAUBT = [('de', 'Korrektur zu Stand 1 vom 30.06.2027.'), ('de', 'Das Jahr 2027 ist noch vorläufig.'),
           ('en', 'Correction of version 2 of 30 June 2027.'), ('nl', 'Correctie van versie 2 van 30 juni 2027.'),
           ('fr', 'Correction de la version 2 du 1er juillet 2027.'), ('es', 'Corrección de la versión 2 del 30 de junio de 2027.'),
           ('de', 'Ein Beleg wurde nachgetragen; die Kategorien sind neu geordnet.')]


@pytest.mark.parametrize('sprache,text', VERBOTEN)
def test_hinweis_gesperrt_p7(sprache, text):
    assert H.text_maengel(text, sprache, []), text


@pytest.mark.parametrize('sprache,text', ERLAUBT)
def test_hinweis_erlaubt(sprache, text):
    assert H.text_maengel(text, sprache, []) == []


@pytest.mark.parametrize('text', ['Dank an Alpha GmbH.', 'Dank an die Alpha!', 'Dank an ALPHA-GMBH', 'Danke, Müllers!',
                                  'Danke Erika Mueller', 'Merci Muller'])
@pytest.mark.parametrize('sprache', V.SPRACHEN)
def test_bekannte_namen_in_jeder_sprachfassung_gesperrt_p7(rt, text, sprache):
    _jahr(rt)
    _fest(rt, 'einnahme', 5000, date(2026, 8, 1), kat='zuwendung', gegenpartei='Erika Müller')
    namen = H.bekannte_namen(rt)
    if text == 'Merci Muller':                                    # andere Schreibweise: dokumentierte Grenze
        assert 'nicht sicher' in H.GRENZEN and H.text_maengel(text, sprache, namen) == []
        return
    assert any('Namen' in m for m in H.text_maengel(text, sprache, namen))


def test_eigener_name_und_gewoehnliche_woerter_erlaubt(rt):
    _jahr(rt)
    assert H.text_maengel(f'{rt.name} hat einen Beleg nachgetragen. OpenMycoNet dankt.', 'de', H.bekannte_namen(rt)) == []


@pytest.mark.parametrize('sprache', V.SPRACHEN)
def test_von_hand_bearbeitete_fassung_verhindert_die_freigabe_p7(rt, client, superadmin, sprache):
    """Auch wenn nur EINE Fassung den Betrag nennt und das Formular direkt abgeschickt wird."""
    _jahr(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    from omn import veroeffentlichung_fin as VF
    texte = {**HINWEIS, sprache: 'Alpha GmbH: 250 €'}
    e = VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=B.jetzt(), hinweis=texte)
    assert e['dateien'] is None
    daten = {'jahr': '2026', 'eigene_frei': '1', 'vorschau_sha': e['vorschau_sha'], 'bestaetigt': '1',
             **{f'hinweis_{s}': t for s, t in texte.items()}}
    r = client.post('/admin/buchhaltung/veroeffentlichung/freigeben', data=daten)
    assert r.status_code == 400 and FinVeroeffentlichung.query.count() == 0
    assert f'Hinweis {sprache.upper()}' in r.get_data(as_text=True)


def test_hinweis_nur_vollstaendig_in_fuenf_sprachen(rt):
    _jahr(rt)
    assert 'es fehlt' in H.pruefen(rt, {**HINWEIS, 'es': ' '})[0]
    assert H.pruefen(rt, {'de': '  '}) == [] and H.pruefen(rt, HINWEIS) == []


def test_deutscher_text_wird_vor_der_uebermittlung_geprueft_p7(rt, monkeypatch):
    _jahr(rt)
    gesendet = []
    monkeypatch.setattr(uebersetzung, 'aktiv', lambda: True)
    monkeypatch.setattr(uebersetzung, 'uebersetze', lambda t, von, nach: gesendet.append(nach) or f'{nach}: Text')
    for text in ('Dank an Alpha GmbH.', 'Dank für 250 €.', '  '):
        with pytest.raises(V.VeroeffentlichungFehler):
            H.uebersetzen(rt, text)
    assert gesendet == []                                         # nichts hat das System verlassen
    erg = H.uebersetzen(rt, 'Ein Beleg wurde nachgetragen.')
    assert gesendet == ['en', 'nl', 'fr', 'es'] and set(erg) == set(V.SPRACHEN)


def test_admin_uebersetzen_und_vorschau_aendern_nichts(rt, client, superadmin, monkeypatch):
    _jahr(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    monkeypatch.setattr(uebersetzung, 'aktiv', lambda: True)
    monkeypatch.setattr(uebersetzung, 'uebersetze', lambda t, von, nach: f'Vorschlag {nach}')
    r = client.post('/admin/buchhaltung/veroeffentlichung',
                    data={'jahr': '2026', 'eigene_frei': '1', 'hinweis_de': 'Beleg nachgetragen.', 'uebersetzen': '1'})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'Vorschlag fr' in html and H.GRENZEN in html
    assert FinVeroeffentlichung.query.count() == 0


# --------------------------------------------------------------------------------------------------------------
# Admin: Vorschau, Freigabe, Schalter
# --------------------------------------------------------------------------------------------------------------

def test_admin_ansehen_zeigt_genau_die_spaeteren_dateien(rt, client, superadmin, monkeypatch):
    _jahr(rt)
    monkeypatch.setattr(B, 'jetzt', lambda: JETZT)
    daten = {'jahr': '2026', 'eigene_frei': '1', **{f'hinweis_{s}': t for s, t in HINWEIS.items()}}
    ziel = '/admin/buchhaltung/veroeffentlichung'
    assert client.post(f'{ziel}/ansehen', data={**daten, 'was': 'json'}).status_code in (302, 401, 403)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    gesehen = {w: client.post(f'{ziel}/ansehen', data={**daten, 'was': w})
               for w in ('json', *(f'pdf-{s}' for s in V.SPRACHEN), *(f'seite-{s}' for s in V.SPRACHEN))}
    assert {w: r.status_code for w, r in gesehen.items() if r.status_code != 200} == {}
    assert all('no-store' in r.headers['Cache-Control'] for r in gesehen.values())
    for s in V.SPRACHEN:
        html = gesehen[f'seite-{s}'].get_data(as_text=True)
        assert 'Vorschau – nicht öffentlich' in html and HINWEIS[s] in html and f'{SEITE}/2026' not in html
    assert client.post(f'{ziel}/ansehen', data={**daten, 'was': 'pdf-it'}).status_code == 404
    assert FinVeroeffentlichung.query.count() == 0
    from omn import veroeffentlichung_fin as VF
    sha = VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=JETZT, hinweis=HINWEIS)['vorschau_sha']
    client.post(f'{ziel}/freigeben', data={**daten, 'vorschau_sha': sha, 'bestaetigt': '1'})
    s = FinVeroeffentlichung.query.one()
    assert json.loads(s.hinweis) == HINWEIS
    for d in V.dateien_von('fin', s):
        assert gesehen['json' if d.art == 'json' else f'pdf-{d.sprache}'].data == d.inhalt, (d.art, d.sprache)


def test_admin_el_ansehen_und_freigeben(rt, client, superadmin, monkeypatch):
    monkeypatch.setattr(B, 'jetzt', lambda: JETZT)
    _er_fest(_ergebnis(rt, stufe='oeffentlich'))
    _el_jahr(rt)
    js = _zwischenstand(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    daten = {'js': str(js.id), 'zeige_stunden': '1'}
    ziel = '/admin/eigenleistung/veroeffentlichung'
    r = client.post(f'{ziel}/ansehen', data={**daten, 'was': 'seite-fr'})
    assert r.status_code == 200 and 'sans assistance de l’IA' in r.get_data(as_text=True)
    html = client.get(f'{ziel}?js={js.id}&zeige_stunden=1').get_data(as_text=True)
    sha = re.search(r'name="vorschau_sha" value="([0-9a-f]{64})"', html).group(1)
    client.post(f'{ziel}/freigeben', data={**daten, 'vorschau_sha': sha, 'bestaetigt': '1'})
    assert ElVeroeffentlichung.query.count() == 1


def test_schalter_nur_mit_grundlage_und_gueltigem_stand(rt, client, superadmin):
    from test_sporist_stufe_a import _formular
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    grund = {'transparenz_sichtbar': '1', 'transparenz_grundlage': 'Datenschutzerklärung geprüft am 01.02.2027'}
    assert client.post('/admin/einstellungen', data=_formular(**grund)).status_code == 400        # kein Stand
    _jahr(rt)
    _fin_stand(rt)
    ohne = {**grund, 'transparenz_grundlage': ''}
    assert client.post('/admin/einstellungen', data=_formular(**ohne)).status_code == 400         # keine Grundlage
    assert E.wert('transparenz_sichtbar') is False
    assert client.post('/admin/einstellungen', data=_formular(**grund)).status_code == 302
    assert E.wert('transparenz_sichtbar') is True and E.wert('zahlungen_freigegeben') is False


def test_veroeffentlichen_laesst_finanzdaten_unveraendert(rt, client):
    _jahr(rt)

    def abbild():
        return [db.session.execute(db.text(f'SELECT * FROM {t} ORDER BY id')).fetchall()
                for t in ('buchung', 'zahlungseingang', 'foerderer', 'fin_kategorie')]
    vorher = abbild()
    s = _fin_stand(rt, hinweis=HINWEIS)
    _an()
    for p in (SEITE, *_wege('fin', s)):
        client.get(p)
    assert abbild() == vorher and V.kette_pruefen('fin', rt) == []


# --------------------------------------------------------------------------------------------------------------
# Eigenleistung ueber mehrere Jahre, Datenschutzerklaerung, Testdaten-Skript
# --------------------------------------------------------------------------------------------------------------

def test_jahressumme_nur_aus_veroeffentlichten_jahren(rt, client, monkeypatch):
    daten = {}

    def stand(jahr, nr=1):
        return type('S', (), {'jahr': jahr, 'nr': nr, 'freigegeben_am': JETZT})()
    for jahr, h in ((2025, 100), (2026, 250)):
        daten[jahr] = {'format': 1, 'bereich': 'el', 'jahr': jahr, 'art': 'endgueltig', 'stichtag': f'{jahr}-12-31',
                       'zeilen': {'stunden': h}, 'dritte_vorhanden': False, 'ergebnisse': [], 'nr': 1,
                       'freigegeben_am': '2027-03-01', 'hinweis': None}
    monkeypatch.setattr(V, 'staende', lambda b, r: [stand(2025), stand(2026)] if b == 'el' else [])
    monkeypatch.setattr(V, 'dateien_von', lambda b, s: [
        type('D', (), {'art': a, 'sprache': sp, 'sha256': '0', 'inhalt': json.dumps(daten[s.jahr])})()
        for a, sp in V.DATEIEN_SOLL])
    weg = set()
    monkeypatch.setattr(TR, 'zustand', lambda b, s: (TR.GESPERRT, None) if s.jahr in weg else (TR.GUELTIG, None))
    assert '2025–2026: 350 h' in TR.seite('de')['jahressumme']
    weg.add(2025)
    assert TR.seite('de')['jahressumme'] is None                   # gesperrtes Jahr nie über die Summe erkennbar


def test_datenschutz_zwei_gleiche_standangaben():
    """Oben (ui.stand) und in Abschnitt 20 muss dasselbe Datum stehen -- war vom 03. bis 12.12.2026 verschieden."""
    for s in V.SPRACHEN:
        tag = TR.datum(RECHTSTEXTE['stand'], s)
        assert RECHTSTEXTE[s]['ui']['stand'].endswith(tag), s
        assert RECHTSTEXTE[s]['datenschutz']['abschnitte'][-1]['html'].endswith(f'{tag}.</p>'), s


def test_testdaten_skript_nur_ausdruecklich_und_nie_auf_dem_server(rt, monkeypatch):
    import runpy
    M = runpy.run_path(str(WURZEL / 'tools/transparenz_testdaten.py'))
    monkeypatch.delenv('CI', raising=False)
    monkeypatch.setattr(sys, 'argv', ['transparenz_testdaten.py'])
    with pytest.raises(SystemExit, match='Abbruch'):
        M['main']()
    if db.engine.dialect.name == 'sqlite':
        _jahr(rt)
        with pytest.raises(SystemExit, match='schon Buchungen'):
            M['anlegen']()
    else:
        with pytest.raises(SystemExit, match='nie auf den Server'):
            M['anlegen']()


def test_testdaten_ergeben_eine_vollstaendige_seite(app, client):
    """Was Lighthouse und pa11y in der CI sehen (nur SQLite, wie dort)."""
    if db.engine.dialect.name != 'sqlite':
        pytest.skip('Skript läuft nur auf SQLite')
    import runpy
    runpy.run_path(str(WURZEL / 'tools/transparenz_testdaten.py'))['anlegen']()
    _, html = _html(client, SEITE)
    assert html.count('class="ft-stand"') == 2 and 'Beispieldaten' in html


def test_freigabedatum_ist_der_berliner_tag(rt):
    _jahr(rt)
    spaet = datetime(2027, 3, 1, 23, 30, tzinfo=timezone.utc)      # in Berlin schon der 2. März
    assert _fin(rt, eigene_frei=True, jetzt=spaet)['freigabedatum'] == date(2027, 3, 2)


@pytest.mark.parametrize('website', ['https://www.openmyconet.de', 'https://www.openmyconet.org'])
def test_bericht_pdf_nennt_hauptdomain(rt, monkeypatch, website):
    """Umzug auf .org: die Fundstelle im Bericht folgt omn/adressen.py."""
    import fpdf

    from omn import adressen
    _jahr(rt)
    daten = TR.oeffentliche_daten(_fin(rt, eigene_frei=True))
    texte, original = [], fpdf.FPDF.normalize_text
    monkeypatch.setattr(fpdf.FPDF, 'normalize_text', lambda self, x: (texte.append(x), original(self, x))[1])
    monkeypatch.setattr(adressen, 'WEBSITE', website)
    assert VD.bericht_pdf(daten, '0' * 64, 'de').startswith(b'%PDF')
    text = ''.join(texte)
    assert website + TR.PFAD in text and text.count('openmyconet.') == text.count(website[12:])
