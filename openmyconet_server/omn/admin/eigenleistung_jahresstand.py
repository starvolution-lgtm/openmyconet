"""Admin: Eigenleistung Stufe EL3a (07.12.2026) -- Jahresstaende (Stand 1 ab 01.01. des Folgejahres, Folgestaende mit
Grund und Veraenderung), Zwischenstaende im laufenden Jahr (eigene Nummern) und die Liste der Kettenanker. Logik: omn/eigenleistung_jahresstand.py, omn/eigenleistung_anker.py.
Nur Superadmin, Einfrieren nur per POST mit CSRF und Audit-Log. Kalkulatorisch: nichts hier schreibt in die Finanzen."""
from datetime import timezone
from zoneinfo import ZoneInfo

from flask import abort, current_app, flash, redirect, request, url_for

from omn import eigenleistung as EL
from omn import eigenleistung_anker as EA
from omn import eigenleistung_bewertung as BW
from omn import eigenleistung_jahresstand as JS
from omn import eigenleistung_wiederherstellung as EW
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.admin.eigenleistung import _rt, _seite, _von
from omn.extensions import db
from omn.models import ElJahresstand

BERLIN = ZoneInfo('Europe/Berlin')


def _zeit(t):
    """Zeitpunkt (timestamptz; SQLite liefert naiv = UTC) als deutsche Zeit."""
    if t is None:
        return '–'
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(BERLIN).strftime('%d.%m.%Y %H:%M')


def _art(quelle):
    art = quelle.get('art') or 'jahresstand'
    if art not in dict(JS.ARTEN):
        abort(404)
    return art


def _seite_js(vorlage, rt, **kw):
    return _seite(vorlage, rt, JS=JS, EA=EA, BW=BW, EW=EW, zeit=_zeit,
                  geprueft=EW.gepruefte_dateien(current_app.instance_path), **kw)


@admin_bp.route('/admin/eigenleistung/jahresstaende')
@role_required('superadmin')
def eigenleistung_jahresstaende():
    rt = _rt()
    return _seite_js('eigenleistung_jahresstaende.html', rt, jahre=JS.jahre_uebersicht(rt), hinweise=JS.hinweise(rt),
                     anker=list(reversed(EA.anker(rt)))[:30], versendet=EA.zuletzt_versendet(rt),
                     anker_fehler=EA.anker_pruefen(rt), ketten_fehler=JS.kette_pruefen(rt))


@admin_bp.route('/admin/eigenleistung/jahresstand/<int:jahr>/vorschau')
@role_required('superadmin')
def eigenleistung_jahresstand_vorschau(jahr):
    rt = _rt()
    if not 2000 <= jahr <= 2100:
        abort(404)
    art = _art(request.args)
    v = JS.vorschau(rt, jahr, art)
    db.session.rollback()
    return _seite_js('eigenleistung_jahresstand_vorschau.html', rt, jahr=jahr, art=art, v=v, d=v['daten'],
                     anz=JS.anzeige(rt, v['daten']), nr=(v['vor'].nr if v['vor'] else 0) + 1)


@admin_bp.route('/admin/eigenleistung/jahresstand/<int:jahr>/einfrieren', methods=['POST'])
@role_required('superadmin')
def eigenleistung_jahresstand_einfrieren(jahr):
    rt = _rt()
    art = _art(request.form)
    try:
        js = JS.einfrieren(rt, jahr, request.form.get('grund'), _von(), art)
    except EL.ElFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(url_for('admin.eigenleistung_jahresstand_vorschau', jahr=jahr, art=art))
    db.session.commit()
    protokollieren('eigenleistung_jahresstand', f'{JS.stand_text(js)} eingefroren (Kette Nr. {js.kette_nr})'
                                                + (f' – Grund: {js.grund}' if js.grund else ''))
    flash(f'{JS.stand_text(js)} eingefroren. Frühere Stände bleiben unverändert.', 'info')
    return redirect(url_for('admin.eigenleistung_jahresstand', stand_id=js.id))


@admin_bp.route('/admin/eigenleistung/jahresstand/<int:stand_id>')
@role_required('superadmin')
def eigenleistung_jahresstand(stand_id):
    rt = _rt()
    js = db.session.get(ElJahresstand, stand_id)
    if js is None or js.rechtstraeger_id != rt.id:
        abort(404)
    vor = db.session.get(ElJahresstand, js.vorgaenger_id) if js.vorgaenger_id else None
    return _seite_js('eigenleistung_jahresstand.html', rt, js=js, d=JS.daten(js), anz=JS.anzeige_von(js),
                     v=JS.veraenderung_von(js), vor=vor, alle=JS.staende(rt, js.jahr, js.art),
                     bw=JS.bewertung_im_stand(rt, js))
