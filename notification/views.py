import json
from notification.utils import extra_general_cts
from django.conf import settings
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_GET
from django.shortcuts import render
from .models import PushSubscription
from django.contrib.contenttypes.models import ContentType


@login_required(login_url='login')
@require_GET
def vapid_public_key(request):
    """Retourne la clé publique VAPID au client."""
    return JsonResponse({'publicKey': settings.VAPID_PUBLIC_KEY})


@login_required(login_url='login')
@require_POST
def push_subscribe(request):
    """Enregistre ou met à jour une subscription push."""
    try:
        data     = json.loads(request.body)
        endpoint = data.get('endpoint', '')
        p256dh   = data.get('keys', {}).get('p256dh', '')
        auth     = data.get('keys', {}).get('auth', '')

        if not endpoint or not p256dh or not auth:
            return JsonResponse({'error': 'Données incomplètes'}, status=400)

        sub, created = PushSubscription.objects.update_or_create(
            endpoint=endpoint,
            defaults={
                'user':   request.user,
                'p256dh': p256dh,
                'auth':   auth,
            }
        )
        return JsonResponse({'ok': True, 'created': created})

    except Exception as e:
        return JsonResponse({'error': 'invalid'}, status=400)


@login_required(login_url='login')
@require_POST
def push_unsubscribe(request):
    """Supprime une subscription push."""
    try:
        data     = json.loads(request.body)
        endpoint = data.get('endpoint', '')
        PushSubscription.objects.filter(endpoint=endpoint, user=request.user).delete()
        return JsonResponse({'ok': True})
    except Exception as e:
        return JsonResponse({'error': 'invalid'}, status=400)


_TOKEN_RE = __import__('re').compile(r'^[0-9a-fA-F]{32,200}$')
# (jeton Android, donné par Firebase : lettres, chiffres, « : », « _ », « - » ; les majuscules comptent)
_FCM_TOKEN_RE = __import__('re').compile(r'^[A-Za-z0-9_:\-]{60,512}$')


def _clean_device_token(token, platform):
    """Le jeton tel qu'on le range, ou None s'il n'a pas la forme attendue pour cette plateforme."""
    from .models import DeviceToken
    token = str(token or '').strip()
    if platform == DeviceToken.ANDROID:
        return token if _FCM_TOKEN_RE.match(token) else None
    return token.lower() if _TOKEN_RE.match(token) else None


@login_required(login_url='login')
@require_POST
def device_register(request):
    """L'application (iPhone, Android) déclare le jeton push de l'appareil pour le membre connecté."""
    from .models import DeviceToken
    try:
        data = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'error': 'invalid'}, status=400)
    platform = str(data.get('platform') or DeviceToken.IOS).lower()
    if platform not in dict(DeviceToken.PLATFORM_CHOICES):
        return JsonResponse({'error': 'invalid'}, status=400)
    token = _clean_device_token(data.get('token'), platform)
    if token is None:
        return JsonResponse({'error': 'invalid'}, status=400)
    # Un appareil = un membre : le jeton suit le dernier compte connecté dessus
    DeviceToken.objects.update_or_create(token=token, defaults={'user': request.user, 'platform': platform})
    request.session['vz_device_token'] = token              # oublié à la déconnexion (voir logout_view)
    return JsonResponse({'ok': True})


@login_required(login_url='login')
@require_POST
def device_unregister(request):
    """Le membre coupe les notifications sur cet appareil."""
    from .models import DeviceToken
    try:
        token = str(json.loads(request.body or b'{}').get('token') or '').strip()
    except ValueError:
        return JsonResponse({'error': 'invalid'}, status=400)
    # (jeton iPhone rangé en minuscules, jeton Android tel quel)
    DeviceToken.objects.filter(token__in=[token, token.lower()], user=request.user).delete()
    request.session.pop('vz_device_token', None)
    return JsonResponse({'ok': True})


def _badge_counts(user):
    """Compteurs des badges cloche / messages pour `user`."""
    from notification.models import Notification
    from friend.models import FriendRequest, FriendList
    from chat.models import UnreadChatRoomMessages
    from post.models import Post as PostModel
    fr_ct   = ContentType.objects.get_for_model(FriendRequest)
    fl_ct   = ContentType.objects.get_for_model(FriendList)
    chat_ct = ContentType.objects.get_for_model(UnreadChatRoomMessages)
    post_ct = ContentType.objects.get_for_model(PostModel)

    from video.models import LiveRoom
    live_ct = ContentType.objects.get_for_model(LiveRoom)
    # FIX: inclure post_ct (likes + commentaires + reposts) et live_ct dans le compteur badge
    general_count = Notification.objects.filter(
        target=user, content_type__in=[fr_ct, fl_ct, post_ct, live_ct, *extra_general_cts()],
        read=False, seen=False,
    ).count()

    chat_count = Notification.objects.filter(
        target=user, content_type=chat_ct,
    ).count()
    from chat.group_models import unread_group_count
    chat_count += unread_group_count(user)

    return {'general': general_count, 'chat': chat_count}


@login_required(login_url='login')
@require_GET
def unread_counts(request):
    """
    HTTP fallback for notification badge counts.
    Returns {"general": N, "chat": N} — used when WebSocket is unavailable.
    """
    return JsonResponse(_badge_counts(request.user))


