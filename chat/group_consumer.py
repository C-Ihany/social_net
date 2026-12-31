"""
Conversation de groupe en temps réel : messages, et signalisation de l'appel vocal à plusieurs.

L'appel est « en maille » : chaque appareil ouvre une connexion WebRTC directe avec chacun des
autres. Le serveur ne transporte aucun son : il tient la liste des participants et fait suivre
les messages de mise en relation (offre, réponse, candidats) de l'un à l'autre.
"""
import json
import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.db.models import F

from chat import group_service as service
from chat.group_models import (GroupChat, GroupChatMember, GroupChatMessage, GroupCallParticipant,
                               MAX_MEMBERS, mark_group_read)

logger = logging.getLogger(__name__)

MAX_TEXT = 4000
MAX_SIGNAL = 20000


class GroupChatConsumer(AsyncJsonWebsocketConsumer):

    async def connect(self):
        self.group = None
        self.in_call = False
        user = self.scope['user']
        try:
            group_id = int(self.scope['url_route']['kwargs']['group_id'])
        except (KeyError, TypeError, ValueError):
            await self.close()
            return
        group = await self._enter(user, group_id) if user.is_authenticated else None
        if group is None:
            await self.close()
            return
        self.group = group
        await self.channel_layer.group_add(group.channel_group, self.channel_name)
        await self.accept()
        await self.send_json({'event': 'hello', 'call': await self._participants()})

    async def disconnect(self, code):
        if self.group is None:
            return
        try:
            await self.channel_layer.group_discard(self.group.channel_group, self.channel_name)
        except Exception:
            pass
        if self.in_call:
            await self._call_leave()
        await self._exit()

    async def receive_json(self, content):
        if self.group is None:
            return
        command = content.get('command')
        try:
            if command == 'send':
                await self._send_text(content)
            elif command == 'delete':
                await self._delete(content.get('id'))
            elif command == 'edit':
                await self._edit(content.get('id'), content.get('message'))
            elif command == 'typing':
                await self.channel_layer.group_send(self.group.channel_group, {
                    'type': 'group.event',
                    'payload': {'event': 'typing', 'user_id': self.scope['user'].pk,
                                'username': self.scope['user'].username}})
            elif command == 'read':
                await self._read()
            elif command == 'call_join':
                await self._call_join()
            elif command == 'call_leave':
                await self._call_leave()
            elif command == 'call_signal':
                await self._call_signal(content)
            elif command == 'call_mute':
                if self.in_call:
                    await self.channel_layer.group_send(self.group.channel_group, {
                        'type': 'group.event',
                        'payload': {'event': 'call_mute', 'user_id': self.scope['user'].pk,
                                    'muted': bool(content.get('muted'))}})
        except Exception:
            logger.exception('groupe : commande %s', command)
            await self.send_json({'event': 'error', 'command': command})

    # ── Événements du channel layer ───────────────────────────────────────────
    async def group_event(self, event):
        payload = event['payload']
        me = self.scope['user'].pk
        if payload.get('event') == 'typing' and payload.get('user_id') == me:
            return
        await self.send_json(payload)
        if payload.get('event') == 'removed' and payload.get('user_id') == me:
            self.in_call = False
            await self.close()
        elif payload.get('event') == 'call_replaced':
            self.in_call = False

    # ── Messages ──────────────────────────────────────────────────────────────
    async def _send_text(self, content):
        text = str(content.get('message') or '')[:MAX_TEXT]
        if not text.strip():
            return
        ok = await self._post(text, content.get('reply_to'))
        if not ok:
            await self.send_json({'event': 'removed', 'user_id': self.scope['user'].pk})
            await self.close()

    @database_sync_to_async
    def _post(self, text, reply_to):
        user, group = self.scope['user'], self.group
        if not group.has_member(user):
            return False
        reply = None
        if reply_to and str(reply_to).isdigit():
            reply = GroupChatMessage.objects.filter(pk=int(reply_to), group=group).first()
        msg = GroupChatMessage.objects.create(group=group, user=user, content=text, reply_to=reply)
        service.announce(group, msg)
        return True

    @database_sync_to_async
    def _edit(self, msg_id, text):
        """Corriger son propre message : texte seul, pas supprimé, dans les 24 h."""
        from datetime import timedelta
        from django.utils import timezone
        text = (text or '').strip()
        if not str(msg_id or '').isdigit() or not text or len(text) > 5000:
            return
        msg = GroupChatMessage.objects.filter(
            pk=int(msg_id), group=self.group, user=self.scope['user'], kind=GroupChatMessage.TEXT,
            deleted_at__isnull=True, file='',
            timestamp__gte=timezone.now() - timedelta(hours=GroupChatMessage.EDIT_HOURS)).first()
        if not msg or not msg.content:
            return
        msg.content = text
        msg.edited_at = timezone.now()
        msg.save(update_fields=['content', 'edited_at'])
        service.broadcast(self.group, {'event': 'edited', 'id': msg.pk, 'content': text})

    @database_sync_to_async
    def _delete(self, msg_id):
        if not str(msg_id or '').isdigit():
            return
        msg = GroupChatMessage.objects.filter(pk=int(msg_id), group=self.group,
                                              user=self.scope['user'], kind=GroupChatMessage.TEXT).first()
        if msg and msg.delete_for_everyone():
            service.broadcast(self.group, {'event': 'deleted', 'id': msg.pk})

    @database_sync_to_async
    def _read(self):
        if mark_group_read(self.group, self.scope['user']):
            service.refresh_badges([self.scope['user'].pk])

    # ── Présence dans la conversation ─────────────────────────────────────────
    @database_sync_to_async
    def _enter(self, user, group_id):
        member = GroupChatMember.objects.select_related('group').filter(group_id=group_id, user=user).first()
        if member is None:
            return None
        GroupChatMember.objects.filter(pk=member.pk).update(connections=F('connections') + 1)
        if mark_group_read(member.group, user):
            service.refresh_badges([user.pk])
        return member.group

    @database_sync_to_async
    def _exit(self):
        GroupChatMember.objects.filter(group=self.group, user=self.scope['user'],
                                       connections__gt=0).update(connections=F('connections') - 1)

    # ── Appel vocal de groupe ─────────────────────────────────────────────────
    @database_sync_to_async
    def _participants(self):
        return service.call_participants(self.group)

    @database_sync_to_async
    def _join_db(self):
        """Inscrit cette connexion dans l'appel. Renvoie (les autres participants, l'ancienne
        connexion de la même personne s'il y en avait une, vrai si l'appel vient de commencer),
        ou None si la personne n'est plus membre ou que l'appel est complet."""
        user, group = self.scope['user'], self.group
        if not group.has_member(user):
            return None
        others = [p for p in service.call_participants(group) if p['user_id'] != user.pk]
        if len(others) >= MAX_MEMBERS - 1:
            return None
        mine = GroupCallParticipant.objects.filter(group=group, user=user).first()
        old_channel = None
        if mine is not None:
            if mine.channel_name != self.channel_name:
                old_channel = mine.channel_name
                mine.channel_name = self.channel_name
                mine.save(update_fields=['channel_name'])
        else:
            GroupCallParticipant.objects.create(group=group, user=user, channel_name=self.channel_name)
        started = not others and mine is None
        if started:
            service.system(group, 'call_started', user)
            service.ring(group, user)
        return others, old_channel, started

    async def _call_join(self):
        result = await self._join_db()
        if result is None:
            await self.send_json({'event': 'call_refused'})
            return
        others, old_channel, _started = result
        self.in_call = True
        if old_channel:
            # La même personne avait rejoint depuis un autre appareil : celui-ci prend le relais.
            await self.channel_layer.send(old_channel, {'type': 'group.event',
                                                        'payload': {'event': 'call_replaced'}})
            await self.channel_layer.group_send(self.group.channel_group, {
                'type': 'group.event', 'payload': {'event': 'call_left', 'user_id': self.scope['user'].pk}})
        await self.send_json({'event': 'call_joined', 'peers': others})
        await self._announce_call()

    @database_sync_to_async
    def _leave_db(self):
        """Retire cette connexion de l'appel. Renvoie vrai si elle y était."""
        group = self.group
        n, _ = GroupCallParticipant.objects.filter(group=group, user=self.scope['user'],
                                                   channel_name=self.channel_name).delete()
        if n and not GroupCallParticipant.objects.filter(group=group).exists() \
                and GroupChat.objects.filter(pk=group.pk).exists():
            service.system(group, 'call_ended')
        return bool(n)

    async def _call_leave(self):
        was_in = self.in_call
        self.in_call = False
        if not was_in:
            return
        if await self._leave_db():
            await self.channel_layer.group_send(self.group.channel_group, {
                'type': 'group.event', 'payload': {'event': 'call_left', 'user_id': self.scope['user'].pk}})
            await self._announce_call()

    async def _announce_call(self):
        await self.channel_layer.group_send(self.group.channel_group, {
            'type': 'group.event',
            'payload': {'event': 'call_state', 'participants': await self._participants()}})

    @database_sync_to_async
    def _peer_channel(self, user_id):
        return (GroupCallParticipant.objects.filter(group=self.group, user_id=user_id)
                .values_list('channel_name', flat=True).first())

    async def _call_signal(self, content):
        if not self.in_call:
            return
        to, data = content.get('to'), content.get('data')
        if not str(to or '').isdigit() or not isinstance(data, dict) or len(json.dumps(data)) > MAX_SIGNAL:
            return
        channel = await self._peer_channel(int(to))
        if channel:
            await self.channel_layer.send(channel, {'type': 'group.event', 'payload': {
                'event': 'call_signal', 'from': self.scope['user'].pk, 'data': data}})
