"""veroeffentlichung_dateien.py -- JSON und fuenf PDF-Berichte eines Veroeffentlichungsstands (Stufe B4b/EL4b, 12.12.2026).

REPRODUZIERBAR (P8): gleiche Eingabe, gleiche Bytes. Nichts haengt von Uhrzeit, Rechner oder Zufall ab -- das
Erstellungsdatum in den PDF-Metadaten ist das Freigabedatum (0 Uhr UTC), die Dokument-ID ist die SHA-256 der JSON-Datei
samt Sprache. Deshalb kann die Freigabe bytegenau mit der Vorschau verglichen werden.

Grundlage ist nur transparenz.oeffentliche_daten(): was nicht in der JSON-Datei steht, steht auch nicht im PDF.
"""
import json
from datetime import datetime, time, timezone

from omn import transparenz
from omn import veroeffentlichung as V
from omn.finanz_export import pdf_absatz, pdf_basis, pdf_h2, pdf_tabelle, pdf_text
from omn.seitentexte import Seitentexte

NAME = {'fin': 'openmyconet-finanzen', 'el': 'openmyconet-eigenleistung'}


def json_datei(entwurf):
    return (json.dumps(transparenz.oeffentliche_daten(entwurf), ensure_ascii=False, sort_keys=True, indent=2)
            + '\n').encode('utf-8')


def _darstellbar(text):
    """Die PDF-Kernschrift kennt nur Latin-1. Statt stillschweigend „?“ zu drucken, wird die Freigabe abgelehnt."""
    if text and pdf_text(text).count('?') != text.count('?'):
        raise V.VeroeffentlichungFehler(f'PDF: ein Zeichen in „{text[:80]}“ lässt sich nicht darstellen – bitte anders '
                                        'schreiben.')
    return text


def bericht_pdf(daten, json_sha, sprache):
    T = Seitentexte('finanzen', sprache)

    def d(text):
        return _darstellbar(text)
    a = transparenz.ansicht(daten, sprache, waehrung='EUR')
    pdf = pdf_basis(d(f'OpenMycoNet · {a["bericht_titel"]}'),
                    d(f'{a["status"]} · {a["stand"]} · {a["freigegeben"]}'),
                    d(f'OpenMycoNet · {a["bericht_titel"]} · {a["stand"]}'), seite=d(T('pdf_seite')))
    pdf.set_creation_date(datetime.combine(datetime.fromisoformat(daten['freigegeben_am']).date(), time(0),
                                           tzinfo=timezone.utc))
    kennung = V.sha(f'{json_sha}:{sprache}')[:32].upper()
    pdf.file_id = lambda: f'<{kennung}><{kennung}>'
    pdf.set_lang(sprache)
    pdf_absatz(pdf, d(a['erlaeuterung'] if daten['bereich'] == 'el' else T('einleitung')),
               kasten='gruen' if daten['bereich'] == 'el' else None)
    if daten['bereich'] == 'el':
        pdf_h2(pdf, d(a['kennzeichnung']))
    if a['hinweis']:
        # ohne Markdown: ein Hinweis ist reiner Text, „**“ und „__“ bleiben stehen
        pdf_absatz(pdf, d(f'{T("hinweis")}: {a["hinweis"]}'), kasten='grau', markdown=False)
    if a['kacheln']:
        kopf = [T('spalte_posten'), T('spalte_betrag')] if daten['bereich'] == 'fin' else [T('spalte_art'),
                                                                                         T('spalte_stunden')]
        pdf_tabelle(pdf, [d(k) for k in kopf],
                    [[d(k['name'] + (f' – {k["text"]}' if k['text'] else '')), d(k['wert'])] for k in a['kacheln']],
                    (76, 24), rechts=(1,), groesse=9)
    for satz in a['saetze']:
        pdf_absatz(pdf, d(satz))
    for tab in a['tabellen']:
        pdf_h2(pdf, d(tab['titel']))
        breiten = (76, 24) if len(tab['kopf']) == 2 else (32, 22, 14, 16, 16)
        pdf_tabelle(pdf, [d(k) for k in tab['kopf']], [[d(w) for w in z] for z in tab['zeilen']], breiten,
                    rechts=tuple(tab['rechts']))
    if a['kacheln']:
        pdf_absatz(pdf, d(a['rundung']), groesse=8.4)
    pdf_h2(pdf, d(T('methode_titel')))
    for k in ('methode_1', 'methode_2', 'methode_3', 'methode_4'):
        pdf_absatz(pdf, d(T(k)), groesse=8.8)
    pdf_absatz(pdf, d(T('pdf_json_summe')), groesse=8.4)
    pdf_absatz(pdf, json_sha, groesse=8.4)
    pdf_absatz(pdf, 'https://www.openmyconet.de' + transparenz.adresse(daten['bereich'], daten['jahr'], daten['nr']),
               groesse=8.4, markdown=False)
    return bytes(pdf.output())


def erzeugen(entwurf):
    """[(art, sprache, name, bytes)] -- JSON zuerst; die PDFs nennen dessen Pruefsumme."""
    daten = transparenz.oeffentliche_daten(entwurf)
    roh = json_datei(entwurf)
    basis = f'{NAME[entwurf["bereich"]]}-{entwurf["jahr"]}-stand-{entwurf["nr"]}'
    return [('json', '--', f'{basis}.json', roh),
            *(('pdf', s, f'{basis}-{s}.pdf', bericht_pdf(daten, V.sha(roh), s)) for s in V.SPRACHEN)]
