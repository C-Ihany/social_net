"""
Accusés de lecture (« vu ») et suppression de son propre message (« supprimer pour tout le monde »).
"""
import asyncio
import time

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.test import Client, TransactionTestCase

from account.models import Account
from chat.constants import DELETED_PREVIEW, MSG_TYPE_DELETED, MSG_TYPE_READ
from chat.consumers import ChatConsumer
from chat.models import (MessageReaction, PrivateChatRoom, RoomChatMessage, UnreadChatRoomMessages,
                         mark_room_read, peer_read_at)
from notification.models import Notification


def mk(name):
    return Account.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')


class Base(TransactionTestCase):
    def setUp(self):
        self.a, self.b = mk('awa'), mk('bintou')
        self.room = PrivateChatRoom.objects.create(user1=self.a, user2=self.b, is_active=True)

    def _comm(self, user):
        comm = WebsocketCommunicator(ChatConsumer.as_asgi(), '/chat/%d/' % self.room.id)
        comm.scope['user'] = user
        return comm

    async def _join(self, user):
        comm = self._comm(user)
        await comm.connect()
        await comm.send_json_to({'command': 'join', 'room': str(self.room.id)})
        await self._drain(comm, lambda d: 'join' in d)
        return comm

    async def _drain(self, comm, want, timeout=2):
        """Lit les trames jusqu'à trouver `want(data)` vrai."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data = await comm.receive_json_from(timeout=0.5)
            except Exception:
                continue
            if want(data):
                return data
        self.fail('trame attendue non reçue')

    async def _nothing(self, comm, want, wait=0.4):
        """Vérifie qu'aucune trame `want` n'arrive (on lit ce qui vient jusqu'à `wait` s de silence).
        (receive_nothing, pas un receive avec délai : un délai dépassé arrête le consumer de test.)"""
        while not await comm.receive_nothing(timeout=wait):
            data = await comm.receive_json_from()
            if want(data):
                self.fail('trame inattendue : %r' % (data,))

    async def _history(self, comm, page=1):
        await comm.send_json_to({'command': 'get_room_chat_messages', 'room_id': str(self.room.id),
                                 'page_number': page})
        return (await self._drain(comm, lambda d: 'messages_payload' in d))['messages']


class AccuseDeLectureTests(Base):
    def test_lecture_enregistree_et_diffusee(self):
        async def scenario():
            ca = await self._join(self.a)
            await ca.send_json_to({'command': 'send', 'room': str(self.room.id), 'message': 'salut'})
            sent = await self._drain(ca, lambda d: d.get('msg_type') == 0)
            # Bintou ouvre la conversation et la regarde : son navigateur envoie « read »
            cb = await self._join(self.b)
            await cb.send_json_to({'command': 'read', 'room': str(self.room.id)})
            read = await self._drain(ca, lambda d: d.get('msg_type') == MSG_TYPE_READ)
            self.assertEqual(read['user_id'], self.b.id)
            self.assertGreaterEqual(read['ts'], sent['ts'])
            # Rien de nouveau à lire : un second « read » n'est pas rediffusé
            await cb.send_json_to({'command': 'read', 'room': str(self.room.id)})
            await self._nothing(ca, lambda d: d.get('msg_type') == MSG_TYPE_READ)
            await ca.disconnect(); await cb.disconnect()
        asyncio.run(scenario())
        unread_b = UnreadChatRoomMessages.objects.get(room=self.room, user=self.b)
        self.assertIsNotNone(unread_b.last_read_at)
        self.assertGreaterEqual(unread_b.last_read_at, RoomChatMessage.objects.get().timestamp)
        # (l'expéditrice, elle, n'a rien « lu » : personne ne lui a écrit)
        self.assertIsNone(UnreadChatRoomMessages.objects.get(room=self.room, user=self.a).last_read_at)

    def test_read_sans_conversation_ouverte_est_ignore(self):
        RoomChatMessage.objects.create(user=self.a, room=self.room, content='coucou')

        async def scenario():
            cb = self._comm(self.b)
            await cb.connect()
            await cb.send_json_to({'command': 'read', 'room': str(self.room.id)})
            await asyncio.sleep(0.3)
            await cb.disconnect()
        asyncio.run(scenario())
        self.assertIsNone(peer_read_at(self.room, self.a))

    def test_historique_marque_lu(self):
        # 12 messages d'Awa (2 pages de 10), lus par Bintou ; puis un 13e, pas encore lu ;
        # et un message de Bintou, qui ne porte jamais « read » pour Awa.
        for i in range(12):
            RoomChatMessage.objects.create(user=self.a, room=self.room, content='m%d' % i)
        RoomChatMessage.objects.create(user=self.b, room=self.room, content='réponse')
        self.assertIsNotNone(mark_room_read(self.room, self.b))
        late = RoomChatMessage.objects.create(user=self.a, room=self.room, content='pas encore lu')

        async def scenario():
            ca = await self._join(self.a)
            page1 = await self._history(ca, 1)
            page2 = await self._history(ca, 2)
            await ca.disconnect()
            # Bintou voit les mêmes messages : aucun n'est « lu » de son point de vue (Awa n'a rien lu)
            cb = await self._join(self.b)
            seen_by_b = await self._history(cb, 1)
            await cb.disconnect()
            return page1, page2, seen_by_b
        page1, page2, seen_by_b = asyncio.run(scenario())
        by_id = {m['msg_id']: m for m in page1 + page2}
        self.assertEqual(len(by_id), 14)
        self.assertNotIn('read', by_id[str(late.id)])
        for m in by_id.values():
            if m['user_id'] == str(self.a.id) and m['msg_id'] != str(late.id):
                self.assertTrue(m.get('read'), m)
            if m['user_id'] == str(self.b.id):
                self.assertNotIn('read', m)
        self.assertTrue(any(m.get('read') for m in page2))      # (la pagination aussi)
        self.assertFalse(any(m.get('read') for m in seen_by_b))

    def test_compteur_de_non_lus_intact(self):
        """Le compteur et la notification de la cloche ne dépendent pas des accusés de lecture."""
        chat_ct = ContentType.objects.get_for_model(UnreadChatRoomMessages)

        async def scenario():
            ca = await self._join(self.a)
            await ca.send_json_to({'command': 'send', 'room': str(self.room.id), 'message': 'un'})
            await self._drain(ca, lambda d: d.get('msg_type') == 0)
            await ca.disconnect()
        asyncio.run(scenario())
        unread_b = UnreadChatRoomMessages.objects.get(room=self.room, user=self.b)
        self.assertEqual(unread_b.count, 1)
        self.assertEqual(Notification.objects.filter(target=self.b, content_type=chat_ct).count(), 1)
        mark_room_read(self.room, self.b)       # (l'accusé seul ne touche ni au compteur ni à la cloche)
        unread_b.refresh_from_db()
        self.assertEqual(unread_b.count, 1)
        self.assertEqual(Notification.objects.filter(target=self.b, content_type=chat_ct).count(), 1)


class SuppressionTests(Base):
    def test_suppression_par_l_auteur(self):
        first = RoomChatMessage.objects.create(user=self.a, room=self.room, content='premier')
        msg = RoomChatMessage.objects.create(user=self.a, room=self.room, content='à effacer')
        MessageReaction.objects.create(message=msg, user=self.b, emoji='👍')

        async def scenario():
            ca = await self._join(self.a)
            cb = await self._join(self.b)
            await ca.send_json_to({'command': 'delete', 'msg_id': str(msg.id)})
            for comm in (ca, cb):       # les deux personnes reçoivent l'événement
                gone = await self._drain(comm, lambda d: d.get('msg_type') == MSG_TYPE_DELETED)
                self.assertEqual(gone['msg_id'], str(msg.id))
                self.assertTrue(gone['was_last'])
            # Déjà supprimé : refusé
            await ca.send_json_to({'command': 'delete', 'msg_id': str(msg.id)})
            err = await self._drain(ca, lambda d: 'error' in d)
            self.assertEqual(err['error'], 'DELETE_DENIED')
            history = await self._history(cb)
            await ca.disconnect(); await cb.disconnect()
            return history
        history = asyncio.run(scenario())
        msg.refresh_from_db()
        self.assertIsNotNone(msg.deleted_at)
        self.assertEqual(msg.content, '')
        self.assertEqual(msg.reactions.count(), 0)
        dumped = {m['msg_id']: m for m in history}
        self.assertTrue(dumped[str(msg.id)]['deleted'])
        self.assertEqual(dumped[str(msg.id)]['message'], '')
        self.assertNotIn('reactions', dumped[str(msg.id)])
        self.assertNotIn('deleted', dumped[str(first.id)])
        self.assertEqual(dumped[str(first.id)]['message'], 'premier')

    def test_suppression_par_un_autre_refusee(self):
        msg = RoomChatMessage.objects.create(user=self.a, room=self.room, content='à moi')
        c = mk('chidi')
        other_room = PrivateChatRoom.objects.create(user1=self.a, user2=c, is_active=True)
        elsewhere = RoomChatMessage.objects.create(user=self.a, room=other_room, content='ailleurs')

        async def scenario():
            ca = await self._join(self.a)
            cb = await self._join(self.b)
            # Bintou ne peut pas supprimer le message d'Awa
            await cb.send_json_to({'command': 'delete', 'msg_id': str(msg.id)})
            err = await self._drain(cb, lambda d: 'error' in d)
            self.assertEqual(err['error'], 'DELETE_DENIED')
            await self._nothing(ca, lambda d: d.get('msg_type') == MSG_TYPE_DELETED)
            # Awa ne peut pas supprimer d'ici un message d'une autre conversation, ni n'importe quoi
            for bad in (str(elsewhere.id), 'abc', None):
                await ca.send_json_to({'command': 'delete', 'msg_id': bad})
                err = await self._drain(ca, lambda d: 'error' in d)
                self.assertEqual(err['error'], 'DELETE_DENIED')
            await ca.disconnect(); await cb.disconnect()
            # Sans conversation ouverte : refusé aussi
            lone = self._comm(self.a)
            await lone.connect()
            await lone.send_json_to({'command': 'delete', 'msg_id': str(msg.id)})
            err = await self._drain(lone, lambda d: 'error' in d)
            self.assertEqual(err['error'], 'ROOM_ACCESS_DENIED')
            await lone.disconnect()
        asyncio.run(scenario())
        for m in (msg, elsewhere):
            m.refresh_from_db()
            self.assertIsNone(m.deleted_at)
        self.assertEqual(msg.content, 'à moi')

    def test_fichier_retire_du_stockage(self):
        msg = RoomChatMessage.objects.create(user=self.a, room=self.room, file_type='document',
                                             file=ContentFile(b'secret', name='note_test_suppr.txt'))
        storage, name = msg.file.storage, msg.file.name
        self.addCleanup(lambda: storage.exists(name) and storage.delete(name))
        self.assertTrue(storage.exists(name))
        c = Client(HTTP_HOST='127.0.0.1'); c.force_login(self.b)
        self.assertEqual(c.get('/chat/fichier/%d/' % msg.id).status_code, 200)

        async def scenario():
            ca = await self._join(self.a)
            await ca.send_json_to({'command': 'delete', 'msg_id': str(msg.id)})
            await self._drain(ca, lambda d: d.get('msg_type') == MSG_TYPE_DELETED)
            history = await self._history(ca)
            await ca.disconnect()
            return history
        history = asyncio.run(scenario())
        self.assertFalse(storage.exists(name))
        msg.refresh_from_db()
        self.assertFalse(msg.file)
        self.assertEqual(c.get('/chat/fichier/%d/' % msg.id).status_code, 404)
        self.assertEqual(history[0]['msg_type'], 0)         # (plus une bulle de fichier)
        self.assertTrue(history[0]['deleted'])
        self.assertNotIn('file_url', history[0])

    def test_message_chiffre_supprime(self):
        """Conversation secrète : le serveur ne connaît que le chiffré, il l'efface."""
        self.room.encrypted = True
        self.room.save(update_fields=['encrypted'])
        msg = RoomChatMessage.objects.create(user=self.a, room=self.room, encrypted=True,
                                             content='{"algorithm":"m.megolm.v1.aes-sha2","ciphertext":"AAAA"}')

        async def scenario():
            ca = await self._join(self.a)
            await ca.send_json_to({'command': 'delete', 'msg_id': str(msg.id)})
            await self._drain(ca, lambda d: d.get('msg_type') == MSG_TYPE_DELETED)
            history = await self._history(ca)
            await ca.disconnect()
            return history
        history = asyncio.run(scenario())
        msg.refresh_from_db()
        self.assertEqual(msg.content, '')
        self.assertEqual(msg.preview, DELETED_PREVIEW)
        self.assertTrue(history[0]['deleted'])
        self.assertFalse(history[0]['encrypted'])       # (rien à déchiffrer)

    def test_apercu_de_la_liste(self):
        RoomChatMessage.objects.create(user=self.a, room=self.room, content='bonjour Bintou')
        msg = RoomChatMessage.objects.create(user=self.a, room=self.room, content='texte à ne plus montrer')
        c = Client(HTTP_HOST='127.0.0.1'); c.force_login(self.b)
        entry = c.get('/chat/').context['m_and_f'][0]
        self.assertEqual(entry['message'], 'texte à ne plus montrer')
        self.assertTrue(msg.delete_for_everyone())
        r = c.get('/chat/')
        self.assertEqual(r.context['m_and_f'][0]['message'], 'Message supprimé')
        self.assertNotContains(r, 'texte à ne plus montrer')
        self.assertContains(r, '<div class="friend-preview">Message supprimé</div>', html=True)

    def test_apercu_non_lu_et_cloche_remplaces(self):
        """Le destinataire n'a pas encore ouvert la conversation : son aperçu et sa notification
        ne montrent plus le texte supprimé ; son compteur ne bouge pas."""
        chat_ct = ContentType.objects.get_for_model(UnreadChatRoomMessages)

        async def scenario():
            ca = await self._join(self.a)
            await ca.send_json_to({'command': 'send', 'room': str(self.room.id), 'message': 'oups, mauvais contact'})
            sent = await self._drain(ca, lambda d: d.get('msg_type') == 0)
            notif = await database_sync_to_async(
                lambda: Notification.objects.get(target=self.b, content_type=chat_ct).verb)()
            self.assertEqual(notif, 'oups, mauvais contact')
            await ca.send_json_to({'command': 'delete', 'msg_id': str(sent['msg_id'])})
            await self._drain(ca, lambda d: d.get('msg_type') == MSG_TYPE_DELETED)
            await ca.disconnect()
        asyncio.run(scenario())
        unread_b = UnreadChatRoomMessages.objects.get(room=self.room, user=self.b)
        self.assertEqual(unread_b.count, 1)
        self.assertEqual(unread_b.most_recent_message, DELETED_PREVIEW)
        self.assertEqual(Notification.objects.get(target=self.b, content_type=chat_ct).verb, DELETED_PREVIEW)

    def test_plus_de_reponse_ni_de_reaction_sur_un_message_supprime(self):
        msg = RoomChatMessage.objects.create(user=self.a, room=self.room, content='x')
        quoting = RoomChatMessage.objects.create(user=self.b, room=self.room, content='je cite', reply_to=msg)
        msg.delete_for_everyone()

        async def scenario():
            cb = await self._join(self.b)
            await cb.send_json_to({'command': 'react', 'msg_id': str(msg.id), 'emoji': '👍'})
            await cb.send_json_to({'command': 'send', 'room': str(self.room.id), 'message': 'réponse',
                                   'reply_to_id': str(msg.id)})
            sent = await self._drain(cb, lambda d: d.get('msg_type') == 0)
            self.assertIsNone(sent['reply_to_id'])
            history = await self._history(cb)
            await cb.disconnect()
            return history
        history = asyncio.run(scenario())
        self.assertEqual(MessageReaction.objects.filter(message=msg).count(), 0)
        cited = {m['msg_id']: m for m in history}[str(quoting.id)]
        self.assertTrue(cited['reply_to_deleted'])
        self.assertEqual(cited['reply_to_content'], DELETED_PREVIEW)
