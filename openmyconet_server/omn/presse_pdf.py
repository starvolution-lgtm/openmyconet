"""presse_pdf.py -- Pressemitteilung als PDF (Stufe P3, 13.12.2026).

Hausvorlage (A4, serifenlos, Titel in OpenMycoNet-Gruen) mit eingebetteter Schrift: die PDF-Kernschrift der uebrigen
Berichte kennt „“, – und das Eurozeichen nicht. Roboto (Apache-Lizenz 2.0, Dateien + Lizenz in omn/daten/schriften/).
"""
import io
import logging
import re
from functools import lru_cache
from html import escape, unescape
from pathlib import Path

from PIL import Image

from omn import adressen
from omn.finanz_export import GRAU, GRUEN, TEXT
from omn.seitentexte import Seitentexte

SCHRIFTEN = Path(__file__).resolve().parent / 'daten' / 'schriften'
LOGO = Path(__file__).resolve().parent.parent / 'app' / 'static' / 'logo-openmyconet.png'
WALD = (11, 44, 32)
ROT = (176, 58, 46)
_ERSATZ = {'→': '->', '←': '<-', '↔': '<->', '₂': '2', '₃': '3', ' ': '\xa0', '‑': '-', '­': ''}
logging.getLogger('fontTools').setLevel(logging.WARNING)     # sonst mehrere Zeilen je PDF im Journal


@lru_cache(maxsize=1)
def _zeichen():
    from fontTools.ttLib import TTFont
    with TTFont(SCHRIFTEN / 'roboto-regular.ttf') as f:
        return frozenset(f.getBestCmap())


def sauber(text):
    """Nicht darstellbare Zeichen ersetzen, statt leere Kaestchen zu drucken."""
    text = ''.join(_ERSATZ.get(z, z) for z in text)
    return ''.join(z if ord(z) in _zeichen() or z in '\n\t' else '?' for z in text)


def _jpeg(pfad):
    """Pressebild als JPEG auf Weiss (WebP wuerde sonst unkomprimiert eingebettet)."""
    with Image.open(pfad) as roh:
        bild = roh.convert('RGBA')
    bild.thumbnail((1600, 1600))
    grund = Image.new('RGB', bild.size, 'white')
    grund.paste(bild, (0, 0), bild)
    puffer = io.BytesIO()
    grund.save(puffer, 'JPEG', quality=85)
    puffer.seek(0)
    return puffer, grund.size


BILDHOEHEN = (78, 64, 54, 46)       # mm; kleinere nur, wenn dadurch eine Seite wegfaellt


def erzeugen(sprache, *, bild_pfad=None, **angaben):
    """PDF als bytes (Angaben siehe _aufbauen). Passt die Mitteilung mit etwas kleinerem Bild auf weniger Seiten, wird
    das Bild verkleinert, statt fuer wenige Zeilen eine fast leere Seite anzuhaengen."""
    bild = _jpeg(bild_pfad) if bild_pfad else None
    pdf = _aufbauen(sprache, bild=bild, bild_hoehe=BILDHOEHEN[0], **angaben)
    if bild and pdf.pages_count > 1:
        for hoehe in BILDHOEHEN[1:]:
            kleiner = _aufbauen(sprache, bild=bild, bild_hoehe=hoehe, **angaben)
            if kleiner.pages_count < pdf.pages_count:
                pdf = kleiner
                break
    return bytes(pdf.output())


