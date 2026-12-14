"""Oeffentlicher Bereich „Presse & Medien“, Stufe P3 (13.12.2026): nur Freigegebenes, Ruecknahme, PDF, Suchmaschinen."""
import io
import json
import re
import sys
from pathlib import Path

import fpdf
import pytest

from omn import presse as P
from omn import presse_bilder as PB
from omn import presse_pdf
from omn.extensions import db
from omn.models import Pressebild, Presseeintrag, Pressemitteilung, PressemitteilungFassung, PressemitteilungLink

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import presse_testdaten

PDF = {}
DE, EN = '/presse/mitteilungen/beispiel', '/presse/mitteilungen/example'


@pytest.fixture()
def daten(app):
    with app.app_context():
        presse_testdaten._schreiben()
        yield


def _f(sprache='de'):
    return PressemitteilungFassung.query.filter_by(sprache=sprache).one()


def _text(client, pfad, status=200):
    r = client.get(pfad)
    assert r.status_code == status, pfad
    return r.get_data(as_text=True)


@pytest.fixture(autouse=True)
def _mitschnitt(monkeypatch):
    """Merkt sich das zuletzt erzeugte PDF und jeden Text, den fpdf hineinschreibt (kein PDF-Leser im Projekt)."""
    original = fpdf.FPDF.normalize_text

    def mit(self, text):
        if PDF.get('pdf') is not self:
            PDF.update(pdf=self, texte=[])
        PDF['texte'].append(text)
        return original(self, text)
    PDF.clear()
    monkeypatch.setattr(fpdf.FPDF, 'normalize_text', mit)


def _pdf_text(inhalt):
    """Text des gerade erzeugten PDF; inhalt muss dieses PDF sein (sonst waere der Mitschnitt veraltet)."""
    assert inhalt.startswith(b'%PDF') and PDF.get('pdf') is not None
    text = '\n'.join(PDF['texte'])
    PDF['fertig'] = PDF.pop('pdf')
    return text


# --- Sichtbarkeit -------------------------------------------------------------------------------------------------

def test_leere_seite(client):
    html = _text(client, '/presse')
    assert 'noch keine Pressemitteilung' in html and 'kein Bildmaterial' in html
    assert 'In den Medien' not in html and 'id="medien"' not in html and 'themenberichte' not in html
    assert '+49 6181 4346300' in html and 'Wo wir stehen' in html
    assert 'noindex' in _text(client, '/presse/bilder')
    _text(client, '/presse/themenberichte', 404)
    assert '/presse/' not in _text(client, '/sitemap.xml')


@pytest.mark.parametrize('lang', ['de', 'en', 'nl', 'fr', 'es'])
def test_alle_sprachen(client, daten, lang):
    for pfad in ('/presse', '/presse/bilder'):
        html = _text(client, f'{pfad}?lang={lang}')
        assert f'<html lang="{lang}"' in html
        ziel = pfad if lang == 'de' else f'{pfad}?lang={lang}'
        assert f'<link id="canonical" rel="canonical" href="https://www.openmyconet.de{ziel}">' in html
        assert html.count('rel="alternate" hreflang=') == 6


def test_entwurf_nirgends_oeffentlich(client, daten):
    f = _f()
    f.status, f.slug, f.veroeffentlicht_am = 'entwurf', None, None
    m = Pressemitteilung(original_sprache='de', fassungen=[PressemitteilungFassung(
        sprache='de', status='entwurf', titel='GEHEIM', teaser='GEHEIM', inhalt='<p>GEHEIM</p>', slug='geheim')])
    db.session.add(m)
    db.session.commit()
    for pfad in ('/presse', '/presse/bilder', '/sitemap.xml', '/llms.txt', EN):
        assert 'GEHEIM' not in _text(client, pfad) and 'geheim' not in _text(client, pfad)
    assert '/mitteilungen/beispiel' not in _text(client, '/presse')
    _text(client, DE, 404)


def test_offene_aenderung_bleibt_verborgen(client, daten):
    f = _f()
    f.titel, f.inhalt, f.teaser = 'GEHEIM', '<p>GEHEIM</p>', 'GEHEIM'
    db.session.commit()
    for pfad in ('/presse', DE, '/llms.txt'):
        assert 'GEHEIM' not in _text(client, pfad)
    assert 'GEHEIM' not in _pdf_text(client.get(DE + '/pdf').data)


