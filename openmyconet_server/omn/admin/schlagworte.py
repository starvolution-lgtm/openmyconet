"""Projekte & Themen verwalten (/admin/schlagworte, 13.12.2026): die gemeinsame Liste, nach der
sich Nachrichten im fachlichen Austausch und Diskussionen der Themenraeume filtern lassen.
Nur Superadmin; jede aendernde Aktion ist ein POST mit Audit-Eintrag. Die Bezeichnungen sehen
alle Teilnehmenden -- deshalb keine Personen- oder vertraulichen Firmennamen."""
from flask import abort, flash, redirect, render_template, request, url_for

from omn import schlagworte as sw
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.extensions import db
from omn.i18n import LANGS, SPRACHNAMEN
from omn.models import Schlagwort

NAME_MAX = 80


def _schlagwort(schlagwort_id):
    s = db.session.get(Schlagwort, schlagwort_id)
    if s is None:
        abort(404)
    return s


def _uebernehmen(s):
    """Formular -> Eintrag; gibt eine Fehlermeldung zurueck oder None."""
    namen = {lang: ' '.join((request.form.get(f'name_{lang}') or '').split())[:NAME_MAX] for lang in LANGS}
    if not namen['de']:
        return 'Die deutsche Bezeichnung ist Pflicht.'
    art = request.form.get('art') if request.form.get('art') in sw.ARTEN else 'thema'
    if any(x.id != s.id and x.art == art and x.name_de.casefold() == namen['de'].casefold() for x in sw.alle()):
        return f'„{namen["de"]}“ gibt es schon.'
    for lang, wert in namen.items():
        setattr(s, f'name_{lang}', wert)
    s.art = art
    nummer = request.form.get('reihenfolge', type=int)
    s.reihenfolge = min(max(nummer, 0), 9999) if nummer is not None else 100
    return None


def _zurueck(text, kategorie='message'):
    flash(text, kategorie)
    return redirect(url_for('admin.schlagworte_admin'))


@admin_bp.route('/admin/schlagworte')
@role_required('superadmin')
def schlagworte_admin():
    zeilen = [{'s': s, 'nachrichten': len(s.kommentare), 'diskussionen': len(s.diskussionen)} for s in sw.alle()]
    return render_template('admin_schlagworte.html', zeilen=zeilen, sprachen=SPRACHNAMEN, langs=LANGS)


@admin_bp.route('/admin/schlagworte/neu', methods=['POST'])
@role_required('superadmin')
def schlagwort_neu():
    s = Schlagwort()
    fehler = _uebernehmen(s)
    if fehler:
        return _zurueck(fehler, 'error')
    db.session.add(s)
    db.session.commit()
    protokollieren('schlagwort_angelegt', f'#{s.id} {s.name_de}')
    return _zurueck(f'„{s.name_de}“ angelegt.')


@admin_bp.route('/admin/schlagworte/<int:schlagwort_id>/speichern', methods=['POST'])
@role_required('superadmin')
def schlagwort_speichern(schlagwort_id):
    s = _schlagwort(schlagwort_id)
    fehler = _uebernehmen(s)
    if fehler:
        return _zurueck(fehler, 'error')
    s.aktiv = bool(request.form.get('aktiv'))
    db.session.commit()
    protokollieren('schlagwort_bearbeitet', f'#{s.id} {s.name_de}')
    return _zurueck(f'„{s.name_de}“ gespeichert.')


@admin_bp.route('/admin/schlagworte/<int:schlagwort_id>/loeschen', methods=['POST'])
@role_required('superadmin')
def schlagwort_loeschen(schlagwort_id):
    """Entfernt nur die Bezeichnung und ihre Zuordnungen, nie Nachrichten oder Diskussionen."""
    s = _schlagwort(schlagwort_id)
    name = s.name_de
    db.session.delete(s)
    db.session.commit()
    protokollieren('schlagwort_geloescht', f'#{schlagwort_id} {name}')
    return _zurueck(f'„{name}“ gelöscht. Nachrichten und Diskussionen sind unverändert.')
