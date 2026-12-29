import datetime

from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import ensure_csrf_cookie
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.contrib import messages
from django.views.decorators.http import require_POST

from .models import LiveRoom
from . import replay as live_replay

# Un live est « zombie » quand son hôte ne donne plus signe de vie :
#  - il a diffusé, mais plus aucun battement depuis STALE_LIVE_MINUTES ;
#  - ou la salle a été créée et jamais rejointe depuis STALE_UNSTARTED_HOURS.
# (L'ancien critère, « créé depuis plus de 3 h », coupait aussi les lives
# longs toujours en cours.)
STALE_LIVE_MINUTES = 10
STALE_UNSTARTED_HOURS = 3
CLEANUP_EVERY = 60   # secondes : le widget du fil interroge l'API toutes les 20 s


def _cleanup_stale_rooms(force=False):
    """Termine les lives abandonnés (au plus une fois par minute)."""
    from django.core.cache import cache
    from django.db.models import Q
    if not force and not cache.add('live:cleanup', 1, CLEANUP_EVERY):
        return
    now = timezone.now()
    LiveRoom.objects.filter(status=LiveRoom.STATUS_ACTIVE).filter(
        Q(last_seen__lt=now - datetime.timedelta(minutes=STALE_LIVE_MINUTES))
        | Q(last_seen__isnull=True, created_at__lt=now - datetime.timedelta(hours=STALE_UNSTARTED_HOURS))
    ).update(
        status=LiveRoom.STATUS_ENDED,
        ended_at=timezone.now(),
        viewer_count=0,
        host_channel='',
    )


@login_required(login_url='login')
@ensure_csrf_cookie
def live_list(request):
    """Page principale : liste des lives actifs + formulaire de création."""
    _cleanup_stale_rooms()
    active_rooms = (
        LiveRoom.objects
        .visible_to(request.user)
        .filter(status=LiveRoom.STATUS_ACTIVE)
        .select_related('host', 'group')
        .order_by('-created_at')
    )
    now = timezone.now()
    replays = (LiveRoom.objects.visible_to(request.user)
               .filter(replay_status=LiveRoom.REPLAY_PUBLISHED, replay_expires_at__gt=now)
               .exclude(replay_file='').select_related('host', 'group').order_by('-ended_at')[:24])
    # Mes rediffusions qui attendent ma décision (ou encore en préparation)
    mine = (LiveRoom.objects.filter(host=request.user,
                                    replay_status__in=[LiveRoom.REPLAY_DRAFT, LiveRoom.REPLAY_PROCESSING])
            .order_by('-ended_at')[:10])
    return render(request, 'video/live_list.html', {
        'active_rooms': active_rooms, 'replays': replays, 'my_replays': mine,
    })


@login_required(login_url='login')
@require_POST
def live_create(request):
    """Crée un nouveau live et redirige vers la salle."""
    title    = request.POST.get('title', '').strip()
    group_id = request.POST.get('group_id', None)

    if not title:
        title = _("Live de %(name)s") % {'name': request.user.username}

    group = None
    if group_id:
        try:
            from group.models import Group
            # On ne peut lancer un live que dans un groupe dont on est membre.
            group = Group.objects.get(pk=group_id, memberships__user=request.user)
            if not group.can_publish(request.user):   # page : seul qui la gère
                group = None
        except Exception:
            pass

    room = LiveRoom.objects.create(
        host=request.user,
        title=title,
        group=group,
    )
    return redirect('video:live-room', room_id=room.pk)


def _unavailable(request):
    """Live introuvable, terminé sans rediffusion, effacé ou réservé : une page qui le dit
    (au lieu de l'erreur 404 nue), la même dans tous les cas pour ne rien révéler."""
    return render(request, 'video/unavailable.html', status=404)


