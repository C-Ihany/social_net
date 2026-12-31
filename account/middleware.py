"""Un compte dont l'adresse e-mail n'est pas confirmée reste en place, mais on ne peut pas s'en
servir : toute page renvoie vers « Confirmez votre adresse » jusqu'à l'ouverture du lien reçu.

Ne sont pas concernés : les comptes sans vraie adresse (créés par numéro de téléphone, adresse
interne en .invalid) et les super-administrateurs (pour ne jamais se fermer l'administration)."""
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _

# Ce qui reste ouvert : confirmer, renvoyer le lien, corriger l'adresse, se déconnecter, supprimer son compte, les
# textes légaux, le choix de la langue, les fichiers de l'application installée.
OPEN_PREFIXES = ('/email/', '/logout/', '/account/supprimer/', '/legal/', '/privacy/', '/i18n/', '/static/', '/media/',
                 '/sw.js', '/manifest.json', '/offline/', '/favicon', '/health', '/admin/login/')


def must_confirm(user):
    from account import security
    return (getattr(settings, 'EMAIL_CONFIRM_REQUIRED', False)
            and user.is_authenticated and not user.email_verified
            and not user.is_superuser and security.has_real_email(user))


class EmailConfirmGate:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and must_confirm(user) and not request.path.startswith(OPEN_PREFIXES):
            wants_json = (request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                          or 'application/json' in request.headers.get('Accept', '')
                          or request.method not in ('GET', 'HEAD'))
            if wants_json:
                return JsonResponse({'error': _("Confirmez d'abord votre adresse e-mail."),
                                     'confirm_url': reverse('email-pending')}, status=403)
            return redirect('email-pending')
        return self.get_response(request)
