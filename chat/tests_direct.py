"""Bouton « Messages » de l'en-tête : il mène droit au chat, et droit à la conversation
quand une seule attend une réponse."""
from django.test import TestCase
from django.urls import reverse

from account.models import Account
from chat.models import PrivateChatRoom, RoomChatMessage, UnreadChatRoomMessages


def mk(name):
    return Account.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')


class DirectChatTests(TestCase):
    def setUp(self):
        self.me, self.ana, self.bao = mk('moi'), mk('ana'), mk('bao')
        self.client.force_login(self.me)
        self.url = reverse('chat:private-chat-room')

    def talk(self, other, unread):
        room = PrivateChatRoom.objects.create(user1=self.me, user2=other, is_active=True)
        RoomChatMessage.objects.create(room=room, user=other, content='coucou')
        UnreadChatRoomMessages.objects.filter(room=room, user=self.me).delete()
        UnreadChatRoomMessages.objects.create(room=room, user=self.me, count=unread)
        return room

    def test_header_button_is_a_direct_link(self):
        page = self.client.get(reverse('post:post-view'))
        self.assertContains(page, f'href="{self.url}?direct=1"')
        self.assertNotContains(page, 'id="id_chat_notification_dropdown_toggle"\n                 data-toggle')

    def test_single_unread_conversation_opens_at_once(self):
        room = self.talk(self.ana, 2)
        self.talk(self.bao, 0)
        r = self.client.get(self.url + '?direct=1')
        self.assertRedirects(r, f'{self.url}?room_id={room.pk}', fetch_redirect_response=False)

    def test_several_or_no_unread_show_the_list(self):
        self.talk(self.ana, 0)
        self.assertEqual(self.client.get(self.url + '?direct=1').status_code, 200)
        self.talk(self.bao, 1)
        UnreadChatRoomMessages.objects.filter(user=self.me).update(count=3)
        self.assertEqual(self.client.get(self.url + '?direct=1').status_code, 200)

    def test_plain_chat_address_never_redirects(self):
        self.talk(self.ana, 2)
        self.assertEqual(self.client.get(self.url).status_code, 200)
