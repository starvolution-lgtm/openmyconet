"""Admin: Verknuepfung Eintrag <-> Ergebnis (Stufe EL2b, 06.12.2026). Logik: omn/eigenleistung_verknuepfung.py.

Nur Superadmin, CSRF (admin_bp), aendernd nur per POST, jede Aenderung im Audit-Log. Vormerken (Entwurf) laeuft ueber
das Eintragsformular, Uebernahmen ueber die Festschreib-Vorschau bzw. das Festschreiben einer Ergebnis-Berichtigung.
"""
from flask import abort, flash, redirect, request, url_for

from omn import eigenleistung as EL
from omn import eigenleistung_ergebnisse as ER
from omn import eigenleistung_verknuepfung as VK
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.admin.eigenleistung import _rt, _von
from omn.extensions import db
from omn.models import ElEintrag, ElErgebnis


def _eintrag(eintrag_id, rt):
    e = db.session.get(ElEintrag, eintrag_id)
    if e is None or e.rechtstraeger_id != rt.id:
        abort(404)
    return e


def _ergebnis(ergebnis_id, rt):
    er = db.session.get(ElErgebnis, ergebnis_id) if ergebnis_id else None
    if er is None or er.rechtstraeger_id != rt.id:
        return None
    return er


def _zurueck(e, er):
    if request.form.get('zurueck') == 'ergebnis' and er is not None:
        return redirect(url_for('admin.eigenleistung_ergebnis', ergebnis_id=er.id) + '#verknuepfungen')
    return redirect(url_for('admin.eigenleistung_detail', eintrag_id=e.id) + '#ergebnisse')


def _text(e, er):
    return f'{EL.nummer(e)} ↔ {ER.nummer(er)} {ER.titel(er)}'


@admin_bp.route('/admin/eigenleistung/<int:eintrag_id>/verknuepfen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_verknuepfen(eintrag_id):
    rt = _rt()
    e = _eintrag(eintrag_id, rt)
    er = _ergebnis(request.form.get('ergebnis_id', type=int), rt)
    grund = request.form.get('grund', '')
    try:
        if er is None:
            raise VK.VerknuepfungFehler('Bitte ein Ergebnis wählen.')
        VK.verknuepfen(e, er, grund, _von())
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(f'Nicht verknüpft: {f}', 'error')
        return _zurueck(e, er)
    protokollieren('eigenleistung_verknuepfung', f'{_text(e, er)} – Grund: {" ".join(grund.split())[:300]}')
    flash(f'Verknüpft: {_text(e, er)}.', 'info')
    return _zurueck(e, er)


@admin_bp.route('/admin/eigenleistung/ergebnis/<int:ergebnis_id>/verknuepfen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_ergebnis_verknuepfen(ergebnis_id):
    """Von der Ergebnis-Seite: Eintrag per Nummer (EL-JJJJ-NNNN)."""
    rt = _rt()
    er = _ergebnis(ergebnis_id, rt)
    if er is None:
        abort(404)
    grund = request.form.get('grund', '')
    try:
        e = VK.eintrag_nach_nummer(rt, request.form.get('eintrag', ''))
        VK.verknuepfen(e, er, grund, _von())
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(f'Nicht verknüpft: {f}', 'error')
        return redirect(url_for('admin.eigenleistung_ergebnis', ergebnis_id=er.id) + '#verknuepfungen')
    protokollieren('eigenleistung_verknuepfung', f'{_text(e, er)} – Grund: {" ".join(grund.split())[:300]}')
    flash(f'Verknüpft: {_text(e, er)}.', 'info')
    return redirect(url_for('admin.eigenleistung_ergebnis', ergebnis_id=er.id) + '#verknuepfungen')


@admin_bp.route('/admin/eigenleistung/<int:eintrag_id>/verknuepfung/<int:ergebnis_id>/widerrufen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_verknuepfung_widerrufen(eintrag_id, ergebnis_id):
    rt = _rt()
    e = _eintrag(eintrag_id, rt)
    er = _ergebnis(ergebnis_id, rt)
    if er is None:
        abort(404)
    grund = request.form.get('grund', '')
    try:
        VK.widerrufen(e, er, grund, _von())
        db.session.commit()
    except EL.ElFehler as f:
        db.session.rollback()
        flash(f'Nicht widerrufen: {f}', 'error')
        return _zurueck(e, er)
    protokollieren('eigenleistung_verknuepfung_widerruf', f'{_text(e, er)} – Grund: {" ".join(grund.split())[:300]}')
    flash(f'Widerrufen: {_text(e, er)}. Die Verknüpfung bleibt im Verlauf sichtbar.', 'info')
    return _zurueck(e, er)
