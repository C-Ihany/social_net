from django.test import TestCase, override_settings


class HealthCheckTests(TestCase):
    """Le contrôle de santé répond 200 même quand tout le reste est redirigé vers HTTPS."""

    def test_healthz_always_answers(self):
        self.assertEqual(self.client.get('/healthz/').content, b'ok')

    @override_settings(DEBUG=False, SECURE_SSL_REDIRECT=True, SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
                       ALLOWED_HOSTS=['*'])
    def test_railway_check_is_not_redirected(self):
        direct = self.client.get('/', HTTP_HOST='healthcheck.railway.app')
        self.assertEqual((direct.status_code, direct.content), (200, b'ok'))
        # Un visiteur arrivé en HTTP par l'entrée publique est renvoyé vers HTTPS
        visitor = self.client.get('/', HTTP_HOST='vazimba.io', HTTP_X_FORWARDED_PROTO='http')
        self.assertEqual(visitor.status_code, 301)
        self.assertTrue(visitor['Location'].startswith('https://'))
        # … et en HTTPS, la vraie page d'accueil
        secure = self.client.get('/', HTTP_HOST='vazimba.io', HTTP_X_FORWARDED_PROTO='https')
        self.assertEqual(secure.status_code, 200)
        self.assertNotEqual(secure.content, b'ok')
        inner = self.client.get('/login/', HTTP_HOST='vazimba.io', HTTP_X_FORWARDED_PROTO='http')
        self.assertEqual(inner.status_code, 301)
