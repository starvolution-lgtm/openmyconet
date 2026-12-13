"""Pressebilder verwalten (/admin/presse/bilder, Stufe P2, 13.12.2026). Regeln und Dateien: omn/presse_bilder.py.

Hochladen und Angaben pflegt jeder Admin-Zugang. Freigeben, zuruecknehmen, loeschen und Texte an freigegebenen Bildern
(wirken sofort oeffentlich) nur der Superadmin. Jede aendernde Route ist ein POST mit Audit-Eintrag."""
from flask import abort, flash, redirect, render_template, request, send_file, session, url_for

from omn import presse as P
from omn import presse_bilder as PB
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, login_required, role_required
from omn.extensions import db
from omn.i18n import LANGS, SPRACHNAMEN
from omn.models import Pressebild

BASIS = '/admin/presse/bilder'


def _bild(bild_id):
    return db.get_or_404(Pressebild, bild_id)


def _von():
    return session.get('admin_username', '')


def _ziel(bild):
    return f'Pressebild #{bild.id}: {P.bild_titel(bild)}'


def _zum_bild(bild):
    return redirect(url_for('admin.pressebild_bearbeiten', bild_id=bild.id))


def _superadmin():
    return session.get('admin_role') == 'superadmin'


@admin_bp.route(BASIS)
@login_required
def pressebilder_admin():
    return render_template('admin_pressebilder.html', P=P, PB=PB, langs=LANGS,
                           bilder=Pressebild.query.order_by(Pressebild.id.desc()).all())


@admin_bp.route(f'{BASIS}/hochladen', methods=['POST'])
@login_required
def pressebild_hochladen():
    try:
        bild = PB.hochladen(request.files.get('datei'), _von())
    except P.PresseFehler as e:
        db.session.rollback()
        flash(str(e), 'error')
        return redirect(url_for('admin.pressebilder_admin'))
    db.session.commit()
    protokollieren('pressebild_hochgeladen', f'Pressebild #{bild.id}')
    flash('Hochgeladen. Versteckte Angaben wie der Standort wurden entfernt. Bitte jetzt die Angaben ergänzen.')
    return _zum_bild(bild)


def _seite(bild, eingabe=None, vorschlaege=None):
    de = PB.text(bild, 'de')
    werte = {f: getattr(bild, f) for f in (*PB.AUSWAHL, *PB.ANGABEN)}
    werte.update({f: getattr(de, f) if de else '' for f in PB.TEXTFELDER})
    return render_template(
        'admin_pressebild_edit.html', P=P, PB=PB, bild=bild, werte=eingabe or werte, langs=LANGS,
        sprachnamen=SPRACHNAMEN, fehlt=PB.fehlt_noch(bild), stand=PB.stand(bild), verwendungen=PB.verwendungen(bild),
        vorschlaege=vorschlaege or {}, darf_freigeben=_superadmin())


@admin_bp.route(f'{BASIS}/<int:bild_id>', methods=['GET', 'POST'])
@login_required
def pressebild_bearbeiten(bild_id):
    bild = _bild(bild_id)
    if request.method == 'POST':
        try:
            if request.form.get('stand') != PB.stand(bild):
                raise P.PresseFehler('Die Angaben wurden inzwischen an anderer Stelle gespeichert. Deine Eingaben stehen '
                                     'noch im Formular, bitte die Seite neu öffnen.')
            PB.angaben_setzen(bild, request.form)
        except P.PresseFehler as e:
            db.session.rollback()
            flash(str(e), 'error')
            return _seite(bild, eingabe=request.form)
        db.session.commit()
        protokollieren('pressebild_bearbeitet', _ziel(bild))
        flash('Gespeichert. Öffentlich wird das Bild erst mit der Freigabe.')
        return _zum_bild(bild)
    return _seite(bild)


@admin_bp.route(f'{BASIS}/<int:bild_id>/text/<sprache>', methods=['POST'])
@login_required
def pressebild_text(bild_id, sprache):
    """aktion=vorschlag zeigt eine automatische Uebersetzung im Formular (nicht gespeichert), sonst speichern."""
    bild = _bild(bild_id)
    if sprache not in LANGS or sprache == 'de':
        abort(404)
    try:
        if request.form.get('aktion') == 'vorschlag':
            return _seite(bild, vorschlaege={sprache: PB.vorschlag(bild, sprache)})
        if bild.freigegeben_am and not _superadmin():
            raise P.PresseFehler('Texte an freigegebenen Bildern ändert nur der Superadmin.')
        PB.text_setzen(bild, sprache, request.form)
    except P.PresseFehler as e:
        db.session.rollback()
        flash(str(e), 'error')
        eingabe = {} if request.form.get('aktion') == 'vorschlag' else {sprache: request.form}
        return _seite(bild, vorschlaege=eingabe)
    db.session.commit()
    protokollieren('pressebild_text', f'{_ziel(bild)} ({sprache})')
    flash(f'Texte auf {SPRACHNAMEN[sprache]} gespeichert.')
    return _zum_bild(bild)


@admin_bp.route(f'{BASIS}/<int:bild_id>/freigeben', methods=['POST'])
@role_required('superadmin')
def pressebild_freigeben(bild_id):
    bild = _bild(bild_id)
    return _ausfuehren(bild, lambda: PB.freigeben(bild, request.form.get('stand'), bool(request.form.get('rechte')),
                                                  _von()),
                       'pressebild_freigegeben', 'Freigegeben.')


@admin_bp.route(f'{BASIS}/<int:bild_id>/zuruecknehmen', methods=['POST'])
@role_required('superadmin')
def pressebild_zuruecknehmen(bild_id):
    bild = _bild(bild_id)
    return _ausfuehren(bild, lambda: PB.freigabe_zuruecknehmen(bild), 'pressebild_zurueckgenommen',
                       'Freigabe zurückgenommen. Das Bild ist überall gesperrt, alle öffentlichen Größen sind gelöscht.')


def _ausfuehren(bild, regel, aktion, meldung):
    try:
        regel()
    except P.PresseFehler as e:
        db.session.rollback()
        flash(str(e), 'error')
    else:
        db.session.commit()
        protokollieren(aktion, _ziel(bild))
        flash(meldung)
    return _zum_bild(bild)


@admin_bp.route(f'{BASIS}/<int:bild_id>/loeschen', methods=['POST'])
@role_required('superadmin')
def pressebild_loeschen(bild_id):
    bild = _bild(bild_id)
    ziel, pfad = _ziel(bild), PB.ordner(bild)
    try:
        PB.loeschen(bild)
    except P.PresseFehler as e:
        db.session.rollback()
        flash(str(e), 'error')
        return _zum_bild(bild)
    db.session.commit()
    PB.ordner_loeschen(pfad)
    protokollieren('pressebild_geloescht', ziel)
    flash('Bild gelöscht.')
    return redirect(url_for('admin.pressebilder_admin'))


@admin_bp.route(f'{BASIS}/<int:bild_id>/datei/<name>')
@login_required
def pressebild_datei(bild_id, name):
    """Ansicht fuer den Admin, auch ohne Freigabe. Die oeffentliche Auslieferung steht in
    omn/presse_seite.py und geht nur ueber presse_bilder.oeffentliche_datei()."""
    gefunden = PB.datei(_bild(bild_id), name)
    if gefunden is None:
        abort(404)
    antwort = send_file(gefunden[0], mimetype=gefunden[1])
    antwort.headers['Cache-Control'] = 'private, no-store'
    antwort.headers['X-Robots-Tag'] = 'noindex'
    if gefunden[1] == 'image/svg+xml':
        antwort.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return antwort
