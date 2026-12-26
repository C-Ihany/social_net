"""Rappels de rendez-vous : la veille (dans les 24 heures qui précèdent), une notification
au patient qui a un compte. Appelé toutes les 30 minutes par le planificateur
(notification/management/commands/run_scheduler.py) ; un rendez-vous n'est rappelé qu'une fois."""
import datetime
import logging

from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from .models import Appointment
from .services import notify, when_text

logger = logging.getLogger(__name__)

AHEAD = datetime.timedelta(hours=24)
TOO_LATE = datetime.timedelta(minutes=45)      # trop près de l'heure : le rappel n'aide plus


def send_reminders(now=None):
    now = now or timezone.now()
    due = (Appointment.objects
           .filter(status=Appointment.CONFIRMED, reminder_sent=False,
                   start__gt=now + TOO_LATE, start__lte=now + AHEAD,
                   created_at__lt=now - datetime.timedelta(hours=2))      # pris à l'instant : inutile
           .select_related('practitioner', 'patient', 'patient__account'))
    sent = 0
    for rdv in due:
        # (marqué d'abord : deux planificateurs ne rappellent pas deux fois)
        if not Appointment.objects.filter(pk=rdv.pk, reminder_sent=False).update(reminder_sent=True):
            continue
        account = rdv.patient.account
        if account is None:
            continue
        with translation.override('fr'):
            text = _('Rappel : rendez-vous avec %(pro)s, %(when)s.') % {
                'pro': rdv.practitioner.display_name, 'when': when_text(rdv)}
        if notify(account, rdv.practitioner.user, text, reverse('sante:mes_rdv'), rdv):
            sent += 1
    return sent
