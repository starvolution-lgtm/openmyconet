"""verfahrensdoku.py -- Verfahrensdokumentation der Finanzverwaltung (Spezifikation B11, Stufe B3b).

Quelle ist genau eine Datei: omn/daten/verfahrensdokumentation.md (im Git, also mit dem Code versioniert). Daraus
entsteht das PDF im OpenMycoNet-Stil (Admin-Download, ZIP-Export). Die Kopie im Kontrollzentrum
(Buchhaltung/Verfahrensdokumentation.md + .pdf) wird aus derselben Datei erzeugt.

Unterstuetzt wird das Markdown, das die Datei nutzt: # / ## Ueberschriften, Absaetze, Listen mit „- “, **fett**,
Tabellen mit | … |.
"""
import re
from pathlib import Path

QUELLE = Path(__file__).resolve().parent / 'daten' / 'verfahrensdokumentation.md'


def text():
    return QUELLE.read_text(encoding='utf-8')


def bloecke(md):
    """[(art, inhalt)] mit art h1 | unter | h2 | absatz | liste (Liste von Punkten) | tabelle (Zeilen)."""
    erg = []
    zeilen = md.splitlines()
    i = 0
    while i < len(zeilen):
        z = zeilen[i].rstrip()
        if not z.strip():
            i += 1
        elif z.startswith('# '):
            erg.append(('h1', z[2:].strip()))
            i += 1
            if i < len(zeilen) and zeilen[i].strip() == '':
                i += 1
            if i < len(zeilen) and zeilen[i].strip() and not zeilen[i].startswith('#'):
                erg.append(('unter', zeilen[i].strip()))
                i += 1
        elif z.startswith('## '):
            erg.append(('h2', z[3:].strip()))
            i += 1
        elif z.lstrip().startswith('|'):
            tab = []
            while i < len(zeilen) and zeilen[i].lstrip().startswith('|'):
                zellen = [c.strip() for c in zeilen[i].strip().strip('|').split('|')]
                if not all(re.fullmatch(r':?-{3,}:?', c) for c in zellen):
                    tab.append(zellen)
                i += 1
            erg.append(('tabelle', tab))
        elif z.startswith('- '):
            punkte = []
            while i < len(zeilen) and (zeilen[i].startswith('- ') or zeilen[i].startswith('  ')):
                if zeilen[i].startswith('- '):
                    punkte.append(zeilen[i][2:].strip())
                else:
                    punkte[-1] += ' ' + zeilen[i].strip()
                i += 1
            erg.append(('liste', punkte))
        else:
            teil = []
            while i < len(zeilen) and zeilen[i].strip() and not zeilen[i].startswith(('#', '- ', '|')):
                teil.append(zeilen[i].strip())
                i += 1
            erg.append(('absatz', ' '.join(teil)))
    return erg


def pdf(md=None):
    """PDF (bytes) im OpenMycoNet-Stil."""
    from omn import finanz_export as X
    bl = bloecke(md if md is not None else text())
    titel = next((t for a, t in bl if a == 'h1'), 'Verfahrensdokumentation')
    unter = next((t for a, t in bl if a == 'unter'), '')
    p = X.pdf_basis(titel, unter, 'OpenMycoNet · Verfahrensdokumentation Finanzverwaltung')
    for art, inhalt in bl:
        if art in ('h1', 'unter'):
            continue
        if art == 'h2':
            X.pdf_h2(p, inhalt)
        elif art == 'absatz':
            X.pdf_absatz(p, inhalt)
        elif art == 'liste':
            p.set_font('Helvetica', '', 9.6)
            for punkt in inhalt:
                p.set_x(p.l_margin + 2)
                p.multi_cell(4, 4.8, '-', new_x='RIGHT', new_y='TOP')
                p.multi_cell(0, 4.8, X.pdf_text(punkt), markdown=True, align='L', new_x='LMARGIN', new_y='NEXT')
                p.ln(0.6)
            p.ln(0.8)
        elif art == 'tabelle':
            spalten = len(inhalt[0])
            breiten = (24, 18, 136) if inhalt[0][0] == 'Datum' else {3: (48, 46, 84)}.get(spalten, tuple([1] * spalten))
            X.pdf_tabelle(p, inhalt[0], inhalt[1:], breiten, groesse=8.8)
    return bytes(p.output())