def test_ruecknahme_410_ohne_inhalt(client, daten):
    P.zuruecknehmen(_f())
    db.session.commit()
    for pfad in (DE, DE + '/pdf'):
        html = _text(client, pfad, 410)
        assert 'nicht mehr verfügbar' in html and 'Platine' not in html
    assert DE not in _text(client, '/presse') and DE not in _text(client, '/sitemap.xml')
    en = _text(client, EN)                       # die andere Sprache bleibt, verweist aber nicht mehr auf Deutsch
    assert DE not in en and 'hreflang="de"' not in en


def test_archiv_bleibt_erreichbar(client, daten):
    P.status_wechseln(_f(), 'archivieren')
    db.session.commit()
    assert 'Archivierte Mitteilung' in _text(client, DE)
    html = _text(client, '/presse')
    assert 'Ältere Mitteilungen' in html and DE in html.split('ps-archiv')[1]
    assert DE in _text(client, '/sitemap.xml')


# --- Mitteilung ---------------------------------------------------------------------------------------------------

def test_seite_in_sprache_der_fassung(client, daten):
    en = _text(client, EN)
    assert '<html lang="en"' in en and 'Press contact' in en and 'About OpenMycoNet' in en
    assert client.get(DE + '?lang=en').headers['Location'] == EN
    assert '<html lang="de"' in _text(client, DE + '?lang=fr')         # gibt es nicht: bleibt deutsch
    de = _text(client, DE)
    assert set(re.findall(r'data-lang="(\w\w)"', de)) == {'de', 'en'}   # Sprachwahl nur mit vorhandenen Fassungen
    assert f'href="{EN}"' in de
    uebersicht = _text(client, '/presse?lang=fr')
    assert DE in uebersicht and EN not in uebersicht and 'Deutsch' in uebersicht


def test_suchmaschinen(client, daten):
    html = _text(client, DE)
    w = 'https://www.openmyconet.de'
    assert f'rel="canonical" href="{w}{DE}"' in html and f'hreflang="en" href="{w}{EN}"' in html
    assert f'hreflang="x-default" href="{w}{DE}"' in html and 'hreflang="fr"' not in html
    bild = _f().oeff_bild
    assert f'property="og:image" content="{w}/presse/bilder/{bild.id}/og"' in html
    ld = [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.DOTALL)]
    artikel = next(x for x in ld if x.get('@type') == 'Article')
    assert artikel['headline'].startswith('BEISPIEL') and artikel['inLanguage'] == 'de'
    karte = _text(client, '/sitemap.xml')
    assert f'<loc>{w}{DE}</loc>' in karte and f'<loc>{w}{EN}</loc>' in karte and '/presse/bilder</loc>' in karte
    from xml.etree import ElementTree
    ElementTree.fromstring(karte)
    assert DE in _text(client, '/llms.txt')


def test_titel_wird_maskiert(client, daten):
    f = _f()
    f.oeff_titel = '</script><script>alert(1)</script>'
    db.session.commit()
    for pfad in (DE, '/presse'):
        assert '<script>alert(1)' not in _text(client, pfad)


def test_portal_link(client, daten):
    f = _f()
    f.links.append(PressemitteilungLink(portal='openPR', url='https://www.openpr.de/x'))
    db.session.commit()
    assert 'https://www.openpr.de/x' in _text(client, DE)
    assert 'openPR' not in _text(client, '/presse')


# --- Bilder -------------------------------------------------------------------------------------------------------

