"""Fabrique des PDF du site : textes légaux (CGU, confidentialité) et documents de la section
Santé (ordonnances, sante/pdf.py).

fpdf2 est en Python pur : aucune bibliothèque système à installer sur le serveur. La police
DejaVu (libre, legal/fonts/) porte les accents, les guillemets et les apostrophes typographiques
que les polices PDF de base n'ont pas.
"""
import functools
import html as html_lib
import os
import re
from html.parser import HTMLParser

from django.conf import settings
from django.template.loader import render_to_string
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from fpdf.fonts import FontFace

FONT_DIR = os.path.join(os.path.dirname(__file__), 'fonts')
FONT = 'DejaVu'
LOGO = os.path.join(settings.BASE_DIR, 'static', 'logo', 'vazimba_v2_icon.png')
SITE = 'vazimba.io'

INK = (26, 32, 44)          # texte
MUTED = (120, 128, 140)     # mentions discrètes
RULE = (214, 219, 226)      # filets
ACCENT = (14, 116, 110)     # titres (le vert « Lagon » du site, figé : un PDF n'a pas de thème)


class VazimbaPDF(FPDF):
    """Page A4, police Unicode, pied de page discret : petit logo, adresse du site, numéro de page."""

    def __init__(self, footer_note='', **kwargs):
        super().__init__(format='A4', unit='mm', **kwargs)
        self.footer_note = footer_note
        self.add_font(FONT, '', os.path.join(FONT_DIR, 'DejaVuSans.ttf'))
        self.add_font(FONT, 'B', os.path.join(FONT_DIR, 'DejaVuSans-Bold.ttf'))
        self.add_font(FONT, 'I', os.path.join(FONT_DIR, 'DejaVuSans-Oblique.ttf'))
        self.add_font(FONT, 'BI', os.path.join(FONT_DIR, 'DejaVuSans-Bold.ttf'))
        self.set_margins(18, 18, 18)
        self.set_auto_page_break(True, margin=22)
        self.set_text_color(*INK)
        self.set_font(FONT, '', 10)
        self.set_creator('Vazimba')
        self.alias_nb_pages()

    def footer(self):
        self.set_y(-15)
        self.set_draw_color(*RULE)
        self.set_line_width(0.2)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        y = self.get_y() + 2.5
        x = self.l_margin
        if os.path.exists(LOGO):
            with self.local_context(fill_opacity=0.55):
                self.image(LOGO, x=x, y=y, h=5)
            x += 7
        self.set_font(FONT, '', 7)
        self.set_text_color(*MUTED)
        self.set_xy(x, y)
        self.cell(0, 5, ' · '.join(p for p in (self.footer_note, SITE) if p))
        self.set_xy(self.l_margin, y)
        self.cell(0, 5, '%d / {nb}' % self.page_no(), align='R')
        self.set_text_color(*INK)

    def output_bytes(self):
        return bytes(self.output())


# ── Textes légaux ──────────────────────────────────────────────────────────────

_ICON = re.compile(r'<span class="material-icons[^"]*">.*?</span>', re.S)
_COMMENT = re.compile(r'<!--.*?-->', re.S)
_CHIP = re.compile(r'<span class="legal-meta-chip">(.*?)</span>', re.S)
_HERO = re.compile(r'<div class="legal-hero">\s*<h1>(.*?)</h1>\s*(?:<p>(.*?)</p>)?', re.S)
_META = re.compile(r'<div class="legal-meta">(.*?)</div>', re.S)
_SPACE = re.compile(r'\s+')
# Pictogrammes en couleur (🚫, ✅…) : absents de la police, et inutiles sur papier.
_EMOJI = re.compile('[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]')


def _clean(text):
    return _SPACE.sub(' ', html_lib.unescape(re.sub(r'<[^>]+>', '', _EMOJI.sub('', text)))).strip()


