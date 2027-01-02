"""Santé, espace du professionnel : fiche, tableau de bord, agenda, horaires et congés,
dossiers patients, consultations, documents.

Toutes ces vues passent par `pro_required` : compte connecté qui a une fiche professionnelle,
heures affichées dans le fuseau du cabinet, page jamais gardée en cache. Un dossier ne se
cherche que parmi ceux du professionnel connecté (`_patient`) : l'identifiant d'un dossier
d'un confrère répond « introuvable »."""
import datetime
import functools
import logging
import zoneinfo
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from bazar.uploads import clean_image
from regions import COUNTRIES, COUNTRY_LABELS, CURRENCIES, CURRENCY_CHOICES, currency_for_user
from ZOOT.middleware import TZ_COOKIE, tz_from_cookie

from .models import (
    MODE_CHOICES, SLOT_CHOICES, SPECIALITY_CHOICES, WEEKDAYS,
    AccessLog, Appointment, Consultation, Patient, PatientDocument, Practitioner, TimeOff, WeeklyHours,
)
from .services import clean_document, log, notify, when_text
from .terms import accept, accept_url, has_accepted
from .views import _text, parse_date, private

logger = logging.getLogger(__name__)

SPECIALITY_CODES = {code for code, _label in SPECIALITY_CHOICES}
MODE_CODES = {code for code, _label in MODE_CHOICES}
SLOT_VALUES = {value for value, _label in SLOT_CHOICES}
TIMEZONES = sorted(zoneinfo.available_timezones() - {'localtime', 'Factory'})
SENSITIVE = ('allergies', 'history', 'treatments', 'notes', 'reason', 'observations', 'diagnosis',
             'prescription', 'first_name', 'last_name', 'birth_date', 'phone', 'email', 'address',
             'emergency_contact')


def pro_required(view):
    @functools.wraps(view)
    @login_required(login_url='login')
    @sensitive_post_parameters(*SENSITIVE)
    def wrapper(request, *args, **kwargs):
        pro = Practitioner.objects.filter(user=request.user).first()
        if pro is None:
            return redirect('sante:pro_register')
        if not has_accepted(request.user):
            return redirect(accept_url(request.get_full_path() if request.method == 'GET' else reverse('sante:dashboard')))
        request.pro = pro
        with timezone.override(pro.tz):
            response = view(request, *args, **kwargs)
        response['Cache-Control'] = 'private, no-store'
        return response
    return wrapper


def _patient(request, pk):
    return get_object_or_404(Patient, pk=pk, practitioner=request.pro)


def _rdv(request, pk):
    return get_object_or_404(Appointment.objects.select_related('patient', 'patient__account'),
                             pk=pk, practitioner=request.pro)


def _parse_time(value):
    try:
        return datetime.time.fromisoformat((value or '').strip()[:5])
    except ValueError:
        return None


def _decimal(post, name, lo, hi):
    raw = (post.get(name) or '').strip().replace(',', '.')
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    return value if value.is_finite() and lo <= value <= hi else None


def _int(post, name, lo, hi):
    value = _decimal(post, name, lo, hi)
    return int(value) if value is not None else None


def _monday(day):
    return day - datetime.timedelta(days=day.weekday())


# ── Fiche professionnelle ──────────────────────────────────────────────────────

