"""presse_seite.py -- oeffentlicher Bereich „Presse & Medien“ (Stufe P3, 13.12.2026).

  /presse                          Uebersicht
  /presse/mitteilungen/<slug>      eine Pressemitteilung, Seite komplett in der Sprache der Fassung
  /presse/mitteilungen/<slug>/pdf  dieselbe Mitteilung als PDF (bei jedem Abruf aus demselben Text)
  /presse/bilder                   freigegebene Pressebilder
  /presse/bilder/<id>/<name>       eine Bilddatei (download, web-480/960/1600, og)
  /presse/themenberichte           Berichte Dritter ueber Mykorrhiza allgemein, nur mit Eintraegen

Ausgegeben werden nur oeff_*-Texte sichtbarer Fassungen und Bilder ueber presse.oeffentliches_bild() bzw.
presse_bilder.oeffentliche_datei(). Entwurf und unbekannte Adresse: 404; zurueckgenommene Mitteilung: 410 ohne Inhalt.
Alle Antworten `no-cache` (Browser fragt immer nach), damit eine Ruecknahme ueberall sofort wirkt; der Service Worker
laesst /presse aus.
"""
import os
from urllib.parse import quote

from flask import Blueprint, Response, abort, current_app, g, redirect, render_template, request, send_file, url_for

from omn import adressen
from omn import presse as P
from omn import presse_bilder as PB
from omn import presse_pdf
from omn.i18n import LANGS, SPRACHNAMEN
from omn.models import Pressebild, Presseeintrag, PressemitteilungFassung
from omn.projektstand import projektstand
from omn.rechtstexte import RECHTSTEXTE
from omn.seitentexte import Seitentexte

presse_bp = Blueprint('presse_seite', __name__)
WEBSITE = adressen.WEBSITE
DATUM = {'de': '%d.%m.%Y', 'en': '%Y-%m-%d', 'nl': '%d-%m-%Y', 'fr': '%d/%m/%Y', 'es': '%d/%m/%Y'}


# Einzige Stelle fuer die Presse-Adresse: gilt fuer alle Presseseiten, die Admin-Vorschau und das PDF. None = allgemeine
# Adresse aus dem Impressum. 'presse@openmyconet.de' erst eintragen, wenn das Postfach eingerichtet und getestet ist.
PRESSE_MAIL = None


def kontakt():
    """Pressekontakt: Name und Telefon aus dem Impressum, Adresse siehe PRESSE_MAIL."""
    f = RECHTSTEXTE['fakten']
    return {'name': f['name'], 'telefon': f['telefon'], 'mail': PRESSE_MAIL or f['mail']}


@presse_bp.after_request
def _kopfzeilen(antwort):
    antwort.headers['Cache-Control'] = 'no-cache'
    return antwort


# --- Daten --------------------------------------------------------------------------------------------------------

def _oeffentliche_fassungen():
    return [f for f in PressemitteilungFassung.query.filter(
        PressemitteilungFassung.status.in_(('veroeffentlicht', 'archiviert'))).all() if P.sichtbar(f)]


def mitteilungen(sprache):
    """Je Mitteilung eine sichtbare Fassung, neueste zuerst: gewuenschte Sprache, sonst Original, sonst irgendeine."""
    je_mitteilung = {}
    for f in _oeffentliche_fassungen():
        je_mitteilung.setdefault(f.mitteilung_id, []).append(f)
    auswahl = [min(fs, key=lambda f: (f.sprache != sprache, not P.ist_original(f), LANGS.index(f.sprache)))
               for fs in je_mitteilung.values()]
    return sorted(auswahl, key=lambda f: P.berlin(f.veroeffentlicht_am), reverse=True)


def mitteilung_url(fassung):
    return f'/presse/mitteilungen/{fassung.slug}'


def _groesse(zahl, sprache):
    einheit, wert = ('MB', zahl / 1e6) if zahl >= 1e6 else ('KB', zahl / 1e3)
    text = f'{wert:.1f}' if einheit == 'MB' else f'{wert:.0f}'
    return f"{text if sprache == 'en' else text.replace('.', ',')} {einheit}"


