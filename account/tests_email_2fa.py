"""Confirmation de l'adresse e-mail et double authentification par code e-mail."""
import re

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from account import security
from account.models import Account, PhoneVerification

MAILS = override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')


@MAILS
class EmailVerificationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = Account.objects.create_user(email='ando@test.mg', username='ando', password='Motdepasse#1')

    def test_registration_sends_link(self):
        r = self.client.post(reverse('register'), {
            'email': 'nouveau@test.mg', 'username': 'nouveau', 'password1': 'Motdepasse#1',
            'password2': 'Motdepasse#1', 'accept_terms': 'on', 'region': 'sn', 'origin_country': ''})
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['registration_form'].errors)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['nouveau@test.mg'])
        self.assertFalse(Account.objects.get(email='nouveau@test.mg').email_verified)

    def test_link_confirms_even_logged_out(self):
        r = self.client.get(reverse('email-verify', args=[security.verify_token(self.user)]))
        self.assertEqual(r.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.email_verified)
        self.assertIsNotNone(self.user.email_verified_at)

    def test_bad_or_stale_link(self):
        self.assertEqual(self.client.get(reverse('email-verify', args=['nimporte'])).status_code, 400)
        token = security.verify_token(self.user)
        Account.objects.filter(pk=self.user.pk).update(email='autre@test.mg')     # l'adresse a changé depuis
        self.assertEqual(self.client.get(reverse('email-verify', args=[token])).status_code, 400)
        self.user.refresh_from_db()
        self.assertFalse(self.user.email_verified)

    def test_resend_is_limited(self):
        self.client.force_login(self.user)
        for _ in range(5):
            self.client.post(reverse('email-verify-send'))
        self.assertEqual(len(mail.outbox), security.VERIFY_SENDS_PER_HOUR)

    def test_changing_email_resets(self):
        Account.objects.filter(pk=self.user.pk).update(email_verified=True, two_factor=True)
        self.user.refresh_from_db()
        security.email_changed(self.user, 'ancien@test.mg')
        self.user.refresh_from_db()
        self.assertFalse(self.user.email_verified)
        self.assertFalse(self.user.two_factor)
        self.assertEqual(mail.outbox[0].to, ['ancien@test.mg'])

    def test_banner_only_when_unverified(self):
        self.client.force_login(self.user)
        url = reverse('account:edit', args=[self.user.pk])
        self.assertContains(self.client.get(url), 'id="vz-mailbar"')
        Account.objects.filter(pk=self.user.pk).update(email_verified=True)
        self.assertNotContains(self.client.get(url), 'id="vz-mailbar"')


@MAILS
class TwoFactorTests(TestCase):
    PW = 'Motdepasse#1'

    def setUp(self):
        cache.clear()
        self.user = Account.objects.create_user(email='ando@test.mg', username='ando', password=self.PW)
        Account.objects.filter(pk=self.user.pk).update(email_verified=True, two_factor=True)
        self.user.refresh_from_db()

    def _password(self):
        return self.client.post(reverse('login'), {'email': 'ando@test.mg', 'password': self.PW})

    def _code(self):
        return re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)

    def _logged_in(self):
        return '_auth_user_id' in self.client.session

    def test_password_alone_does_not_log_in(self):
        r = self._password()
        self.assertRedirects(r, reverse('login-code'))
        self.assertFalse(self._logged_in())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.client.get(reverse('account:edit', args=[self.user.pk])).status_code, 302)

    def test_good_code_logs_in(self):
        self._password()
        r = self.client.post(reverse('login-code'), {'code': self._code()})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(self._logged_in())
        self.assertNotIn(security.TRUST_COOKIE, r.cookies)

    def test_wrong_codes_then_locked(self):
        self._password()
        good = self._code()
        wrong = '000000' if good != '000000' else '111111'
        for _ in range(PhoneVerification.MAX_ATTEMPTS):
            self.client.post(reverse('login-code'), {'code': wrong})
        self.client.post(reverse('login-code'), {'code': good})       # trop tard : code perdu
        self.assertFalse(self._logged_in())

    def test_code_page_needs_password_first(self):
        self.assertRedirects(self.client.get(reverse('login-code')), reverse('login'))

    def test_only_digest_is_stored(self):
        self._password()
        self.assertFalse(PhoneVerification.objects.filter(code=self._code()).exists())

    def test_remembered_device_skips_code_until_password_changes(self):
        self._password()
        self.client.post(reverse('login-code'), {'code': self._code(), 'remember': '1'})
        self.assertIn(security.TRUST_COOKIE, self.client.cookies)
        self.client.post(reverse('logout'))
        mail.outbox.clear()
        self._password()
        self.assertTrue(self._logged_in())
        self.assertEqual(len(mail.outbox), 0)
        # mot de passe changé : l'appareil n'est plus retenu
        self.client.post(reverse('logout'))
        self.user.set_password('Nouveau#Passe2'); self.user.save()
        r = self.client.post(reverse('login'), {'email': 'ando@test.mg', 'password': 'Nouveau#Passe2'})
        self.assertRedirects(r, reverse('login-code'))

    def test_cookie_of_another_account_is_useless(self):
        other = Account.objects.create_user(email='b@test.mg', username='bb', password=self.PW)
        from django.http import HttpResponse
        resp = security.trust_device(HttpResponse(), other)
        self.client.cookies[security.TRUST_COOKIE] = resp.cookies[security.TRUST_COOKIE].value
        self.assertRedirects(self._password(), reverse('login-code'))

    def test_resend_limited(self):
        self._password()
        for _ in range(5):
            self.client.post(reverse('login-code'), {'action': 'resend'})
        self.assertEqual(len(mail.outbox), PhoneVerification.MAX_SENDS_PER_HOUR)

    def test_toggle_needs_password_and_verified_email(self):
        self.client.force_login(self.user)
        self.client.post(reverse('two-factor'), {'action': 'off', 'password': 'faux'})
        self.user.refresh_from_db(); self.assertTrue(self.user.two_factor)
        self.client.post(reverse('two-factor'), {'action': 'off', 'password': self.PW})
        self.user.refresh_from_db(); self.assertFalse(self.user.two_factor)
        Account.objects.filter(pk=self.user.pk).update(email_verified=False)
        self.client.post(reverse('two-factor'), {'action': 'on', 'password': self.PW})
        self.user.refresh_from_db(); self.assertFalse(self.user.two_factor)
        Account.objects.filter(pk=self.user.pk).update(email_verified=True)
        self.client.post(reverse('two-factor'), {'action': 'on', 'password': self.PW})
        self.user.refresh_from_db(); self.assertTrue(self.user.two_factor)

    def test_without_two_factor_login_unchanged(self):
        Account.objects.filter(pk=self.user.pk).update(two_factor=False)
        self._password()
        self.assertTrue(self._logged_in())
        self.assertEqual(len(mail.outbox), 0)
