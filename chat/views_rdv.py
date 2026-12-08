"""Rendez-vous entre deux personnes d'une conversation.

L'un propose un lieu et une heure, l'autre accepte (ou propose autre chose). Une fois le
rendez-vous accepté, et seulement autour de l'heure convenue, chacun peut partager sa
position : l'autre voit la distance qui lui reste et reçoit les étapes (en route, à 1 km,
à 200 m, arrivé). La position est effacée dès l'arrêt du partage, à l'arrivée et à la fin.
"""
import datetime
import logging
import math

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from account.models import Account, UserBlock
from chat.models import Meetup, MeetupPosition
from chat.utils import find_or_create_private_chat

logger = logging.getLogger(__name__)


def distance_m(lat1, lng1, lat2, lng2):
    """Distance à vol d'oiseau, en mètres (formule de haversine)."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return int(round(2 * r * math.asin(min(1.0, math.sqrt(a)))))


def _coords(post):
    """(lat, lng) valides tirés d'un formulaire, ou None."""
    try:
        lat, lng = float(post.get('lat', '')), float(post.get('lng', ''))
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lng)) or abs(lat) > 90 or abs(lng) > 180:
        return None
    return lat, lng


def _when(value):
    """L'heure du rendez-vous envoyée par le navigateur (ISO 8601 en UTC), ou None.
    Elle doit être à venir, et dans l'année."""
    try:
        when = datetime.datetime.fromisoformat((value or '').strip().replace('Z', '+00:00'))
    except ValueError:
        return None
    if timezone.is_naive(when):
        return None
    now = timezone.now()
    if when < now - datetime.timedelta(minutes=5) or when > now + datetime.timedelta(days=366):
        return None
    return when


def _mine(user):
    return (Meetup.objects.filter(Q(room__user1=user) | Q(room__user2=user))
            .select_related('room', 'room__user1', 'room__user2', 'creator', 'proposed_by'))


def _get(user, pk):
    return get_object_or_404(_mine(user), pk=pk)


def _tell(request, meetup, text, chat=True, chat_text=None):
    """Prévient l'autre personne : notification (cloche + push) et, sauf conversation
    secrète, un message dans la conversation avec le lien du rendez-vous."""
    user, other = request.user, meetup.other(request.user)
    url = request.build_absolute_uri(meetup.get_absolute_url())
    try:
        from notification.models import Notification, PushSubscription
        Notification.objects.create(target=other, from_user=user, redirect_url=url,
                                    verb=text[:255], content_object=meetup)
        PushSubscription.send_notification(user=other, title=_('Vazimba — Rendez-vous'), body=text[:160], url=url)
    except Exception:
        logger.exception('rendez-vous : notification')
    if chat and not meetup.room.encrypted:
        try:
            from chat.views import post_text
            # (texte neutre : la bulle est lue par les deux personnes, y compris celle qui l'envoie)
            post_text(user, meetup.room, '%s\n[%s](%s)' % (chat_text or text, _('Voir le rendez-vous'), url))
        except Exception:
            logger.exception('rendez-vous : message')


@login_required(login_url='login')
def rdv_list(request):
    now = timezone.now()
    meetups = list(_mine(request.user).exclude(status__in=[Meetup.DECLINED, Meetup.CANCELLED])
                   .filter(when__gte=now - Meetup.WINDOW_AFTER))
    past = list(_mine(request.user).filter(when__lt=now - Meetup.WINDOW_AFTER).order_by('-when')[:10])
    for m in meetups + past:
        m.friend = m.other(request.user)
        m.awaiting_me = m.status == Meetup.PROPOSED and m.proposed_by_id != request.user.id
    return render(request, 'chat/rdv_list.html', {'meetups': meetups, 'past': past})


