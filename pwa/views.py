from django.shortcuts import render
from django.http import HttpResponse


def service_worker(request):
    """
    Sert /sw.js depuis un template Django (pour pouvoir y injecter des URLs).
    Le Service Worker DOIT être servi depuis la racine pour avoir scope = '/'.
    """
    response = render(request, 'pwa/sw.js', content_type='application/javascript; charset=utf-8')
    # Autoriser le scope '/' même si servi depuis /sw.js
    response['Service-Worker-Allowed'] = '/'
    # Ne JAMAIS mettre en cache le SW lui-même
    response['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response['Pragma'] = 'no-cache'
    return response


def manifest(request):
    """Sert /manifest.json (requis par les navigateurs pour l'installation PWA)."""
    response = render(request, 'pwa/manifest.json', content_type='application/manifest+json')
    response['Cache-Control'] = 'public, max-age=86400'  # 1 jour
    return response


def offline(request):
    """Page de fallback hors ligne — mise en cache par le SW."""
    return render(request, 'pwa/offline.html')


# ── Liens qui ouvrent l'application installée ────────────────────────────────
# iPhone : « liens universels ». Apple lit ce fichier pour savoir que l'application
# com.vazimba.io (équipe 68V358P3P8) a le droit d'ouvrir les liens du site. Il ne
# sert que si l'application déclare aussi le domaine (Associated Domains).
_APPLE_APP_ID = '68V358P3P8.com.vazimba.io'


def apple_app_site_association(request):
    from django.http import JsonResponse
    return JsonResponse({
        'applinks': {
            'details': [{
                'appIDs': [_APPLE_APP_ID],
                'components': [
                    {'/': '/admin/*', 'exclude': True},
                    {'/': '/static/*', 'exclude': True},
                    {'/': '/media/*', 'exclude': True},
                    {'/': '/.well-known/*', 'exclude': True},
                    {'/': '/*'},
                ],
            }],
        },
    })


def assetlinks(request):
    """Android : « App Links ». Google vérifie ici que l'application com.vazimba.io,
    signée avec l'une des empreintes listées (réglage ANDROID_APP_SHA256), peut ouvrir
    les liens du site. Sans empreinte configurée, le fichier n'existe pas (404)."""
    from django.conf import settings
    from django.http import Http404, JsonResponse
    prints = [p for p in getattr(settings, 'ANDROID_APP_SHA256', []) if p]
    if not prints:
        raise Http404
    return JsonResponse([{
        'relation': ['delegate_permission/common.handle_all_urls'],
        'target': {
            'namespace': 'android_app',
            'package_name': 'com.vazimba.io',
            'sha256_cert_fingerprints': prints,
        },
    }], safe=False)
