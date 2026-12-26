"""L'ordonnance d'une consultation, en PDF.

Le fichier est fabriqué à la demande et n'est jamais enregistré : rien de médical n'est écrit
en clair dans le stockage. Seuls y figurent l'en-tête du professionnel, l'identité du patient
et le texte « prescription » — ni le motif, ni les observations, ni le diagnostic.
"""
from django.utils.formats import date_format, number_format
from django.utils.translation import gettext as _
from fpdf.enums import XPos, YPos

from legal.pdf import ACCENT, FONT, INK, MUTED, RULE, VazimbaPDF


def _line(pdf, text, size=9, style='', color=INK, height=4.6, align='L', width=0):
    pdf.set_font(FONT, style, size)
    pdf.set_text_color(*color)
    pdf.multi_cell(width, height, text, align=align, new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def prescription_pdf(consultation):
    """Octets du PDF. `consultation.patient.practitioner` est le prescripteur."""
    patient = consultation.patient
    pro = patient.practitioner
    title = _('Ordonnance')

    # Le « badge » Vazimba : petit logo estompé et une ligne grise en pied de page, rien de plus.
    pdf = VazimbaPDF(footer_note=_('Document généré avec Vazimba'))
    pdf.set_title('%s — %s' % (title, patient.full_name))
    pdf.set_author(pro.display_name)
    pdf.set_margins(20, 20, 20)
    pdf.add_page()
    half = pdf.epw / 2

    # — En-tête : le professionnel à gauche, ses coordonnées à droite —
    top = pdf.get_y()
    _line(pdf, pro.display_name, size=14, style='B', height=7, width=half + 10)
    _line(pdf, pro.speciality_label, size=9.5, color=ACCENT, style='B', height=5, width=half + 10)
    if pro.licence_number:
        _line(pdf, _("N° d'inscription : %(n)s") % {'n': pro.licence_number}, size=8.5, color=MUTED, width=half + 10)
    left_bottom = pdf.get_y()

    contact = [x for x in (pro.address, pro.place, pro.phone) if x]
    pdf.set_y(top + 1)
    for item in contact:
        pdf.set_x(pdf.l_margin + half + 10)
        pdf.set_font(FONT, '', 8.5)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(half - 10, 4.4, item, align='R', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_y(max(left_bottom, pdf.get_y()) + 4)
    pdf.set_draw_color(*ACCENT)
    pdf.set_line_width(0.5)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(7)

    # — Lieu et date —
    day = date_format(consultation.date, 'j F Y')
    where = _('%(city)s, le %(date)s') % {'city': pro.city, 'date': day} if pro.city else _('Le %(date)s') % {'date': day}
    _line(pdf, where, size=9.5, align='R')
    pdf.ln(4)

    # — Patient —
    _line(pdf, _('Patient'), size=7.5, color=MUTED, style='B', height=4)
    _line(pdf, patient.full_name, size=12, style='B', height=6.5)
    facts = []
    if patient.birth_date:
        facts.append(_('Né(e) le %(date)s (%(age)d ans)') % {
            'date': date_format(patient.birth_date, 'j F Y'), 'age': patient.age})
    if consultation.weight_kg is not None:
        facts.append(_('Poids : %(kg)s kg') % {'kg': number_format(consultation.weight_kg, 1)})
    if facts:
        _line(pdf, '  ·  '.join(facts), size=9, color=MUTED, height=5)
    pdf.ln(9)

    # — Titre —
    pdf.set_font(FONT, 'B', 12)
    pdf.set_text_color(*INK)
    pdf.set_char_spacing(2.2)
    pdf.cell(0, 7, title.upper(), align='C', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_char_spacing(0)
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.2)
    middle = pdf.w / 2
    pdf.line(middle - 14, pdf.get_y() + 1.5, middle + 14, pdf.get_y() + 1.5)
    pdf.ln(9)

    # — Prescription, telle que saisie —
    text = (consultation.prescription or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    _line(pdf, text, size=11, height=6.6)

    # — Signature : jamais seule en haut d'une page sans le texte, jamais coupée —
    if pdf.get_y() > pdf.h - pdf.b_margin - 42:
        pdf.add_page()
    pdf.ln(14)
    pdf.set_x(pdf.l_margin + half + 10)
    pdf.set_font(FONT, '', 8.5)
    pdf.set_text_color(*MUTED)
    pdf.cell(half - 10, 5, _('Signature et cachet'), align='C', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    y = pdf.get_y() + 24
    pdf.set_draw_color(*RULE)
    pdf.line(pdf.l_margin + half + 16, y, pdf.w - pdf.r_margin - 6, y)
    pdf.set_y(y + 2)
    pdf.set_x(pdf.l_margin + half + 10)
    pdf.set_text_color(*INK)
    pdf.set_font(FONT, '', 9)
    pdf.cell(half - 10, 5, pro.display_name, align='C')
    return pdf.output_bytes()
