"""Corriger son propre message dans une conversation privée."""
import asyncio
import datetime

from channels.db import database_sync_to_async
from django.utils import timezone

from chat.models import RoomChatMessage
from chat.tests_lu_suppression import Base


class ModifierMessageTests(Base):
    def test_edit_own_message_broadcast_and_marked(self):
        async def scenario():
            ca = await self._join(self.a)
            cb = await self._join(self.b)
            await ca.send_json_to({'command': 'send', 'room': str(self.room.id), 'message': 'salu'})
            sent = await self._drain(ca, lambda d: d.get('msg_type') == 0)
            await ca.send_json_to({'command': 'edit', 'msg_id': sent['msg_id'], 'message': 'salut'})
            got = await self._drain(cb, lambda d: d.get('msg_type') == 15)
            self.assertEqual(got['message'], 'salut')
            history = await self._history(cb)
            self.assertTrue(history[0].get('edited'))
            self.assertEqual(history[0]['message'], 'salut')
            # L'autre personne ne peut pas corriger ce message
            await cb.send_json_to({'command': 'edit', 'msg_id': sent['msg_id'], 'message': 'pirate'})
            err = await self._drain(cb, lambda d: d.get('error'))
            self.assertEqual(err['error'], 'EDIT_DENIED')
            # Passé 24 h, l'auteur non plus
            await database_sync_to_async(RoomChatMessage.objects.filter(pk=int(sent['msg_id'])).update)(
                timestamp=timezone.now() - datetime.timedelta(hours=25))
            await ca.send_json_to({'command': 'edit', 'msg_id': sent['msg_id'], 'message': 'trop tard'})
            err = await self._drain(ca, lambda d: d.get('error'))
            self.assertEqual(err['error'], 'EDIT_DENIED')
            await ca.disconnect(); await cb.disconnect()
        asyncio.run(scenario())
        self.assertEqual(RoomChatMessage.objects.get().content, 'salut')
