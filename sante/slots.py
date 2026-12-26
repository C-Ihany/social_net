"""Créneaux libres d'un professionnel : horaires de la semaine, moins les congés, moins les
rendez-vous déjà pris. Tout se calcule dans le fuseau du cabinet."""
import datetime

from django.utils import timezone

from .models import Appointment

MIN_NOTICE = datetime.timedelta(hours=1)      # on ne réserve pas un créneau qui commence dans l'heure
MAX_HORIZON = 120


def horizon(pro):
    return max(1, min(MAX_HORIZON, pro.horizon_days or 30))


def free_slots(pro, first_day, last_day, now=None):
    """{jour: [début, …]} des créneaux libres entre deux jours inclus (dates du cabinet)."""
    now = now or timezone.now()
    tz = pro.tz
    today = now.astimezone(tz).date()
    first_day = max(first_day, today)
    last_day = min(last_day, today + datetime.timedelta(days=horizon(pro)))
    if last_day < first_day:
        return {}

    by_weekday = {}
    for h in pro.hours.all():
        by_weekday.setdefault(h.weekday, []).append((h.start, h.end))
    if not by_weekday:
        return {}
    off = list(pro.time_off.filter(last_day__gte=first_day, first_day__lte=last_day)
               .values_list('first_day', 'last_day'))
    range_start = datetime.datetime.combine(first_day, datetime.time.min, tzinfo=tz)
    range_end = datetime.datetime.combine(last_day + datetime.timedelta(days=1), datetime.time.min, tzinfo=tz)
    busy = list(Appointment.objects.filter(practitioner=pro, status__in=Appointment.ACTIVE,
                                           start__lt=range_end, end__gt=range_start)
                .values_list('start', 'end'))

    step = datetime.timedelta(minutes=pro.slot_minutes)
    earliest = now + MIN_NOTICE
    out = {}
    day = first_day
    while day <= last_day:
        if not any(a <= day <= b for a, b in off):
            slots = []
            for start_t, end_t in by_weekday.get(day.weekday(), []):
                cur = datetime.datetime.combine(day, start_t, tzinfo=tz)
                stop = datetime.datetime.combine(day, end_t, tzinfo=tz)
                while cur + step <= stop:
                    nxt = cur + step
                    if cur >= earliest and not any(b_start < nxt and b_end > cur for b_start, b_end in busy):
                        slots.append(cur)
                    cur = nxt
            if slots:
                out[day] = sorted(set(slots))
        day += datetime.timedelta(days=1)
    return out


def is_free(pro, start, now=None):
    """Ce début de créneau est-il (encore) proposé ?"""
    day = start.astimezone(pro.tz).date()
    return start in free_slots(pro, day, day, now=now).get(day, [])


def next_days(pro, from_day=None, count=5, now=None):
    """Les `count` prochains jours qui ont au moins un créneau : [(jour, [débuts])], et le jour
    à partir duquel chercher la suite (None s'il n'y a plus rien dans la période ouverte)."""
    now = now or timezone.now()
    today = now.astimezone(pro.tz).date()
    limit = today + datetime.timedelta(days=horizon(pro))
    start = max(from_day or today, today)
    days = sorted(free_slots(pro, start, limit, now=now).items())
    shown = days[:count]
    more = days[count][0] if len(days) > count else None
    return shown, more
