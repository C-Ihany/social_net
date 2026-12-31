"""
account/security.py
───────────────────
La sécurité du compte autour de l'adresse e-mail :

1. CONFIRMER SON ADRESSE : un lien signé (valable 3 jours) part à l'inscription, et à la demande
   depuis « Modifier le profil ». Rien n'est gardé en base : le lien porte le compte et l'adresse,
   signés avec la clé du site ; si l'adresse a changé depuis, il ne vaut plus rien.

2. DOUBLE AUTHENTIFICATION : après le mot de passe, un code à 6 chiffres part à l'adresse
   confirmée. Mêmes protections que les codes par téléphone, dont on réutilise la table
   (PhoneVerification, but « second ») : seule l'empreinte est gardée, 10 minutes, 5 essais,
   3 envois par heure. « Se souvenir de cet appareil » pose un cookie signé de 30 jours, qui
   tombe dès que le mot de passe change.

La connexion par numéro de téléphone ne passe pas par ce second code : le code reçu sur le
téléphone est déjà une preuve de possession.
"""
import logging

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext as _

from account import otp as otp_codes
from account.models import Account, PhoneVerification

logger = logging.getLogger(__name__)

VERIFY_SALT = 'vazimba.email-verify'
VERIFY_DAYS = 3
VERIFY_SENDS_PER_HOUR = 3

SECOND_PURPOSE = 'second'
TRUST_COOKIE = 'vz_trust'
TRUST_SALT = 'vazimba.trusted-device'
TRUST_DAYS = 30
SESSION_KEY = 'second_step'          # {'u': pk, 'next': url} entre le mot de passe et le code
SECOND_STEP_MINUTES = 15


def has_real_email(user):
    """Faux pour les comptes créés depuis Pola sans adresse (adresse interne en .invalid)."""
    return bool(user.email) and not user.email.lower().endswith('.invalid')


# ── 1. Confirmation de l'adresse ────────────────────────────────────────────

def verify_token(user):
    return signing.dumps({'u': user.pk, 'e': user.email.lower()}, salt=VERIFY_SALT)


def read_verify_token(token):
    """Le compte désigné par un lien de confirmation valable, sinon None."""
    try:
        data = signing.loads(token, salt=VERIFY_SALT, max_age=VERIFY_DAYS * 24 * 3600)
    except signing.BadSignature:
        return None
    user = Account.objects.filter(pk=data.get('u'), is_active=True).first()
    if user is None or user.email.lower() != data.get('e'):
        return None
    return user


def mark_verified(user):
    if not user.email_verified:
        user.email_verified = True
        user.email_verified_at = timezone.now()
        user.save(update_fields=['email_verified', 'email_verified_at'])


def send_verification(request, user):
    """Envoie le lien de confirmation. Rend None si c'est parti, sinon le message à montrer."""
    if not has_real_email(user):
        return _("Ce compte n'a pas d'adresse e-mail : ajoutez-en une dans votre profil.")
    key = f'email-verify:{user.pk}'
    cache.add(key, 0, timeout=3600)
    try:
        sent = cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=3600)
        sent = 1
    if sent > VERIFY_SENDS_PER_HOUR:
        return _("Trop d'envois : réessayez dans une heure.")
    link = request.build_absolute_uri(reverse('email-verify', args=[verify_token(user)]))
    try:
        send_mail(
            subject=_("Confirmez votre adresse e-mail Vazimba"),
            message=_("Bonjour %(name)s,\n\n"
                      "Pour confirmer que cette adresse est bien la vôtre, ouvrez ce lien :\n%(link)s\n\n"
                      "Il est valable %(days)s jours. Si vous n'avez pas de compte Vazimba, ignorez ce message.")
                    % {'name': user.username, 'link': link, 'days': VERIFY_DAYS},
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None),
            recipient_list=[user.email],
        )
    except Exception as exc:  # noqa: BLE001 - le fournisseur a refusé ou ne répond pas
        logger.error('[E-MAIL] Lien de confirmation non envoyé au compte %s : %s', user.pk, exc)
        return _("L'envoi de l'e-mail a échoué. Réessayez plus tard.")
    # (la page « Confirmez votre adresse » n'en renvoie pas un second d'elle-même aujourd'hui)
    cache.set(f'email-pending-auto:{user.pk}', 1, timeout=86400)
    return None


