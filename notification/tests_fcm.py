"""Application Android : jeton d'appareil, envoi par Firebase (FCM)."""
import base64
import json

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from notification import fcm
from notification.models import DeviceToken, PushSubscription

User = get_user_model()
TOKEN = 'fGh1:APA91b' + 'Ab_c-D9' * 20          # (forme d'un jeton Firebase : majuscules et minuscules)

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PEM = _KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                          serialization.NoEncryption()).decode()
ACCOUNT = json.dumps({'project_id': 'vazimba-test', 'client_email': 'push@vazimba-test.iam.gserviceaccount.com',
                      'private_key': _PEM, 'token_uri': 'https://oauth2.googleapis.com/token'})
FCM = dict(FCM_SERVICE_ACCOUNT=ACCOUNT, PUSH_ASYNC=False, VAPID_PUBLIC_KEY='', VAPID_PRIVATE_KEY='',
           APNS_KEY_ID='', APNS_TEAM_ID='', APNS_AUTH_KEY='')


class _Response:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class _Client:
    """Faux client HTTP : donne un jeton d'accès, puis répond aux envois dans l'ordre prévu."""
    def __init__(self, answers):
        self.answers, self.sent, self.token_requests = list(answers), [], []

    def post(self, url, data=None, json=None, headers=None):
        if 'oauth2' in url:
            self.token_requests.append(data)
            return _Response(200, {'access_token': 'acces-google', 'expires_in': 3600})
        self.sent.append({'url': url, 'json': json, 'headers': headers})
        return self.answers.pop(0)

    def close(self):
        pass


def mk(name='awa'):
    return User.objects.create_user(email=f'{name}@test.mg', username=name, password='x12345678')


class RegisterTests(TestCase):
    def setUp(self):
        self.user = mk()
        self.client.force_login(self.user)

    def _post(self, body):
        return self.client.post(reverse('notification:device-register'), json.dumps(body),
                                content_type='application/json')

    def test_android_token_is_kept_as_given(self):
        self.assertEqual(self._post({'token': TOKEN, 'platform': 'android'}).status_code, 200)
        device = DeviceToken.objects.get()
        self.assertEqual((device.token, device.platform, device.user), (TOKEN, 'android', self.user))

    def test_bad_tokens_are_refused(self):
        self.assertEqual(self._post({'token': 'court', 'platform': 'android'}).status_code, 400)
        self.assertEqual(self._post({'token': TOKEN + ' <script>', 'platform': 'android'}).status_code, 400)
        self.assertEqual(self._post({'token': TOKEN, 'platform': 'ios'}).status_code, 400)       # pas un jeton Apple
        self.assertEqual(self._post({'token': TOKEN, 'platform': 'windows'}).status_code, 400)
        self.assertFalse(DeviceToken.objects.exists())

    def test_unregister_and_logout_forget_the_device(self):
        self._post({'token': TOKEN, 'platform': 'android'})
        self.client.post(reverse('notification:device-unregister'), json.dumps({'token': TOKEN}),
                         content_type='application/json')
        self.assertFalse(DeviceToken.objects.exists())
        self._post({'token': TOKEN, 'platform': 'android'})
        self.client.post(reverse('logout'))
        self.assertFalse(DeviceToken.objects.exists())