@login_required(login_url='login')
def rdv_form(request):
    """Proposer un rendez-vous (?user_id=…) ou en modifier un (?id=…)."""
    user = request.user
    meetup = None
    if request.GET.get('id') or request.POST.get('id'):
        meetup = _get(user, request.GET.get('id') or request.POST.get('id'))
        if meetup.status in (Meetup.CANCELLED, Meetup.DECLINED) or meetup.is_past:
            return redirect(meetup.get_absolute_url())
        friend = meetup.other(user)
    else:
        try:
            friend = Account.objects.get(pk=int(request.GET.get('user_id') or request.POST.get('user_id') or 0))
        except (Account.DoesNotExist, ValueError):
            raise Http404
        if friend == user or not friend.visible_to(user) or UserBlock.is_blocked_between(user, friend):
            raise Http404

    error = ''
    if request.method == 'POST':
        place = (request.POST.get('place') or '').strip()[:120]
        coords, when = _coords(request.POST), _when(request.POST.get('when'))
        if not place:
            error = _('Donnez un nom au lieu du rendez-vous.')
        elif coords is None:
            error = _('Touchez la carte pour placer le lieu du rendez-vous.')
        elif when is None:
            error = _("Choisissez une date et une heure à venir.")
        elif UserBlock.is_blocked_between(user, friend):
            raise Http404
        else:
            if meetup is None:
                meetup = Meetup.objects.create(
                    room=find_or_create_private_chat(user, friend), creator=user, proposed_by=user,
                    place=place, lat=coords[0], lng=coords[1], when=when)
                text, chat_text = _('%(name)s vous propose un rendez-vous : %(place)s.'), _('Rendez-vous proposé : %(place)s.')
            else:
                meetup.place, (meetup.lat, meetup.lng), meetup.when = place, coords, when
                meetup.proposed_by, meetup.status = user, Meetup.PROPOSED
                meetup.save()
                meetup.positions.all().delete()
                text, chat_text = _('%(name)s a modifié le rendez-vous : %(place)s.'), _('Rendez-vous modifié : %(place)s.')
            _tell(request, meetup, text % {'name': user.username, 'place': place}, chat_text=chat_text % {'place': place})
            return redirect(meetup.get_absolute_url())

    return render(request, 'chat/rdv_form.html', {'meetup': meetup, 'friend': friend, 'error': error})


@login_required(login_url='login')
def rdv_detail(request, pk):
    meetup = _get(request.user, pk)
    friend = meetup.other(request.user)
    return render(request, 'chat/rdv_detail.html', {
        'meetup': meetup, 'friend': friend,
        'awaiting_me': meetup.status == Meetup.PROPOSED and meetup.proposed_by_id != request.user.id,
        'awaiting_other': meetup.status == Meetup.PROPOSED and meetup.proposed_by_id == request.user.id,
        'open': meetup.status in (Meetup.PROPOSED, Meetup.ACCEPTED) and not meetup.is_past,
        'chat_url': reverse('chat:private-chat-room') + '?room_id=%d' % meetup.room_id,
    })


@login_required(login_url='login')
@require_POST
def rdv_respond(request, pk):
    meetup = _get(request.user, pk)
    action, name = request.POST.get('action'), request.user.username
    if meetup.is_past or meetup.status in (Meetup.CANCELLED, Meetup.DECLINED):
        return JsonResponse({'ok': False, 'error': 'closed'}, status=409)
    if action in ('accept', 'decline'):
        if meetup.status != Meetup.PROPOSED or meetup.proposed_by_id == request.user.id:
            return JsonResponse({'ok': False, 'error': 'not yours'}, status=409)
        meetup.status = Meetup.ACCEPTED if action == 'accept' else Meetup.DECLINED
        text = (_('%(name)s a accepté le rendez-vous : %(place)s.') if action == 'accept'
                else _('%(name)s a refusé le rendez-vous : %(place)s.'))
        chat_text = _('Rendez-vous accepté : %(place)s.') if action == 'accept' else _('Rendez-vous refusé : %(place)s.')
    elif action == 'cancel':
        meetup.status = Meetup.CANCELLED
        text, chat_text = _('%(name)s a annulé le rendez-vous : %(place)s.'), _('Rendez-vous annulé : %(place)s.')
    else:
        return JsonResponse({'ok': False, 'error': 'action'}, status=400)
    meetup.save(update_fields=['status', 'updated_at'])
    if meetup.status != Meetup.ACCEPTED:
        meetup.positions.all().delete()
    _tell(request, meetup, text % {'name': name, 'place': meetup.place}, chat_text=chat_text % {'place': meetup.place})
    return JsonResponse({'ok': True, 'status': meetup.status})


