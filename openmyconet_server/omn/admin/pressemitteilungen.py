"""Eigene Pressemitteilungen verwalten (/admin/presse/mitteilungen, Stufe P1, 13.12.2026). Regeln: omn/presse.py.

Entwuerfe bearbeitet jeder Admin-Zugang. Alles, was Oeffentliches aendert (veroeffentlichen, uebernehmen,
zuruecknehmen, archivieren, Portal-Links), nur der Superadmin. Jede aendernde Route ist ein POST mit Audit-Eintrag."""
from datetime import datetime

from flask import abort, flash, g, make_response, redirect, render_template, request, session, url_for

from omn import presse as P
from omn import presse_seite as PS
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, login_required, role_required
from omn.extensions import db
from omn.i18n import LANGS, SPRACHNAMEN
from omn.models import Pressebild, Pressemitteilung, PressemitteilungFassung, PressemitteilungLink
from omn.unterstuetzer import sichere_url

BASIS = '/admin/presse/mitteilungen'


def _fassung(fassung_id):
    return db.get_or_404(PressemitteilungFassung, fassung_id)


def _von():
    return session.get('admin_username', '')


def _ziel(fassung):
    return f'Pressemitteilung #{fassung.mitteilung_id} ({fassung.sprache}): {fassung.titel}'


def _gewaehltes_bild():
    nummer = request.form.get('bild', type=int)
    return db.get_or_404(Pressebild, nummer) if nummer else None


def _bildauswahl(fassung):
    """Freigegebene Bilder, dazu das schon gewaehlte (dessen Freigabe kann zurueckgenommen sein)."""
    return Pressebild.query.filter(db.or_(Pressebild.freigegeben_am.isnot(None), Pressebild.id == fassung.bild_id)
                                   ).order_by(Pressebild.id.desc()).all()


def _zur_bearbeitung(fassung):
    return redirect(url_for('admin.pressemitteilung_bearbeiten', fassung_id=fassung.id))


def _kontext(**mehr):
    return {'P': P, 'langs': LANGS, 'sprachnamen': SPRACHNAMEN,
            'darf_freigeben': session.get('admin_role') == 'superadmin', **mehr}


@admin_bp.route(BASIS)
@login_required
def pressemitteilungen_admin():
    zeilen = []
    for m in Pressemitteilung.query.order_by(Pressemitteilung.id.desc()).all():
        zeilen.append({'m': m, 'original': P.original(m), 'fassungen': {f.sprache: f for f in m.fassungen}})
    return render_template('admin_pressemitteilungen.html', **_kontext(zeilen=zeilen))