@login_required(login_url='login')
@private
@sensitive_post_parameters('licence_number')
def pro_register(request):
    """Créer sa fiche professionnelle, ou la modifier."""
    user = request.user
    pro = Practitioner.objects.filter(user=user).first()
    is_new = pro is None
    needs_terms = not has_accepted(user)
    if needs_terms and not is_new:
        return redirect(accept_url(reverse('sante:pro_register')))
    error = ''
    cookie_tz = tz_from_cookie(request.COOKIES.get(TZ_COOKIE))
    values = {}

    if request.method == 'POST':
        p = request.POST
        values = {
            'display_name': _text(p, 'display_name', 120),
            'speciality': _text(p, 'speciality'),
            'speciality_detail': _text(p, 'speciality_detail', 120),
            'licence_number': _text(p, 'licence_number', 60),
            'bio': _text(p, 'bio', 4000),
            'languages': _text(p, 'languages', 250),
            'country': _text(p, 'country'),
            'city': _text(p, 'city', 100),
            'address': _text(p, 'address', 250),
            'phone': _text(p, 'phone', 30),
            'at_office': bool(p.get('at_office')),
            'remote': bool(p.get('remote')),
            'home_visits': bool(p.get('home_visits')),
            'fee': _decimal(p, 'fee', 0, Decimal('9999999999')),
            'currency': _text(p, 'currency'),
            'timezone': _text(p, 'timezone', 64),
        }
        from ZOOT.geo import parse_point
        values['latitude'], values['longitude'] = parse_point(p)
        if not values['display_name']:
            error = _("Indiquez votre nom d'exercice.")
        elif values['speciality'] not in SPECIALITY_CODES:
            error = _('Choisissez une spécialité dans la liste.')
        elif values['country'] and values['country'] not in COUNTRY_LABELS:
            error = _('Choisissez un pays dans la liste.')
        elif values['timezone'] not in TIMEZONES:
            error = _('Choisissez un fuseau horaire dans la liste.')
        elif not (values['at_office'] or values['remote'] or values['home_visits']):
            error = _('Cochez au moins une façon de consulter.')
        elif is_new and not p.get('attest'):
            error = _("Confirmez que vous êtes autorisé à exercer cette profession.")
        elif needs_terms and not p.get('accept_terms'):
            error = _("Cochez la case d'acceptation des Conditions et de la Politique de confidentialité de Vazimba Santé.")
        if values['currency'] not in CURRENCIES:
            values['currency'] = currency_for_user(user)

        photo = licence_doc = None
        if not error and request.FILES.get('photo'):
            try:
                photo = clean_image(request.FILES['photo'])
            except ValidationError as e:
                error = e.messages[0]
        if not error and request.FILES.get('licence_document'):
            try:
                licence_doc = clean_document(request.FILES['licence_document'])
            except ValidationError as e:
                error = e.messages[0]

        if not error:
            if is_new:
                pro = Practitioner(user=user)
            for key, value in values.items():
                setattr(pro, key, value)
            if photo:
                pro.photo = photo
            if licence_doc:
                pro.licence_document = licence_doc
            if not is_new:
                pro.is_active = bool(p.get('is_active'))
            pro.save()
            if needs_terms:
                accept(user)
            if is_new:
                messages.success(request, _('Fiche créée. Réglez maintenant vos horaires pour proposer des rendez-vous.'))
                return redirect('sante:horaires')
            messages.success(request, _('Fiche enregistrée.'))
            return redirect('sante:dashboard')

    current = values or {}
    return render(request, 'sante/pro/register.html', {
        'pro': pro, 'is_new': is_new, 'needs_terms': needs_terms, 'error': error, 'v': current,
        'specialities': SPECIALITY_CHOICES, 'countries': COUNTRIES,
        'currencies': CURRENCY_CHOICES, 'timezones': TIMEZONES,
        'sel_speciality': current.get('speciality') or (pro.speciality if pro else 'generaliste'),
        'sel_country': current.get('country') if values else (pro.country if pro else (user.region if user.region in COUNTRY_LABELS else '')),
        'sel_currency': current.get('currency') or (pro.currency if pro else currency_for_user(user)),
        'sel_timezone': current.get('timezone') or (pro.timezone if pro else (str(cookie_tz) if cookie_tz else 'UTC')),
    })


# ── Tableau de bord ────────────────────────────────────────────────────────────

@pro_required
def dashboard(request):
    pro = request.pro
    now = timezone.now()
    today = timezone.localdate()
    day_start = datetime.datetime.combine(today, datetime.time.min, tzinfo=pro.tz)
    day_end = day_start + datetime.timedelta(days=1)
    week_end = datetime.datetime.combine(_monday(today) + datetime.timedelta(days=7), datetime.time.min, tzinfo=pro.tz)
    base = pro.appointments.select_related('patient', 'consultation')
    todays = list(base.filter(start__gte=day_start, start__lt=day_end)
                  .exclude(status=Appointment.CANCELLED).order_by('start'))
    pending = list(base.filter(status=Appointment.PENDING, start__gt=now).order_by('start')[:20])
    upcoming = list(base.filter(status=Appointment.CONFIRMED, start__gte=day_end).order_by('start')[:6])
    month_start = day_start.replace(day=1)
    done_month = pro.appointments.filter(start__gte=month_start, start__lt=day_end,
                                         status__in=[Appointment.DONE, Appointment.NOSHOW])
    counts = done_month.aggregate(done=Count('pk', filter=Q(status=Appointment.DONE)),
                                  noshow=Count('pk', filter=Q(status=Appointment.NOSHOW)))
    return render(request, 'sante/pro/dashboard.html', {
        'pro': pro, 'tab': 'dashboard', 'today': today, 'now': now,
        'todays': todays, 'pending': pending, 'upcoming': upcoming,
        'stats': {
            'today': len([a for a in todays if a.status != Appointment.NOSHOW]),
            'week': pro.appointments.filter(status__in=Appointment.ACTIVE, start__gte=now, start__lt=week_end).count(),
            'patients': pro.patients.filter(is_archived=False).count(),
            'done_month': counts['done'] or 0,
            'noshow_month': counts['noshow'] or 0,
        },
        'has_hours': pro.hours.exists(),
    })


