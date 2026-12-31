"""Vues de sécurité du compte : confirmer son adresse e-mail, double authentification."""
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from account import security

_BACKEND = 'account.backends.CaseInsensitiveModelBackend'


@login_required(login_url='login')
@require_POST
def email_verify_send(request):
    """Renvoie le lien de confirmation à l'adresse du compte."""
    if request.user.email_verified:
        messages.info(request, _("Votre adresse e-mail est déjà confirmée."))
    else:
        error = security.send_verification(request, request.user)
        if error:
            messages.error(request, error)
        else:
            messages.success(request, _("E-mail envoyé : ouvrez le lien reçu pour confirmer votre adresse "
                                        "(regardez aussi dans les indésirables)."))
    from account.middleware import must_confirm
    if must_confirm(request.user):
        return redirect('email-pending')
    return redirect('account:edit', user_id=request.user.pk)


def email_verify_confirm(request, token):
    """Le lien reçu par e-mail. Pas besoin d'être connecté : le lien signé suffit."""
    user = security.read_verify_token(token)
    if user is None:
        return render(request, 'account/email_verify.html', {'ok': False}, status=400)
    security.mark_verified(user)
    return render(request, 'account/email_verify.html', {'ok': True})


@login_required(login_url='login')
@require_POST
def two_factor_toggle(request):
    """Active ou désactive la double authentification, mot de passe à l'appui."""
    user = request.user
    back = redirect('account:edit', user_id=user.pk)
    if user.has_usable_password() and not user.check_password(request.POST.get('password', '')):
        messages.error(request, _("Mot de passe incorrect."))
        return back
    if request.POST.get('action') == 'on':
        if not user.has_usable_password():
            messages.error(request, _("Ce compte se connecte par numéro de téléphone : il n'a pas de mot de passe à protéger."))
        elif not user.email_verified:
            messages.error(request, _("Confirmez d'abord votre adresse e-mail."))
        else:
            user.two_factor = True
            user.save(update_fields=['two_factor'])
            messages.success(request, _("Double authentification activée : un code vous sera envoyé par e-mail à chaque connexion sur un nouvel appareil."))
            return security.trust_device(back, user)      # cet appareil vient de prouver le mot de passe
    else:
        user.two_factor = False
        user.save(update_fields=['two_factor'])
        messages.info(request, _("Double authentification désactivée."))
    return back


def login_code_view(request):
    """Deuxième étape de la connexion : le code reçu par e-mail."""
    if request.user.is_authenticated:
        return redirect('post:index')
    user, destination = security.pending_user(request)
    if user is None:
        return redirect('login')
    context = {'email': security.masked_email(user)}
    if request.method == 'POST' and request.POST.get('action') == 'resend':
        error = security.send_login_code(user)
        context['error' if error else 'info'] = error or _("Nouveau code envoyé.")
    elif request.method == 'POST':
        error = security.check_login_code(user, request.POST.get('code'))
        if error:
            context['error'] = error
        else:
            request.session.pop(security.SESSION_KEY, None)
            login(request, user, backend=_BACKEND)
            if not url_has_allowed_host_and_scheme(destination, allowed_hosts={request.get_host()},
                                                   require_https=request.is_secure()):
                destination = ''
            response = redirect(destination or 'post:index')
            if request.POST.get('remember'):
                security.trust_device(response, user)
            return response
    return render(request, 'account/login_code.html', context)


@login_required(login_url='login')
def email_pending(request):
    """La page où attend un compte dont l'adresse n'est pas confirmée : renvoyer le lien,
    ou corriger l'adresse si elle a été mal tapée."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email
    from account.middleware import must_confirm
    from account.models import Account
    user = request.user
    if not must_confirm(user):
        return redirect('post:index')
    if request.method == 'POST':
        if request.POST.get('action') == 'change':
            new = (request.POST.get('email') or '').strip().lower()
            try:
                validate_email(new)
            except ValidationError:
                new = ''
            if not new or new.endswith('.invalid'):
                messages.error(request, _("Cette adresse e-mail n'est pas valable."))
            elif Account.objects.filter(email__iexact=new).exclude(pk=user.pk).exists():
                messages.error(request, _("Cette adresse est déjà utilisée par un autre compte."))
            elif new != (user.email or '').lower():
                old = user.email
                user.email = new
                user.save(update_fields=['email'])
                security.email_changed(user, old)
                error = security.send_verification(request, user)
                if error:
                    messages.error(request, error)
                else:
                    messages.success(request, _("Adresse corrigée : un e-mail vient de partir pour la confirmer."))
        else:
            error = security.send_verification(request, user)
            if error:
                messages.error(request, error)
            else:
                messages.success(request, _("E-mail envoyé : ouvrez le lien reçu pour confirmer votre adresse "
                                            "(regardez aussi dans les indésirables)."))
        return redirect('email-pending')
    # Premier passage (membre inscrit avant cette règle) : le lien part tout seul, une fois par jour
    from django.core.cache import cache
    if cache.add(f'email-pending-auto:{user.pk}', 1, timeout=86400):
        error = security.send_verification(request, user)
        if error:
            messages.error(request, error)
    return render(request, 'account/email_pending.html', {})


@login_required(login_url='login')
def data_export(request):
    """« Télécharger mes données » : confirmation par mot de passe, puis une archive ZIP."""
    from django.http import HttpResponse
    from django.utils import timezone
    from account import export
    user = request.user
    has_password = user.has_usable_password()
    error = None
    if request.method == 'POST':
        if has_password and not user.check_password(request.POST.get('password', '')):
            error = _("Mot de passe incorrect.")
        else:
            response = HttpResponse(export.build_archive(user), content_type='application/zip')
            name = 'vazimba-mes-donnees-%s.zip' % timezone.localdate().strftime('%Y-%m-%d')
            response['Content-Disposition'] = f'attachment; filename="{name}"'
            response['Cache-Control'] = 'no-store'
            return response
    return render(request, 'account/data_export.html', {'error': error, 'has_password': has_password},
                  status=400 if error else 200)
