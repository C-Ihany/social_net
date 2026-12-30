"""Santé, côté public et côté patient : annuaire, fiche d'un professionnel, prise de
rendez-vous, « Mes rendez-vous », documents partagés. L'espace du professionnel est dans
views_pro.py."""
import datetime
import functools
import logging
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import get_language, gettext as _
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from account.models import UserBlock
from regions import COUNTRIES, COUNTRY_LABELS

from . import slots as slot_calc
from .models import (
    MODE_CHOICES, SPECIALITY_CHOICES, SPECIALITY_ICONS,
    AccessLog, Appointment, Consultation, Patient, PatientDocument, Practitioner,
)
from .services import log, notify, serve_private, when_text
from .terms import TERMS_DATE, accept, has_accepted, terms_required

logger = logging.getLogger(__name__)

MAX_ACTIVE_PER_PRO = 3            # rendez-vous à venir qu'un patient peut tenir chez un même professionnel
SPECIALITY_LABELS = dict(SPECIALITY_CHOICES)
MODE_LABELS = dict(MODE_CHOICES)


def private(view):
    """Page personnelle : ni le navigateur ni le service worker ne la gardent."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        response['Cache-Control'] = 'private, no-store'
        return response
    return wrapper


def _text(post, name, max_len=None):
    value = (post.get(name) or '').strip()
    return value[:max_len] if max_len else value


def parse_date(value):
    try:
        return datetime.date.fromisoformat((value or '').strip())
    except ValueError:
        return None


def my_pro(user):
    """La fiche professionnelle de ce membre, ou None."""
    if not getattr(user, 'is_authenticated', False):
        return None
    return Practitioner.objects.filter(user=user).first()


# ── Annuaire ───────────────────────────────────────────────────────────────────

def home(request):
    q = request.GET.get('q', '').strip()[:80]
    spec = request.GET.get('spec', '').strip()
    country = request.GET.get('pays', '').strip()
    mode = request.GET.get('mode', '').strip()

    qs = Practitioner.objects.filter(is_verified=True, is_active=True).select_related('user')
    if q:
        qs = qs.filter(Q(display_name__icontains=q) | Q(city__icontains=q) | Q(speciality_detail__icontains=q)
                       | Q(bio__icontains=q))
    if spec in SPECIALITY_LABELS:
        qs = qs.filter(speciality=spec)
    else:
        spec = ''
    if country in COUNTRY_LABELS:
        qs = qs.filter(country=country)
    else:
        country = ''
    if mode == 'visio':
        qs = qs.filter(remote=True)
    elif mode == 'domicile':
        qs = qs.filter(home_visits=True)
    else:
        mode = ''

    page_obj = Paginator(qs, 12).get_page(request.GET.get('page'))
    used = set(Practitioner.objects.filter(is_verified=True, is_active=True)
               .values_list('speciality', flat=True).distinct())
    return render(request, 'sante/home.html', {
        'page_obj': page_obj, 'q': q, 'spec': spec, 'country': country, 'mode': mode,
        'filters_qs': urlencode({k: v for k, v in (('q', q), ('spec', spec), ('pays', country), ('mode', mode)) if v}),
        'specialities': [(k, label, SPECIALITY_ICONS.get(k, 'health_and_safety'))
                         for k, label in SPECIALITY_CHOICES if k in used],
        'all_specialities': SPECIALITY_CHOICES,
        'countries': COUNTRIES,
        'my_pro': my_pro(request.user),
        'has_filters': bool(q or spec or country or mode),
    })


# ── Fiche d'un professionnel ───────────────────────────────────────────────────

def _visible_pro(request, pk):
    pro = get_object_or_404(Practitioner.objects.select_related('user'), pk=pk)
    owner = request.user.is_authenticated and pro.user_id == request.user.pk
    if not pro.is_public and not owner and not getattr(request.user, 'is_staff', False):
        raise Http404()
    return pro, owner


def pro_detail(request, pk):
    pro, owner = _visible_pro(request, pk)
    from_day = parse_date(request.GET.get('du'))
    dossier = None
    blocked = False
    if request.user.is_authenticated and not owner:
        dossier = Patient.objects.filter(practitioner=pro, account=request.user).first()
        blocked = UserBlock.is_blocked_between(request.user, pro.user)
    bookable = pro.is_public and not owner and not blocked and (pro.accepts_new or dossier is not None)
    with timezone.override(pro.tz):
        days, more = slot_calc.next_days(pro, from_day=from_day) if pro.is_public else ([], None)
        return render(request, 'sante/pro_detail.html', {
            'pro': pro, 'owner': owner, 'dossier': dossier, 'bookable': bookable,
            'days': days, 'more': more, 'from_day': from_day,
            'has_hours': pro.hours.exists(),
            'default_mode': pro.mode_codes[0] if pro.mode_codes else 'cabinet',
            'needs_terms': request.user.is_authenticated and not has_accepted(request.user),
        })


@login_required(login_url='login')
@sensitive_post_parameters('reason', 'first_name', 'last_name', 'birth_date', 'phone')
@require_POST
def book(request, pk):
    pro = get_object_or_404(Practitioner.objects.select_related('user'), pk=pk, is_verified=True, is_active=True)
    user = request.user
    back = redirect(pro.get_absolute_url())
    if pro.user_id == user.pk or UserBlock.is_blocked_between(user, pro.user):
        raise Http404()

    try:
        start = datetime.datetime.fromisoformat(_text(request.POST, 'slot'))
    except ValueError:
        start = None
    if start is None or timezone.is_naive(start):
        messages.error(request, _('Choisissez un créneau.'))
        return back
    if not has_accepted(user):
        if not request.POST.get('accept_terms'):
            messages.error(request, _("Pour prendre rendez-vous, cochez la case d'acceptation des Conditions et de la Politique de confidentialité de Vazimba Santé."))
            return back
        accept(user)
    mode = _text(request.POST, 'mode')
    if mode not in pro.mode_codes:
        mode = pro.mode_codes[0] if pro.mode_codes else 'cabinet'

    dossier = Patient.objects.filter(practitioner=pro, account=user).first()
    if dossier is None:
        if not pro.accepts_new:
            messages.error(request, _("Ce professionnel n'accepte pas de nouveaux patients pour le moment."))
            return back
        first_name = _text(request.POST, 'first_name', 80)
        if not first_name:
            messages.error(request, _('Indiquez votre prénom et votre nom.'))
            return back
    upcoming = Appointment.objects.filter(practitioner=pro, patient__account=user, status__in=Appointment.ACTIVE,
                                          start__gt=timezone.now()).count()
    if upcoming >= MAX_ACTIVE_PER_PRO:
        messages.error(request, _('Vous avez déjà %(n)d rendez-vous à venir avec ce professionnel.') % {'n': upcoming})
        return back
    if not slot_calc.is_free(pro, start):
        messages.error(request, _("Ce créneau n'est plus disponible. Choisissez-en un autre."))
        return back

    try:
        with transaction.atomic():
            if dossier is None:
                dossier = Patient.objects.create(
                    practitioner=pro, account=user, first_name=first_name,
                    last_name=_text(request.POST, 'last_name', 80),
                    birth_date=parse_date(request.POST.get('birth_date')),
                    phone=_text(request.POST, 'phone', 30) or (user.phone_number or ''),
                    email=user.email or '')
                log(dossier, user, AccessLog.CREATE)
            elif dossier.is_archived:
                dossier.is_archived = False
                dossier.save(update_fields=['is_archived', 'updated_at'])
            rdv = Appointment.objects.create(
                practitioner=pro, patient=dossier, start=start,
                end=start + datetime.timedelta(minutes=pro.slot_minutes), mode=mode,
                reason=_text(request.POST, 'reason', 1000),
                status=Appointment.CONFIRMED if pro.auto_confirm else Appointment.PENDING,
                created_by=Appointment.BY_PATIENT)
    except IntegrityError:
        messages.error(request, _("Ce créneau vient d'être pris. Choisissez-en un autre."))
        return back

    text = (_('Nouveau rendez-vous : %(name)s, %(when)s.') if pro.auto_confirm
            else _('Demande de rendez-vous à confirmer : %(name)s, %(when)s.'))
    notify(pro.user, user, text % {'name': dossier.full_name, 'when': when_text(rdv)},
           reverse('sante:agenda') + '?semaine=%s' % start.astimezone(pro.tz).date().isoformat(), rdv)
    messages.success(request, _('Rendez-vous enregistré : %(when)s.') % {'when': when_text(rdv)} if pro.auto_confirm
                     else _('Demande envoyée : %(when)s. Vous serez prévenu dès sa confirmation.') % {'when': when_text(rdv)})
    return redirect('sante:mes_rdv')


# ── Mes rendez-vous (patient) ──────────────────────────────────────────────────

@login_required(login_url='login')
@private
@terms_required
def mes_rdv(request):
    now = timezone.now()
    mine = (Appointment.objects.filter(patient__account=request.user)
            .select_related('practitioner', 'practitioner__user', 'patient'))
    upcoming = list(mine.filter(status__in=Appointment.ACTIVE, end__gt=now).order_by('start'))
    past = list(mine.exclude(pk__in=[a.pk for a in upcoming]).order_by('-start')[:20])
    documents = list(PatientDocument.objects.filter(patient__account=request.user, shared=True)
                     .select_related('patient__practitioner')[:30])
    prescriptions = list(Consultation.objects.filter(patient__account=request.user, prescription_shared=True)
                         .exclude(prescription='').select_related('patient__practitioner')[:30])
    return render(request, 'sante/mes_rdv.html', {
        'upcoming': upcoming, 'past': past, 'documents': documents, 'prescriptions': prescriptions,
        'my_pro': my_pro(request.user),
    })


@login_required(login_url='login')
@require_POST
def rdv_cancel(request, pk):
    rdv = get_object_or_404(Appointment.objects.select_related('practitioner', 'practitioner__user', 'patient'),
                            pk=pk, patient__account=request.user)
    if not rdv.can_cancel:
        messages.error(request, _('Ce rendez-vous ne peut plus être annulé.'))
        return redirect('sante:mes_rdv')
    rdv.status, rdv.cancelled_by = Appointment.CANCELLED, Appointment.BY_PATIENT
    rdv.save(update_fields=['status', 'cancelled_by', 'updated_at'])
    pro = rdv.practitioner
    notify(pro.user, request.user,
           _('Rendez-vous annulé par le patient : %(name)s, %(when)s.') % {'name': rdv.patient.full_name, 'when': when_text(rdv)},
           reverse('sante:agenda') + '?semaine=%s' % rdv.start.astimezone(pro.tz).date().isoformat(), rdv)
    messages.success(request, _('Rendez-vous annulé.'))
    return redirect('sante:mes_rdv')


# ── Fichiers ───────────────────────────────────────────────────────────────────

@login_required(login_url='login')
def document(request, pk):
    """Un document de dossier : au professionnel du dossier, ou au patient si le document
    lui est partagé. Même réponse (introuvable) pour tout le reste."""
    doc = (PatientDocument.objects.select_related('patient', 'patient__practitioner').filter(pk=pk).first())
    if doc is None:
        raise Http404()
    is_pro = doc.patient.practitioner.user_id == request.user.pk
    is_patient = doc.shared and doc.patient.account_id == request.user.pk
    if not (is_pro or is_patient):
        raise Http404()
    log(doc.patient, request.user, AccessLog.DOC_OPEN)
    return serve_private(doc.file, download_name='document-%d' % doc.pk)


@login_required(login_url='login')
def licence(request, pk):
    """Le justificatif professionnel : au professionnel lui-même et à l'administration (vérification)."""
    pro = get_object_or_404(Practitioner, pk=pk)
    if not (pro.user_id == request.user.pk or request.user.is_staff):
        raise Http404()
    return serve_private(pro.licence_document, download_name='justificatif-%d' % pro.pk)