@login_required(login_url='login')
def live_room(request, room_id):
    """La salle live (hôte ou spectateur)."""
    room = LiveRoom.objects.select_related('group').filter(pk=room_id).first()
    if room is None or not room.can_view(request.user):
        return _unavailable(request)

    if room.status == LiveRoom.STATUS_ENDED:
        if room.can_watch_replay(request.user):          # terminé, mais on peut le revoir
            return redirect('video:replay', room_id=room.pk)
        return _unavailable(request)

    is_host = (room.host == request.user)

    return render(request, 'video/live_room.html', {
        'room': room,
        'is_host': is_host,
        # Chrono du direct : écoulé depuis l'ouverture, d'après l'horloge du serveur
        'elapsed': max(0, int((timezone.now() - room.created_at).total_seconds())),
        'record_max': live_replay.MAX_SECONDS,
    })


@login_required(login_url='login')
@require_POST
def live_end(request, room_id):
    """Termine un live (hôte uniquement).
    Supporte deux modes :
    - Formulaire classique → redirection vers la liste
    - navigator.sendBeacon (ping de fin) → réponse 204 No Content (pas de redirection)
    """
    room = get_object_or_404(LiveRoom, pk=room_id, host=request.user)
    room.status       = LiveRoom.STATUS_ENDED
    room.ended_at     = timezone.now()
    room.host_channel = ''
    room.viewer_count = 0
    room.save(update_fields=['status', 'ended_at', 'host_channel', 'viewer_count'])

    # sendBeacon envoie Content-Type multipart/form-data, n'attend pas de redirection
    is_beacon = (request.POST.get('_beacon') == '1' or
                 'multipart' in request.content_type or
                 request.headers.get('X-Requested-With') == 'beacon')
    if is_beacon or request.headers.get('Accept') == '*/*':
        return JsonResponse({'ok': True}, status=200)
    return redirect('video:live-list')


def live_api_active(request):
    """
    JSON : live rooms actives (pour le widget feed / header).
    Accessible sans authentification pour simplifier le polling client.
    """
    _cleanup_stale_rooms()
    rooms = (
        LiveRoom.objects
        .visible_to(request.user)
        .filter(status=LiveRoom.STATUS_ACTIVE)
        .select_related('host', 'group')
        .order_by('-created_at')[:10]
    )
    data = []
    for r in rooms:
        try:
            avatar = r.host.profile_image.url
        except Exception:
            avatar = ''
        data.append({
            'id':           r.pk,
            'title':        r.title,
            'host':         r.host.username,
            'host_avatar':  avatar,
            'viewer_count': r.viewer_count,
            'group':        r.group.name if r.group else None,
            'url':          reverse('video:live-room', args=[r.pk]),
        })
    return JsonResponse({'lives': data})


@login_required(login_url='login')
def replay(request, room_id):
    """Revoir un live terminé. Tant que l'hôte ne l'a pas publiée, lui seul voit la rediffusion."""
    room = LiveRoom.objects.select_related('host', 'group').filter(pk=room_id).first()
    if room is None or not room.can_watch_replay(request.user):
        return _unavailable(request)
    return render(request, 'video/replay.html', {
        'room': room, 'is_host': room.host_id == request.user.pk,
        'is_draft': room.replay_status == LiveRoom.REPLAY_DRAFT,
        'mime': 'video/mp4' if room.replay_file.name.endswith('.mp4') else 'video/webm',
    })


@login_required(login_url='login')
@require_POST
def replay_action(request, room_id):
    """L'hôte publie sa rediffusion, la retire de la vue des autres, ou la supprime."""
    from . import replay as live_replay
    room = get_object_or_404(LiveRoom, pk=room_id, host=request.user)
    action = request.POST.get('action')
    if action == 'delete':
        live_replay.remove(room)
        messages.success(request, _("Rediffusion supprimée."))
        return redirect('video:live-list')
    if not room.has_replay:
        raise Http404
    if action == 'publish':
        LiveRoom.objects.filter(pk=room.pk).update(replay_status=LiveRoom.REPLAY_PUBLISHED, replay_available=True)
        messages.success(request, _("Rediffusion publiée : on peut la revoir pendant 30 jours après le live."))
    elif action == 'unpublish':
        LiveRoom.objects.filter(pk=room.pk).update(replay_status=LiveRoom.REPLAY_DRAFT, replay_available=False)
        messages.info(request, _("Rediffusion retirée : vous seul la voyez."))
    return redirect('video:replay', room_id=room.pk)
