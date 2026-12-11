from django.test import TestCase

from account.models import Account
from friend.models import FriendList, FriendRequest
from notification.models import Notification


class FriendRequestRulesTests(TestCase):
    """Règles d'amitié corrigées le 2026-11-22 (audit, constats 3 et 6)."""

    def setUp(self):
        self.alice = Account.objects.create_user('alice@test.mg', 'Alice', 'pw12345678')
        self.bob = Account.objects.create_user('bob@test.mg', 'Bob', 'pw12345678')
        self.client.force_login(self.alice)

    def test_une_demande_annulee_ne_peut_plus_etre_acceptee(self):
        fr = FriendRequest.objects.create(sender=self.bob, receiver=self.alice)
        fr.cancel()
        response = self.client.post(f'/friend/friend_request_accept/{fr.pk}/')
        self.assertEqual(response.status_code, 409)
        self.assertFalse(FriendList.objects.get(user=self.alice).friends.filter(pk=self.bob.pk).exists())

    def test_une_demande_en_attente_s_accepte(self):
        fr = FriendRequest.objects.create(sender=self.bob, receiver=self.alice)
        response = self.client.post(f'/friend/friend_request_accept/{fr.pk}/')
        self.assertEqual(response.json()['response'], 'Friend request accepted.')
        self.assertTrue(FriendList.objects.get(user=self.alice).friends.filter(pk=self.bob.pk).exists())
        self.assertTrue(FriendList.objects.get(user=self.bob).friends.filter(pk=self.alice.pk).exists())

    def test_retirer_un_inconnu_n_envoie_aucune_notification(self):
        before = Notification.objects.count()
        response = self.client.post('/friend/friend_remove/', {'receiver_user_id': self.bob.pk})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Notification.objects.count(), before)

    def test_la_liste_d_amis_d_un_non_ami_renvoie_au_profil(self):
        response = self.client.get(f'/friend/list/{self.bob.pk}')
        self.assertRedirects(response, f'/account/{self.bob.pk}/', fetch_redirect_response=False)


class FriendRequestRealtimeOrderTests(TestCase):
    """Une demande acceptée ou refusée ne doit jamais partir en temps réel avec l'état
    « en attente » : la carte s'afficherait « acceptée » avec ses boutons Refuser / Accepter."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        self.a = User.objects.create_user(email='ordre-a@test.mg', username='ordre_a', password='x12345678')
        self.b = User.objects.create_user(email='ordre-b@test.mg', username='ordre_b', password='x12345678')

    def _pushed(self, action):
        from unittest import mock
        from friend.models import FriendRequest
        from notification.utils import LazyNotificationEncoder
        fr = FriendRequest.objects.create(sender=self.a, receiver=self.b)
        seen = []

        def fake_push(notif):
            data = LazyNotificationEncoder().serialize([notif])[0]
            if data.get('notification_type') == 'FriendRequest':
                seen.append((notif.target_id, data['is_active'], notif.verb))

        # En production (hors transaction), on_commit s'exécute tout de suite : chaque
        # notification part au moment même où elle est enregistrée. Ici aussi.
        with mock.patch('notification.signals.push_notification', fake_push), \
                mock.patch('notification.signals.transaction.on_commit', lambda fn: fn()):
            getattr(fr, action)()
        return seen

    def test_acceptee_jamais_poussee_en_attente(self):
        seen = self._pushed('accept')
        self.assertTrue(any(t == self.b.id and 'You accepted' in v for t, _a, v in seen))
        self.assertEqual({a for _t, a, _v in seen}, {'False'})

    def test_refusee_jamais_poussee_en_attente(self):
        seen = self._pushed('decline')
        self.assertTrue(seen)
        self.assertEqual({a for _t, a, _v in seen}, {'False'})
