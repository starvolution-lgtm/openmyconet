"""
llms.py -- Textfassung der Website fuer KI-Assistenten (Vorschlag llms.txt).

  /llms.txt          kurzes Inhaltsverzeichnis in Markdown: was OpenMycoNet ist,
                     die Einordnung "kein Wirkungsnachweis", die Seiten mit Link
  /llms-full.txt     alle Website-Texte auf Deutsch, nach Themen
  /llms-full-en.txt  dasselbe auf Englisch
Die beiden Volltexte beginnen mit einem YAML-Frontmatter (titel, sprache,
stand, quelle, hinweis); /llms.txt bewusst nicht (muss laut Vorschlag mit '# ' beginnen).

Alles wird aus translations.json erzeugt (Themengruppen aus omn/wissensbasis.py,
dieselben wie beim RAG-Chatbot) -- keine zweite Textkopie, die veralten kann.
Nicht fuer Suchmaschinen gedacht: `X-Robots-Tag: noindex` + canonical auf die
Startseite, damit die Textfassung den HTML-Seiten keine Konkurrenz macht.
Links zeigen immer auf die kanonische Domain (auch auf Staging).
"""
import json
import os
from datetime import datetime, timezone

from flask import Response

from omn import adressen, presse_seite, transparenz
from omn.i18n import _TRANSLATIONS_PATH, TRANSLATIONS
from omn.landingpage import aktiv as landingpage_aktiv
from omn.landingpage import fachstart
from omn.projektstand import projektstand
from omn.rechtstexte import RECHTSTEXTE, abschnitt
from omn.seitentexte import Seitentexte
from omn.wissensbasis import aktuelle_abschnitte, clean, seiten_pfad


def impressum(lang='de'):
    """Angaben aus dem Impressum (omn/rechtstexte.json) fuer llms.txt. Bewusst
    ohne Strasse und Telefon (stehen im verlinkten Impressum). Fehlt ein Abschnitt
    -> KeyError/StopIteration, das faengt test_llms.py ab, bevor es live geht."""
    fakten = RECHTSTEXTE['fakten']
    land = (RECHTSTEXTE.get(lang) or RECHTSTEXTE['de'])['ui']['land']
    absaetze = abschnitt('impressum', 'urheberrecht', lang).split('</p>')
    return {
        'anbieter': f"{fakten['name']}, {fakten['ort']}, {land}",
        'mail': fakten['mail'],
        'schutzrechte': clean(abschnitt('impressum', 'schutzrechte', lang)),
        'lizenz': clean(next(p for p in absaetze if 'CC BY' in p)),
    }


WEBSITE = adressen.WEBSITE