_STEPS = {
    MeetupPosition.STARTED: lambda: _('%(name)s est en route vers %(place)s.'),
    MeetupPosition.NEAR:    lambda: _('%(name)s est à moins de 1 km de %(place)s.'),
    MeetupPosition.CLOSE:   lambda: _('%(name)s est à moins de 200 m de %(place)s.'),
    MeetupPosition.ARRIVED: lambda: _('%(name)s est arrivé au rendez-vous : %(place)s.'),
}


def _state(meetup, user):
    """Ce que la page affiche : où en est chacun (la position de l'autre seulement s'il la partage)."""
    live = meetup.is_live
    by_user = {p.user_id: p for p in meetup.positions.all()}

    def side(u, with_coords):
        p = by_user.get(u.pk)
        if p is None or not live:
            return {'sharing': False, 'arrived': bool(p and p.arrived_at and live), 'distance': None}
        fresh = p.sharing and p.lat is not None
        out = {'sharing': bool(p.sharing), 'arrived': p.arrived_at is not None,
               'distance': p.distance_m if (fresh or p.arrived_at) else None,
               'age': int((timezone.now() - p.updated_at).total_seconds())}
        if with_coords and fresh:
            out.update(lat=p.lat, lng=p.lng)
        return out

    return {'ok': True, 'status': meetup.status, 'live': live,
            'me': side(user, True), 'other': side(meetup.other(user), True)}


@login_required(login_url='login')
def rdv_state(request, pk):
    meetup = _get(request.user, pk)
    if meetup.is_past:
        # Rendez-vous terminé : plus aucune position n'est gardée
        meetup.positions.filter(lat__isnull=False).update(lat=None, lng=None, sharing=False)
    return JsonResponse(_state(meetup, request.user))


@login_required(login_url='login')
@require_POST
def rdv_position(request, pk):
    """Ma position sur le chemin du rendez-vous (ou `stop=1` : j'arrête de la partager)."""
    meetup = _get(request.user, pk)
    if not meetup.is_live:
        return JsonResponse({'ok': False, 'error': 'not live'}, status=409)
    pos, _created = MeetupPosition.objects.get_or_create(meetup=meetup, user=request.user)

    if request.POST.get('stop'):
        pos.clear()
        pos.save()
        return JsonResponse(_state(meetup, request.user))

    coords = _coords(request.POST)
    if coords is None:
        return JsonResponse({'ok': False, 'error': 'coords'}, status=400)
    if pos.arrived_at:
        return JsonResponse(_state(meetup, request.user))

    d = distance_m(coords[0], coords[1], meetup.lat, meetup.lng)
    step = (MeetupPosition.ARRIVED if d <= MeetupPosition.ARRIVED_M else
            MeetupPosition.CLOSE if d <= MeetupPosition.CLOSE_M else
            MeetupPosition.NEAR if d <= MeetupPosition.NEAR_M else MeetupPosition.STARTED)
    pos.lat, pos.lng, pos.distance_m, pos.sharing = coords[0], coords[1], d, True
    reached = step if step > pos.milestone else None
    if reached:
        pos.milestone = step
    if step == MeetupPosition.ARRIVED:
        pos.arrived_at = timezone.now()
        pos.clear()                       # arrivé : le partage s'arrête de lui-même
        pos.distance_m = d
    pos.save()
    if reached:
        # Une seule annonce par étape ; seule l'arrivée est aussi écrite dans la conversation.
        _tell(request, meetup, _STEPS[reached]() % {'name': request.user.username, 'place': meetup.place},
              chat=(reached == MeetupPosition.ARRIVED))
    return JsonResponse(_state(meetup, request.user))
