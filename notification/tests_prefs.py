from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from account.models import Account
from chat.models import PrivateChatRoom
from notification.models import MutedThread, NotificationPrefs, PushSubscription, push_category


@override_settings(PUSH_ASYNC=False, VAPID_PUBLIC_KEY='k', VAPID_PRIVATE_KEY='k')
class PrefsTests(TestCase):
    def setUp(self):
        self.me = Account.objects.create_user(email='np1@test.mg', username='np1', password='x12345678')
        self.other = Account.objects.create_user(email='np2@test.mg', username='np2', password='x12345678')
        self.room = PrivateChatRoom.objects.create(user1=self.me, user2=self.other)
        self.client.force_login(self.me)

    def _sent(self, **kw):
        with mock.patch.object(PushSubscription, '_deliver') as deliver:
            PushSubscription.send_notification(self.me, 't', 'b', **kw)
        return deliver.called

    def test_categories(self):
        self.assertEqual(push_category({'url': '/chat/?room_id=7'}), ('messages', 'room:7'))
        self.assertEqual(push_category({'url': 'https://vazimba.io/chat/?room_id=7'}), ('messages', 'room:7'))
        self.assertEqual(push_category({'url': '/chat/groupe/4/'}), ('messages', 'group:4'))
        self.assertEqual(push_category({'url': '/chat/groupe/4/', 'kind': 'call'}), (None, None))
        self.assertEqual(push_category({'url': '/chat/rdv/3/'}), (None, None))
        self.assertEqual(push_category({'url': '/bazar/boutiques/commande/3/'}), (None, None))
        self.assertEqual(push_category({'url': '/feed/', 'kind': 'digest'}), ('digest', None))
        self.assertEqual(push_category({'type': 'incoming_call', 'url': '/chat/'}), (None, None))

    def test_category_off_blocks_push_but_not_orders(self):
        self.assertTrue(self._sent(url='/feed/post/3/'))
        self.client.post(reverse('notification:preferences'), {'messages': 'on', 'groups': 'on', 'lives': 'on', 'digest': 'on'})
        self.assertFalse(NotificationPrefs.objects.get(user=self.me).activity)
        self.assertFalse(self._sent(url='/feed/post/3/'))
        self.assertTrue(self._sent(url='/chat/?room_id=%d' % self.room.pk))
        self.assertTrue(self._sent(url='/resto/commandes/'))

    def test_mute_thread(self):
        url = '/chat/?room_id=%d' % self.room.pk
        key = 'room:%d' % self.room.pk
        r = self.client.post(reverse('notification:mute'), {'thread': key, 'on': '1'})
        self.assertTrue(r.json()['muted'])
        self.assertFalse(self._sent(url=url))
        self.assertIn('np2', self.client.get(reverse('notification:preferences')).content.decode())
        self.client.post(reverse('notification:mute'), {'thread': key, 'on': '0'})
        self.assertTrue(self._sent(url=url))
        # Une conversation qui n'est pas la sienne
        stranger = Account.objects.create_user(email='np3@test.mg', username='np3', password='x12345678')
        room = PrivateChatRoom.objects.create(user1=self.other, user2=stranger)
        self.assertEqual(self.client.post(reverse('notification:mute'), {'thread': 'room:%d' % room.pk, 'on': '1'}).status_code, 404)
        self.assertFalse(MutedThread.objects.exists())