# Seiten nach Zweck gegliedert: ({lang: Ueberschrift}, [(Pfad, Titel-Key oder
# {lang: Titel}, Beschreibungs-Key oder None), ...]). Pfade mit #anker zeigen auf
# Abschnitte der Startseite.
SEITEN_GRUPPEN = [
    ({'de': 'Wissenschaft & Methode', 'en': 'Science & method'}, [
        ('/', {'de': 'Startseite', 'en': 'Home'}, 'meta_desc_index'),
        # Erkenntnisweg der Website-Neuordnung (Etappe 2, 28.11.2026); Beschreibungen = Einstieg der Seiten
        ('/leben-im-boden', {'de': 'Leben im Boden', 'en': 'Life in the soil'}, ('leben_im_boden', 'lead2')),
        ('/was-wir-wissen', {'de': 'Was wir wissen – und was nicht', 'en': 'What we know – and what we don’t'},
         ('was_wir_wissen', 'blick_merksatz')),
        ('/was-wir-herausfinden', {'de': 'Was wir herausfinden möchten', 'en': 'What we want to find out'}, None),
        ('/wie-wir-forschen', {'de': 'Wie wir forschen', 'en': 'How we do research'}, None),
        ('/wo-wir-stehen', {'de': 'Wo wir stehen', 'en': 'Where we stand'}, None),
        ('/quellen', {'de': 'Quellen', 'en': 'References'}, ('quellen_seite', 'lead1')),
    ]),
    ({'de': 'BioComm-Plattform', 'en': 'BioComm platform'}, [
        ('/biocomm', 'bc_page_title', 'bc_meta_desc'),
        ('/biocomm/hardware', 'bch_page_title', 'bch_meta_desc'),
        ('/biocomm/software', 'bcs_page_title', 'bcs_meta_desc'),
        ('/biocomm/datenlabor', 'bdl_page_title', 'bdl_meta_desc'),
    ]),
    # Die Abschnitte /#mitmachen, /#anmelden, /#spenden, /#daten der alten Startseite gibt es seit dem
    # Einbau der neuen Startseite (Etappe 1, 28.11.2026) nicht mehr; ihre Inhalte stehen ab Etappe 2 auf
    # /mitmachen. Die neuen Seiten kommen in Etappe 2 hier hinein.
    ({'de': 'Mitmachen & Unterstützen', 'en': 'Participation & support'}, [
        ('/mitmachen', {'de': 'Mitmachen', 'en': 'Get involved'}, ('mitmachen', 'mm_einstieg_1')),
        ('/sporist-werden', {'de': 'Sporist werden', 'en': 'Become a Sporist'}, ('mitmachen', 'mm_spo_1')),
        ('/unsere-sporists', {'de': 'Unsere Sporists', 'en': 'Our Sporists'}, ('unterstuetzer', 'sp_1')),
        ('/unsere-hyphists', {'de': 'Unsere Hyphists', 'en': 'Our Hyphists'}, ('unterstuetzer', 'hy_1')),
        ('/kontakt', 'kontakt_page_title', 'kontakt_meta_desc'),
        ('/ueber-openmyconet', {'de': 'Über OpenMycoNet', 'en': 'About OpenMycoNet'}, None),
    ]),
    ({'de': 'Weiteres', 'en': 'More'}, [
        ('/datenschutz.html', {'de': 'Datenschutz', 'en': 'Privacy policy'}, None),
        ('/impressum.html', {'de': 'Impressum', 'en': 'Legal notice'}, None),
        ('/medien.html', 'h1_medien', 'desc_medien'),
        ('/news', {'de': 'Neuigkeiten', 'en': 'News'}, None),
        ('/presse', {'de': 'Presse & Medien', 'en': 'Press & media'}, ('presse', 'beschreibung')),
        ('/status', 'status_page_title', 'status_meta_desc'),
        ('/ueber-den-initiator', 'footer_initiator', 'vorwort_meta_desc'),
    ]),
]
SEITEN = [s for _, seiten in SEITEN_GRUPPEN for s in seiten]
# Nur solange die Seite sichtbar ist (omn/transparenz.py): Titel + Beschreibung, nie eine Zahl.
TRANSPARENZ_NACH = '/ueber-openmyconet'
TRANSPARENZ_SEITE = ('/finanzen-und-transparenz', ('finanzen', 'titel'), ('finanzen', 'meta'))

# Eckdaten: ({lang: Bezeichnung}, Seitentext-Datei, Keys). Alles aus den freigegebenen Website-Texten
# (omn/daten/seiten/, seit Etappe 6 der Neuordnung 28.11.2026; vorher alte translations.json-Texte) --
# bewusst KEINE frei formulierten Angaben. Der Projektstand kommt je Bereich aus omn/daten/projektstand.json.
ECKDATEN = [
    ({'de': 'Initiator', 'en': 'Initiator'}, 'ueber_openmyconet', ('uo_ent_1',)),
    ({'de': 'Organisation', 'en': 'Organisation'}, 'ueber_openmyconet', ('uo_org_form_1',)),
    ({'de': 'Offene Daten', 'en': 'Open data'}, 'ueber_openmyconet', ('uo_daten_1', 'uo_daten_4')),
    ({'de': 'Finanzierung', 'en': 'Funding'}, 'ueber_openmyconet', ('uo_fin_1', 'uo_fin_2')),
]

# Themengruppe -> Seite, auf der die Texte stehen (fuer die Quellenangabe).
GRUPPEN_SEITE = {
    'mykorrhiza-grundlagen': '/leben-im-boden',
    'kritische-einordnung': '/was-wir-wissen',
    'elektrische-aktivitaet': '/was-wir-wissen',
    'reize-und-reaktionen': '/was-wir-herausfinden',
    'biocomm-plattform': '/biocomm',
    'biocomm-hardware': '/biocomm/hardware',
    'biocomm-software': '/biocomm/software',
    'biocomm-datenlabor': '/biocomm/datenlabor',
    'biocomm-datenlabor-nutzung': '/biocomm/datenlabor',
    'rollen-methodik': '/wie-wir-forschen',
    'citizen-science': '/mitmachen',
    'datenschutz': '/datenschutz.html',
    'foerderer-kooperation': '/sporist-werden',
    'medien-musik-buch': '/medien.html',
    'quellen-erkenntnispfad': '/quellen',
}


def seite_von(slug):
    """Seite zu einem Wissensabschnitt; Quellen-Abschnitte (quellen-<thema>[-n]) aus dem Verzeichnis -> Quellenseite."""
    if seiten_pfad(slug):
        return seiten_pfad(slug)
    if slug in GRUPPEN_SEITE:
        return GRUPPEN_SEITE[slug]
    return '/quellen' if slug.startswith('quellen-') else '/'