# ── Agenda ─────────────────────────────────────────────────────────────────────

@pro_required
def agenda(request):
    pro = request.pro
    today = timezone.localdate()
    monday = _monday(parse_date(request.GET.get('semaine')) or today)
    start = datetime.datetime.combine(monday, datetime.time.min, tzinfo=pro.tz)
    end = start + datetime.timedelta(days=7)
    rdvs = list(pro.appointments.filter(start__gte=start, start__lt=end)
                .select_related('patient', 'consultation').order_by('start'))
    show_cancelled = request.GET.get('annules') == '1'
    off = list(pro.time_off.filter(last_day__gte=monday, first_day__lte=monday + datetime.timedelta(days=6)))
    open_days = set(pro.hours.values_list('weekday', flat=True))
    days = []
    for i in range(7):
        day = monday + datetime.timedelta(days=i)
        items = [a for a in rdvs if timezone.localtime(a.start).date() == day
                 and (show_cancelled or a.status != Appointment.CANCELLED)]
        days.append({
            'date': day, 'items': items, 'is_today': day == today,
            'off': next((o for o in off if o.first_day <= day <= o.last_day), None),
            'closed': i not in open_days,
        })
    return render(request, 'sante/pro/agenda.html', {
        'pro': pro, 'tab': 'agenda', 'days': days, 'monday': monday,
        'sunday': monday + datetime.timedelta(days=6),
        'prev': monday - datetime.timedelta(days=7), 'next': monday + datetime.timedelta(days=7),
        'is_current_week': monday == _monday(today), 'show_cancelled': show_cancelled,
        'cancelled_count': len([a for a in rdvs if a.status == Appointment.CANCELLED]),
        'now': timezone.now(),
    })


@pro_required
def rdv_new(request):
    """Rendez-vous posé par le professionnel (téléphone, suivi) : n'importe quelle heure,
    pourvu qu'elle ne chevauche pas un autre rendez-vous."""
    pro = request.pro
    patients = list(pro.patients.filter(is_archived=False))
    selected = None
    pid = request.POST.get('patient') or request.GET.get('patient')
    if pid:
        selected = next((p for p in patients if str(p.pk) == str(pid)), None)
    error = ''
    v = {'date': request.GET.get('date', ''), 'time': '', 'duration': pro.slot_minutes,
         'mode': pro.mode_codes[0] if pro.mode_codes else 'cabinet', 'reason': ''}
    if request.method == 'POST':
        day, at = parse_date(request.POST.get('date')), _parse_time(request.POST.get('time'))
        duration = _int(request.POST, 'duration', 5, 480) or pro.slot_minutes
        mode = _text(request.POST, 'mode')
        v = {'date': request.POST.get('date', ''), 'time': request.POST.get('time', ''), 'duration': duration,
             'mode': mode, 'reason': _text(request.POST, 'reason', 1000)}
        if selected is None:
            error = _('Choisissez un patient.')
        elif day is None or at is None:
            error = _('Indiquez la date et l\'heure.')
        elif mode not in MODE_CODES:
            error = _('Choisissez le type de consultation.')
        else:
            start = datetime.datetime.combine(day, at, tzinfo=pro.tz)
            end = start + datetime.timedelta(minutes=duration)
            if Appointment.overlapping(pro, start, end).exists():
                error = _('Un autre rendez-vous occupe déjà cette heure.')
            else:
                try:
                    with transaction.atomic():
                        rdv = Appointment.objects.create(
                            practitioner=pro, patient=selected, start=start, end=end, mode=mode,
                            reason=v['reason'], status=Appointment.CONFIRMED, created_by=Appointment.BY_PRO)
                except IntegrityError:
                    error = _('Un autre rendez-vous occupe déjà cette heure.')
                else:
                    if start > timezone.now():
                        notify(selected.account, request.user,
                               _('%(pro)s vous a fixé un rendez-vous : %(when)s.') % {'pro': pro.display_name, 'when': when_text(rdv)},
                               reverse('sante:mes_rdv'), rdv)
                    messages.success(request, _('Rendez-vous enregistré.'))
                    return redirect(reverse('sante:agenda') + '?semaine=%s' % day.isoformat())
    return render(request, 'sante/pro/rdv_form.html', {
        'pro': pro, 'tab': 'agenda', 'patients': patients, 'selected': selected, 'error': error, 'v': v,
        'modes': MODE_CHOICES, 'durations': sorted(SLOT_VALUES | {pro.slot_minutes, 90, 120}),
    })


