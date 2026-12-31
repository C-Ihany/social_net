from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from account import security
from account.models import Account


@override_settings(EMAIL_CONFIRM_REQUIRED=True)
class EmailGateTests(TestCase):
    """Adresse non confirmée : le compte reste, mais toute page renvoie vers la confirmation."""

    def setUp(self):
        cache.clear()
        self.user = Account.objects.create_user(email='new@test.mg', username='newbie', password='x12345678')
        self.client.force_login(self.user)

    def test_pages_redirect_until_confirmed(self):
        for name in ('post:index', 'post:post-view', 'boutique:index'):
            r = self.client.get(reverse(name))
            self.assertRedirects(r, reverse('email-pending'), fetch_redirect_response=False)
        r = self.client.post(reverse('post:like-post'), {'post_id': 1})
        self.assertEqual(r.status_code, 403)
        page = self.client.get(reverse('email-pending'))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)                 # le lien part tout seul la première fois
        self.client.get(reverse('email-pending'))
        self.assertEqual(len(mail.outbox), 1)
        # Le lien reçu ouvre le compte
        self.client.get(reverse('email-verify', args=[security.verify_token(self.user)]))
        self.assertEqual(self.client.get(reverse('post:post-view')).status_code, 200)

    def test_fix_wrong_address(self):
        Account.objects.create_user(email='taken@test.mg', username='other', password='x12345678')
        self.client.post(reverse('email-pending'), {'action': 'change', 'email': 'taken@test.mg'})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'new@test.mg')
        self.client.post(reverse('email-pending'), {'action': 'change', 'email': 'Right@Test.mg'})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'right@test.mg')
        self.assertIn('right@test.mg', [m.to[0] for m in mail.outbox])

    def test_exempt_accounts(self):
        phone = Account.objects.create_user(email='u261340000000@phone.invalid', username='tel', password='x12345678')
        boss = Account.objects.create_superuser(email='boss2@test.mg', username='boss2', password='x12345678')
        for u in (phone, boss):
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse('post:post-view')).status_code, 200)

    def test_open_pages(self):
        self.assertEqual(self.client.get(reverse('logout')).status_code, 200)
        self.assertNotEqual(self.client.get('/legal/cgu/').status_code, 302)