def legal_fragment(template_name, context=None):
    """Découpe une page légale : (titre, sous-titre, mentions, corps HTML)."""
    html = render_to_string(template_name, context or {})
    start = html.find('<div class="legal-hero">')
    if start == -1:
        raise ValueError('gabarit légal inattendu : %s' % template_name)
    end = html.find('class="legal-foot"')
    end = html.rfind('<p', start, end) if end != -1 else len(html)
    html = _ICON.sub('', _COMMENT.sub('', html[start:end]))
    hero = _HERO.search(html)
    meta = _META.search(html)
    title = _clean(hero.group(1)) if hero else ''
    lead = _clean(hero.group(2) or '') if hero else ''
    chips = [_clean(c) for c in _CHIP.findall(meta.group(1))] if meta else []
    last = meta or hero
    return title, lead, chips, _EMOJI.sub('', html[last.end():] if last else html)


class _LegalWriter(HTMLParser):
    """Met en page le petit sous-ensemble de HTML des textes légaux : titres, paragraphes,
    listes, tableaux, gras et italique. Le reste (div, span, liens) ne garde que son texte."""

    SIZE = 9.5
    LINE = 5.0

    def __init__(self, pdf):
        super().__init__(convert_charrefs=True)
        self.pdf = pdf
        self.bold = self.italic = 0
        self.block = None            # 'p', 'li', 'h2', 'h3' : le bloc en cours d'écriture
        self.at_line_start = True
        self.table = None            # lignes du tableau en cours : [(est_entête, [cellules])]
        self.cell = None

    # — texte courant —
    def _font(self, size=None):
        style = ('B' if self.bold else '') + ('I' if self.italic else '')
        self.pdf.set_font(FONT, style, size or self.SIZE)

    def _open(self, kind):
        self._close()
        pdf = self.pdf
        self.block = kind
        self.at_line_start = True
        if kind == 'h2':
            if pdf.get_y() > pdf.h - 45:          # pas de titre seul en bas de page
                pdf.add_page()
            pdf.ln(4.5)
            pdf.set_text_color(*ACCENT)
        elif kind == 'h3':
            pdf.ln(2)
        elif kind == 'li':
            pdf.set_x(pdf.l_margin + 2)
            pdf.set_text_color(*ACCENT)
            pdf.set_font(FONT, '', self.SIZE)
            pdf.cell(4, self.LINE, '•')
            pdf.set_text_color(*INK)
            pdf.set_left_margin(pdf.l_margin + 6)
            pdf.set_x(pdf.l_margin)

    def _close(self):
        pdf = self.pdf
        if self.block is None:
            return
        if self.block == 'li':
            pdf.ln(self.LINE + 0.8)
            pdf.set_left_margin(pdf.l_margin - 6)
            pdf.set_x(pdf.l_margin)
        elif self.block == 'h2':
            pdf.ln(7.5)
            pdf.set_text_color(*INK)
        elif self.block == 'h3':
            pdf.ln(6.5)
        else:
            pdf.ln(self.LINE + 2)
        self.block = None

    def handle_starttag(self, tag, attrs):
        if self.table is not None:
            if tag == 'tr':
                self.table.append([False, []])
            elif tag in ('td', 'th') and self.table:
                self.cell = ''
                if tag == 'th':
                    self.table[-1][0] = True
            elif tag == 'br' and self.cell is not None:
                self.cell += '\n'
            return
        if tag in ('p', 'li', 'h2', 'h3'):
            self._open(tag)
        elif tag in ('strong', 'b'):
            self.bold += 1
        elif tag in ('em', 'i'):
            self.italic += 1
        elif tag == 'br' and self.block:
            self.pdf.ln(self.LINE)
            self.at_line_start = True
        elif tag == 'table':
            self._close()
            self.table = []

    def handle_endtag(self, tag):
        if self.table is not None:
            if tag in ('td', 'th') and self.cell is not None and self.table:
                self.table[-1][1].append(_SPACE.sub(' ', self.cell.replace('\n', '\0')).replace('\0', '\n').strip())
                self.cell = None
            elif tag == 'table':
                self._table()
                self.table = None
            return
        if tag in ('p', 'li', 'h2', 'h3'):
            self._close()
        elif tag in ('strong', 'b'):
            self.bold = max(0, self.bold - 1)
        elif tag in ('em', 'i'):
            self.italic = max(0, self.italic - 1)

    def handle_data(self, data):
        if self.table is not None:
            if self.cell is not None:
                self.cell += data
            return
        text = _SPACE.sub(' ', data)
        if self.block is None:
            if not text.strip():
                return
            self._open('p')                       # texte hors paragraphe : on ne le perd pas
        if self.at_line_start:
            text = text.lstrip()
        if not text:
            return
        self.at_line_start = False
        if self.block == 'h2':
            self.pdf.set_font(FONT, 'B', 12)
            self.pdf.write(6, text)
        elif self.block == 'h3':
            self.pdf.set_font(FONT, 'B', 10.5)
            self.pdf.write(5.5, text)
        else:
            self._font()
            self.pdf.write(self.LINE, text)

    def _table(self):
        rows = [r for r in self.table if r[1]]
        if not rows:
            return
        pdf = self.pdf
        columns = max(len(cells) for _head, cells in rows)
        has_head = rows[0][0]
        pdf.set_font(FONT, '', 8.3)
        pdf.set_draw_color(*RULE)
        pdf.set_line_width(0.2)
        widths = (34, 66) if columns == 2 else None
        with pdf.table(
                col_widths=widths, line_height=4.3, text_align='LEFT', align='LEFT',
                borders_layout='HORIZONTAL_LINES', first_row_as_headings=has_head,
                headings_style=FontFace(emphasis='B', color=ACCENT), padding=(1.6, 2, 1.6, 0.5),
                width=pdf.epw) as table:
            for _head, cells in rows:
                row = table.row()
                for i in range(columns):
                    text = cells[i] if i < len(cells) else ''
                    if columns == 2 and i == 0 and not has_head:
                        row.cell(text, style=FontFace(emphasis='B'))
                    else:
                        row.cell(text)
        pdf.ln(4)
        pdf.set_font(FONT, '', self.SIZE)

    def finish(self):
        self._close()


