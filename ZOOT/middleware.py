"""
Middleware personnalisé pour Vazimba / Zoot.
"""

from django.utils import translation
from django.conf import settings


class DefaultFrenchMiddleware:
    """
    Force le français comme langue par défaut pour tout visiteur.

    Fonctionnement :
    - Si le cookie LANGUAGE_COOKIE_NAME n'existe PAS → active 'fr' et pose le cookie.
    - Si le cookie vaut 'fr', 'en' ou 'mg' (choix délibéré) → on ne touche à rien.

    Placement : doit être listé APRÈS LocaleMiddleware dans settings.MIDDLEWARE,
    de façon à s'exécuter après lui dans la phase "requête" et à pouvoir
    écraser la langue qu'il a activée via Accept-Language.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        cookie_name = getattr(settings, 'LANGUAGE_COOKIE_NAME', 'django_language')
        current_lang = request.COOKIES.get(cookie_name)

        # Forcer le français seulement si aucun cookie n'existe. 'fr', 'en' et
        # 'mg' sont des choix délibérés faits dans le sélecteur de langue : on les
        # respecte. (Jusqu'au 2026-10-15, 'en' était ramené à 'fr' pour corriger
        # un ancien système géo-IP ; cela rendait l'anglais impossible à choisir.)
        force_french = not current_lang

        if force_french:
            translation.activate('fr')

        response = self.get_response(request)

        if force_french:
            response.set_cookie(
                cookie_name,
                'fr',
                max_age=getattr(settings, 'LANGUAGE_COOKIE_AGE', 365 * 24 * 3600),
                path=getattr(settings, 'LANGUAGE_COOKIE_PATH', '/'),
                domain=getattr(settings, 'LANGUAGE_COOKIE_DOMAIN', None),
                secure=getattr(settings, 'LANGUAGE_COOKIE_SECURE', False),
                httponly=getattr(settings, 'LANGUAGE_COOKIE_HTTPONLY', False),
                samesite=getattr(settings, 'LANGUAGE_COOKIE_SAMESITE', 'Lax'),
            )

        return response


# ── Fuseau horaire de la personne ────────────────────────────────────────────
# Le navigateur dépose son fuseau (« Europe/Paris ») dans le cookie `vz_tz` : les heures
# affichées par le serveur (messages, dates) sont alors celles de l'endroit où l'on se
# trouve, pas celles du serveur. Sans cookie, ou avec une valeur inconnue : TIME_ZONE.
TZ_COOKIE = 'vz_tz'


def tz_from_cookie(value):
    """Le fuseau nommé par le cookie, ou None s'il est absent ou inconnu."""
    import re
    import zoneinfo
    from urllib.parse import unquote
    value = unquote(value or '')   # (un ancien cookie a pu être écrit encodé : Europe%2FParis)
    if not value or len(value) > 64 or not re.fullmatch(r'[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+){0,2}', value):
        return None
    try:
        return zoneinfo.ZoneInfo(value)
    except Exception:
        return None


class UserTimezoneMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.utils import timezone
        tz = tz_from_cookie(request.COOKIES.get(TZ_COOKIE))
        if tz is not None:
            timezone.activate(tz)
        else:
            timezone.deactivate()
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()


class TimezoneScopeMiddleware:
    """Même chose pour les WebSockets (heure des messages du chat) : le fuseau est activé
    pour toute la durée de la connexion, propre à chaque personne connectée."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        from http.cookies import SimpleCookie
        from django.utils import timezone
        value = ''
        for name, raw in scope.get('headers', []):
            if name == b'cookie':
                try:
                    jar = SimpleCookie()
                    jar.load(raw.decode('latin-1'))
                    if TZ_COOKIE in jar:
                        value = jar[TZ_COOKIE].value
                except Exception:
                    value = ''
        tz = tz_from_cookie(value)
        if tz is not None:
            timezone.activate(tz)
        else:
            timezone.deactivate()
        return await self.inner(scope, receive, send)


class HealthCheckMiddleware:
    """Répond « ok » au contrôle de santé de l'hébergeur, avant tout le reste.

    Railway interroge le conteneur en direct (hôte healthcheck.railway.app, sans passer par
    l'entrée HTTPS, donc sans en-tête X-Forwarded-Proto). Avec la redirection HTTP→HTTPS,
    Django lui répondrait 301 et le déploiement serait refusé. Ici la réponse part avant
    SecurityMiddleware : le contrôle ne dépend plus de la redirection.
    /healthz/ répond aussi, pour une surveillance extérieure."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.http import HttpResponse
        if request.path == '/healthz/':
            return HttpResponse('ok', content_type='text/plain')
        if request.path == '/' and request.META.get('HTTP_HOST', '').split(':')[0].lower() == 'healthcheck.railway.app':
            return HttpResponse('ok', content_type='text/plain')
        return self.get_response(request)