@admin_bp.route(f'{BASIS}/neu', methods=['GET', 'POST'])
@login_required
def pressemitteilung_neu():
    eingabe = {}
    if request.method == 'POST':
        eingabe = request.form
        sprache = request.form.get('sprache', 'de')
        if sprache not in LANGS:
            abort(400)
        fassung = PressemitteilungFassung(sprache=sprache, herkunft='original', status='entwurf')
        try:
            P.text_setzen(fassung, request.form)
        except P.PresseFehler as e:
            flash(str(e), 'error')
        else:
            m = Pressemitteilung(original_sprache=sprache, erstellt_von=_von(), fassungen=[fassung])
            db.session.add(m)
            db.session.commit()
            protokollieren('pressemitteilung_angelegt', _ziel(fassung))
            flash('Entwurf gespeichert.')
            return _zur_bearbeitung(fassung)
    return render_template('admin_pressemitteilung_edit.html', **_kontext(
        fassung=None, eingabe=eingabe, inhalt=P.html_bereinigen(eingabe.get('inhalt'))))


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>', methods=['GET', 'POST'])
@login_required
def pressemitteilung_bearbeiten(fassung_id):
    fassung = _fassung(fassung_id)
    eingabe = {f: getattr(fassung, f) for f in P.FELDER}
    if request.method == 'POST':
        try:
            if request.form.get('stand') != P.stand(fassung):
                raise P.PresseFehler('Diese Fassung wurde inzwischen an anderer Stelle gespeichert. Dein Text steht noch '
                                     'im Formular. Bitte kopieren und die Seite neu öffnen.')
            P.text_setzen(fassung, request.form)
            if 'bild' in request.form:
                P.bild_setzen(fassung, _gewaehltes_bild())
        except P.PresseFehler as e:
            db.session.rollback()
            flash(str(e), 'error')
            eingabe = request.form
        else:
            db.session.commit()
            protokollieren('pressemitteilung_bearbeitet', _ziel(fassung))
            flash('Gespeichert. Öffentlich ändert sich erst etwas, wenn du die Änderungen übernimmst.'
                  if P.sichtbar(fassung) else 'Entwurf gespeichert.')
            return _zur_bearbeitung(fassung)
    return render_template('admin_pressemitteilung_edit.html', **_kontext(
        fassung=fassung, eingabe=eingabe, inhalt=P.html_bereinigen(eingabe.get('inhalt')),
        stand=request.form.get('stand') or P.stand(fassung),
        fassungen={f.sprache: f for f in fassung.mitteilung.fassungen}, bilder=_bildauswahl(fassung),
        gewaehlt=request.form.get('bild', type=int) if 'bild' in request.form else fassung.bild_id))


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/vorschau')
@login_required
def pressemitteilung_vorschau(fassung_id):
    """Die gespeicherte Arbeitsfassung in der oeffentlichen Vorlage, Seite komplett in der Sprache der Fassung."""
    fassung = _fassung(fassung_id)
    g.lang = fassung.sprache
    bild = fassung.bild and PS.bild_ansicht(fassung.bild, fassung.sprache, admin_url=url_for(
        'admin.pressebild_datei', bild_id=fassung.bild_id, name='vorschau'))
    antwort = make_response(render_template(
        'site/pressemitteilung.html', current_page='presse', is_preview=True, kontakt=PS.kontakt(),
        datumsform=PS.DATUM[fassung.sprache], mit_lang='' if fassung.sprache == 'de' else f'?lang={fassung.sprache}',
        **PS.seiten_daten(fassung, oeffentlich=False, bild=bild)))
    antwort.headers['X-Robots-Tag'] = 'noindex, nofollow'
    antwort.headers['Cache-Control'] = 'no-store'
    return antwort


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/pdf')
@login_required
def pressemitteilung_pdf(fassung_id):
    """PDF der gespeicherten Arbeitsfassung, auf jeder Seite als Entwurf gekennzeichnet."""
    antwort = PS.pdf_antwort(_fassung(fassung_id), oeffentlich=False)
    antwort.headers['X-Robots-Tag'] = 'noindex, nofollow'
    antwort.headers['Cache-Control'] = 'no-store'
    return antwort


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/pruefen')
@login_required
def pressemitteilung_pruefen(fassung_id):
    """Letzter Blick vor der Freigabe: bei Entwuerfen der ganze Text, bei Aenderungen alt gegen neu."""
    fassung = _fassung(fassung_id)
    if P.sichtbar(fassung) and not P.offene_aenderungen(fassung):
        flash('Es gibt keine offenen Änderungen.')
        return _zur_bearbeitung(fassung)
    return render_template('admin_pressemitteilung_pruefen.html', **_kontext(
        fassung=fassung, stand=P.stand(fassung), hinweise=P.pruefhinweise(fassung),
        vergleich=P.vergleich(fassung) if P.sichtbar(fassung) else None,
        quelle=None if P.ist_original(fassung) else P.quelle(fassung.mitteilung)))


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/<any(veroeffentlichen, uebernehmen):aktion>', methods=['POST'])
@role_required('superadmin')
def pressemitteilung_freigeben(fassung_id, aktion):
    fassung = _fassung(fassung_id)
    regel = P.veroeffentlichen if aktion == 'veroeffentlichen' else P.uebernehmen
    try:
        regel(fassung, request.form.get('stand'), bool(request.form.get('geprueft')), _von())
    except P.PresseFehler as e:
        db.session.rollback()
        flash(str(e), 'error')
        return redirect(url_for('admin.pressemitteilung_pruefen', fassung_id=fassung_id))
    db.session.commit()
    protokollieren('pressemitteilung_' + aktion, _ziel(fassung))
    flash('Veröffentlicht.' if aktion == 'veroeffentlichen' else 'Änderungen übernommen.')
    return _zur_bearbeitung(fassung)


AKTIONEN = {
    'archivieren': (lambda f: P.status_wechseln(f, 'archivieren'), 'Archiviert. Die Adresse bleibt erreichbar.'),
    'reaktivieren': (lambda f: P.status_wechseln(f, 'reaktivieren'), 'Wieder aus dem Archiv geholt.'),
    'zuruecknehmen': (P.zuruecknehmen, 'Zurückgenommen. Die Fassung ist wieder ein Entwurf.'),
}


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/<any(archivieren, reaktivieren, zuruecknehmen):aktion>',
                methods=['POST'])
