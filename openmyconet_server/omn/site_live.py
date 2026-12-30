"""
site_live.py — Produktivrouten fuer die migrierten Hauptseiten (Phase 4, Schritt 4).
Seit der Website-Neuordnung (28.11.2026) die einzigen oeffentlichen Seitenrouten; die alte
Vorschau /preview/* (site_preview.py) ist entfernt. Das sind
die URLs, die nach dem DNS-Cutover unter www.openmyconet.de erreichbar sein sollen.

Einbinden in app.py: from site_live import site_live_bp; app.register_blueprint(site_live_bp)
"""
import os

from flask import Blueprint, render_template, redirect, url_for, request, abort, current_app

from omn import datengrundlage, landingpage
from omn.extensions import db
from omn.i18n import LANGS

site_live_bp = Blueprint('site_live', __name__)


def _neueste_news(sprache, anzahl=3):
    """Die neuesten News für die Startseite: in der gewählten Sprache, sonst die deutschen."""
    from omn.models import News
    from omn.public import news_exzerpt
    zeilen = News.query.filter_by(sprache=sprache).order_by(News.veroeffentlicht.desc()).limit(anzahl).all()
    if not zeilen and sprache != 'de':
        zeilen = News.query.filter_by(sprache='de').order_by(News.veroeffentlicht.desc()).limit(anzahl).all()
    return [{'titel': n.titel, 'datum': n.veroeffentlicht, 'slug': n.slug,
             'text': news_exzerpt(n.inhalt or '', 160)} for n in zeilen]


def _vorschau_texte(sprache):
    """Texte des Mini-Dashboards (startseite-vorschau.js) aus translations.json."""
    from omn.i18n import TRANSLATIONS
    block = TRANSLATIONS.get(sprache) or TRANSLATIONS['de']
    return {k: v for k, v in block.items() if k.startswith('vorschau_')}


@site_live_bp.route('/')
def index():
    """Startseite der Website-Neuordnung (seit 28.11.2026, Grundgerüst site/kombi_base.html).
    Ist die Landingpage eingeschaltet (omn/landingpage.py), steht sie hier und diese Seite unter /startseite."""
    if landingpage.aktiv():
        return render_template('site/landing.html', news=landingpage.news_ziele(_sprache()),
                               js_texte=landingpage.js_texte())
    return _fachstartseite()


@site_live_bp.route(landingpage.PFAD_FACHSEITE)
def startseite():
    if not landingpage.aktiv():
        lang = request.args.get('lang')
        return redirect(url_for('site_live.index', lang=lang if lang in LANGS else None), code=302)
    return _fachstartseite()


def _fachstartseite():
    sprache = _sprache()
    return render_template('site/startseite.html', current_page='index',
                           news_liste=_neueste_news(sprache),
                           vorschau_texte=_vorschau_texte(sprache), vorschau_texte_de=_vorschau_texte('de'))


@site_live_bp.route('/index.html')
def index_html_redirect():
    # live('index.html') wird intern ueberall verwendet (Logo-Link, Footer, ...) --
    # die kanonische URL ist aber '/' (siehe canonical-Tag in site/index.html),
    # daher hier ein 301 statt Duplicate Content unter zwei URLs zu erzeugen.
    return redirect(url_for('site_live.index'), code=301)


@site_live_bp.route('/index-<lang>.html')
def index_lang_redirect(lang):
    # Alte Sprachvarianten-URLs von der vor-Cutover-Seite (index-en.html usw.),
    # die frueher per .htaccess auf /?lang=xx umgeleitet haben. Bei der SSR-
    # Migration nur fuer /index.html selbst nachgebaut, hier fuer die restlichen
    # Sprachen ergaenzt (GSC meldete 404 fuer index-es/-fr/-en/-nl.html).
    if lang == 'de' or lang not in LANGS:
        abort(404)
    return redirect(url_for('site_live.index', lang=lang), code=301)


@site_live_bp.route('/foerderer-<lang>.html')
def foerderer_lang_redirect(lang):
    if lang == 'de' or lang not in LANGS:
        abort(404)
    return redirect(url_for('site_live.sporist_werden', lang=lang), code=301)


@site_live_bp.route('/leihgeraete.html')
def leihgeraete():
    # Leihbedingungen entfallen (Robby 27.11.2026); Messstation-Bewerbung steht auf /mitmachen.
    return redirect(url_for('site_live.mitmachen', **request.args) + '#messstation', code=301)