def test_bildauslieferung(client, daten):
    b, ki = Pressebild.query.order_by(Pressebild.id).all()
    r = client.get(f'/presse/bilder/{b.id}/download')
    assert r.status_code == 200 and r.headers['Cache-Control'] == 'no-cache'
    assert re.fullmatch(r'attachment; filename=OpenMycoNet_platine-beispiel_\d+\.jpg', r.headers['Content-Disposition'])
    for name in ('web-480', 'web-960', 'web-1600', 'og'):
        assert client.get(f'/presse/bilder/{b.id}/{name}').status_code == 200
    for name in ('quelle', 'vorschau', '..%2Fquelle', 'x'):
        assert client.get(f'/presse/bilder/{b.id}/{name}').status_code == 404
    assert client.get('/presse/bilder/99999999999999/og').status_code == 404
    # „Nur auf Anfrage“: Ansicht ja, Download nein
    assert client.get(f'/presse/bilder/{ki.id}/download').status_code == 404
    html = _text(client, '/presse/bilder')
    assert f'/presse/bilder/{ki.id}/download' not in html and 'Nutzung anfragen' in html
    assert 'KI-generierte Illustration, kein Foto' in html and 'Beispielwerkzeug' in html
    assert 'Technische Visualisierung, kein Foto · Entwurf, noch nicht gefertigt' in html


def test_bildruecknahme_wirkt_ueberall(client, daten):
    b = _f().oeff_bild
    adressen = [f'/presse/bilder/{b.id}/{n}' for n in PB.OEFFENTLICHE_DATEIEN]
    assert 'Beispielbild' in _pdf_text(client.get(DE + '/pdf').data)
    PB.freigabe_zuruecknehmen(b)
    db.session.commit()
    assert {client.get(a).status_code for a in adressen} == {404}
    for pfad in ('/presse', '/presse/bilder', DE, EN):
        assert f'/presse/bilder/{b.id}/' not in _text(client, pfad)
    assert 'og-image.jpg' in _text(client, DE)
    pdf = client.get(DE + '/pdf').data
    assert 'Beispielbild' not in _pdf_text(pdf)
    assert len(PDF['fertig'].image_cache.images) == 1                  # nur noch das Logo


def test_svg_nur_auf_anfrage_nicht_freigebbar():
    b = Pressebild(format='svg', kategorie='logo', art='logo', entwicklungsstand='keiner', urheber='x', bildnachweis='x',
                   nutzung='anfrage')
    assert any('SVG' in x for x in PB.fehlt_noch(b))


def test_svg_logo(client, daten):
    from werkzeug.datastructures import FileStorage
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 80"><rect width="200" height="80"/></svg>'
    b = PB.hochladen(FileStorage(io.BytesIO(svg), 'logo.svg'), 'x')
    PB.angaben_setzen(b, {'kategorie': 'logo', 'art': 'logo', 'entwicklungsstand': 'keiner', 'nutzung': 'frei',
                          'urheber': 'x', 'bildnachweis': 'x', 'titel': 'Logo', 'unterschrift': 'L', 'alternativtext': 'L'})
    PB.freigeben(b, PB.stand(b), True, 'x')
    f = _f()
    f.bild = f.oeff_bild = b
    db.session.commit()
    r = client.get(f'/presse/bilder/{b.id}/download')
    assert r.mimetype == 'image/svg+xml' and 'sandbox' in r.headers['Content-Security-Policy']
    assert f'src="/presse/bilder/{b.id}/download"' in _text(client, '/presse/bilder')
    assert 'og-image.jpg' in _text(client, DE)
    assert client.get(DE + '/pdf').status_code == 200


# --- PDF ----------------------------------------------------------------------------------------------------------

def test_pdf_inhalt_und_zeichen(client, daten):
    r = client.get(DE + '/pdf')
    assert r.mimetype == 'application/pdf' and r.headers['Link'].startswith('<https://www.openmyconet.de' + DE)
    t = ' '.join(_pdf_text(r.data).split())
    for erwartet in ('PRESSEMITTEILUNG', '„Anführungszeichen“', '– und 12 €', 'Prüfung im Labor', 'Wie es weitergeht',
                     'Technische Visualisierung, kein Foto', 'Über OpenMycoNet', 'Robert Jank', '+49 6181 4346300',
                     'https://www.openmyconet.de' + DE):
        assert erwartet in t, erwartet
    assert 'ENTWURF' not in t
    assert 'PRESS RELEASE' in _pdf_text(client.get(EN + '/pdf').data)


def test_pdf_fremde_zeichen():
    assert presse_pdf.sauber('œ ñ ß é → ₂ 漢') == 'œ ñ ß é -> 2 ?'


