from django.test import TestCase, override_settings
from django.urls import reverse

from account.models import Account
from account.sms import otp_channels, sms_ready

SOON = "pas encore disponible"


class SmsReadyTests(TestCase):
    """Tant que le fournisseur de SMS est en bac à sable, la confirmation du numéro est annoncée
    comme « pas encore disponible » au lieu d'échouer."""

    def setUp(self):
        self.user = Account.objects.create_user(email='sms@test.mg', username='smsuser', password='x12345678')
        self.client.force_login(self.user)

    @override_settings(DEBUG=False, SMS_BACKEND='africastalking', AT_USERNAME='sandbox', WHATSAPP_TOKEN='')
    def test_sandbox_is_not_ready(self):
        self.assertFalse(sms_ready())
        self.assertEqual(otp_channels(), [])
        html = self.client.get(reverse('account:edit', args=[self.user.pk])).content.decode()
        self.assertIn(SOON, html)
        self.assertNotIn('id="phone-input"', html)
        r = self.client.post(reverse('account:phone-send-otp'), {'phone': '0340000000', 'country': 'MG'})
        self.assertEqual(r.status_code, 400)
        self.assertIn(SOON, r.json()['error'])

    @override_settings(DEBUG=False, SMS_BACKEND='africastalking', AT_USERNAME='vazimba', WHATSAPP_TOKEN='')
    def test_real_account_is_ready(self):
        self.assertTrue(sms_ready())
        self.assertEqual(otp_channels(), ['sms'])
        html = self.client.get(reverse('account:edit', args=[self.user.pk])).content.decode()
        self.assertNotIn(SOON, html)
        self.assertIn('id="phone-input"', html)

    @override_settings(DEBUG=False, SMS_BACKEND='', AT_USERNAME='sandbox', WHATSAPP_TOKEN='')
    def test_empty_backend_is_not_ready(self):
        """Variable vidée dans l'hébergeur : rien ne partirait, donc rien n'est proposé."""
        self.assertFalse(sms_ready())
        self.assertEqual(otp_channels(), [])
        html = self.client.get(reverse('account:edit', args=[self.user.pk])).content.decode()
        self.assertIn(SOON, html)
