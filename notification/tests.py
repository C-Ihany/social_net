from django.test import TestCase

# Create your tests here.


class NotificationSeenTests(TestCase):
    """Ouvrir la cloche remet la pastille à zéro sans marquer les cartes comme lues."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from friend.models import FriendRequest
        User = get_user_model()
        self.a = User.objects.create_user(email='vu-a@test.mg', username='vu_a', password='x12345678')
        self.b = User.objects.create_user(email='vu-b@test.mg', username='vu_b', password='x12345678')
        FriendRequest.objects.create(sender=self.a, receiver=self.b)     # une notification pour b
        self.client.force_login(self.b)

    def _count(self):
        return self.client.get('/notif/counts/').json()

    def test_ouvrir_la_cloche_remet_la_pastille_a_zero(self):
        from notification.models import Notification
        before = self._count()
        self.assertEqual(before['general'], 1)
        r = self.client.post('/notif/seen/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._count()['general'], 0)
        # la carte reste « non lue » (surbrillance) jusqu'au clic
        self.assertTrue(Notification.objects.filter(target=self.b, read=False).exists())

    def test_une_notification_rearmee_compte_de_nouveau(self):
        from notification.models import Notification
        self.client.post('/notif/seen/')
        n = Notification.objects.filter(target=self.b).first()
        n.read = False
        n.save(update_fields=['read', 'timestamp'])
        self.assertEqual(self._count()['general'], 1)

    def test_une_nouvelle_notification_compte(self):
        from friend.models import FriendRequest
        self.client.post('/notif/seen/')
        c = type(self.a).objects.create_user(email='vu-c@test.mg', username='vu_c', password='x12345678')
        FriendRequest.objects.create(sender=c, receiver=self.b)
        self.assertEqual(self._count()['general'], 1)
