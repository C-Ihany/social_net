"""Application iPhone : jeton d'appareil, envoi APNs, pages adaptées à l'application."""
import base64
import json
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from notification import apns
from notification.models import DeviceToken, PushSubscription

User = get_user_model()
TOKEN = 'ab' * 32
IOS_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 VazimbaApp/1.0 iOS'

_KEY = ec.generate_private_key(ec.SECP256R1())
_PEM = _KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                          serialization.NoEncryption()).decode()
APNS = dict(APNS_KEY_ID='KEY1234567', APNS_TEAM_ID='TEAM123456', APNS_AUTH_KEY=_PEM.replace('\n', '\\n'),
            APNS_TOPIC='com.vazimba.io', PUSH_ASYNC=False, VAPID_PUBLIC_KEY='', VAPID_PRIVATE_KEY='')


class _Response:
    def __init__(self, status, reason=''):
        self.status_code, self._reason = status, reason

    def json(self):
        return {'reason': self._reason} if self._reason else {}


class _Client:
    """Faux client HTTP : répond selon l'hôte appelé et garde la trace des envois."""
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def post(self, url, content=None, headers=None):
        self.calls.append((url, json.loads(content), headers))
        for host, response in self.answers.items():
            if url.startswith(host):
                return response
        return _Response(200)


def _b64d(part):
    return base64.urlsafe_b64decode(part + '=' * (-len(part) % 4))


@override_settings(**APNS)
class ApnsTests(TestCase):
    def setUp(self):
        apns._forget_provider_token()
        self.user = User.objects.create_user(email='ios@test.io', username='ios', password='pass12345')
        self.device = DeviceToken.objects.create(user=self.user, token=TOKEN)

    def test_jeton_fournisseur_signe_es256(self):
        head, body, sig = apns.provider_token().split('.')
        self.assertEqual(json.loads(_b64d(head)), {'alg': 'ES256', 'kid': 'KEY1234567'})
        self.assertEqual(json.loads(_b64d(body))['iss'], 'TEAM123456')
        raw = _b64d(sig)
        der = encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
        _KEY.public_key().verify(der, f'{head}.{body}'.encode(), ec.ECDSA(hashes.SHA256()))     # lève si invalide
        self.assertEqual(apns.provider_token(), f'{head}.{body}.{sig}')                          # gardé en mémoire

    def test_charge_utile(self):
        p = apns.build_payload({'title': 'Awa', 'body': 'Bonjour', 'url': '/chat/?room_id=3', 'type': 'chat'}, badge=4)
        self.assertEqual(p['aps']['alert'], {'title': 'Awa', 'body': 'Bonjour'})
        self.assertEqual((p['aps']['badge'], p['url'], p['type']), (4, '/chat/?room_id=3', 'chat'))

    def test_envoi_accepte(self):
        client = _Client({})
        self.assertEqual(apns.send([self.device], {'title': 't', 'body': 'b', 'url': '/feed/'}, client=client), 1)
        url, payload, headers = client.calls[0]
        self.assertEqual(url, f'{apns.HOST_PRODUCTION}/3/device/{TOKEN}')
        self.assertEqual(headers['apns-topic'], 'com.vazimba.io')
        self.assertTrue(headers['authorization'].startswith('bearer '))
        self.assertEqual(payload['url'], '/feed/')

    def test_jeton_du_bac_a_sable_reconnu(self):
        client = _Client({apns.HOST_PRODUCTION: _Response(400, 'BadDeviceToken')})
        self.assertEqual(apns.send([self.device], {'title': 't'}, client=client), 1)
        self.assertEqual(len(client.calls), 2)
        self.device.refresh_from_db()
        self.assertTrue(self.device.sandbox)

    def test_jeton_perime_supprime(self):
        client = _Client({apns.HOST_PRODUCTION: _Response(410, 'Unregistered')})
        self.assertEqual(apns.send([self.device], {'title': 't'}, client=client), 0)
        self.assertFalse(DeviceToken.objects.exists())

    def test_la_notification_part_aussi_vers_l_iphone(self):
        with mock.patch('notification.apns.send', return_value=1) as send:
            PushSubscription.send_notification(self.user, 'Titre', 'Corps', url='/notif/journal/')
        devices, data = send.call_args[0][:2]
        self.assertEqual([d.pk for d in devices], [self.device.pk])
        self.assertEqual((data['title'], data['url']), ('Titre', '/notif/journal/'))

    @override_settings(APNS_AUTH_KEY='')
    def test_sans_reglage_rien_ne_part(self):
        with mock.patch('notification.apns.send') as send:
            PushSubscription.send_notification(self.user, 'Titre', 'Corps')
        send.assert_not_called()


class AppareilTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email='ios@test.io', username='ios', password='pass12345')
        self.client.login(email='ios@test.io', password='pass12345')

    def _post(self, name, body):
        return self.client.post(reverse(name), json.dumps(body), content_type='application/json')

    def test_enregistrement_puis_deconnexion(self):
        self.assertEqual(self._post('notification:device-register', {'token': TOKEN.upper(), 'platform': 'ios'}).status_code, 200)
        self.assertEqual(DeviceToken.objects.get().token, TOKEN)
        # Le même appareil, un autre compte : le jeton change de propriétaire, pas de doublon
        other = User.objects.create_user(email='b@test.io', username='b', password='pass12345')
        self.client.login(email='b@test.io', password='pass12345')
        self._post('notification:device-register', {'token': TOKEN})
        self.assertEqual(DeviceToken.objects.get().user, other)
        # Déconnexion : l'appareil ne reçoit plus rien pour ce compte
        self.client.post(reverse('logout'))
        self.assertFalse(DeviceToken.objects.exists())

    def test_jeton_invalide_refuse(self):
        self.assertEqual(self._post('notification:device-register', {'token': 'pas un jeton'}).status_code, 400)
        self.assertEqual(self._post('notification:device-register', {'token': TOKEN, 'platform': 'windows'}).status_code, 400)
        self.client.logout()
        self.assertEqual(self._post('notification:device-register', {'token': TOKEN}).status_code, 302)

    def test_desinscription(self):
        self._post('notification:device-register', {'token': TOKEN})
        self._post('notification:device-unregister', {'token': TOKEN})
        self.assertFalse(DeviceToken.objects.exists())


class PagesDansLApplicationTests(TestCase):
    def test_accueil_renvoie_a_la_connexion(self):
        self.assertRedirects(self.client.get('/', HTTP_USER_AGENT=IOS_UA), reverse('login'))
        self.assertEqual(self.client.get('/').status_code, 200)            # navigateur : la vitrine

    def test_pas_de_google_play_dans_l_application_iphone(self):
        html = self.client.get(reverse('login'), HTTP_USER_AGENT=IOS_UA).content.decode()
        self.assertNotIn('play.google.com', html)
        self.assertIn('play.google.com', self.client.get(reverse('login')).content.decode())
        legal = self.client.get(reverse('legal:confidentialite'), HTTP_USER_AGENT=IOS_UA).content.decode()
        self.assertNotIn('Google Play', legal)

    def test_script_de_l_application_charge_pour_un_membre(self):
        User.objects.create_user(email='ios@test.io', username='ios', password='pass12345')
        self.client.login(email='ios@test.io', password='pass12345')
        html = self.client.get(reverse('notification:journal'), HTTP_USER_AGENT=IOS_UA).content.decode()
        self.assertIn('vz-native', html)
        self.assertIn(reverse('notification:device-register'), html)
        # Servi aussi sans la signature de l'application (Android + service worker) : le script
        # ne fait rien dans un navigateur.
        self.assertIn('vz-native', self.client.get(reverse('notification:journal')).content.decode())