def bild_ansicht(bild, sprache, admin_url=None):
    """Alles, was eine Seite zu einem Bild zeigt. Ohne admin_url nur fuer freigegebene Bilder verwenden."""
    T = Seitentexte('presse', sprache)
    text = PB.text(bild, sprache) or PB.text(bild, 'de')
    a = {'id': bild.id, 'breite': bild.breite, 'hoehe': bild.hoehe, 'art': bild.art, 'text': text,
         'text_sprache': text.sprache if text else None, 'urheber': bild.urheber, 'nachweis': bild.bildnachweis,
         'ki_werkzeug': bild.ki_werkzeug if bild.art == 'ki_illustration' else '',
         'kennzeichnung': ' · '.join(
             ([T('pb_art_' + bild.art)] if bild.art else [])
             + ([T('pb_stand_' + bild.entwicklungsstand)] if bild.entwicklungsstand not in ('', 'keiner') else [])),
         'nutzung': {'frei': T('bi_frei'), 'anfrage': T('bi_anfrage')}.get(bild.nutzung, bild.nutzung_text),
         'nutzung_sprache': 'de' if bild.nutzung == 'eigene' else None,
         'src': admin_url, 'srcset': None, 'laden': None, 'datei': None}
    if admin_url:
        return a

    def url(name):
        return url_for('presse_seite.bild_datei', bild_id=bild.id, name=name)
    if bild.format == 'svg':
        a['src'] = url('download')
    else:
        a['src'] = url('web-960')
        a['srcset'] = ', '.join(f'{url(f"web-{b}")} {b}w' for b in PB.WEB_BREITEN if b <= bild.breite) or None
    gefunden = PB.oeffentliche_datei(bild, 'download')
    if gefunden:
        a['laden'] = url('download')
        a['datei'] = (f'{bild.format.upper()}, {bild.breite} × {bild.hoehe} px, '
                      f'{_groesse(os.path.getsize(gefunden[0]), sprache)}')
    return a


def bilder(sprache, anzahl=None):
    reihe = list(PB.KATEGORIEN)
    alle = sorted(Pressebild.query.filter(Pressebild.freigegeben_am.isnot(None)).all(),
                  key=lambda b: (reihe.index(b.kategorie), -b.id))
    return [bild_ansicht(b, sprache) for b in alle[:anzahl]]


def berichte(bezug):
    return Presseeintrag.query.filter_by(veroeffentlicht=True, bezug=bezug).order_by(
        Presseeintrag.datum.desc().nullslast(), Presseeintrag.erstellt_am.desc())


def steckbriefe(sprache):
    """[(href, Textschluessel, Groesse)] -- zuerst die Fassung, die zur Seitensprache passt. Die PDFs liegen nur auf dem
    Server (deploy-exclude.txt); ohne Datei kein Knopf."""
    from omn.site_live import STECKBRIEF_PDF, _steckbrief_da
    if not _steckbrief_da():
        return []
    paare = [('/' + name, key, _groesse(os.path.getsize(os.path.join(current_app.static_folder, name)), sprache))
             for name, key in zip(STECKBRIEF_PDF, ('pr_sb_de', 'pr_sb_en'), strict=True)]
    return paare if sprache == 'de' else paare[::-1]


def _seite(vorlage, **mehr):
    return render_template(vorlage, current_page='presse', kontakt=kontakt(), datumsform=DATUM[g.lang],
                           mit_lang='' if g.lang == 'de' else f'?lang={g.lang}', **mehr)


# --- Seiten -------------------------------------------------------------------------------------------------------

@presse_bp.route('/presse')
def uebersicht():
    alle = mitteilungen(g.lang)
    return _seite('site/presse.html', P=P, mitteilung_url=mitteilung_url,
                  aktuell=[f for f in alle if f.status == 'veroeffentlicht'],
                  archiv=[f for f in alle if f.status == 'archiviert'],
                  bilder=bilder(g.lang, 3), medien=berichte('openmyconet').all(), stand=projektstand(g.lang),
                  steckbriefe=steckbriefe(g.lang), themen_da=berichte('thema').first() is not None)


