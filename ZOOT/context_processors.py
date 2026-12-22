"""Variables disponibles dans tous les gabarits."""
import re

_APP_RE = re.compile(r'VazimbaApp/[\d.]+\s+(iOS|Android)', re.I)


def native_platform(request):
    """'ios', 'android' ou '' : la page est-elle affichée dans l'application installée ?
    (Les applications ajoutent « VazimbaApp/x.y iOS|Android » à leur agent utilisateur.)"""
    m = _APP_RE.search(request.META.get('HTTP_USER_AGENT', '') or '')
    if m:
        return m.group(1).lower()
    # Dans l'application Android, les pages demandées par le service worker (cache hors
    # connexion) partent sans la signature de l'application : la page pose donc aussi un
    # témoin « vz_app » (templates/base.html), qui suit toutes les requêtes.
    app = request.COOKIES.get('vz_app', '')
    return app if app in ('ios', 'android') else ''


def native_app(request):
    return {'vz_native': native_platform(request)}