# --- Website-Neuordnung, Etappe 2 (28.11.2026): alte Seiten -> neue Seiten (301, Weiterleitungstabelle im
# Kontrollzentrum, freigegeben 28.11.). Abfrageparameter (?lang=) gehen mit, Sprungmarken haengt der Browser an.
def _weiter(endpunkt):
    return redirect(url_for(endpunkt, **request.args), code=301)


@site_live_bp.route('/quellennachweise.html')
def quellennachweise():
    return _weiter('site_live.quellen')


@site_live_bp.route('/mykorrhiza-netzwerke.html')
def mykorrhiza_netzwerke():
    return _weiter('site_live.leben_im_boden')


@site_live_bp.route('/bioelektrizitaet-biocomm.html')
def bioelektrizitaet_biocomm():
    return _weiter('site_live.was_wir_wissen')


# --- Neue Inhaltsseiten (Texte omn/daten/seiten/, Quellenlisten omn/neue_seiten.py)
def _sprache():
    from flask import g
    return getattr(g, 'lang', 'de')


@site_live_bp.route('/leben-im-boden')
def leben_im_boden():
    from omn import neue_seiten as N
    return render_template('site/leben_im_boden.html', current_page='leben-im-boden',
                           quellen=N.seitenquellen(N.QUELLEN_LIB, _sprache()))


@site_live_bp.route('/was-wir-wissen')
def was_wir_wissen():
    from omn import neue_seiten as N
    return render_template('site/was_wir_wissen.html', current_page='was-wir-wissen',
                           quellen=N.seitenquellen(N.QUELLEN_WWW, _sprache()))


@site_live_bp.route('/was-wir-herausfinden')
def was_wir_herausfinden():
    from omn import neue_seiten as N
    return render_template('site/was_wir_herausfinden.html', current_page='was-wir-herausfinden',
                           quellen=N.seitenquellen(N.QUELLEN_WWH, _sprache()))


@site_live_bp.route('/wie-wir-forschen')
def wie_wir_forschen():
    from omn import neue_seiten as N
    return render_template('site/wie_wir_forschen.html', current_page='wie-wir-forschen',
                           quellen=N.seitenquellen(N.QUELLEN_WWF, _sprache()), bild=N.BILD_WWF)


@site_live_bp.route('/wo-wir-stehen')
def wo_wir_stehen():
    from omn import neue_seiten as N
    return render_template('site/wo_wir_stehen.html', current_page='wo-wir-stehen',
                           quellen=N.seitenquellen(N.QUELLEN_WOS, _sprache()))


@site_live_bp.route('/ueber-openmyconet')
def ueber_openmyconet():
    return render_template('site/ueber_openmyconet.html', current_page='ueber-openmyconet',
                           steckbrief_da=_steckbrief_da())


@site_live_bp.route('/quellen')
def quellen():
    from omn import neue_seiten as N
    return render_template('site/quellen.html', current_page='quellen', **N.quellen_seite(_sprache()))


@site_live_bp.route('/citizen-science-openmyconet.html')
def citizen_science_openmyconet():
    return _weiter('site_live.mitmachen')


@site_live_bp.route('/foerderer.html')
def foerderer():
    return _weiter('site_live.sporist_werden')


# --- Mitmachen + Sporist werden (Etappe 4, 28.11.2026; Texte omn/daten/seiten/mitmachen.json)
@site_live_bp.route('/mitmachen')
def mitmachen():
    return render_template('site/mitmachen.html', current_page='mitmachen')


@site_live_bp.route('/sporist-werden')
def sporist_werden():
    # Die Liste der Sporists steht seit 28.11.2026 auf /unsere-sporists (hier nur ein Verweis).
    return render_template('site/sporist_werden.html', current_page='sporist-werden')


# --- Unterstützer (28.11.2026, omn/unterstuetzer.py; Texte omn/daten/seiten/unterstuetzer.json)
@site_live_bp.route('/unsere-sporists')
def unsere_sporists():
    from omn import unterstuetzer
    return render_template('site/unsere_sporists.html', current_page='unsere-sporists',
                           eintraege=unterstuetzer.zufall(unterstuetzer.sporists()))


@site_live_bp.route('/unsere-hyphists')
def unsere_hyphists():
    from omn import unterstuetzer
    return render_template('site/unsere_hyphists.html', current_page='unsere-hyphists',
                           eintraege=unterstuetzer.zufall(unterstuetzer.hyphists()))