# Nur Zusammenfassung anderer Gruppen (fuer den Chatbot praktisch), in der
# Volltextfassung waere es eine Dublette.
NICHT_IM_VOLLTEXT = {'entwicklungsstand'}

TEXTE = {
    'de': {
        'eckdaten': 'Projekt-Eckdaten',
        'anbieter': 'Anbieter und verantwortlich',
        'impressum': 'Impressum',
        'kontakt': 'Kontakt',
        'schutzrechte': 'Schutzrechte',
        'lizenz': 'Lizenz der Messdaten',
        'einordnung': 'Einordnung',
        'projektstand': 'Projektstand',
        'stand': 'Stand dieser Datei',
        'volltext': 'Vollständige Texte',
        'volltext_de': 'Alle Website-Texte auf Deutsch, nach Themen',
        'volltext_en': 'All website texts in English, by topic',
        'titel_volltext': 'OpenMycoNet — alle Website-Texte (Deutsch)',
        'hinweis_volltext': ('Automatisch aus den Texten der Website erzeugt. Maßgeblich ist die '
                             'jeweils verlinkte Seite.'),
        'seite': 'Seite',
    },
    'en': {
        'eckdaten': 'Project facts',
        'anbieter': 'Provider and responsible person',
        'impressum': 'legal notice',
        'kontakt': 'Contact',
        'schutzrechte': 'Intellectual property',
        'lizenz': 'Licence of the measurement data',
        'einordnung': 'Context',
        'projektstand': 'Project status',
        'stand': 'This file as of',
        'titel_volltext': 'OpenMycoNet — all website texts (English)',
        'hinweis_volltext': ('Generated automatically from the website texts. The linked page is '
                             'authoritative.'),
        'seite': 'Page',
    },
}


def _t(lang, key):
    return TRANSLATIONS.get(lang, {}).get(key) or TRANSLATIONS['de'].get(key)


def _kurzbeschreibung(lang):
    """Ein Satz über das Projekt: Beschreibung der neuen Startseite (freigegeben 26.11.2026)."""
    return clean(Seitentexte('startseite', lang)('meta_beschreibung'))


def _url(pfad, lang):
    pfad, _, anker = pfad.partition('#')
    if pfad == '/':   # gemeint ist immer die bisherige Startseite (mit Landingpage: /startseite)
        pfad = fachstart()
    return (WEBSITE + pfad + ('' if lang == 'de' else f'?lang={lang}')
            + (f'#{anker}' if anker else ''))


def _seitenliste(lang, ebene):
    zeilen = []
    for gruppe, seiten in SEITEN_GRUPPEN:
        zeilen += [f"{ebene} {gruppe[lang]}", '']
        if any(p == TRANSPARENZ_NACH for p, _, _ in seiten) and transparenz.verlinkt():
            seiten = [*seiten, TRANSPARENZ_SEITE]
        for pfad, titel, beschreibung in seiten:
            if pfad == '/' and landingpage_aktiv():
                T = Seitentexte('landing', lang)
                zeilen.append(f"- [{clean(T('titel_seite'))}]({WEBSITE}/{'' if lang == 'de' else '?lang=' + lang}): "
                              f"{clean(T('meta_beschreibung'))}")
            if isinstance(titel, tuple):
                name = clean(Seitentexte(titel[0], lang)(titel[1]))
            else:
                name = (titel.get(lang) or titel['de']) if isinstance(titel, dict) else clean(_t(lang, titel))
            zeile = f'- [{name}]({_url(pfad, lang)})'
            if isinstance(beschreibung, tuple):  # (Seitentextdatei, Key) der neuen Seiten
                zeile += f': {clean(Seitentexte(beschreibung[0], lang)(beschreibung[1]))}'
            elif beschreibung:
                zeile += f': {clean(_t(lang, beschreibung))}'
            zeilen.append(zeile)
            if pfad == '/presse':
                zeilen += presse_seite.llms_zeilen(lang)
        zeilen.append('')
    return zeilen


def _eckdaten(lang, ebene):
    tx = TEXTE[lang]
    imp = impressum(lang)
    zeilen = [f"{ebene} {tx['eckdaten']}", '']
    zeilen += [f"- **{name[lang]}:** {_seitentext(datei, keys, lang)}" for name, datei, keys in ECKDATEN]
    ps = projektstand(lang)
    zeilen += [f"- **{tx['projektstand']} – {b['titel']}** ({b['status']}): {clean(b['kurz'])}" for b in ps['bereiche']]
    zeilen += [
        f"- **{tx['anbieter']}:** {imp['anbieter']} ([{tx['impressum']}]({_url('/impressum.html', lang)}))",
        f"- **{tx['kontakt']}:** {imp['mail']}",
        f"- **{tx['schutzrechte']}:** {imp['schutzrechte']}",
        f"- **{tx['lizenz']}:** {imp['lizenz']}",
        f"- **{tx['stand']}:** {stand()}",
        '',
    ]
    return zeilen