@pro_required
@require_POST
def rdv_action(request, pk):
    rdv = _rdv(request, pk)
    pro, action = request.pro, request.POST.get('action')
    account = rdv.patient.account
    back = request.POST.get('next') or ''
    if not back.startswith('/sante/'):
        back = reverse('sante:agenda') + '?semaine=%s' % timezone.localtime(rdv.start).date().isoformat()
    text = None
    if action == 'confirm' and rdv.status == Appointment.PENDING:
        rdv.status = Appointment.CONFIRMED
        text = _('%(pro)s a confirmé votre rendez-vous : %(when)s.')
    elif action == 'cancel' and rdv.is_active:
        rdv.status, rdv.cancelled_by = Appointment.CANCELLED, Appointment.BY_PRO
        if rdv.start > timezone.now():
            text = _('%(pro)s a annulé votre rendez-vous : %(when)s.')
    elif action == 'done' and rdv.status in (Appointment.CONFIRMED, Appointment.NOSHOW) and rdv.start <= timezone.now():
        rdv.status = Appointment.DONE
    elif action == 'noshow' and rdv.status in (Appointment.CONFIRMED, Appointment.DONE) and rdv.start <= timezone.now():
        rdv.status = Appointment.NOSHOW
    else:
        messages.error(request, _('Action impossible sur ce rendez-vous.'))
        return redirect(back)
    rdv.save(update_fields=['status', 'cancelled_by', 'updated_at'])
    if text:
        notify(account, request.user, text % {'pro': pro.display_name, 'when': when_text(rdv)},
               reverse('sante:mes_rdv'), rdv)
    messages.success(request, _('Rendez-vous mis à jour.'))
    return redirect(back)


# ── Horaires et congés ─────────────────────────────────────────────────────────

@pro_required
def horaires(request):
    pro = request.pro
    error = ''
    if request.method == 'POST':
        ranges = []
        for weekday, _label in WEEKDAYS:
            for part in ('a', 'b'):
                start = _parse_time(request.POST.get('d%d_%s_start' % (weekday, part)))
                end = _parse_time(request.POST.get('d%d_%s_end' % (weekday, part)))
                raw = (request.POST.get('d%d_%s_start' % (weekday, part)) or request.POST.get('d%d_%s_end' % (weekday, part)) or '').strip()
                if not raw:
                    continue
                if start is None or end is None or end <= start:
                    error = _("Vérifiez les horaires : l'heure de fin doit suivre l'heure de début.")
                else:
                    ranges.append((weekday, start, end))
        ranges.sort()
        for (d1, _s1, e1), (d2, s2, _e2) in zip(ranges, ranges[1:]):
            if d1 == d2 and s2 < e1:
                error = _("Deux plages d'un même jour se chevauchent.")
        slot = _int(request.POST, 'slot_minutes', 5, 240)
        if slot not in SLOT_VALUES:
            slot = pro.slot_minutes
        if not error:
            with transaction.atomic():
                pro.hours.all().delete()
                WeeklyHours.objects.bulk_create(
                    [WeeklyHours(practitioner=pro, weekday=d, start=s, end=e) for d, s, e in ranges])
                pro.slot_minutes = slot
                pro.horizon_days = _int(request.POST, 'horizon_days', 1, 120) or pro.horizon_days
                pro.auto_confirm = bool(request.POST.get('auto_confirm'))
                pro.accepts_new = bool(request.POST.get('accepts_new'))
                pro.save(update_fields=['slot_minutes', 'horizon_days', 'auto_confirm', 'accepts_new', 'updated_at'])
            messages.success(request, _('Horaires enregistrés.'))
            return redirect('sante:horaires')

    by_day = {}
    for h in pro.hours.all():
        by_day.setdefault(h.weekday, []).append(h)
    rows = []
    for weekday, label in WEEKDAYS:
        parts = by_day.get(weekday, [])
        rows.append({'weekday': weekday, 'label': label,
                     'a': parts[0] if parts else None, 'b': parts[1] if len(parts) > 1 else None})
    return render(request, 'sante/pro/horaires.html', {
        'pro': pro, 'tab': 'horaires', 'rows': rows, 'error': error, 'slot_choices': SLOT_CHOICES,
        'time_off': pro.time_off.filter(last_day__gte=timezone.localdate()),
    })