def legal_pdf(template_name, context=None):
    """Le PDF d'une page légale (octets)."""
    title, lead, chips, body = legal_fragment(template_name, context)
    pdf = VazimbaPDF(footer_note=title)
    pdf.set_title(title)
    pdf.set_author('Vazimba')
    pdf.add_page()

    if os.path.exists(LOGO):
        pdf.image(LOGO, x=pdf.l_margin, y=pdf.t_margin, h=11)
    pdf.set_xy(pdf.l_margin + 14, pdf.t_margin + 1)
    pdf.set_font(FONT, 'B', 13)
    pdf.cell(0, 6, 'Vazimba', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(pdf.l_margin + 14)
    pdf.set_font(FONT, '', 7.5)
    pdf.set_text_color(*MUTED)
    pdf.cell(0, 4, SITE, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(8)

    pdf.set_text_color(*ACCENT)
    pdf.set_font(FONT, 'B', 18)
    pdf.multi_cell(0, 8.5, title, align='L', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(*INK)
    if lead:
        pdf.ln(1.5)
        pdf.set_font(FONT, '', 10)
        pdf.multi_cell(0, 5.2, lead, align='L', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    if chips:
        pdf.ln(1.5)
        pdf.set_font(FONT, '', 8)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(0, 4.5, '  ·  '.join(chips), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(*INK)
    pdf.ln(3)
    pdf.set_draw_color(*RULE)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(1)

    writer = _LegalWriter(pdf)
    writer.feed(body)
    writer.close()
    writer.finish()
    return pdf.output_bytes()


@functools.lru_cache(maxsize=32)
def cached_legal_pdf(template_name, context_items=()):
    """Les textes ne changent qu'à une mise en ligne (le processus redémarre) : un PDF par
    gabarit (un par langue) suffit pour toute la vie du processus. `context_items` : couples
    (nom, valeur) passés au gabarit."""
    return legal_pdf(template_name, dict(context_items))
