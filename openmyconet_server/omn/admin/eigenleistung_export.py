"""Admin: Eigenleistung Stufe EL3b (07.12.2026) -- Jahres- und Gesamtexport mit Inhaltsuebersicht (16.4).
Logik: omn/eigenleistung_export.py. Nur Superadmin. Die Inhaltsuebersicht ist ein GET (aendert nichts); erzeugt wird
nur per POST mit CSRF, Protokollzeile (el_mappe) und Audit-Log. Kalkulatorisch: nichts hier schreibt in die Finanzen."""
import io

from flask import abort, flash, redirect, request, send_file, url_for

from omn import eigenleistung_export as EX
from omn import eigenleistung_jahresstand as JS
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.admin.eigenleistung import _rt, _seite, _von
from omn.extensions import db


def _jahr(quelle):
    roh = (quelle.get('jahr') or '').strip()
    return int(roh) if roh.isdigit() else None


def _umfang(quelle):
    umfang = quelle.get('umfang') or 'jahr'
    if umfang not in dict(EX.UMFAENGE):
        abort(404)
    return umfang


@admin_bp.route('/admin/eigenleistung/exporte')
@role_required('superadmin')
def eigenleistung_exporte():
    rt = _rt()
    return _seite('eigenleistung_exporte.html', rt, EX=EX, JS=JS, jahre=EX.uebersicht_exporte(rt),
                  protokoll=EX.protokoll(rt), zeit=EX.zeit_text)


@admin_bp.route('/admin/eigenleistung/export/uebersicht')
@role_required('superadmin')
def eigenleistung_export_uebersicht():
    rt = _rt()
    umfang, jahr, quelle = _umfang(request.args), _jahr(request.args), request.args.get('quelle')
    try:
        g = EX.grundlage(rt, umfang, jahr, quelle)
    except EX.ExportFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(url_for('admin.eigenleistung_exporte'))
    ue = EX.uebersicht(g)
    db.session.rollback()
    return _seite('eigenleistung_export_uebersicht.html', rt, EX=EX, JS=JS, g=g, ue=ue, umfang=umfang, jahr=jahr,
                  quelle=quelle, stufe_text=EX.STUFE_TEXT)


@admin_bp.route('/admin/eigenleistung/export/erzeugen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_export_erzeugen():
    rt = _rt()
    f = request.form
    umfang, jahr, quelle = _umfang(f), _jahr(f), f.get('quelle') or None
    try:
        daten, name, mappe = EX.erzeugen(rt, umfang, jahr, quelle, f.get('uebersicht_sha'), f.getlist('mit'),
                                         f.get('zweck'), f.get('bestaetigt') == '1', _von(),
                                         summen=f.get('summen') or 'gefiltert')
    except EX.ExportFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        if umfang == 'gesamt':
            return redirect(url_for('admin.eigenleistung_export_uebersicht', umfang='gesamt'))
        return redirect(url_for('admin.eigenleistung_export_uebersicht', umfang=umfang, jahr=jahr, quelle=quelle))
    db.session.commit()
    protokollieren('eigenleistung_export',
                   f'{mappe.titel} – Summen {mappe.summen} – {mappe.platzhalter_anzahl} Platzhalter, '
                   f'{mappe.vertraulich_anzahl} vertraulich'
                   f' – Manifest {mappe.manifest_sha[:12]}')
    return send_file(io.BytesIO(daten), mimetype='application/zip', as_attachment=True, download_name=name)