@pro_required
@require_POST
def conge_add(request):
    first, last = parse_date(request.POST.get('first_day')), parse_date(request.POST.get('last_day'))
    last = last or first
    if first is None or last < first or last < timezone.localdate():
        messages.error(request, _('Vérifiez les dates du congé.'))
    elif (last - first).days > 366:
        messages.error(request, _("Un congé dure au plus un an."))
    else:
        TimeOff.objects.create(practitioner=request.pro, first_day=first, last_day=last,
                               label=_text(request.POST, 'label', 80))
        start = datetime.datetime.combine(first, datetime.time.min, tzinfo=request.pro.tz)
        end = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, tzinfo=request.pro.tz)
        n = Appointment.overlapping(request.pro, start, end).count()
        if n:
            messages.warning(request, _('Congé enregistré. %(n)d rendez-vous déjà pris tombent sur cette période : pensez à les déplacer ou à les annuler.') % {'n': n})
        else:
            messages.success(request, _('Congé enregistré.'))
    return redirect('sante:horaires')


@pro_required
@require_POST
def conge_delete(request, pk):
    get_object_or_404(TimeOff, pk=pk, practitioner=request.pro).delete()
    messages.success(request, _('Congé supprimé.'))
    return redirect('sante:horaires')


# ── Patients ───────────────────────────────────────────────────────────────────

@pro_required
def patients(request):
    pro = request.pro
    q = request.GET.get('q', '').strip()[:80]
    archived = request.GET.get('archives') == '1'
    qs = pro.patients.filter(is_archived=archived)
    for word in q.split()[:4]:
        qs = qs.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word) | Q(phone__icontains=word))
    page_obj = Paginator(qs, 30).get_page(request.GET.get('page'))
    return render(request, 'sante/pro/patients.html', {
        'pro': pro, 'tab': 'patients', 'page_obj': page_obj, 'q': q, 'archived': archived,
        'filters_qs': '&'.join(x for x in ('q=%s' % q if q else '', 'archives=1' if archived else '') if x),
        'total': pro.patients.filter(is_archived=False).count(),
        'archived_count': pro.patients.filter(is_archived=True).count(),
    })


def _patient_values(post):
    return {
        'first_name': _text(post, 'first_name', 80), 'last_name': _text(post, 'last_name', 80),
        'birth_date': parse_date(post.get('birth_date')), 'sex': _text(post, 'sex', 1),
        'phone': _text(post, 'phone', 30), 'email': _text(post, 'email', 120),
        'address': _text(post, 'address', 250), 'emergency_contact': _text(post, 'emergency_contact', 160),
        'blood_group': _text(post, 'blood_group', 3),
        'allergies': _text(post, 'allergies', 4000), 'history': _text(post, 'history', 8000),
        'treatments': _text(post, 'treatments', 4000), 'notes': _text(post, 'notes', 8000),
    }