@presse_bp.route('/presse/bilder')
def bilder_seite():
    return _seite('site/presse_bilder.html', bilder=bilder(g.lang))


@presse_bp.route('/presse/bilder/<int:bild_id>/<name>')
def bild_datei(bild_id, name):
    bild = Pressebild.query.filter_by(id=bild_id).first() if bild_id < 2**31 else None
    gefunden = PB.oeffentliche_datei(bild, name) if bild else None
    if gefunden is None:
        abort(404)
    laden = name == 'download'
    from omn.admin.news import slugify
    antwort = send_file(gefunden[0], mimetype=gefunden[1], as_attachment=laden, conditional=True,
                        download_name=f'OpenMycoNet_{slugify(P.bild_titel(bild))[:60]}_{bild.id}.{bild.format}'
                        if laden else None)
    if gefunden[1] == 'image/svg+xml':
        antwort.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return antwort


@presse_bp.route('/presse/themenberichte')
def themenberichte():
    if berichte('thema').first() is None:
        abort(404)
    sprache = request.args.get('sprache', '')
    sprache = sprache if sprache in LANGS else ''
    liste = berichte('thema')
    return _seite('site/presse_themen.html', filter_sprache=sprache, sprachen=list(SPRACHNAMEN.items()),
                  liste=(liste.filter_by(sprache=sprache) if sprache else liste).all())


def _fassung(slug):
    """Sichtbare Fassung oder fertige Antwort: (fassung, None) | (None, antwort)."""
    f = PressemitteilungFassung.query.filter_by(slug=slug).first_or_404()
    g.lang = f.sprache
    if P.sichtbar(f):
        return f, None
    T = Seitentexte('presse', f.sprache)
    return None, (render_template(
        'site/mitteilung.html', current_page='presse', marke=T('pm_marke'), titel=T('pm_weg_titel'),
        absaetze=[T('pm_weg_text')], links=[('/presse' + ('' if f.sprache == 'de' else f'?lang={f.sprache}'),
                                             T('zur_presse'))]), 410, {'X-Robots-Tag': 'noindex'})


def seiten_daten(fassung, oeffentlich=True, bild=None):
    """Vorlagenwerte der Mitteilungsseite, gemeinsam fuer die oeffentliche Seite und die Admin-Vorschau."""
    praefix = 'oeff_' if oeffentlich else ''
    return {'pm': {f: getattr(fassung, praefix + f) or '' for f in P.FELDER}, 'sprache': fassung.sprache,
            'links': fassung.links, 'bild': bild, 'datum': P.berlin(fassung.veroeffentlicht_am or P.jetzt()),
            'geaendert': P.berlin(fassung.geaendert_am), 'archiviert': fassung.status == 'archiviert'}


@presse_bp.route('/presse/mitteilungen/<slug>')
def mitteilung(slug):
    f, weg = _fassung(slug)
    if weg:
        return weg
    fassungen = {x.sprache: mitteilung_url(x) for x in sorted(f.mitteilung.fassungen, key=lambda x: LANGS.index(x.sprache))
                 if P.sichtbar(x)}
    wunsch = request.args.get('lang')
    if wunsch != f.sprache and wunsch in fassungen:
        return redirect(fassungen[wunsch])
    bild = P.oeffentliches_bild(f)
    return _seite('site/pressemitteilung.html', **seiten_daten(f, bild=bild and bild_ansicht(bild, f.sprache)),
                  url=WEBSITE + mitteilung_url(f), sprach_ziele=fassungen, website=WEBSITE,
                  original=fassungen.get(f.mitteilung.original_sprache, mitteilung_url(f)),
                  og_bild=WEBSITE + url_for('presse_seite.bild_datei', bild_id=bild.id, name='og')
                  if bild and PB.oeffentliche_datei(bild, 'og') else None,
                  mail_link='mailto:?subject=' + quote(f.oeff_titel) + '&body=' + quote(WEBSITE + mitteilung_url(f)))