@override_settings(**FCM)
class SendTests(TestCase):
    def setUp(self):
        fcm._forget_access_token()
        self.user = mk()
        self.device = DeviceToken.objects.create(user=self.user, token=TOKEN, platform='android')

    def test_message_and_signed_request(self):
        client = _Client([_Response(200, {'name': 'ok'})])
        sent = fcm.send([self.device], {'title': 'Famille', 'body': 'awa : coucou', 'url': '/chat/groupe/1/'},
                        client=client)
        self.assertEqual(sent, 1)
        call = client.sent[0]
        self.assertTrue(call['url'].endswith('/projects/vazimba-test/messages:send'))
        self.assertEqual(call['headers']['authorization'], 'Bearer acces-google')
        msg = call['json']['message']
        self.assertEqual(msg['token'], TOKEN)
        self.assertEqual(msg['notification'], {'title': 'Famille', 'body': 'awa : coucou'})
        self.assertEqual(msg['data']['url'], '/chat/groupe/1/')
        self.assertEqual(msg['android']['notification']['channel_id'], fcm.CHANNEL_ID)
        # la demande de jeton d'accès est signée par la clé du compte de service
        head, body, signature = client.token_requests[0]['assertion'].split('.')
        pad = lambda s: s + '=' * (-len(s) % 4)
        _KEY.public_key().verify(base64.urlsafe_b64decode(pad(signature)), f'{head}.{body}'.encode(),
                                 padding.PKCS1v15(), hashes.SHA256())
        claims = json.loads(base64.urlsafe_b64decode(pad(body)))
        self.assertEqual(claims['iss'], 'push@vazimba-test.iam.gserviceaccount.com')
        self.assertEqual(claims['scope'], fcm.SCOPE)

    def test_access_token_is_reused(self):
        client = _Client([_Response(200), _Response(200)])
        other = DeviceToken.objects.create(user=self.user, token=TOKEN + 'x', platform='android')
        self.assertEqual(fcm.send([self.device, other], {'title': 't'}, client=client), 2)
        self.assertEqual(len(client.token_requests), 1)

    def test_dead_token_is_forgotten(self):
        client = _Client([_Response(404, {'error': {'status': 'NOT_FOUND',
                                                    'details': [{'errorCode': 'UNREGISTERED'}]}})])
        self.assertEqual(fcm.send([self.device], {'title': 't'}, client=client), 0)
        self.assertFalse(DeviceToken.objects.exists())

    def test_rejected_message_keeps_the_token(self):
        client = _Client([_Response(400, {'error': {'status': 'INVALID_ARGUMENT', 'details': [
            {'errorCode': 'INVALID_ARGUMENT'}, {'fieldViolations': [{'field': 'message.android.ttl'}]}]}})])
        self.assertEqual(fcm.send([self.device], {'title': 't'}, client=client), 0)
        self.assertTrue(DeviceToken.objects.exists())

    def test_temporary_error_keeps_the_token(self):
        client = _Client([_Response(503, {'error': {'status': 'UNAVAILABLE'}})])
        self.assertEqual(fcm.send([self.device], {'title': 't'}, client=client), 0)
        self.assertTrue(DeviceToken.objects.exists())

    def test_nombre_sur_l_icone(self):
        msg = fcm.build_message(TOKEN, {'title': 't'}, badge=4)
        self.assertEqual(msg['message']['android']['notification']['notification_count'], 4)
        msg = fcm.build_message(TOKEN, {'title': 't'})
        self.assertNotIn('notification_count', msg['message']['android']['notification'])

    def test_call_expires_quickly(self):
        msg = fcm.build_message(TOKEN, {'type': 'incoming_call', 'title': 'awa', 'room_id': 3, 'call_mode': 'audio'})
        self.assertEqual(msg['message']['android']['ttl'], '30s')
        self.assertEqual(msg['message']['data'], {'url': '/', 'type': 'incoming_call', 'room_id': '3', 'call_mode': 'audio'})

    def test_site_notifications_reach_android_devices(self):
        from unittest import mock
        with mock.patch('notification.fcm.send', return_value=1) as send:
            PushSubscription.send_notification(self.user, 'Titre', 'Corps', url='/feed/')
        devices, data = send.call_args[0]
        self.assertEqual([d.pk for d in devices], [self.device.pk])
        self.assertEqual((data['title'], data['body'], data['url']), ('Titre', 'Corps', '/feed/'))


class NotConfiguredTests(TestCase):
    @override_settings(FCM_SERVICE_ACCOUNT='')
    def test_nothing_is_sent_without_the_setting(self):
        self.assertFalse(fcm.is_configured())
        device = DeviceToken(token=TOKEN, platform='android')
        self.assertEqual(fcm.send([device], {'title': 't'}, client=_Client([])), 0)

    @override_settings(FCM_SERVICE_ACCOUNT=base64.b64encode(ACCOUNT.encode()).decode())
    def test_base64_setting_is_read(self):
        self.assertTrue(fcm.is_configured())

    @override_settings(FCM_SERVICE_ACCOUNT='nimporte quoi')
    def test_unreadable_setting_is_ignored(self):
        self.assertFalse(fcm.is_configured())


class AppRecognitionTests(TestCase):
    """L'application Android n'est pas toujours reconnue par son agent utilisateur (service worker)."""
    def test_device_script_is_served_without_the_app_signature(self):
        self.client.force_login(mk())
        html = self.client.get('/feed/', follow=True).content.decode()
        self.assertIn('js/vz-native.js', html)
        self.assertIn(reverse('notification:device-register'), html)

    def test_cookie_marks_the_installed_app(self):
        from django.test import RequestFactory
        from ZOOT.context_processors import native_platform
        rf = RequestFactory()
        request = rf.get('/'); request.COOKIES['vz_app'] = 'android'
        self.assertEqual(native_platform(request), 'android')
        request = rf.get('/'); request.COOKIES['vz_app'] = 'autre'
        self.assertEqual(native_platform(request), '')
        request = rf.get('/', HTTP_USER_AGENT='Mozilla/5.0 VazimbaApp/1.0 iOS'); request.COOKIES['vz_app'] = 'android'
        self.assertEqual(native_platform(request), 'ios')
