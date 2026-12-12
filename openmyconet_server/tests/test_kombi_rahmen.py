"""Neues Grundgerüst site/kombi_base.html + neue Startseite (Website-Neuordnung, Etappe 1, 28.11.2026)."""
import json
import re
from pathlib import Path

import pytest

from omn import seitentexte

SEITEN = Path(__file__).resolve().parent.parent / "omn" / "daten" / "seiten"


@pytest.mark.parametrize("name", ["rahmen", "startseite"])
def test_textdateien_vollstaendig_deutsch(name):
    texte = json.loads((SEITEN / f"{name}.json").read_text(encoding="utf-8"))["texte"]
    assert texte and all(v.get("de", "").strip() for v in texte.values())


@pytest.mark.parametrize("name", ["rahmen", "startseite"])
def test_in_allen_sprachen(name):
    texte = seitentexte.laden(name)
    for key, v in texte.items():
        for lang in seitentexte.SPRACHEN:
            assert v.get(lang, "").strip(), (key, lang)


def test_fehlender_text_faellt_auf():
    with pytest.raises(KeyError):
        seitentexte.Seitentexte("rahmen", "de")("gibt_es_nicht")


def test_fehlende_uebersetzung_faellt_auf_deutsch(monkeypatch):
    texte = {"nur_de": {"de": "Nur Deutsch"}}
    monkeypatch.setattr(seitentexte, "laden", lambda name: texte)
    assert seitentexte.Seitentexte("x", "nl")("nur_de") == "Nur Deutsch"


@pytest.mark.parametrize("lang", ["de", "en", "nl", "fr", "es"])
def test_startseite_rahmen(client, lang):
    html = client.get(f"/?lang={lang}").get_data(as_text=True)
    assert f'<html lang="{lang}"' in html
    assert 'href="#inhalt"' in html and 'id="inhalt"' in html
    R = seitentexte.Seitentexte("rahmen", lang)
    for key in ("verstehen", "forschung", "mitmachen", "ueber_uns", "einloggen", "fragen", "impressum"):
        assert R(key) in html
    # Sprachwahl: alle fünf Sprachen als ?lang=-Links
    assert all(f'href="?lang={l}"' in html for l in ("de", "en", "nl", "fr", "es"))
    # CSP: keine style-Attribute, Inline-Skripte nur mit Nonce
    assert not re.search(r"<[^>]+\sstyle=", html)
    assert all("nonce=" in s for s in re.findall(r"<script(?![^>]*\ssrc=)[^>]*>", html)
               if "application/ld+json" not in s)
    # Player, Chat, FAQ und Service Worker sind dabei
    assert 'id="omn-audio"' in html and "biocomm-chat.js" in html and "biocomm-faq.js" in html
    assert "serviceWorker" in html and "kombi-rahmen.js" in html


def test_startseite_kanonisch_und_hreflang(client):
    html = client.get("/?lang=fr").get_data(as_text=True)
    assert '<link rel="canonical" href="https://www.openmyconet.de/?lang=fr">' in html
    assert 'hreflang="x-default"' in html
    assert 'content="fr_FR"' in html


def test_alte_startseiten_marken_werden_weitergeleitet():
    js = (Path(__file__).resolve().parent.parent / "app" / "static" / "kombi-rahmen.js").read_text(encoding="utf-8")
    for alt, neu in (("#anmelden", "/mitmachen#mycelist"), ("#spenden", "/mitmachen#unterstuetzen"),
                     ("#ueber", "/ueber-openmyconet"), ("#mitmachen", "/mitmachen")):
        assert f"'{alt}': '{neu}'" in js


# --- Etappe 2 (28.11.2026): Inhaltsseiten des Erkenntniswegs ------------------------------------