@login_required(login_url='login')
def notification_journal(request):
    """Page journal de toutes les notifications de l'utilisateur."""
    from notification.models import Notification
    from friend.models import FriendRequest, FriendList
    from chat.models import UnreadChatRoomMessages
    from post.models import Post as PostModel

    from video.models import LiveRoom
    fr_ct   = ContentType.objects.get_for_model(FriendRequest)
    fl_ct   = ContentType.objects.get_for_model(FriendList)
    chat_ct = ContentType.objects.get_for_model(UnreadChatRoomMessages)
    post_ct = ContentType.objects.get_for_model(PostModel)
    live_ct = ContentType.objects.get_for_model(LiveRoom)

    notifications = (
        Notification.objects
        .filter(target=request.user, content_type__in=[fr_ct, fl_ct, post_ct, live_ct, *extra_general_cts()])
        .select_related('from_user', 'content_type')
        # (l'icône de la carte se déduit du type de contenu : plus de requête
        #  par notification pour charger l'objet lié)
        .order_by('-timestamp')
    )

    # On fige la liste AVANT de marquer lu : la page affiche ainsi une
    # dernière fois les non-lues en surbrillance (.vz-card--unread).
    items = list(notifications[:100])
    kinds = {fr_ct.id: 'FriendRequest', fl_ct.id: 'FriendList', post_ct.id: 'Post', live_ct.id: 'Live'}
    from group.models import Group
    page_ct = ContentType.objects.get_for_model(Group)
    kinds[page_ct.id] = 'Page'
    pages = {str(g.pk): g for g in Group.objects.filter(
        pk__in=[n.object_id for n in items if n.content_type_id == page_ct.id and str(n.object_id).isdigit()])}
    for n in items:
        n.kind = kinds.get(n.content_type_id, '')
        # Une page parle en son nom : sa photo, pas celle de son créateur
        page = pages.get(str(n.object_id)) if n.kind == 'Page' else None
        n.page_avatar = page.avatar_url if page else ''
    notifications.filter(read=False).update(read=True)

    return render(request, 'notification/journal.html', {
        'notifications': items,
    })


@login_required(login_url='login')
@require_POST
def mark_seen(request):
    """La cloche a été ouverte (repli HTTP du WebSocket) : la pastille retombe à zéro."""
    from notification.utils import mark_general_seen
    mark_general_seen(request.user)
    return JsonResponse(_badge_counts(request.user))


@login_required(login_url='login')
@require_POST
def mark_read(request, pk):
    """Marque UNE notification comme lue (clic sur une carte, repli HTTP du WebSocket)."""
    from notification.models import Notification
    Notification.objects.filter(pk=pk, target=request.user, read=False).update(read=True)
    return JsonResponse(_badge_counts(request.user))


# ── Préférences ───────────────────────────────────────────────────────────────
@login_required(login_url='login')
def preferences(request):
    """Choisir ce que l'on reçoit sur son téléphone ; liste des conversations en sourdine."""
    from django.contrib import messages
    from django.shortcuts import redirect
    from django.utils.translation import gettext as _
    from .models import MutedThread, NotificationPrefs
    prefs, _created = NotificationPrefs.objects.get_or_create(user=request.user)
    if request.method == 'POST':
        for name in NotificationPrefs.CATEGORIES:
            setattr(prefs, name, request.POST.get(name) == 'on')
        prefs.save()
        messages.success(request, _("Préférences enregistrées."))
        return redirect('notification:preferences')
    return render(request, 'notification/preferences.html', {
        'prefs': prefs, 'muted': _muted_labels(request.user),
    })


def _muted_labels(user):
    """[{'key', 'name', 'url'}] des conversations en sourdine encore existantes."""
    from django.urls import reverse
    from chat.group_models import GroupChat
    from chat.models import PrivateChatRoom
    from .models import MutedThread
    out = []
    for key in MutedThread.objects.filter(user=user).values_list('key', flat=True):
        kind, _sep, pk = key.partition(':')
        if kind == 'room':
            room = PrivateChatRoom.objects.filter(pk=pk).select_related('user1', 'user2').first()
            if room and user.pk in (room.user1_id, room.user2_id):
                other = room.user2 if room.user1_id == user.pk else room.user1
                out.append({'key': key, 'name': other.username,
                            'url': reverse('chat:private-chat-room') + f'?room_id={room.pk}'})
        elif kind == 'group':
            group = GroupChat.objects.filter(pk=pk, memberships__user=user).first()
            if group:
                out.append({'key': key, 'name': group.name, 'url': group.get_absolute_url()})
    return out


@login_required(login_url='login')
@require_POST
def mute_thread(request):
    """Met en sourdine (ou réactive) une conversation dont on fait partie."""
    from chat.group_models import GroupChatMember
    from chat.models import PrivateChatRoom
    from django.db.models import Q
    from .models import MutedThread
    key = (request.POST.get('thread') or '').strip()
    kind, _sep, pk = key.partition(':')
    if not pk.isdigit():
        return JsonResponse({'error': 'thread'}, status=400)
    if kind == 'room':
        mine = PrivateChatRoom.objects.filter(Q(user1=request.user) | Q(user2=request.user), pk=pk).exists()
    elif kind == 'group':
        mine = GroupChatMember.objects.filter(group_id=pk, user=request.user).exists()
    else:
        mine = False
    if not mine:
        return JsonResponse({'error': 'thread'}, status=404)
    if request.POST.get('on') == '1':
        MutedThread.objects.get_or_create(user=request.user, key=key)
        muted = True
    else:
        MutedThread.objects.filter(user=request.user, key=key).delete()
        muted = False
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest' and request.POST.get('back'):
        from django.shortcuts import redirect
        return redirect('notification:preferences')
    return JsonResponse({'ok': True, 'muted': muted})
