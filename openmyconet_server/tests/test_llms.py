"""/llms.txt + /llms-full(-en).txt: Textfassung fuer KI-Assistenten, erzeugt aus
translations.json (omn/llms.py, Gruppen aus omn/wissensbasis.py)."""
import pytest

from omn.i18n import TRANSLATIONS
from omn.llms import ECKDATEN, GRUPPEN_SEITE, NICHT_IM_VOLLTEXT, SEITEN, SEITEN_GRUPPEN, WEBSITE, _url
from omn.wissensbasis import GROUPS, aktuelle_abschnitte, clean

URLS = ['/llms.txt', '/llms-full.txt', '/llms-full-en.txt']


@pytest.mark.parametrize('url', URLS)
def test_antwort_und_header(client, url):
    r = client.get(url)
    assert r.status_code == 200
    assert r.headers['Content-Type'] == 'text/plain; charset=utf-8'
    # Textfassung soll den HTML-Seiten in Suchmaschinen keine Konkurrenz machen
    assert r.headers['X-Robots-Tag'] == 'noindex'
    assert r.headers['Link'] == f'<{WEBSITE}/>; rel="canonical"'


def test_llms_txt_inhalt(client):
    text = client.get('/llms.txt').get_data(as_text=True)
    assert text.startswith('# OpenMycoNet\n')
    # Einordnung + Eckdaten kommen aus den freigegebenen Seitentexten (seit Etappe 6, 28.11.2026), nicht aus einer Kopie
    from omn.projektstand import projektstand
    from omn.seitentexte import Seitentexte
    for lang in ('de', 'en'):
        assert clean(Seitentexte('biocomm', lang)('bdl2_wichtig_2')) in text
        for _, datei, keys in ECKDATEN:
            for key in keys:
                assert clean(Seitentexte(datei, lang)(key)) in text
        for b in projektstand(lang)['bereiche']:
            assert clean(b['kurz']) in text
    for pfad, _, _ in SEITEN:
        assert f'({_url(pfad, "de")})' in text
        assert f'({_url(pfad, "en")})' in text
    for gruppe, _ in SEITEN_GRUPPEN:
        assert f"## {gruppe['de']}\n" in text and f"### {gruppe['en']}\n" in text
    assert f'{WEBSITE}/llms-full.txt' in text and f'{WEBSITE}/llms-full-en.txt' in text
    assert '<' not in text.replace('<https', '')  # kein HTML durchgerutscht


@pytest.mark.parametrize('lang, url', [('de', '/llms-full.txt'), ('en', '/llms-full-en.txt')])
def test_volltext_enthaelt_alle_themen(client, lang, url):
    text = client.get(url).get_data(as_text=True)
    for slug, titel, absaetze in aktuelle_abschnitte(TRANSLATIONS, lang):
        if slug in NICHT_IM_VOLLTEXT:
            assert f'## {titel}\n' not in text or slug != 'entwicklungsstand'
            continue
        assert f'## {titel}\n' in text
        for absatz in absaetze:
            assert absatz in text
    # die FAQ der Datenlabor-Seite (fiel beim Chatbot frueher weg) ist drin – seit Etappe 3 von der neuen Seite
    from omn.seitentexte import Seitentexte
    B = Seitentexte('biocomm', lang)
    assert clean(B('bdl2_faq_1_q')) in text and clean(B('bdl2_faq_1_a1')) in text
    # Kurzbeschreibung = freigegebene Fassung der neuen Startseite, nicht mehr die alte meta_desc_index
    assert clean(Seitentexte('startseite', lang)('meta_beschreibung')) in text


@pytest.mark.parametrize('lang', ['de', 'en'])
def test_seiten_keys_existieren(lang):
    """Umbenannte/gestrichene Text-Keys fielen sonst still auf Deutsch oder None zurueck."""
    keys = [k for _, titel, beschreibung in SEITEN for k in (titel, beschreibung)
            if not isinstance(k, tuple)]
    for key in keys:
        if isinstance(key, str):
            assert TRANSLATIONS[lang].get(key), f'{lang}: {key} fehlt'


def test_gruppen_seite_passt_zu_gruppen():
    slugs = {slug for slug, _, _ in GROUPS}
    assert set(GRUPPEN_SEITE) <= slugs
    assert slugs >= NICHT_IM_VOLLTEXT
    assert set(GRUPPEN_SEITE.values()) <= {pfad for pfad, _, _ in SEITEN}


@pytest.mark.parametrize('pfad', [p for p, _, _ in SEITEN])
def test_verlinkte_seiten_gibt_es(client, pfad):
    pfad, _, anker = pfad.partition('#')
    r = client.get(pfad)
    assert r.status_code == 200, pfad
    if anker:
        assert f'id="{anker}"' in r.get_data(as_text=True), anker


def test_impressum_angaben():
    """Aus app/static/impressum.html gelesen; bricht, wenn das Impressum umgebaut wird."""
    from omn.llms import impressum

    imp = impressum()
    assert imp['anbieter'] == 'Robert Jank, Maintal, Deutschland'
    assert imp['mail'] == 'kontakt@openmyconet.de'
    assert 'Gebrauchsmuster' in imp['schutzrechte'] and 'DPMA' in imp['schutzrechte']
    assert 'CC BY 4.0' in imp['lizenz'] and 'Rohmessdaten' in imp['lizenz']
    # Robby 29.11.2026: Lizenz nur für freigegebene Rohmessdaten, Abgrenzung steht dabei
    assert 'simulierte Messdaten' in imp['lizenz'] and 'nicht automatisch erfasst' in imp['lizenz']
    en = impressum('en')
    assert en['anbieter'] == 'Robert Jank, Maintal, Germany'
    assert 'CC BY 4.0' in en['lizenz'] and 'raw measurement data' in en['lizenz']


@pytest.mark.parametrize('url', URLS)
def test_impressum_in_allen_fassungen(client, url):
    from omn.llms import impressum

    text = client.get(url).get_data(as_text=True)
    # llms.txt: deutscher + englischer Teil; Volltexte je in ihrer Sprache
    sprachen = {'/llms.txt': ['de', 'en'], '/llms-full.txt': ['de'], '/llms-full-en.txt': ['en']}[url]
    for lang in sprachen:
        for wert in impressum(lang).values():
            assert wert in text, (lang, wert)
    assert 'German original' not in text
    # Strasse und Telefon bleiben im Impressum, nicht in der KI-Textfassung
    assert 'Backesweg' not in text and '4346300' not in text


def test_url_mit_anker():
    assert _url('/#anmelden', 'en') == f'{WEBSITE}/?lang=en#anmelden'
    assert _url('/#anmelden', 'de') == f'{WEBSITE}/#anmelden'


@pytest.mark.parametrize('lang, url', [('de', '/llms-full.txt'), ('en', '/llms-full-en.txt')])
def test_volltext_frontmatter(client, lang, url):
    """YAML-Kopf mit Stand-Datum; /llms.txt bleibt ohne (muss mit '# ' beginnen)."""
    import json

    from omn.llms import TEXTE, stand

    text = client.get(url).get_data(as_text=True)
    assert text.startswith('---\n')
    kopf, rest = text[4:].split('\n---\n', 1)
    felder = dict(zeile.split(': ', 1) for zeile in kopf.splitlines())
    assert felder['sprache'] == lang
    assert felder['stand'] == stand()
    assert json.loads(felder['titel']) == TEXTE[lang]['titel_volltext']
    assert json.loads(felder['quelle']) == f'{WEBSITE}/'
    assert rest.lstrip('\n').startswith('# ')
    assert not client.get('/llms.txt').get_data(as_text=True).startswith('---')