@role_required('superadmin')
def pressemitteilung_status(fassung_id, aktion):
    regel, meldung = AKTIONEN[aktion]
    return _ausfuehren(_fassung(fassung_id), regel, 'pressemitteilung_' + aktion, meldung)


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/verwerfen', methods=['POST'])
@login_required
def pressemitteilung_verwerfen(fassung_id):
    return _ausfuehren(_fassung(fassung_id), P.verwerfen, 'pressemitteilung_verworfen',
                       'Änderungen verworfen. Die Arbeitsfassung entspricht wieder dem öffentlichen Text.')


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/passt-weiterhin', methods=['POST'])
@role_required('superadmin')
def pressemitteilung_passt(fassung_id):
    return _ausfuehren(_fassung(fassung_id), lambda f: P.passt_weiterhin(f, _von()), 'pressemitteilung_geprueft',
                       'Vermerkt: Die Übersetzung passt weiterhin zum Original.')


def _ausfuehren(fassung, regel, aktion, meldung):
    try:
        regel(fassung)
    except P.PresseFehler as e:
        db.session.rollback()
        flash(str(e), 'error')
    else:
        db.session.commit()
        protokollieren(aktion, _ziel(fassung))
        flash(meldung)
    return _zur_bearbeitung(fassung)


@admin_bp.route(f'{BASIS}/<int:mitteilung_id>/uebersetzen/<sprache>', methods=['POST'])
@login_required
def pressemitteilung_uebersetzen(mitteilung_id, sprache):
    """art=ki: Entwurf automatisch uebersetzen (auch erneut), art=hand: Original als Vorlage anlegen."""
    m = db.get_or_404(Pressemitteilung, mitteilung_id)
    try:
        fassung = P.uebersetzung_anlegen(m, sprache, request.form.get('art') == 'ki')
    except P.PresseFehler as e:
        db.session.rollback()
        flash(str(e), 'error')
        return _zur_bearbeitung(P.original(m))
    db.session.commit()
    protokollieren('pressemitteilung_uebersetzt', f'{_ziel(fassung)} [{fassung.herkunft}]')
    flash('Entwurf angelegt. Bitte sorgfältig prüfen, veröffentlicht ist noch nichts.')
    return _zur_bearbeitung(fassung)


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/loeschen', methods=['POST'])
@login_required
def pressemitteilung_loeschen(fassung_id):
    fassung = _fassung(fassung_id)
    if not P.loeschbar(fassung):
        flash('Was einmal veröffentlicht war, lässt sich nicht löschen, nur zurücknehmen oder archivieren.', 'error')
        return _zur_bearbeitung(fassung)
    ziel, ganz, m = _ziel(fassung), P.ist_original(fassung), fassung.mitteilung
    db.session.delete(m if ganz else fassung)
    db.session.commit()
    protokollieren('pressemitteilung_geloescht', ziel + (' mit allen Sprachen' if ganz else ''))
    flash('Entwurf gelöscht.')
    return redirect(url_for('admin.pressemitteilungen_admin')) if ganz else _zur_bearbeitung(P.original(m))


@admin_bp.route(f'{BASIS}/fassung/<int:fassung_id>/link', methods=['POST'])
@role_required('superadmin')
def pressemitteilung_link_neu(fassung_id):
    fassung = _fassung(fassung_id)
    portal = ' '.join(request.form.get('portal', '').split())[:100]
    url = sichere_url(request.form.get('url', ''))
    try:
        roh = request.form.get('datum', '').strip()
        datum = datetime.strptime(roh, '%Y-%m-%d').date() if roh else None
    except ValueError:
        abort(400)
    if not portal or not url or len(url) > 500:
        flash('Bitte Portal und eine vollständige Adresse (https://…) angeben.', 'error')
        return _zur_bearbeitung(fassung)
    fassung.links.append(PressemitteilungLink(portal=portal, url=url, datum=datum))
    db.session.commit()
    protokollieren('pressemitteilung_link_angelegt', f'{_ziel(fassung)}: {url}')
    flash('Link gespeichert.')
    return _zur_bearbeitung(fassung)


@admin_bp.route(f'{BASIS}/link/<int:link_id>/loeschen', methods=['POST'])
@role_required('superadmin')
def pressemitteilung_link_loeschen(link_id):
    link = db.get_or_404(PressemitteilungLink, link_id)
    fassung, url = link.fassung, link.url
    db.session.delete(link)
    db.session.commit()
    protokollieren('pressemitteilung_link_geloescht', f'{_ziel(fassung)}: {url}')
    flash('Link gelöscht.')
    return _zur_bearbeitung(fassung)
