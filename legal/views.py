from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils.translation import get_language


def _get_lang(request):
    lang = get_language() or 'fr'
    if lang.startswith('en'):
        return 'en'
    if lang.startswith('mg'):
        return 'mg'
    return 'fr'


def cgu_view(request):
    lang = _get_lang(request)
    templates = {
        'fr': 'legal/cgu_fr.html',
        'en': 'legal/cgu_en.html',
        'mg': 'legal/cgu_mg.html',
    }
    return render(request, templates[lang])


def confidentialite_view(request):
    lang = _get_lang(request)
    templates = {
        'fr': 'legal/confidentialite_fr.html',
        'en': 'legal/confidentialite_en.html',
        'mg': 'legal/confidentialite_mg.html',
    }
    return render(request, templates[lang])


def securite_enfants_view(request):
    """Normes publiques contre l'exploitation des mineurs (exigées par Google Play).
    Une seule page, en français puis en anglais, lisible sans compte."""
    return render(request, 'legal/securite_enfants.html')


PDF_DOCS = {
    'cgu': ('legal/cgu_%s.html', 'vazimba-cgu'),
    'confidentialite': ('legal/confidentialite_%s.html', 'vazimba-confidentialite'),
}


def pdf_response(template_name, filename, context_items=()):
    """Un texte légal en PDF, à garder ou à imprimer. Ouvert à tous, comme la page."""
    from .pdf import cached_legal_pdf
    response = HttpResponse(cached_legal_pdf(template_name, tuple(context_items)), content_type='application/pdf')
    response['Content-Disposition'] = 'inline; filename="%s.pdf"' % filename
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def pdf_view(request, doc):
    if doc not in PDF_DOCS:
        raise Http404()
    template, name = PDF_DOCS[doc]
    lang = _get_lang(request)
    return pdf_response(template % lang, '%s-%s' % (name, lang))
