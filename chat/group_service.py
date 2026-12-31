"""Conversations de groupe : ce que partagent les vues (HTTP) et la connexion temps réel."""
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

from chat.group_models import (GroupChat, GroupChatMember, GroupChatMessage, GroupCallParticipant,
                               MAX_MEMBERS, bump_unread)

logger = logging.getLogger(__name__)


def _group_send(name, event):
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        async_to_sync(layer.group_send)(name, event)
    except Exception:
        logger.debug('groupe : diffusion %s ignorée', event.get('type'), exc_info=True)


def broadcast(group, payload):
    """Envoie `payload` aux navigateurs qui ont la conversation ouverte."""
    _group_send(group.channel_group, {'type': 'group.event', 'payload': payload})


def refresh_badges(user_ids):
    """Fait recalculer la pastille « Messages » de ces personnes, où qu'elles soient sur le site."""
    for uid in user_ids:
        _group_send(f'user_{uid}', {'type': 'notif.counts'})


def announce(group, msg, push=True):
    """Diffuse un message tout juste enregistré et le compte comme non lu chez les absents."""
    broadcast(group, {'event': 'message', 'message': msg.as_dict()})
    if msg.kind == GroupChatMessage.SYSTEM:
        return
    away = bump_unread(group, msg.user_id)
    refresh_badges(away)
    if push and away:
        _push(group, away, msg)


def _push(group, user_ids, msg):
    try:
        from notification.models import PushSubscription
        sender = msg.user.username if msg.user else ''
        body = f'{sender} : {msg.preview}'[:160]
        for uid in user_ids:
            PushSubscription.send_notification(user=uid, title=group.name, body=body,
                                               url=group.get_absolute_url())
    except Exception:
        logger.exception('groupe : notification push')


def system(group, code, actor=None, target=None, extra=''):
    msg = group.add_system(code, actor, target, extra)
    broadcast(group, {'event': 'message', 'message': msg.as_dict()})
    return msg


def friends_of(user):
    """Les amis de `user` (les seules personnes qu'il peut inviter), sans les comptes bloqués."""
    from account.models import UserBlock
    from friend.models import FriendList
    try:
        friends = FriendList.objects.get(user=user).friends.filter(is_active=True)
    except FriendList.DoesNotExist:
        return []
    hidden = UserBlock.hidden_user_ids(user)
    return [f for f in friends.order_by('username') if f.pk not in hidden]


@transaction.atomic
def create_group(creator, name, members, image=None):
    group = GroupChat.objects.create(name=name, creator=creator, image=image or None)
    GroupChatMember.objects.create(group=group, user=creator, is_admin=True)
    for m in members[:MAX_MEMBERS - 1]:
        GroupChatMember.objects.get_or_create(group=group, user=m)
    group.add_system('created', creator)
    return group


def members_changed(group):
    broadcast(group, {'event': 'members'})


def remove_member(group, user):
    """Retire `user` du groupe (départ ou exclusion). S'il n'y a plus personne, le groupe est
    supprimé ; s'il n'y a plus d'administrateur, le plus ancien membre le devient.
    Renvoie False si le groupe a été supprimé."""
    GroupChatMember.objects.filter(group=group, user=user).delete()
    GroupCallParticipant.objects.filter(group=group, user=user).delete()
    rest = group.memberships.order_by('joined_at', 'pk')
    if not rest.exists():
        for m in group.messages.exclude(file='').exclude(file__isnull=True):
            try:
                m.file.storage.delete(m.file.name)
            except Exception:
                pass
        group.delete()
        return False
    if not rest.filter(is_admin=True).exists():
        first = rest.first()
        first.is_admin = True
        first.save(update_fields=['is_admin'])
    return True


def call_participants(group):
    """Qui est dans l'appel vocal du groupe, dans l'ordre d'arrivée."""
    out = []
    for p in group.call_participants.select_related('user').order_by('joined_at', 'pk'):
        try:
            image = p.user.profile_image.url if p.user.profile_image else ''
        except ValueError:
            image = ''
        out.append({'user_id': p.user_id, 'username': p.user.username, 'image': image})
    return out


def ring(group, caller):
    """Fait sonner l'appel de groupe chez les autres membres : bandeau sur le site s'ils y sont,
    notification push sinon."""
    try:
        image = caller.profile_image.url if caller.profile_image else ''
    except ValueError:
        image = ''
    url = group.get_absolute_url() + '?appel=1'
    others = [uid for uid in group.member_ids() if uid != caller.pk]
    for uid in others:
        _group_send(f'user_{uid}', {
            'type': 'group.call', 'group_id': group.pk, 'group_name': group.name,
            'caller': caller.username, 'image': group.image_url or image, 'url': url,
        })
    try:
        from notification.models import PushSubscription
        for uid in others:
            PushSubscription.send_notification(
                user=uid, title=f'📞 {group.name}',
                body=f'{caller.username} : appel vocal de groupe', url=url, kind='call')
    except Exception:
        logger.exception('groupe : notification push de l\'appel')