def test_pdf_langer_text(app, daten):
    with app.test_request_context():
        g_werte = dict(titel='T' * 200, untertitel='', teaser='', inhalt='<p>Wort &amp; Satz. </p>' * 200, datum='1',
                       geaendert='2', url='', kontakt={'name': 'n', 'telefon': 't', 'mail': 'm'})
        text = _pdf_text(presse_pdf.erzeugen('fr', entwurf=True, **g_werte))
        assert len(PDF['fertig'].pages) > 2 and 'Wort & Satz.' in text and '&amp;' not in text


def test_admin_vorschau_und_entwurf_pdf(client, daten, superadmin):
    from conftest import eingeloggt
    f = _f()
    assert client.get(f'/admin/presse/mitteilungen/fassung/{f.id}/pdf').status_code == 302
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    f.titel = 'Neuer Arbeitstitel'
    db.session.commit()
    r = client.get(f'/admin/presse/mitteilungen/fassung/{f.id}/pdf')
    text = _pdf_text(r.data)
    assert 'ENTWURF' in text and 'Neuer Arbeitstitel' in text
    assert 'no-store' in r.headers['Cache-Control']
    html = _text(client, f'/admin/presse/mitteilungen/fassung/{f.id}/vorschau')
    assert 'Neuer Arbeitstitel' in html and 'rel="canonical"' not in html and 'noindex' in html


# --- Medienberichte und Rahmen ------------------------------------------------------------------------------------

def test_medienberichte_getrennt(client, app):
    with app.app_context():
        for bezug, titel in (('openmyconet', 'Bericht ueber uns'), ('thema', 'Allgemeiner Bericht')):
            db.session.add(Presseeintrag(titel=titel, url='https://example.com/' + bezug, quelle='Q', anreissertext='A',
                                         veroeffentlicht=True, bezug=bezug, art='podcast'))
        db.session.commit()
    html = _text(client, '/presse')
    assert 'Bericht ueber uns' in html and 'Allgemeiner Bericht' not in html
    assert 'OpenMycoNet in den Medien' in html and 'Podcast' in html and '/presse/themenberichte' in html
    themen = _text(client, '/presse/themenberichte')
    assert 'Allgemeiner Bericht' in themen and 'Bericht ueber uns' not in themen


def test_menue_und_medienseite(client):
    html = _text(client, '/presse')
    menue = html.split('id="hauptmenue"')[1].split('</nav>')[0]
    assert '<a href="/presse" aria-current="page">Presse &amp; Medien</a>' in menue
    assert '<a href="/medien.html">Medien</a>' in menue          # eigener Menuepunkt (wieder seit 14.12.2026)
    assert 'href="/medien.html"' in html
    en = _text(client, '/medien.html?lang=en')
    assert '<link rel="canonical" href="https://www.openmyconet.de/medien.html?lang=en">' in en and 'href="/presse"' in en


def test_serviceworker_laesst_presse_aus():
    js = (Path(__file__).resolve().parent.parent / 'app/static/sw.js').read_text(encoding='utf-8')
    assert "reqPath === '/presse' || reqPath.indexOf('/presse/') === 0) return" in js


def test_testdaten_nie_auf_dem_server(app, monkeypatch):
    monkeypatch.delenv('CI', raising=False)
    monkeypatch.setattr(sys, 'argv', ['x'])
    with pytest.raises(SystemExit):
        presse_testdaten.main()
    with app.app_context():
        monkeypatch.setattr(db.engine.dialect, 'name', 'postgresql')
        with pytest.raises(SystemExit, match='SQLite'):
            presse_testdaten.anlegen()
        assert Pressemitteilung.query.count() == 0


def test_beispielinhalte_werden_nicht_ausgeliefert():
    """Robby 13.12.2026: kein Beispielinhalt auf dem Server. Das Skript bleibt beim Deploy aussen vor, und in den
    mitgelieferten Texten steht nichts Erfundenes."""
    wurzel = Path(__file__).resolve().parent.parent
    assert '/tools/presse_testdaten.py' in (wurzel / 'deploy/deploy-exclude.txt').read_text(encoding='utf-8').split()
    texte = (wurzel / 'omn/daten/seiten/presse.json').read_text(encoding='utf-8')
    assert 'BEISPIEL' not in texte and 'rfunden' not in texte
    treffer = [p.name for p in (wurzel / 'migrations/versions').glob('*.py')
               if 'BEISPIEL' in p.read_text(encoding='utf-8')]
    assert not treffer