@pro_required
def patient_form(request, pk=None):
    pro = request.pro
    patient = _patient(request, pk) if pk else None
    error = ''
    if request.method == 'POST':
        values = _patient_values(request.POST)
        if values['sex'] not in dict(Patient.SEX_CHOICES):
            values['sex'] = ''
        if values['blood_group'] not in dict(Patient.BLOOD_CHOICES):
            values['blood_group'] = ''
        if not values['first_name']:
            error = _('Indiquez au moins le prénom du patient.')
        elif values['birth_date'] and values['birth_date'] > timezone.localdate():
            error = _('La date de naissance est dans le futur.')
        if error:
            patient = patient or Patient(practitioner=pro)
            for key, value in values.items():
                setattr(patient, key, value)
        else:
            created = patient is None
            patient = patient or Patient(practitioner=pro)
            for key, value in values.items():
                setattr(patient, key, value)
            patient.save()
            log(patient, request.user, AccessLog.CREATE if created else AccessLog.UPDATE)
            messages.success(request, _('Dossier enregistré.'))
            return redirect(patient.get_absolute_url())
    return render(request, 'sante/pro/patient_form.html', {
        'pro': pro, 'tab': 'patients', 'patient': patient, 'is_new': pk is None, 'error': error,
        'sexes': Patient.SEX_CHOICES, 'blood_groups': Patient.BLOOD_CHOICES,
    })


@pro_required
def patient_detail(request, pk):
    patient = _patient(request, pk)
    printing = request.GET.get('imprimer') == '1'
    log(patient, request.user, AccessLog.EXPORT if printing else AccessLog.VIEW)
    now = timezone.now()
    rdvs = list(patient.appointments.select_related('patient', 'consultation').order_by('-start')[:30])
    return render(request, 'sante/pro/patient_detail.html', {
        'pro': request.pro, 'tab': 'patients', 'patient': patient, 'printing': printing, 'now': now,
        'consultations': list(patient.consultations.all()[:100]),
        'documents': list(patient.documents.all()),
        'upcoming': sorted([a for a in rdvs if a.is_active and a.end > now], key=lambda a: a.start),
        'past': [a for a in rdvs if not (a.is_active and a.end > now)][:10],
        'logs': list(patient.access_logs.select_related('actor')[:12]),
        'doc_kinds': PatientDocument.KIND_CHOICES,
    })


@pro_required
@require_POST
def patient_archive(request, pk):
    patient = _patient(request, pk)
    patient.is_archived = not patient.is_archived
    patient.save(update_fields=['is_archived', 'updated_at'])
    log(patient, request.user, AccessLog.UPDATE)
    messages.success(request, _('Dossier archivé.') if patient.is_archived else _('Dossier rétabli.'))
    return redirect(patient.get_absolute_url())


@pro_required
@require_POST
def patient_delete(request, pk):
    """Suppression définitive : dossier, consultations, documents (fichiers compris), rendez-vous."""
    patient = _patient(request, pk)
    if _text(request.POST, 'confirm').upper() != 'SUPPRIMER':
        messages.error(request, _('Recopiez le mot SUPPRIMER pour confirmer.'))
        return redirect(patient.get_absolute_url())
    patient.delete()
    messages.success(request, _('Dossier supprimé définitivement.'))
    return redirect('sante:patients')


# ── Consultations ──────────────────────────────────────────────────────────────

@pro_required
def consultation_form(request, pk, cid=None):
    patient = _patient(request, pk)
    consultation = get_object_or_404(Consultation, pk=cid, patient=patient) if cid else None
    rdv = None
    rdv_id = request.POST.get('rdv') or request.GET.get('rdv')
    if rdv_id and consultation is None:
        rdv = Appointment.objects.filter(pk=rdv_id, patient=patient, consultation__isnull=True).first() \
            if str(rdv_id).isdigit() else None
    error = ''
    if request.method == 'POST':
        p = request.POST
        c = consultation or Consultation(patient=patient)
        c.date = parse_date(p.get('date')) or timezone.localdate()
        c.reason, c.observations = _text(p, 'reason', 2000), _text(p, 'observations', 10000)
        c.diagnosis, c.prescription = _text(p, 'diagnosis', 4000), _text(p, 'prescription', 6000)
        c.weight_kg, c.height_cm = _decimal(p, 'weight_kg', 0, 500), _decimal(p, 'height_cm', 0, 280)
        c.temperature = _decimal(p, 'temperature', 25, 45)
        c.bp_systolic, c.bp_diastolic = _int(p, 'bp_systolic', 30, 300), _int(p, 'bp_diastolic', 20, 200)
        c.heart_rate = _int(p, 'heart_rate', 20, 300)
        if not (c.reason or c.observations or c.diagnosis or c.prescription or c.has_vitals):
            error = _('La consultation est vide : écrivez au moins une ligne.')
            consultation = c
        else:
            if rdv is not None:
                c.appointment = rdv
            c.save()
            if rdv is not None and rdv.status == Appointment.CONFIRMED and rdv.start <= timezone.now():
                rdv.status = Appointment.DONE
                rdv.save(update_fields=['status', 'updated_at'])
            log(patient, request.user, AccessLog.CONSULT)
            messages.success(request, _('Consultation enregistrée.'))
            return redirect(patient.get_absolute_url() + '#consultations')
    elif consultation is None and rdv is not None:
        consultation = Consultation(patient=patient, reason=rdv.reason, date=timezone.localtime(rdv.start).date())
    return render(request, 'sante/pro/consultation_form.html', {
        'pro': request.pro, 'tab': 'patients', 'patient': patient, 'c': consultation,
        'is_new': cid is None, 'rdv': rdv, 'error': error, 'today': timezone.localdate(),
    })