def _aufbauen(sprache, *, titel, untertitel, teaser, inhalt, datum, geaendert, url, kontakt, entwurf=False,
              bild=None, bild_hoehe=0, bild_text='', bild_angaben=''):
    """Fertiges, noch nicht ausgegebenes Dokument. inhalt ist das bereinigte HTML der Mitteilung; teaser steht
    nur auf der Uebersichtsseite."""
    from fpdf import FPDF
    from fpdf.fonts import TextStyle

    T = Seitentexte('presse', sprache)

    class _Pdf(FPDF):
        def header(self):
            if self.page_no() == 1:
                self.set_fill_color(*WALD)
                self.rect(0, 0, self.w, 27, style='F')
                self.image(LOGO, x=self.l_margin, y=5.5, h=16)
                self.set_xy(self.l_margin, 10.5)
                self.set_font('Roboto', 'B', 11)
                self.set_text_color(240, 200, 112)
                self.cell(0, 6, T('pm_marke').upper(), align='R')
                self.set_y(34)
            if entwurf:
                self.set_font('Roboto', 'B', 11)
                self.set_text_color(*ROT)
                self.cell(0, 6, T('pm_entwurf'), align='C', new_x='LMARGIN', new_y='NEXT')
                self.ln(2)
            self.set_text_color(*TEXT)

        def footer(self):
            self.set_y(-12)
            self.set_font('Roboto', '', 7.5)
            self.set_text_color(*GRAU)
            self.cell(0, 5, f"OpenMycoNet · {adressen.WEBSITE_TEXT} · {T('pm_seite')} {self.page_no()}/{{nb}}", align='C')

    pdf = _Pdf('P', 'mm', 'A4')
    for stil, name in (('', 'regular'), ('B', 'bold'), ('I', 'italic'), ('BI', 'bolditalic')):
        pdf.add_font('Roboto', stil, SCHRIFTEN / f'roboto-{name}.ttf')
    pdf.set_margins(17, 15, 17)
    pdf.c_margin = 0          # Text buendig mit Bild und Linien
    pdf.set_auto_page_break(True, 16)
    pdf.set_title(sauber(titel))
    pdf.set_author('OpenMycoNet')
    pdf.set_creator('OpenMycoNet')
    pdf.set_lang(sprache)
    pdf.add_page()

    def absatz(text, stil='', groesse=10.2, farbe=TEXT, danach=1.5, link=''):
        pdf.set_font('Roboto', stil, groesse)
        pdf.set_text_color(*farbe)
        pdf.multi_cell(0, groesse * 0.49, sauber(text), align='L', new_x='LMARGIN', new_y='NEXT', link=link)
        pdf.ln(danach)

    absatz(datum + (f" · {T('pm_geaendert')} {geaendert}" if geaendert else ''), groesse=9, farbe=GRAU)
    absatz(titel, 'B', 17, GRUEN, 1.5)
    if untertitel:
        absatz(untertitel, '', 12, danach=2)
    pdf.ln(1.5)

    if bild:
        jpeg, (b, h) = bild
        jpeg.seek(0)
        hoehe = min(pdf.epw * h / b, bild_hoehe)
        if pdf.get_y() + hoehe > pdf.page_break_trigger - 14:
            pdf.add_page()
        pdf.image(jpeg, x=pdf.l_margin, h=hoehe)
        pdf.ln(1.5)
        if bild_text:
            absatz(bild_text, '', 8.8, danach=0)
        absatz(bild_angaben, 'B', 8.2, GRAU, 3)

    stile = {
        'h2': TextStyle('Roboto', 'B', 11.5, GRUEN, t_margin=3, b_margin=0.4),
        'h3': TextStyle('Roboto', 'B', 10.2, GRUEN, t_margin=3, b_margin=0.4),
        'a': TextStyle(color=GRUEN, font_style='U'),
        'p': TextStyle(b_margin=0),
        'li': TextStyle(t_margin=0.8, l_margin=5),
        'blockquote': TextStyle('Roboto', 'I', 10.2, TEXT, t_margin=1.5, l_margin=6, b_margin=1.5),
    }
    # Zeichenersatz am entschluesselten Text je Textstueck: &nbsp; und &amp; loest der HTML-Leser selbst auf
    for teil in re.split(r'(?=<h[23]>)', _html(inhalt)):
        if not teil.strip():
            continue
        if teil.startswith('<h') and pdf.get_y() > pdf.page_break_trigger - 26:
            pdf.add_page()          # Ueberschrift nie allein am Seitenende
        pdf.set_font('Roboto', '', 10.2)
        pdf.set_text_color(*TEXT)
        pdf.write_html(teil, font_family='Roboto', ul_bullet_char='\u2022', li_prefix_color=GRUEN, tag_styles=stile)
    pdf.ln(3)

    # „Ueber OpenMycoNet“ und Pressekontakt bleiben je fuer sich zusammen, duerfen aber auf zwei Seiten stehen
    dokument = pdf
    with dokument.unbreakable() as pdf:       # absatz() schreibt in diesen Block
        pdf.set_draw_color(*GRUEN)
        pdf.cell(0, 3, '', border='T', new_x='LMARGIN', new_y='NEXT')
        absatz(T('pm_ueber'), 'B', 10.6, GRUEN, 0.8)
        absatz(f"{T('ueber_1')} {T('ueber_2')}", groesse=9.4, danach=3)
    with dokument.unbreakable() as pdf:
        absatz(T('pr_kontakt'), 'B', 10.6, GRUEN, 0.8)
        absatz(f"{kontakt['name']}, {T('pr_funktion')}, OpenMycoNet\n{T('pr_telefon')}: {kontakt['telefon']} · "
               f"{T('pr_mail')}: {kontakt['mail']}\n{adressen.WEBSITE_TEXT}", groesse=9.4, danach=1.2)
        if url:
            absatz(f"{T('pm_adresse')}: {url}", groesse=9.4, danach=0, link=url)
    return dokument


def _html(html):
    """Bereinigtes HTML mit darstellbaren Zeichen (die Auszeichnung selbst ist reines ASCII)."""
    text = ''.join(t if t.startswith('<') else escape(sauber(unescape(t)), quote=False)
                   for t in re.split(r'(<[^>]+>)', html) if t)
    return re.sub(r'<(p|ul|ol)>', r'<\1 line-height="1.35">', text)      # sonst stehen die Zeilen ohne Abstand