# Musikvideos auf /medien.html (30.12.2026): die MP4 sind serververwaltet (deploy-exclude.txt, nicht im Git).
# Ein Video erscheint erst, wenn seine Datei auf dem Server liegt. Standbild + Untertitel liegen im Git.
MUSIKVIDEOS = [
    {'name': 'when-the-data-flows', 'titel': 'When the Data Flows', 'dauer': '5:00'},
    {'name': 'what-the-ground-might-say', 'titel': 'What the Ground Might Say', 'dauer': '3:22'},
]


def _musikvideos():
    return [v for v in MUSIKVIDEOS
            if os.path.exists(os.path.join(current_app.static_folder, f"video-{v['name']}.mp4"))]


def _songtext_aus_vtt(name):
    """Textzeilen einer WebVTT-Datei ohne Zeitstempel (Volltext unter dem Video, WCAG 1.2.1)."""
    with open(os.path.join(current_app.static_folder, 'lyrics', f'{name}.vtt'), encoding='utf-8') as f:
        bloecke = f.read().replace('\r\n', '\n').strip().split('\n\n')[1:]
    return '\n'.join('\n'.join(z for z in b.split('\n') if '-->' not in z and not z.isdigit()) for b in bloecke)


@site_live_bp.route('/medien.html')
def medien():
    videos = [{**v, 'songtext': _songtext_aus_vtt(v['name'])} for v in _musikvideos()]
    return render_template('site/medien.html', current_page='medien', videos=videos)


# Alte Adresse des Romans (bis 14.12.2026): Lesezeichen und Suchtreffer bekommen die ueberarbeitete Fassung,
# auch wenn die alte Datei noch auf dem Server liegt (eigene Route geht der Static-Auslieferung vor).
@site_live_bp.route('/Das letzte Korn_Komplett_down.pdf')
def buch_alte_adresse():
    return redirect('/Das_letzte_Korn_DE.pdf', code=301)


@site_live_bp.route('/wie-wir-arbeiten')
def wie_wir_arbeiten():
    return _weiter('site_live.wie_wir_forschen')


@site_live_bp.route('/ueber-den-initiator')
def ueber_den_initiator():
    """Persoenliches Vorwort (omn/vorwort.py). Oeffentlich ohne Kenntnisnahme; der Haken
    erscheint nur mit ?kenntnisnahme=1 fuer angemeldete Personen mit offener Kenntnisnahme."""
    from omn import vorwort
    from omn.datenlabor import _nutzer
    nutzer = _nutzer()
    kenntnis = vorwort.kenntnis(nutzer) if nutzer else None
    haken = bool(request.args.get('kenntnisnahme') and nutzer is not None and kenntnis is None and vorwort.aktiv())
    return render_template('site/initiator.html', current_page='ueber-den-initiator', absaetze=vorwort.absatz_keys(),
                           haken=haken, kenntnis=kenntnis, weiter=vorwort.sicheres_ziel(request.args.get('weiter')))


@site_live_bp.route('/kontakt')
def kontakt():
    return render_template('site/kontakt.html', current_page='kontakt')


def _rechtstext(art):
    from flask import g

    from omn.rechtstexte import seite
    texte, ui = seite(art, getattr(g, 'lang', 'de'))
    return render_template('site/rechtstext.html', current_page=art, art=art, texte=texte, ui=ui)


# Vorher statische, nur deutsche Dateien unter app/static/ (seit 28.09.2026 fuenfsprachig).
@site_live_bp.route('/status')
def status():
    """Oeffentliche Statusseite (seit 23.10.2026), billige lokale Pruefungen mit
    eigenem 60-s-Cache -- siehe omn/status_oeffentlich.py."""
    from datetime import datetime, timezone

    from omn.status_oeffentlich import status_lesen
    ergebnisse, zeitpunkt = status_lesen()
    antwort = current_app.make_response(render_template(
        'site/status.html', current_page='status', ergebnisse=ergebnisse,
        zeitpunkt=datetime.fromtimestamp(zeitpunkt, timezone.utc)))
    antwort.headers['Cache-Control'] = 'no-cache'
    return antwort


@site_live_bp.route('/impressum.html')
def impressum():
    return _rechtstext('impressum')


