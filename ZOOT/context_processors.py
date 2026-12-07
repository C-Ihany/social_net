"""Variables disponibles dans tous les gabarits."""
import re

_APP_RE = re.compile(r'VazimbaApp/[\d.]+\s+(iOS|Android)', re.I)


def native_platform(request):
    """'ios', 'android' ou '' : la page est-elle affichée dans l'application installée ?
    (Les applications ajoutent « VazimbaApp/x.y iOS|Android » à leur agent utilisateur.)"""
    m = _APP_RE.search(request.META.get('HTTP_USER_AGENT', '') or '')
    return m.group(1).lower() if m else ''


def native_app(request):
    return {'vz_native': native_platform(request)}
