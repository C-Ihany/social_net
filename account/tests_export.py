import io
import json
import zipfile

from django.test import TestCase
from django.urls import reverse

from account.models import Account
from chat.models import PrivateChatRoom, RoomChatMessage
from post.models import Post


class DataExportTests(TestCase):
    def setUp(self):
        self.me = Account.objects.create_user(email='ex1@test.mg', username='ex1', password='x12345678')
        self.other = Account.objects.create_user(email='ex2@test.mg', username='ex2', password='x12345678')
        Post.objects.create(author=self.me, title='', body='Mon texte à moi')
        Post.objects.create(author=self.other, title='', body='Texte de quelqu’un d’autre')
        room = PrivateChatRoom.objects.create(user1=self.me, user2=self.other)
        RoomChatMessage.objects.create(user=self.me, room=room, content='bonjour')
        RoomChatMessage.objects.create(user=self.me, room=room, content='AAAA', encrypted=True)
        RoomChatMessage.objects.create(user=self.other, room=room, content='réponse privée')
        self.client.force_login(self.me)

    def test_password_required(self):
        r = self.client.post(reverse('account:export'), {'password': 'faux'})
        self.assertEqual(r.status_code, 400)
        self.assertNotEqual(r['Content-Type'], 'application/zip')

    def test_archive_holds_only_my_data(self):
        r = self.client.post(reverse('account:export'), {'password': 'x12345678'})
        self.assertEqual(r['Content-Type'], 'application/zip')
        archive = zipfile.ZipFile(io.BytesIO(r.content))
        names = archive.namelist()
        self.assertIn('LISEZ-MOI.txt', names)
        account = json.loads(archive.read('compte.json'))
        self.assertEqual(account['email'], 'ex1@test.mg')
        self.assertNotIn('password', account)
        posts = json.loads(archive.read('publications.json'))
        self.assertEqual([p['body'] for p in posts], ['Mon texte à moi'])
        sent = json.loads(archive.read('messages_prives_envoyes.json'))
        self.assertEqual([m['content'] for m in sent], ['bonjour', '(chiffré de bout en bout)'])
        everything = ' '.join(archive.read(n).decode() for n in names)
        self.assertNotIn('réponse privée', everything)
        self.assertNotIn('pbkdf2', everything)