@site_live_bp.route('/datenschutz.html')
def datenschutz():
    return _rechtstext('datenschutz')


# BioComm-Seiten der Website-Neuordnung (Etappe 3, 28.11.2026; Texte omn/daten/seiten/biocomm.json)
@site_live_bp.route('/biocomm')
def biocomm():
    return render_template('site/biocomm_uebersicht.html', current_page='biocomm')


@site_live_bp.route('/biocomm/hardware')
def biocomm_hardware():
    return render_template('site/biocomm_hardware.html', current_page='biocomm-hardware')


@site_live_bp.route('/biocomm/software')
def biocomm_software():
    return render_template('site/biocomm_software.html', current_page='biocomm-software')


@site_live_bp.route('/biocomm/datenlabor')
def biocomm_datenlabor():
    # Oeffentliche Erklaerseite; das Datenlabor selbst (omn/datenlabor.py)
    # liegt hinter dem Login unter /dashboard/datenlabor.
    # Kasten "Datengrundlage": gespeicherte Zaehlung (instance/datengrundlage_sandbox.json,
    # keine DB-Abfrage pro Aufruf), Zahlen je Sprache vorformatiert fuer den Umschalter.
    # Abtastrate + Rohdatendauer der festen Texte ebenfalls von dort (ohne Zaehlung aus
    # der Generator-Konfiguration), der Kasten selbst nur mit Zaehlung.
    # Neue Seite (Etappe 3): Werte nur in der Seitensprache; ohne Zaehlung entfaellt der Kasten.
    from flask import g
    daten = datengrundlage.lesen(db.engine, current_app.instance_path, 'sandbox')
    gw = datengrundlage.platzhalter(daten, getattr(g, 'lang', 'de')) if daten and daten.get('roh') else None
    return render_template('site/biocomm_datenlabor.html', current_page='biocomm-datenlabor', gw=gw,
                           galerie=_vorhandene_bilder(DATENLABOR_GALERIE))


# Bildschirmansichten des Datenlabors (aufgenommen von Robby auf Staging, freigegeben 28.11.2026; Ablesezeile,
# Mauslinie und aufgeklappte Details entfernt). Die Galerie erscheint nur, wenn ALLE Dateien da sind -- nie
# Platzhalter auf der öffentlichen Seite. klein = Vorschaubild 800 px, datei = Großansicht.
def _ansicht(nr, breite, hoehe, kb, kh, text):
    return {'datei': f'seiten/bilder/datenlabor_ansicht_{nr}.webp', 'breite': breite, 'hoehe': hoehe,
            'klein': f'seiten/bilder/datenlabor_ansicht_{nr}-800.webp', 'klein_breite': kb, 'klein_hoehe': kh,
            'text': text}


DATENLABOR_GALERIE = [
    _ansicht(1, 1127, 873, 800, 620, 'bdl2_gal_1'),       # Jahresverlauf (Bodentemperatur, Baseline)
    _ansicht(2, 1127, 881, 800, 625, 'bdl2_gal_2'),       # Stimulations- und Kontrollreihe (7 Tage)
    _ansicht(3, 1120, 660, 800, 471, 'bdl2_gal_3'),       # Rohdatenansicht (10 s, 250 Werte/s)
    _ansicht(4, 1129, 880, 800, 624, 'bdl2_sz_f_h'),      # Technische Datenqualität (Woche mit Vermerk)
]
# Projektsteckbrief als PDF (Text wird noch abgestimmt); Links erst, wenn beide Dateien da sind (Robby 28.11.2026).
STECKBRIEF_PDF = ['OpenMycoNet_Projektsteckbrief_DE.pdf', 'OpenMycoNet_Project_profile_EN.pdf']   # EN-Name seit 30.11.2026 (Robby)


def _vorhandene_bilder(liste):
    ordner = current_app.static_folder
    return liste if all(os.path.exists(os.path.join(ordner, b[k])) for b in liste for k in ('datei', 'klein')) else []


def _steckbrief_da():
    return all(os.path.exists(os.path.join(current_app.static_folder, f)) for f in STECKBRIEF_PDF)


@site_live_bp.app_template_filter('grundlage_fuellen')
def _grundlage_fuellen(text, werte):
    """'{roh} simulierte Rohwerte' -> '51,1 Mio. simulierte Rohwerte'."""
    for name, wert in (werte or {}).items():
        text = text.replace('{' + name + '}', wert)
    return text