@login_required(login_url='login')
def ordonnance(request, cid):
    """L'ordonnance d'une consultation en PDF : au professionnel du dossier, ou au patient si
    elle lui est partagée. Fabriquée à la demande, jamais enregistrée."""
    c = Consultation.objects.select_related('patient', 'patient__practitioner').filter(pk=cid).first()
    if c is None or not c.prescription.strip():
        raise Http404()
    is_pro = c.patient.practitioner.user_id == request.user.pk
    is_patient = c.prescription_shared and c.patient.account_id == request.user.pk
    if not (is_pro or is_patient):
        raise Http404()
    from .pdf import prescription_pdf
    log(c.patient, request.user, AccessLog.RX_OPEN)
    response = HttpResponse(prescription_pdf(c), content_type='application/pdf')
    response['Content-Disposition'] = 'inline; filename="ordonnance-%s.pdf"' % c.date.isoformat()
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


# ── Conditions et confidentialité de la section Santé ──────────────────────────

LEGAL_DOCS = {'conditions': 'sante/legal/conditions_%s.html', 'confidentialite': 'sante/legal/confidentialite_%s.html'}


def _lang():
    lang = (get_language() or 'fr')[:2]
    return lang if lang in ('fr', 'en', 'mg') else 'fr'


def legal_page(request, doc):
    """Un des deux textes de la section Santé. Lisible sans compte, comme les CGU du site."""
    if doc not in LEGAL_DOCS:
        raise Http404()
    lang = _lang()
    return render(request, LEGAL_DOCS[doc] % lang, {'doc': doc, 'updated': TERMS_DATE[lang]})


