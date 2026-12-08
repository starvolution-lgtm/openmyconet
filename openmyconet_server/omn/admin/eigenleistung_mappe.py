"""Admin: Eigenleistung Stufe EL3c2 (08.12.2026) -- Nachweismappe mit Pruefprogramm (Spezifikation V2.2 §9, 16.4,
16.6, 16.7; EL3c-Umsetzungsplan Abschnitte 3/4/8 mit P1-P5 und Auflagen 8.5). Logik: omn/eigenleistung_mappe.py.

Nur Superadmin. Auswahl und Inhaltsuebersicht sind GET (aendern nichts); erzeugt wird nur per POST mit CSRF,
Protokollzeile (el_mappe, art 'mappe') und Audit-Log. Kalkulatorisch: nichts hier schreibt in die Finanzen."""
import io
from datetime import date

from flask import abort, flash, redirect, request, send_file, url_for

from omn import eigenleistung_export as EX
from omn import eigenleistung_jahresstand as JS
from omn import eigenleistung_mappe as MP
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.admin.eigenleistung import _rt, _seite, _von
from omn.extensions import db


def _zahl(roh):
    roh = (roh or '').strip()
    return int(roh) if roh.isdigit() else None


def _datum(roh, was):
    roh = (roh or '').strip()
    if not roh:
        return None
    try:
        return date.fromisoformat(roh)
    except ValueError:
        raise MP.MappeFehler(f'{was}: bitte ein Datum wählen.') from None


def _parameter(q):
    """Grundlage + Filter aus Formular/Adresse (GET der Uebersicht und POST des Erzeugens gleich)."""
    umfang = q.get('umfang') or 'jahr'
    if umfang not in dict(EX.UMFAENGE):
        abort(404)
    filt = {'von': _datum(q.get('von'), 'Zeitraum von'), 'bis': _datum(q.get('bis'), 'Zeitraum bis'),
            'herkuenfte': q.getlist('herkunft'), 'ergebnisse': q.getlist('ergebnis'),
            'vorgaenger': q.get('vorgaenger') == '1'}
    return {'umfang': umfang, 'jahr': _zahl(q.get('jahr')), 'quelle': q.get('quelle') or 'aktuell',
            'anker': _zahl(q.get('anker')), 'filt': filt}


def _zurueck(p):
    """Adresse der Uebersicht mit denselben Parametern (nach einer Ablehnung)."""
    f = p['filt']
    return url_for('admin.eigenleistung_mappe_uebersicht', umfang=p['umfang'], jahr=p['jahr'] or '',
                   quelle=p['quelle'], anker=p['anker'] or '',
                   von=f['von'].isoformat() if f['von'] else '', bis=f['bis'].isoformat() if f['bis'] else '',
                   herkunft=f['herkuenfte'], ergebnis=f['ergebnisse'], vorgaenger='1' if f['vorgaenger'] else '')


@admin_bp.route('/admin/eigenleistung/mappen')
@role_required('superadmin')
def eigenleistung_mappen():
    rt = _rt()
    anker = MP.anker_mit_wurzel(rt)
    gewaehlt = next((a for a in anker if a.id == _zahl(request.args.get('anker'))), anker[0] if anker else None)
    return _seite('eigenleistung_mappen.html', rt, MP=MP, EX=EX, JS=JS, anker=anker, gewaehlt=gewaehlt,
                  jahre=MP.jahre_waehlbar(rt, gewaehlt), ergebnisse=MP.ergebnisse_waehlbar(rt),
                  herkuenfte=MP.HERKUNFT_TEXT, protokoll=MP.protokoll(rt), auswahl_von=MP.protokoll_auswahl,
                  zeit=EX.zeit_text)


@admin_bp.route('/admin/eigenleistung/mappe/uebersicht')
@role_required('superadmin')
def eigenleistung_mappe_uebersicht():
    rt = _rt()
    try:
        p = _parameter(request.args)
        g = MP.grundlage(rt, p['umfang'], p['jahr'], p['quelle'], p['anker'], p['filt'])
        ue = MP.uebersicht(g)
    except MP.MappeFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(url_for('admin.eigenleistung_mappen', anker=request.args.get('anker') or None))
    db.session.rollback()
    return _seite('eigenleistung_mappe_uebersicht.html', rt, MP=MP, EX=EX, JS=JS, g=g, ue=ue, p=p,
                  filter_text=MP.filter_text(g['filter']), stufe_text=EX.STUFE_TEXT,
                  herkuenfte=MP.HERKUNFT_TEXT)


@admin_bp.route('/admin/eigenleistung/mappe/erzeugen', methods=['POST'])
@role_required('superadmin')
def eigenleistung_mappe_erzeugen():
    rt = _rt()
    f = request.form
    try:
        p = _parameter(f)
        daten, name, mappe = MP.erzeugen(rt, p['umfang'], p['jahr'], p['quelle'], p['anker'], p['filt'],
                                         f.get('mappe_sha'), f.getlist('mit'), f.get('zweck'),
                                         f.get('bestaetigt') == '1', _von(), summen=f.get('summen') or 'gefiltert',
                                         dateien=f.getlist('datei'), stufen=f.getlist('stufe'))
    except EX.ExportFehler as fehler:                       # auch MP.MappeFehler (Unterklasse)
        db.session.rollback()
        flash(str(fehler), 'error')
        try:
            return redirect(_zurueck(_parameter(f)))
        except MP.MappeFehler:
            return redirect(url_for('admin.eigenleistung_mappen'))
    db.session.commit()
    ausw = MP.protokoll_auswahl(mappe)
    protokollieren('eigenleistung_mappe',
                   f'Anker {ausw["anker"]["datum"]} – Manifest {mappe.manifest_sha[:12]} – {ausw["offengelegt"]} '
                   f'offengelegt, {ausw["nicht_offengelegt"]} nicht – {mappe.vertraulich_anzahl} vertraulich – '
                   f'Summen {mappe.summen} – {mappe.titel}')
    return send_file(io.BytesIO(daten), mimetype='application/zip', as_attachment=True, download_name=name)