def email_changed(user, old_email):
    """L'adresse du compte vient de changer : elle est à reconfirmer, et la double
    authentification (qui reposait sur l'ancienne) s'arrête. L'ancienne adresse est prévenue."""
    had_second = user.two_factor
    user.email_verified, user.email_verified_at, user.two_factor = False, None, False
    user.save(update_fields=['email_verified', 'email_verified_at', 'two_factor'])
    if old_email and not old_email.lower().endswith('.invalid'):
        try:
            send_mail(
                subject=_("L'adresse e-mail de votre compte Vazimba a changé"),
                message=_("Bonjour %(name)s,\n\n"
                          "L'adresse e-mail de votre compte Vazimba vient d'être remplacée par une autre.\n"
                          "Si c'est vous, il n'y a rien à faire. Sinon, changez votre mot de passe tout de suite "
                          "et écrivez-nous.") % {'name': user.username}
                        + ("\n\n" + _("La double authentification a été désactivée : réactivez-la une fois "
                                      "la nouvelle adresse confirmée.") if had_second else ''),
                from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None),
                recipient_list=[old_email],
            )
        except Exception as exc:  # noqa: BLE001
            logger.error('[E-MAIL] Avis de changement d\'adresse non envoyé (compte %s) : %s', user.pk, exc)


# ── 2. Double authentification ──────────────────────────────────────────────

def _code_key(user):
    """Ce qui tient lieu de « numéro » dans la table des codes."""
    return f'u{user.pk}'


def _password_mark(user):
    """Change dès que le mot de passe change : les appareils retenus sont alors oubliés."""
    return salted_hmac(TRUST_SALT, user.password).hexdigest()[:24]


def device_trusted(request, user):
    raw = request.COOKIES.get(TRUST_COOKIE)
    if not raw:
        return False
    try:
        data = signing.loads(raw, salt=TRUST_SALT, max_age=TRUST_DAYS * 24 * 3600)
    except signing.BadSignature:
        return False
    return data.get('u') == user.pk and data.get('p') == _password_mark(user)


def trust_device(response, user):
    response.set_cookie(TRUST_COOKIE, signing.dumps({'u': user.pk, 'p': _password_mark(user)}, salt=TRUST_SALT),
                        max_age=TRUST_DAYS * 24 * 3600, samesite='Lax', secure=not settings.DEBUG, httponly=True)
    return response


def needs_second_step(request, user):
    return bool(user.two_factor and user.email_verified and has_real_email(user)
                and not device_trusted(request, user))


def send_login_code(user):
    """Fabrique et envoie le code de connexion. Rend None si c'est parti, sinon le message d'erreur."""
    key = _code_key(user)
    if otp_codes.too_many_sends(key):
        return _("Trop de codes demandés. Réessayez dans une heure.")
    PhoneVerification.objects.filter(user=user, phone=key, purpose=SECOND_PURPOSE, verified=False) \
        .update(attempts=PhoneVerification.MAX_ATTEMPTS)
    code = PhoneVerification.generate_code()
    otp = PhoneVerification.objects.create(user=user, phone=key, purpose=SECOND_PURPOSE, channel='email',
                                           code=PhoneVerification.digest(key, code))
    try:
        send_mail(
            subject=_("Votre code de connexion Vazimba : %(code)s") % {'code': code},
            message=_("Bonjour %(name)s,\n\n"
                      "Votre code pour terminer la connexion à Vazimba : %(code)s\n"
                      "Il est valable %(minutes)s minutes.\n\n"
                      "Si ce n'est pas vous, quelqu'un connaît votre mot de passe : changez-le. "
                      "Ne donnez ce code à personne, même pas à quelqu'un qui dit venir de Vazimba.")
                    % {'name': user.username, 'code': code, 'minutes': PhoneVerification.OTP_VALID_MINUTES},
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None),
            recipient_list=[user.email],
        )
    except Exception as exc:  # noqa: BLE001
        logger.error('[2FA] Code non envoyé au compte %s : %s', user.pk, exc)
        otp.delete()
        return _("L'envoi du code a échoué. Réessayez.")
    return None


def check_login_code(user, code):
    """Rend None si le code est bon, sinon le message d'erreur."""
    key = _code_key(user)
    pending = PhoneVerification.objects.filter(user=user, phone=key, purpose=SECOND_PURPOSE, verified=False,
                                               attempts__lt=PhoneVerification.MAX_ATTEMPTS).exists()
    if not pending:
        return _("Aucun code en cours. Demandez-en un nouveau.")
    _otp, error = otp_codes.check_code(key, SECOND_PURPOSE, code, user=user)
    return error


def masked_email(user):
    name, _sep, domain = user.email.partition('@')
    return (name[:2] + '•••@' + domain) if domain else user.email


# ── Entre le mot de passe et le code ────────────────────────────────────────

def start_second_step(request, user, destination):
    request.session[SESSION_KEY] = {'u': user.pk, 'next': destination or '', 't': timezone.now().timestamp()}


def pending_user(request):
    """Le compte qui a donné le bon mot de passe et attend son code (15 minutes au plus)."""
    data = request.session.get(SESSION_KEY) or {}
    if not data or timezone.now().timestamp() - data.get('t', 0) > SECOND_STEP_MINUTES * 60:
        request.session.pop(SESSION_KEY, None)
        return None, ''
    user = Account.objects.filter(pk=data.get('u'), is_active=True).first()
    return user, data.get('next') or ''