NEUE_SEITEN = {"/leben-im-boden": "leben_im_boden", "/was-wir-wissen": "was_wir_wissen",
               "/was-wir-herausfinden": "was_wir_herausfinden", "/wie-wir-forschen": "wie_wir_forschen",
               "/wo-wir-stehen": "wo_wir_stehen", "/ueber-openmyconet": "ueber_openmyconet", "/quellen": "quellen_seite",
               # Etappe 3
               "/biocomm": "biocomm", "/biocomm/hardware": "biocomm", "/biocomm/software": "biocomm",
               "/biocomm/datenlabor": "biocomm",
               # Etappe 4
               "/mitmachen": "mitmachen", "/sporist-werden": "mitmachen", "/foerderer/antrag": "formulare",
               "/foerderer/kooperation": "formulare",
               # Unterstützer (28.11.2026)
               "/unsere-sporists": "unterstuetzer", "/unsere-hyphists": "unterstuetzer",
               # Etappe 5
               "/news": "news"}


@pytest.mark.parametrize("name", sorted(set(NEUE_SEITEN.values())))
def test_seitentexte_vollstaendig(name):
    """Jeder Text in allen fünf Sprachen; HTML-Auszeichnung und {q}-Stellen gleich wie im Deutschen."""
    tag = re.compile(r"</?([a-z]+)")
    for key, v in seitentexte.laden(name).items():
        for lang in seitentexte.SPRACHEN:
            assert v.get(lang, "").strip(), (name, key, lang)
            assert sorted(tag.findall(v[lang])) == sorted(tag.findall(v["de"])), (name, key, lang)
            assert v[lang].count("{q}") == v["de"].count("{q}"), (name, key, lang)