def pdf_antwort(fassung, oeffentlich=True):
    """PDF der oeffentlichen Fassung bzw. (nur Admin) der Arbeitsfassung mit dem Aufdruck „Entwurf“."""
    bild = P.oeffentliches_bild(fassung) if oeffentlich else fassung.bild
    datei = None
    if bild and bild.format != 'svg':     # Logos als SVG: die PDF-Bibliothek gibt sie nicht zuverlaessig wieder
        datei = PB.oeffentliche_datei(bild, 'web-1600') if oeffentlich else PB.datei(bild, 'quelle')
    ansicht = bild_ansicht(bild, fassung.sprache, admin_url='-') if datei else None
    d = seiten_daten(fassung, oeffentlich, ansicht)
    inhalt = presse_pdf.erzeugen(
        fassung.sprache, **d['pm'], kontakt=kontakt(), datum=d['datum'].strftime(DATUM[fassung.sprache]),
        geaendert=d['geaendert'].strftime(DATUM[fassung.sprache]) if d['geaendert'] else '',
        url=WEBSITE + mitteilung_url(fassung) if fassung.slug else '', entwurf=not oeffentlich,
        bild_pfad=datei[0] if datei else None,
        bild_text=ansicht['text'].unterschrift if ansicht and ansicht['text'] else '',
        bild_angaben=ansicht and f"{ansicht['kennzeichnung']} · {Seitentexte('presse', fassung.sprache)('pb_nachweis')}: {ansicht['nachweis']}")
    antwort = Response(inhalt, mimetype='application/pdf')
    name = f'OpenMycoNet_{fassung.slug[:80].strip("-")}.pdf' if oeffentlich else 'Entwurf.pdf'
    antwort.headers['Content-Disposition'] = f'inline; filename="{name}"'
    return antwort


@presse_bp.route('/presse/mitteilungen/<slug>/pdf')
def mitteilung_pdf(slug):
    f, weg = _fassung(slug)
    if weg:
        return weg
    antwort = pdf_antwort(f)
    antwort.headers['Link'] = f'<{WEBSITE}{mitteilung_url(f)}>; rel="canonical"'
    return antwort


# --- Suchmaschinen ------------------------------------------------------------------------------------------------

def _sitemap_eintrag(url, stand, ziele):
    sprachen = ''.join(f'    <xhtml:link rel="alternate" hreflang="{s}" href="{WEBSITE}{u}"/>\n' for s, u in ziele)
    return (f'  <url>\n    <loc>{WEBSITE}{url}</loc>\n' + (f'    <lastmod>{stand}</lastmod>\n' if stand else '')
            + f'{sprachen}  </url>\n')


def sitemap_eintraege():
    """Nur Oeffentliches: jede sichtbare Fassung mit Verweisen auf die sichtbaren Fassungen derselben Mitteilung, dazu
    Bilder- und Themenseite, solange sie Inhalt haben."""
    sichtbare = _oeffentliche_fassungen()
    teile = []
    for f in sichtbare:
        ziele = [(x.sprache, mitteilung_url(x)) for x in sichtbare if x.mitteilung_id == f.mitteilung_id]
        teile.append(_sitemap_eintrag(
            mitteilung_url(f), P.berlin(f.geaendert_am or f.veroeffentlicht_am).date().isoformat(), ziele))
    for pfad, da in (('/presse/bilder', Pressebild.query.filter(Pressebild.freigegeben_am.isnot(None)).first()),
                     ('/presse/themenberichte', berichte('thema').first())):
        if da:
            ziele = [(s, pfad + ('' if s == 'de' else f'?lang={s}')) for s in LANGS]
            teile.append(_sitemap_eintrag(pfad, None, [*ziele, ('x-default', pfad)]))
    return ''.join(teile)


def llms_zeilen(sprache):
    """Pressemitteilungen fuer /llms.txt, nur Fassungen in dieser Sprache."""
    marke = Seitentexte('presse', sprache)('pm_marke')
    return [f'- [{marke}: {f.oeff_titel}]({WEBSITE}{mitteilung_url(f)}): {f.oeff_teaser}'
            for f in mitteilungen(sprache) if f.sprache == sprache]