def legal_pdf(request, doc):
    if doc not in LEGAL_DOCS:
        raise Http404()
    from legal.views import pdf_response
    lang = _lang()
    return pdf_response(LEGAL_DOCS[doc] % lang, 'vazimba-sante-%s-%s' % (doc, lang),
                        (('doc', doc), ('updated', TERMS_DATE[lang])))


@login_required(login_url='login')
@private
def accepter(request):
    """L'entrée dans la partie personnelle de la section Santé : lire les deux textes, cocher,
    continuer. Enregistre la date de l'accord (modèle Consent)."""
    target = request.POST.get('next') or request.GET.get('next') or ''
    if not (target.startswith('/sante/') and url_has_allowed_host_and_scheme(target, allowed_hosts=None)):
        target = reverse('sante:home')
    if has_accepted(request.user):
        return redirect(target)
    error = ''
    if request.method == 'POST':
        if request.POST.get('accept_terms'):
            accept(request.user)
            return redirect(target)
        error = _("Cochez la case pour continuer.")
    return render(request, 'sante/accepter.html', {'next': target, 'error': error})


# ── Partage dans son fil ──────────────────────────────────────────────────────

@login_required
@require_POST
def share_to_feed(request, pk):
    """Partage la fiche publique d'un professionnel dans le fil du membre."""
    from post.sharing import share_in_feed, share_response
    pro = get_object_or_404(Practitioner, pk=pk)
    if not pro.is_public:
        raise Http404()
    text = '%s — %s' % (pro.display_name, pro.speciality_label)
    if pro.place:
        text += ' (%s)' % pro.place
    return share_response(*share_in_feed(request.user, pro.get_absolute_url(), text, pro.photo))
