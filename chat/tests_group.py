"""
Conversations de groupe : création, accès réservé aux membres, non-lus, départ et exclusion,
messages en temps réel et signalisation de l'appel vocal à plusieurs.
"""
import asyncio
import time

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from account.models import Account
from chat import group_service as service
from chat.group_consumer import GroupChatConsumer
from chat.group_models import (GroupCallParticipant, GroupChat, GroupChatMember, GroupChatMessage,
                               MAX_MEMBERS, unread_group_count)
from friend.models import FriendList


def mk(name):
    return Account.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')


def befriend(a, b):
    FriendList.objects.get_or_create(user=a)[0].friends.add(b)
    FriendList.objects.get_or_create(user=b)[0].friends.add(a)


class GroupViewsTests(TestCase):
    def setUp(self):
        cache.clear()           # (limite de fréquence des vues : on repart de zéro à chaque test)
        self.a, self.b, self.c, self.x = mk('awa'), mk('bintou'), mk('chen'), mk('xavier')
        befriend(self.a, self.b)
        befriend(self.a, self.c)
        self.ca, self.cb, self.cx = Client(), Client(), Client()
        self.ca.force_login(self.a)
        self.cb.force_login(self.b)
        self.cx.force_login(self.x)

    def _create(self, members=None, name='Famille'):
        members = [self.b.pk, self.c.pk] if members is None else members
        return self.ca.post(reverse('chat:group-new'), {'name': name, 'members': members})

    def test_create_with_friends_only(self):
        r = self._create(members=[self.b.pk, self.x.pk])       # xavier n'est pas un ami : ignoré
        group = GroupChat.objects.get()
        self.assertRedirects(r, group.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(set(group.member_ids()), {self.a.pk, self.b.pk})
        self.assertTrue(GroupChatMember.objects.get(group=group, user=self.a).is_admin)
        self.assertFalse(GroupChatMember.objects.get(group=group, user=self.b).is_admin)

    def test_create_needs_name_and_member(self):
        self._create(name='   ')
        self._create(members=[])
        self._create(members=[self.x.pk])
        self.assertEqual(GroupChat.objects.count(), 0)

    def test_pages_are_for_members_only(self):
        self._create()
        group = GroupChat.objects.get()
        for name in ('chat:group-room', 'chat:group-messages'):
            self.assertEqual(self.cb.get(reverse(name, args=[group.pk])).status_code, 200)
            self.assertEqual(self.cx.get(reverse(name, args=[group.pk])).status_code, 404)
        self.assertEqual(Client().get(reverse('chat:group-room', args=[group.pk])).status_code, 302)
        f = SimpleUploadedFile('a.txt', b'bonjour', content_type='text/plain')
        self.assertEqual(self.cx.post(reverse('chat:group-upload', args=[group.pk]), {'file': f}).status_code, 404)

    def test_group_listed_in_messages(self):
        self._create()
        r = self.cb.get(reverse('chat:private-chat-room'))
        self.assertContains(r, 'Famille')
        self.assertNotContains(self.cx.get(reverse('chat:private-chat-room')), 'Famille')

    def test_upload_and_file_access(self):
        self._create()
        group = GroupChat.objects.get()
        bad = SimpleUploadedFile('x.html', b'<script>1</script>', content_type='text/html')
        self.assertEqual(self.ca.post(reverse('chat:group-upload', args=[group.pk]), {'file': bad}).status_code, 400)
        f = SimpleUploadedFile('note.txt', b'bonjour', content_type='text/plain')
        r = self.ca.post(reverse('chat:group-upload', args=[group.pk]), {'file': f})
        self.assertEqual(r.status_code, 200)
        msg = GroupChatMessage.objects.get(pk=r.json()['id'])
        self.addCleanup(lambda: msg.file.storage.delete(msg.file.name))
        self.assertEqual(msg.file_type, 'document')
        url = reverse('chat:group-file', args=[msg.pk])
        self.assertEqual(self.cb.get(url).status_code, 200)
        self.assertEqual(self.cx.get(url).status_code, 404)

    def test_unread_counts_and_reset(self):
        self._create()
        group = GroupChat.objects.get()
        msg = GroupChatMessage.objects.create(group=group, user=self.a, content='coucou')
        service.announce(group, msg, push=False)
        self.assertEqual(GroupChatMember.objects.get(group=group, user=self.b).unread, 1)
        self.assertEqual(GroupChatMember.objects.get(group=group, user=self.a).unread, 0)
        self.assertEqual(unread_group_count(self.b), 1)
        from notification.views import _badge_counts
        self.assertEqual(_badge_counts(self.b)['chat'], 1)
        self.cb.get(reverse('chat:group-room', args=[group.pk]))
        self.assertEqual(unread_group_count(self.b), 0)

    def test_history_pagination(self):
        self._create()
        group = GroupChat.objects.get()
        for i in range(35):
            GroupChatMessage.objects.create(group=group, user=self.a, content=f'm{i}')
        url = reverse('chat:group-messages', args=[group.pk])
        first = self.cb.get(url).json()
        self.assertEqual(len(first['messages']), 30)
        self.assertTrue(first['more'])
        rest = self.cb.get(url, {'before': first['messages'][-1]['id']}).json()
        self.assertFalse(rest['more'])
        self.assertEqual(len(first['messages']) + len(rest['messages']), 36)      # 35 + « a créé le groupe »

    def test_only_admin_removes_and_renames(self):
        self._create()
        group = GroupChat.objects.get()
        self.cb.post(reverse('chat:group-remove-member', args=[group.pk, self.c.pk]))
        self.cb.post(reverse('chat:group-update', args=[group.pk]), {'name': 'Pirates'})
        group.refresh_from_db()
        self.assertEqual(group.name, 'Famille')
        self.assertTrue(group.has_member(self.c))
        self.ca.post(reverse('chat:group-remove-member', args=[group.pk, self.c.pk]))
        self.ca.post(reverse('chat:group-update', args=[group.pk]), {'name': 'Tribu'})
        group.refresh_from_db()
        self.assertEqual(group.name, 'Tribu')
        self.assertFalse(group.has_member(self.c))

    def test_member_adds_own_friends_up_to_limit(self):
        self._create(members=[self.b.pk])
        group = GroupChat.objects.get()
        befriend(self.b, self.x)
        self.cb.post(reverse('chat:group-add-members', args=[group.pk]), {'members': [self.x.pk]})
        self.assertTrue(group.has_member(self.x))
        extra = [mk(f'ami{i}') for i in range(MAX_MEMBERS)]
        for e in extra:
            befriend(self.a, e)
        self.ca.post(reverse('chat:group-add-members', args=[group.pk]), {'members': [e.pk for e in extra]})
        self.assertEqual(group.memberships.count(), 3)          # refusé en bloc : trop de monde
        self.ca.post(reverse('chat:group-add-members', args=[group.pk]),
                     {'members': [e.pk for e in extra[:MAX_MEMBERS - 3]]})
        self.assertEqual(group.memberships.count(), MAX_MEMBERS)

    def test_leave_hands_over_admin_then_deletes(self):
        self._create(members=[self.b.pk])
        group = GroupChat.objects.get()
        self.ca.post(reverse('chat:group-leave', args=[group.pk]))
        self.assertTrue(GroupChatMember.objects.get(group=group, user=self.b).is_admin)
        self.assertEqual(self.ca.get(reverse('chat:group-room', args=[group.pk])).status_code, 404)
        self.cb.post(reverse('chat:group-leave', args=[group.pk]))
        self.assertFalse(GroupChat.objects.exists())


class GroupRealtimeTests(TransactionTestCase):
    def setUp(self):
        self.a, self.b, self.c, self.x = mk('awa'), mk('bintou'), mk('chen'), mk('xavier')
        self.group = service.create_group(self.a, 'Famille', [self.b, self.c])

    def _comm(self, user):
        comm = WebsocketCommunicator(GroupChatConsumer.as_asgi(), f'/chat-groupe/{self.group.pk}/')
        comm.scope['user'] = user
        comm.scope['url_route'] = {'kwargs': {'group_id': self.group.pk}}
        return comm

    async def _open(self, user):
        comm = self._comm(user)
        ok, _ = await comm.connect()
        self.assertTrue(ok)
        await self._until(comm, 'hello')
        return comm

    async def _until(self, comm, event, timeout=3):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data = await comm.receive_json_from(timeout=max(0.05, end - time.monotonic()))
            except asyncio.TimeoutError:
                break
            if data.get('event') == event:
                return data
        self.fail(f'événement {event} non reçu')

    async def test_stranger_is_refused(self):
        ok, _ = await self._comm(self.x).connect()
        self.assertFalse(ok)

    async def test_message_reaches_open_pages_and_counts_unread_for_the_others(self):
        ca, cb = await self._open(self.a), await self._open(self.b)
        await ca.send_json_to({'command': 'send', 'message': 'Bonjour\n\n  tous'})
        got = await self._until(cb, 'message')
        self.assertEqual(got['message']['content'], 'Bonjour\n\n  tous')
        self.assertEqual(got['message']['username'], 'awa')
        unread = await database_sync_to_async(
            lambda: dict(GroupChatMember.objects.filter(group=self.group).values_list('user__username', 'unread')))()
        self.assertEqual(unread, {'awa': 0, 'bintou': 0, 'chen': 1})      # chen n'a pas la page ouverte
        await ca.disconnect()
        await cb.disconnect()
        left = await database_sync_to_async(
            lambda: list(GroupChatMember.objects.filter(group=self.group).values_list('connections', flat=True)))()
        self.assertEqual(left, [0, 0, 0])

    async def test_delete_own_message_only(self):
        ca, cb = await self._open(self.a), await self._open(self.b)
        await ca.send_json_to({'command': 'send', 'message': 'oups'})
        msg_id = (await self._until(cb, 'message'))['message']['id']
        await cb.send_json_to({'command': 'delete', 'id': msg_id})          # pas le sien : sans effet
        await ca.send_json_to({'command': 'delete', 'id': msg_id})
        self.assertEqual((await self._until(cb, 'deleted'))['id'], msg_id)
        msg = await database_sync_to_async(GroupChatMessage.objects.get)(pk=msg_id)
        self.assertTrue(msg.deleted_at)
        self.assertEqual(msg.content, '')
        await ca.disconnect()
        await cb.disconnect()

    async def test_edit_own_message_only(self):
        ca = await self._open(self.a)
        cb = await self._open(self.b)
        await ca.send_json_to({'command': 'send', 'message': 'bonjour a tous'})
        msg = (await self._until(ca, 'message'))['message']
        await cb.send_json_to({'command': 'edit', 'id': msg['id'], 'message': 'pirate'})
        await ca.send_json_to({'command': 'edit', 'id': msg['id'], 'message': 'bonjour à tous'})
        got = await self._until(cb, 'edited')
        self.assertEqual(got['content'], 'bonjour à tous')
        stored = await database_sync_to_async(GroupChatMessage.objects.get)(pk=msg['id'])
        self.assertEqual(stored.content, 'bonjour à tous')
        self.assertTrue(stored.edited_at)
        await ca.disconnect(); await cb.disconnect()

    async def test_voice_call_join_signal_leave(self):
        ca, cb = await self._open(self.a), await self._open(self.b)
        await ca.send_json_to({'command': 'call_join'})
        self.assertEqual((await self._until(ca, 'call_joined'))['peers'], [])
        state = await self._until(cb, 'call_state')
        self.assertEqual([p['username'] for p in state['participants']], ['awa'])
        # bintou arrive : elle reçoit la liste de ceux qui sont là, et leur propose la connexion
        await cb.send_json_to({'command': 'call_join'})
        self.assertEqual([p['username'] for p in (await self._until(cb, 'call_joined'))['peers']], ['awa'])
        await cb.send_json_to({'command': 'call_signal', 'to': self.a.pk, 'data': {'type': 'offer', 'sdp': {'x': 1}}})
        sig = await self._until(ca, 'call_signal')
        self.assertEqual(sig['from'], self.b.pk)
        self.assertEqual(sig['data']['type'], 'offer')
        # quelqu'un qui n'est pas dans l'appel ne peut rien y envoyer
        cc = await self._open(self.c)
        await cc.send_json_to({'command': 'call_signal', 'to': self.a.pk, 'data': {'type': 'offer'}})
        # bintou coupe la page : elle sort de l'appel
        await cb.disconnect()
        self.assertEqual((await self._until(ca, 'call_left'))['user_id'], self.b.pk)
        await ca.send_json_to({'command': 'call_leave'})
        for _ in range(6):                      # (chen voit aussi passer le départ de bintou)
            if not (await self._until(cc, 'call_state'))['participants']:
                break
        count = await database_sync_to_async(GroupCallParticipant.objects.count)()
        self.assertEqual(count, 0)
        codes = await database_sync_to_async(lambda: [m.content.split('|')[0] for m in GroupChatMessage.objects.filter(
            group=self.group, kind='system').order_by('pk')])()
        self.assertEqual(codes, ['created', 'call_started', 'call_ended'])
        await ca.disconnect()
        await cc.disconnect()

    async def test_removed_member_is_disconnected(self):
        cb = await self._open(self.b)
        await database_sync_to_async(service.remove_member)(self.group, self.b)
        await database_sync_to_async(service.broadcast)(self.group, {'event': 'removed', 'user_id': self.b.pk})
        await self._until(cb, 'removed')
        out = await cb.receive_output(timeout=2)
        self.assertEqual(out['type'], 'websocket.close')