@pro_required
@require_POST
def consultation_delete(request, pk, cid):
    patient = _patient(request, pk)
    get_object_or_404(Consultation, pk=cid, patient=patient).delete()
    log(patient, request.user, AccessLog.UPDATE)
    messages.success(request, _('Consultation supprimée.'))
    return redirect(patient.get_absolute_url() + '#consultations')


@pro_required
@require_POST
def ordonnance_share(request, pk, cid):
    """Rendre l'ordonnance (PDF) d'une consultation visible du patient, ou la lui retirer."""
    patient = _patient(request, pk)
    c = get_object_or_404(Consultation, pk=cid, patient=patient)
    if patient.account_id is None or not c.prescription.strip():
        raise Http404()
    c.prescription_shared = not c.prescription_shared
    c.save(update_fields=['prescription_shared', 'updated_at'])
    log(patient, request.user, AccessLog.RX_SHARE)
    if c.prescription_shared:
        notify(patient.account, request.user,
               _('%(pro)s a partagé une ordonnance avec vous.') % {'pro': request.pro.display_name},
               reverse('sante:mes_rdv') + '#ordonnances', request.pro)
    messages.success(request, _('Ordonnance partagée avec le patient.') if c.prescription_shared
                     else _("Le patient ne voit plus cette ordonnance."))
    return redirect(patient.get_absolute_url() + '#consultations')


# ── Documents ──────────────────────────────────────────────────────────────────

@pro_required
@require_POST
def document_add(request, pk):
    patient = _patient(request, pk)
    try:
        upload = clean_document(request.FILES.get('file'))
    except ValidationError as e:
        messages.error(request, e.messages[0])
        return redirect(patient.get_absolute_url() + '#documents')
    kind = _text(request.POST, 'kind')
    if kind not in dict(PatientDocument.KIND_CHOICES):
        kind = 'autre'
    title = _text(request.POST, 'title', 120) or str(dict(PatientDocument.KIND_CHOICES)[kind])
    shared = bool(request.POST.get('shared')) and patient.account_id is not None
    doc = PatientDocument.objects.create(patient=patient, title=title, kind=kind, file=upload, shared=shared)
    log(patient, request.user, AccessLog.DOC_ADD)
    if shared:
        notify(patient.account, request.user,
               _('%(pro)s a partagé un document avec vous.') % {'pro': request.pro.display_name},
               reverse('sante:mes_rdv') + '#documents', doc.patient.practitioner)
    messages.success(request, _('Document ajouté.'))
    return redirect(patient.get_absolute_url() + '#documents')


@pro_required
@require_POST
def document_action(request, pk, did):
    patient = _patient(request, pk)
    doc = get_object_or_404(PatientDocument, pk=did, patient=patient)
    action = request.POST.get('action')
    if action == 'delete':
        doc.delete()
        log(patient, request.user, AccessLog.DOC_DELETE)
        messages.success(request, _('Document supprimé.'))
    elif action == 'share' and patient.account_id is not None:
        doc.shared = not doc.shared
        doc.save(update_fields=['shared'])
        log(patient, request.user, AccessLog.DOC_SHARE)
        if doc.shared:
            notify(patient.account, request.user,
                   _('%(pro)s a partagé un document avec vous.') % {'pro': request.pro.display_name},
                   reverse('sante:mes_rdv') + '#documents', request.pro)
        messages.success(request, _('Document partagé avec le patient.') if doc.shared
                         else _("Le patient ne voit plus ce document."))
    else:
        raise Http404()
    return redirect(patient.get_absolute_url() + '#documents')