@pytest.mark.parametrize("pfad", list(NEUE_SEITEN))
@pytest.mark.parametrize("lang", ["de", "en", "fr"])
def test_neue_seiten(client, pfad, lang):
    r = client.get(f"{pfad}?lang={lang}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert f'<html lang="{lang}"' in html
    assert not re.search(r"<[^>]+\sstyle=", html)
    assert "T(" not in html and "{q}" not in html and "{datum}" not in html


@pytest.mark.parametrize("alt,neu", [("/quellennachweise.html", "/quellen"), ("/mykorrhiza-netzwerke.html", "/leben-im-boden"),
                                     ("/bioelektrizitaet-biocomm.html", "/was-wir-wissen"),
                                     ("/wie-wir-arbeiten", "/wie-wir-forschen"),
                                     ("/citizen-science-openmyconet.html", "/mitmachen"), ("/foerderer.html", "/sporist-werden")])
def test_alte_seiten_leiten_weiter(client, alt, neu):
    r = client.get(alt + "?lang=en")
    assert r.status_code == 301 and r.headers["Location"].endswith(neu + "?lang=en")


def test_html_texte_werden_als_html_ausgegeben():
    """Texte mit Auszeichnung (<a>, <b>, &times; …) dürfen in den Vorlagen nicht als Text erscheinen."""
    from pathlib import Path
    vorlagen = Path(__file__).resolve().parent.parent / "app" / "templates" / "site"
    fehler = []
    for f in sorted(vorlagen.glob("*.html")):
        src = f.read_text(encoding="utf-8")
        m = re.search(r"seitentexte\('(\w+)'\)", src)
        if not m:
            continue
        texte = seitentexte.laden(m.group(1))
        for mm in re.finditer(r"T\('([\w-]+)'\)(\|\w+)?", src):
            key, filt = mm.group(1), mm.group(2) or ""
            assert key in texte, (f.name, key)
            if any("<" in v or re.search(r"&#?\w+;", v) for v in texte[key].values()) and filt not in ("|safe", "|mitq", "|platz", "|verlinke", "|replace"):
                fehler.append((f.name, key))
    assert not fehler


# --- Etappe 5 (28.11.2026): Rechtstexte, News, Medien, Kontakt, Vorwort, Status auf dem neuen Grundgerüst
ETAPPE5_SEITEN = ["/impressum.html", "/datenschutz.html", "/news", "/medien.html", "/kontakt", "/status",
                  "/ueber-den-initiator"]


@pytest.mark.parametrize("pfad", ETAPPE5_SEITEN)
@pytest.mark.parametrize("lang", ["de", "en", "es"])
def test_etappe5_seiten_im_neuen_rahmen(client, pfad, lang):
    r = client.get(f"{pfad}?lang={lang}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert f'<html lang="{lang}"' in html
    assert 'class="stil-kombi' in html and 'id="hauptmenue"' in html       # kombi_base, nicht mehr site/base.html
    assert not re.search(r"<[^>]+\sstyle=", html)
    assert "function setLang" not in html                                 # Sprachwechsel lädt neu (?lang=)


def test_player_hilfsfunktion_im_neuen_rahmen(client):
    """omnSetDynStyle stand bis 28.11.2026 nur in site/base.html; ohne sie brach der große Player auf /medien.html
    beim ersten Titel ab (Playlist leer). Jetzt im gemeinsamen Player-Skript, vor ihrer ersten Verwendung."""
    html = client.get("/medien.html").get_data(as_text=True)
    assert html.count("window.omnSetDynStyle = ") == 1
    assert html.index("window.omnSetDynStyle = ") < html.index("omnSetDynStyle('audioBar'")


# --- Etappe 6 (28.11.2026): keine Platzhalter/Vorschauhinweise auf öffentlichen Seiten (Entscheidungen Robby)
@pytest.mark.parametrize("pfad", ["/", *NEUE_SEITEN, *ETAPPE5_SEITEN])
def test_keine_platzhalter(client, pfad):
    html = client.get(pfad).get_data(as_text=True)
    for spur in ("ws-platzhalter", 'class="entsteht"', "Ansicht folgt", "dl-platzhalter", "dl-vorschau-hinweis",
                 "Vorschau:", "Gestaltungsentwurf"):
        assert spur not in html, (pfad, spur)


def test_datenlabor_galerie_nur_mit_allen_bildern(client, monkeypatch):
    """Seit 28.11.2026 liegen die Aufnahmen im Repo -> Galerie mit 4 Bildern; fehlt eine Datei, keine Galerie."""
    from pathlib import Path

    from PIL import Image

    from omn import site_live
    static = Path(client.application.static_folder)
    for b in site_live.DATENLABOR_GALERIE:
        for k, bk, hk in (("datei", "breite", "hoehe"), ("klein", "klein_breite", "klein_hoehe")):
            with Image.open(static / b[k]) as im:
                assert im.size == (b[bk], b[hk]), b[k]
    html = client.get("/biocomm/datenlabor").get_data(as_text=True)
    assert 'class="bs-galerie dl-galerie"' in html and html.count('class="bs-bild"') == 4
    kaputt = [dict(b) for b in site_live.DATENLABOR_GALERIE]
    kaputt[2]["klein"] = "seiten/bilder/gibt-es-nicht.webp"
    monkeypatch.setattr(site_live, "DATENLABOR_GALERIE", kaputt)
    assert 'class="bs-galerie dl-galerie"' not in client.get("/biocomm/datenlabor").get_data(as_text=True)


def test_steckbrief_links_erst_mit_pdfs(client, monkeypatch):
    from omn import site_live
    assert "Projektsteckbrief_DE.pdf" not in client.get("/ueber-openmyconet").get_data(as_text=True)
    monkeypatch.setattr(site_live, "STECKBRIEF_PDF", ["favicon.ico"])
    assert 'href="/OpenMycoNet_Projektsteckbrief_DE.pdf"' in client.get("/ueber-openmyconet").get_data(as_text=True)


@pytest.mark.parametrize("pfad", ["/", *NEUE_SEITEN, *ETAPPE5_SEITEN, "/unsere-sporists", "/unsere-hyphists"])
def test_seitenbeschreibung_fuer_suchmaschinen(client, pfad):
    """CI 28.11.2026: Lighthouse-SEO fiel auf 0.92, weil 14 neue Seiten keine meta description hatten."""
    html = client.get(pfad).get_data(as_text=True)
    m = re.search(r'<meta id="meta-description" name="description" content="([^"]*)"', html)
    assert m and len(m.group(1).strip()) > 40, pfad
    assert "<" not in m.group(1)


# --- Robby 29.11.2026: Seitentitel übersetzt, Knopf „Nach oben“
@pytest.mark.parametrize("pfad, titel_en", [("/mitmachen", "Get involved"), ("/leben-im-boden", None),
                                            ("/biocomm/datenlabor", None), ("/medien.html", None)])
def test_seitentitel_in_seitensprache(client, pfad, titel_en):
    de = re.search(r"<title[^>]*>([^<]+)</title>", client.get(f"{pfad}?lang=de").get_data(as_text=True)).group(1)
    en = re.search(r"<title[^>]*>([^<]+)</title>", client.get(f"{pfad}?lang=en").get_data(as_text=True)).group(1)
    assert de != en and en.endswith("– OpenMycoNet") and "<" not in en
    if titel_en:
        assert en.startswith(titel_en)


def test_nach_oben_knopf(client):
    html = client.get("/wo-wir-stehen?lang=fr").get_data(as_text=True)
    assert 'id="nach-oben"' in html and 'aria-label="Haut de page"' in html


def test_sprachwahl_zweimal_mit_allen_sprachen(client):
    """Seit 29.11.2026: Sprachwahl zusätzlich im Kopf (Handy), Inhalt identisch zur Werkzeug-Fassung."""
    html = client.get("/mitmachen?lang=nl").get_data(as_text=True)
    assert 'id="sprachwahl-kopf"' in html and 'id="sprachwahl"' in html
    for l in ("de", "en", "nl", "fr", "es"):
        assert html.count(f'data-lang="{l}"') == 2
    assert html.count('aria-current="true">Nederlands') == 2


def test_medienseite_beschreibung_in_seitensprache(client):
    """Seit 29.11.2026: Beschreibung + Vorschau-Angaben der Medienseite nicht mehr fest deutsch."""
    from omn.i18n import TRANSLATIONS
    en = client.get("/medien.html?lang=en").get_data(as_text=True)
    beschreibung = TRANSLATIONS["en"]["desc_medien"].replace('"', "&#34;").replace("'", "&#39;")
    assert f'name="description" content="{beschreibung}"' in en
    assert 'content="en_US"' in en and 'hreflang="fr"' in en
    assert "Broschüre, Musik und Roman" not in en


def test_handy_menue_scrollt_selbst():
    """29.11.2026: Kopfleiste sticky, Menü hängt daran -> war es höher als der Bildschirm, waren Medien/Kontakt
    unerreichbar. Das aufgeklappte Menü ist jetzt höchstens bildschirmhoch und scrollt selbst."""
    from pathlib import Path
    css = Path("app/static/kombi-rahmen.css").read_text(encoding="utf-8")
    teil = css[css.index("Menü scrollt selbst"):]
    assert "max-height:calc(100dvh" in teil and "overflow-y:auto" in teil


def test_sprachhinweis_daten_fuer_alle_sprachen(client):
    """30.11.2026: Hinweis beim ersten Besuch (kombi-rahmen.js), Texte aller Sprachen im data-Attribut, zunächst verborgen."""
    import html as h
    import json
    seite = client.get('/').get_data(as_text=True)
    m = re.search(r'<div class="sprachhinweis" id="sprachhinweis" role="region" hidden data-seite="de" data-texte="([^"]+)"', seite)
    assert m
    texte = json.loads(h.unescape(m.group(1)))
    assert set(texte) == {'de', 'en', 'nl', 'fr', 'es'}
    assert texte['en'] == {'text': 'This page is also available in English.', 'knopf': 'Read in English',
                           'nein': 'No, thanks', 'aria': 'Language notice'}
    js = Path('app/static/kombi-rahmen.js').read_text(encoding='utf-8')
    assert "getElementById('sprachhinweis')" in js and 'merkeSprache(seite)' in js
