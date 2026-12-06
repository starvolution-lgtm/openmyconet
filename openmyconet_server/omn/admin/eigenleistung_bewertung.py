"""Admin: Eigenleistung Stufe EL1b (06.12.2026) -- Stundensaetze, Bewertungsversionen BW-n, Jahresuebersicht,
„Seit Projektbeginn“. Gleicher Bereich wie omn/admin/eigenleistung.py (Menuepunkt „Eigenleistung“), nur Superadmin,
aendernde Aktionen nur per POST mit CSRF und Audit-Log. Kalkulatorisch: nichts hier schreibt in die Finanzen."""
from flask import abort, flash, redirect, request, url_for

from omn import buchhaltung as B
from omn import eigenleistung as EL
from omn import eigenleistung_bewertung as BW
from omn.admin.audit import protokollieren
from omn.admin.core import admin_bp, role_required
from omn.admin.eigenleistung import _rt, _seite, _von
from omn.extensions import db


def _bw_aus_anfrage(rt):
    """?bw=n waehlt eine fruehere Bewertungsversion; sonst die aktuelle (oder None)."""
    roh = (request.args.get('bw') or '').strip()
    if roh.isdigit():
        bw = BW.bewertung_nach_nr(rt, int(roh))
        if bw is None:
            abort(404)
        return bw
    return BW.aktuelle_bewertung(rt)


def _seite_bw(vorlage, rt, **kw):
    return _seite(vorlage, rt, BW=BW, bewertungen=BW.bewertungen(rt), **kw)


# --------------------------------------------------------------------------------------------------------------
# Stundensatz + Bewertungsversionen
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/bewertung')
@role_required('superadmin')
def eigenleistung_bewertung():
    rt = _rt()
    aktuell = BW.aktuelle_bewertung(rt)
    return _seite_bw('eigenleistung_bewertung.html', rt, saetze=BW.saetze(rt), aktuell=aktuell,
                     neue=BW.neue_saetze_seit(rt, aktuell), arten={a.id: EL.art_name(a) for a in EL.taetigkeitsarten(False)})


@admin_bp.route('/admin/eigenleistung/stundensatz', methods=['POST'])
@role_required('superadmin')
def eigenleistung_satz_neu():
    rt = _rt()
    f = request.form
    try:
        gueltig_ab = EL.datum_lesen(f.get('gueltig_ab'), was='„gültig ab“')
        try:
            cent = B.betrag_lesen(f.get('satz'))
        except B.BuchungsFehler as fehler:
            raise BW.BewertungFehler(str(fehler)) from None
        s = BW.satz_anlegen(rt, gueltig_ab, cent, f.get('begruendung'), _von())
    except EL.ElFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(url_for('admin.eigenleistung_bewertung'))
    db.session.commit()
    protokollieren('eigenleistung_stundensatz', f'{B.euro(s.cent_pro_stunde)}/h ab {s.gueltig_ab:%d.%m.%Y} – '
                                                f'Begründung: {s.begruendung}')
    flash(f'Satzversion angelegt: {B.euro(s.cent_pro_stunde)} je Stunde ab {s.gueltig_ab:%d.%m.%Y}. Sie wirkt erst mit '
          'einer neuen Bewertungsversion.', 'info')
    return redirect(url_for('admin.eigenleistung_bewertung'))


@admin_bp.route('/admin/eigenleistung/bewertung/neu', methods=['POST'])
@role_required('superadmin')
def eigenleistung_bewertung_neu():
    rt = _rt()
    try:
        bw = BW.bewertung_anlegen(rt, request.form.get('grund'), _von())
    except EL.ElFehler as fehler:
        db.session.rollback()
        flash(str(fehler), 'error')
        return redirect(url_for('admin.eigenleistung_bewertung'))
    db.session.commit()
    protokollieren('eigenleistung_bewertung', f'{BW.bw_nummer(bw)} – Grund: {bw.grund}')
    flash(f'{BW.bw_nummer(bw)} angelegt. Alle Auswertungen bewerten ab jetzt nach {BW.bw_nummer(bw)}.', 'info')
    return redirect(url_for('admin.eigenleistung_bewertung'))


@admin_bp.route('/admin/eigenleistung/bewertung/vergleich')
@role_required('superadmin')
def eigenleistung_bewertung_vergleich():
    """Reine Ansicht: Wert je Jahr nach BW-a und BW-b (16.3)."""
    rt = _rt()
    alle = BW.bewertungen(rt)
    if len(alle) < 2:
        return redirect(url_for('admin.eigenleistung_bewertung'))
    a = BW.bewertung_nach_nr(rt, request.args.get('a', type=int) or alle[-2].nr)
    b = BW.bewertung_nach_nr(rt, request.args.get('b', type=int) or alle[-1].nr)
    if a is None or b is None:
        abort(404)
    zeilen = []
    for jahr in BW.jahre_mit_daten(rt):
        eintraege = BW.eintraege_jahr(rt, jahr)
        zeilen.append((jahr, BW.bewertung_summe(eintraege, a), BW.bewertung_summe(eintraege, b)))
    return _seite_bw('eigenleistung_vergleich.html', rt, a=a, b=b, zeilen=zeilen)


# --------------------------------------------------------------------------------------------------------------
# Jahresuebersicht + Seit Projektbeginn
# --------------------------------------------------------------------------------------------------------------

@admin_bp.route('/admin/eigenleistung/jahr')
@admin_bp.route('/admin/eigenleistung/jahr/<int:jahr>')
@role_required('superadmin')
def eigenleistung_jahr(jahr=None):
    rt = _rt()
    jahre = BW.jahre_mit_daten(rt)
    jahr = jahr or jahre[0]
    if jahr not in jahre:
        abort(404)
    bw = _bw_aus_anfrage(rt)
    from omn import eigenleistung_ergebnisse as ER
    from omn import eigenleistung_verknuepfung as VK
    return _seite_bw('eigenleistung_jahr.html', rt, jahr=jahr, jahre=jahre, bw=bw, a=BW.jahresauswertung(rt, jahr, bw),
                     ER=ER, nach=VK.jahr_nach_ergebnis(rt, jahr, bw))


@admin_bp.route('/admin/eigenleistung/seit-projektbeginn')
@role_required('superadmin')
def eigenleistung_seit():
    rt = _rt()
    bw = _bw_aus_anfrage(rt)
    zeilen, gesamt, groesstes = BW.seit_projektbeginn(rt, bw)
    return _seite_bw('eigenleistung_seit.html', rt, bw=bw, zeilen=zeilen, gesamt=gesamt, groesstes=groesstes)


@admin_bp.app_template_filter('stunden_ca')
def _stunden_ca(minuten):
    """Rechnerisch angenommene Werte (16.2): gerundet und als Annahme gekennzeichnet, z. B. „≈ 12,4 h“."""
    if not minuten:
        return '–'
    return '≈ ' + f'{minuten / 60:.1f}'.replace('.', ',') + ' h'