def _seitentext(datei, keys, lang):
    T = Seitentexte(datei, lang)
    return ' '.join(clean(T(k)) for k in keys)


def _einordnung(lang, ebene):
    return [f"{ebene} {TEXTE[lang]['einordnung']}", '',
            f"**{_seitentext('biocomm', ('bdl2_wichtig_h',), lang)}** "
            f"{_seitentext('biocomm', ('bdl2_wichtig_1', 'bdl2_wichtig_2', 'bdl2_wichtig_3', 'bdl2_wichtig_4'), lang)}",
            '']


def llms_txt():
    de = TEXTE['de']
    teile = [
        '# OpenMycoNet',
        '',
        f"> {_kurzbeschreibung('de')}",
        '',
        *_eckdaten('de', '##'),
        *_einordnung('de', '##'),
        *_seitenliste('de', '##'),
        f"## {de['volltext']}",
        '',
        f"- [llms-full.txt]({WEBSITE}/llms-full.txt): {de['volltext_de']}",
        f"- [llms-full-en.txt]({WEBSITE}/llms-full-en.txt): {de['volltext_en']}",
        '',
        '## English',
        '',
        f"> {_kurzbeschreibung('en')}",
        '',
        *_eckdaten('en', '###'),
        *_einordnung('en', '###'),
        *_seitenliste('en', '###'),
    ]
    return '\n'.join(teile)


def stand():
    """Datum der Website-Texte (UTC). Auf dem Server = Commit-Zeit des Deploys:
    `git archive` setzt die Datei-Zeit auf den Commit, rsync -a behaelt sie.
    Seit 28.11.2026 die juengste von translations.json und den Textablagen omn/daten/ (Seitentexte,
    Projektstand, Forschungsfragen) -- die neuen Seiten stehen nicht mehr in translations.json."""
    daten = os.path.join(os.path.dirname(__file__), 'daten')
    dateien = [_TRANSLATIONS_PATH] + [os.path.join(ordner, f) for ordner, _, namen in os.walk(daten)
                                      for f in namen if f.endswith('.json')]
    return datetime.fromtimestamp(max(map(os.path.getmtime, dateien)), timezone.utc).date().isoformat()


def _frontmatter(lang):
    """YAML-Kopf fuer die Volltexte (nicht fuer /llms.txt: die muss mit '# ' beginnen).
    Werte als JSON-Strings -- gueltiges YAML, auch mit Doppelpunkt/Anfuehrungszeichen."""
    tx = TEXTE[lang]
    felder = {
        'titel': tx['titel_volltext'],
        'sprache': lang,
        'stand': stand(),
        'quelle': WEBSITE + '/',
        'hinweis': tx['hinweis_volltext'],
    }
    zeilen = [f'{k}: {v if k in ("sprache", "stand") else json.dumps(v, ensure_ascii=False)}'
              for k, v in felder.items()]
    return ['---', *zeilen, '---', '']


def llms_full(lang):
    tx = TEXTE[lang]
    teile = [*_frontmatter(lang), f"# {tx['titel_volltext']}", '',
             f"> {_kurzbeschreibung(lang)}", '', tx['hinweis_volltext'], '']
    for slug, titel, absaetze in aktuelle_abschnitte(TRANSLATIONS, lang):
        if slug in NICHT_IM_VOLLTEXT:
            continue
        teile += [f'## {titel}', '', f"{tx['seite']}: {_url(seite_von(slug), lang)}", '']
        for absatz in absaetze:
            teile += [absatz, '']
    imp = impressum(lang)
    teile += [f"## {tx['impressum'][:1].upper()}{tx['impressum'][1:]}", '',
              f"{tx['seite']}: {_url('/impressum.html', lang)}", '',
              f"{tx['anbieter']}: {imp['anbieter']} · {imp['mail']}", '',
              f"{tx['schutzrechte']}: {imp['schutzrechte']}", '',
              f"{tx['lizenz']}: {imp['lizenz']}", '']
    return '\n'.join(teile)


def _antwort(text):
    r = Response(text, mimetype='text/plain')
    r.headers['X-Robots-Tag'] = 'noindex'
    r.headers['Link'] = f'<{WEBSITE}/>; rel="canonical"'
    r.headers['Cache-Control'] = 'public, max-age=3600'
    return r


def register(app):
    app.add_url_rule('/llms.txt', 'llms_txt', lambda: _antwort(llms_txt()))
    app.add_url_rule('/llms-full.txt', 'llms_full_de', lambda: _antwort(llms_full('de')))
    app.add_url_rule('/llms-full-en.txt', 'llms_full_en', lambda: _antwort(llms_full('en')))