# --- Steckbrief, Presse-Adresse, Seitenumbruch ----------------------------------------------------------------------

def test_steckbrief_als_download(client, app, monkeypatch, tmp_path):
    from omn.site_live import STECKBRIEF_PDF
    de, en = STECKBRIEF_PDF
    assert de not in _text(client, '/presse')              # ohne Datei kein Knopf
    for name in STECKBRIEF_PDF:
        (tmp_path / name).write_bytes(b'x' * 2_900_000)
    monkeypatch.setattr(app, 'static_folder', str(tmp_path))
    html = _text(client, '/presse')
    knopf = re.search(r'<a class="ps-knopf ps-haupt" href="([^"]+)" download>(.*?)</a>', html)
    assert knopf[1] == '/' + de and '2,9 MB' in knopf[2] and '/' + en in html
    assert f'ps-haupt" href="/{en}"' in _text(client, '/presse?lang=fr')


def test_presse_adresse_an_einer_stelle(client, daten, monkeypatch):
    from omn import presse_seite
    seiten = ('/presse', '/presse/bilder', DE)
    assert presse_seite.PRESSE_MAIL is None                # bis das Postfach eingerichtet und getestet ist
    for pfad in seiten:
        assert 'mailto:kontakt@openmyconet.de' in _text(client, pfad)
    monkeypatch.setattr(presse_seite, 'PRESSE_MAIL', 'presse@openmyconet.de')
    for pfad in seiten:
        html = _text(client, pfad)
        assert 'mailto:presse@openmyconet.de' in html and 'kontakt@openmyconet.de' not in html
    text = _pdf_text(client.get(DE + '/pdf').data)
    assert 'presse@openmyconet.de' in text and 'kontakt@' not in text


def _seiten(app, inhalt, bild=True, tmp=None):
    angaben = dict(titel='Kurzer Titel', untertitel='Untertitel', teaser='', inhalt=inhalt, datum='1', geaendert='',
                   url='https://www.openmyconet.de/x', kontakt={'name': 'n', 'telefon': 't', 'mail': 'm'})
    if bild:
        from PIL import Image
        Image.new('RGB', (1500, 1000), 'green').save(tmp / 'b.jpg')
        angaben.update(bild_pfad=tmp / 'b.jpg', bild_text='Text', bild_angaben='Nachweis')
    with app.test_request_context():
        return len(re.findall(rb'/Type /Page\b(?!s)', presse_pdf.erzeugen('de', **angaben)))


def test_pdf_kurze_mitteilung_bleibt_auf_einer_seite(app, tmp_path):
    satz = '<p>' + 'Ein Satz mit mehreren Woertern zum Pruefen. ' * 9 + '</p>'
    assert _seiten(app, satz * 2, tmp=tmp_path) == 1
    assert _seiten(app, satz * 3, tmp=tmp_path) == 1       # nur mit verkleinertem Bild
    assert _seiten(app, satz * 9, tmp=tmp_path) == 2
    assert _seiten(app, satz * 5, bild=False) == 1


def test_pdf_ueberschrift_nie_allein_am_seitenende(app):
    """Kopf (einziger Text in 11,5 pt) und der Absatz danach (einziger Link) muessen auf derselben Seite stehen."""
    seiten = set()
    with app.test_request_context():
        for zeilen in range(15, 40):
            pdf = presse_pdf._aufbauen(
                'de', titel='T', untertitel='', teaser='', datum='1', geaendert='', url='',
                kontakt={'name': 'n', 'telefon': 't', 'mail': 'm'},
                inhalt='<p>Zeile</p>' * zeilen + '<h2>Kopf</h2><p><a href="https://x.de/">Danach</a></p>')
            kopf = [n for n, s in pdf.pages.items() if b' 11.50 Tf' in bytes(s.contents)]
            link = [n for n, s in pdf.pages.items() if s.annots]
            assert kopf == link and len(kopf) == 1, zeilen
            seiten |= set(kopf)
    assert seiten == {1, 2}                                # beide Faelle kamen vor
