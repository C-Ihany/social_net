"""Ce que partagent les vues Santé : notifications, fichiers privés, journal d'accès."""
import logging
import mimetypes

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404, HttpResponseRedirect
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy

from .models import AccessLog

logger = logging.getLogger(__name__)

MAX_DOC_MB = 10


def notify(target, from_user, text, url, obj):
    """Notification (cloche + push). Le texte ne porte jamais d'information médicale :
    il s'affiche sur un écran verrouillé."""
    if target is None or (from_user is not None and target.pk == from_user.pk):
        return False
    try:
        from notification.models import Notification, PushSubscription
        Notification.objects.create(
            target=target, from_user=from_user, verb=text[:255], redirect_url=url,
            content_type=ContentType.objects.get_for_model(obj), object_id=str(obj.pk))
        PushSubscription.send_notification(target, _('Vazimba Santé'), text[:160], url)
        return True
    except Exception:
        logger.exception('santé : notification')
        return False


def when_text(appointment):
    """« mardi 3 mars à 10:30 », à l'heure du cabinet."""
    local = appointment.start.astimezone(appointment.practitioner.tz)
    return _('%(day)s à %(time)s') % {'day': date_format(local, 'l j F'), 'time': date_format(local, 'H:i')}


def log(patient, user, action):
    try:
        AccessLog.objects.create(patient=patient, actor=user, action=action)
    except Exception:
        logger.exception('santé : journal')


def private_files_ready():
    """Faux en production tant que le seau privé (R2_PRIVATE_BUCKET_NAME) n'est pas configuré :
    sans lui, un document médical irait dans le seau public des médias, lisible par qui en
    aurait le lien. On refuse alors l'envoi plutôt que de l'y déposer. En développement
    (fichiers sur le disque, servis seulement par les vues), rien n'est bloqué."""
    from django.conf import settings
    if not getattr(settings, 'R2_ACCOUNT_ID', None):
        return True
    return bool(getattr(settings, 'R2_PRIVATE_BUCKET_NAME', None))


def clean_document(upload):
    """Un document de dossier : PDF ou image, 10 Mo au plus. Le contenu est contrôlé, pas le nom."""
    if upload is None:
        raise ValidationError(_('Aucun fichier reçu.'))
    if not private_files_ready():
        raise ValidationError(_("L'envoi de documents n'est pas encore ouvert sur Vazimba Santé."))
    if upload.size > MAX_DOC_MB * 1024 * 1024:
        raise ValidationError(_('Le fichier dépasse %(mb)d Mo.') % {'mb': MAX_DOC_MB})
    upload.seek(0)
    head = upload.read(5)
    upload.seek(0)
    if head == b'%PDF-':
        if not upload.name.lower().endswith('.pdf'):
            upload.name = 'document.pdf'
        return upload
    from bazar.uploads import clean_image
    try:
        return clean_image(upload, max_mb=MAX_DOC_MB)
    except ValidationError:
        raise ValidationError(_('Format refusé : envoyez un PDF ou une image (JPG, PNG, WebP, HEIC).'))


def serve_private(fieldfile, download_name='document'):
    """Donne un fichier privé à quelqu'un dont le droit vient d'être vérifié par la vue.
    Seau privé : lien signé de 5 minutes. Sinon le fichier passe par le serveur : son adresse
    de stockage n'est jamais montrée."""
    from ZOOT.storage import is_private_storage
    if not fieldfile:
        raise Http404()
    storage, name = fieldfile.storage, fieldfile.name
    if is_private_storage(storage):
        if not storage.exists(name):
            raise Http404()
        response = HttpResponseRedirect(storage.url(name))
    else:
        try:
            handle = fieldfile.open('rb')
        except (FileNotFoundError, OSError):
            raise Http404()
        ext = ('.' + name.rsplit('.', 1)[-1].lower()) if '.' in name else ''
        ctype = mimetypes.types_map.get(ext, 'application/octet-stream')
        if not (ctype == 'application/pdf' or ctype.startswith('image/')) or ctype == 'image/svg+xml':
            ctype = 'application/octet-stream'
        response = FileResponse(handle, content_type=ctype, filename=download_name + ext,
                                as_attachment=(ctype == 'application/octet-stream'))
        response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store'
    return response


VERIFIED_SUBJECT = _lazy('Félicitations : votre fiche Vazimba Santé est vérifiée')
VERIFIED_BODY = _lazy(
    "Bonjour %(name)s,\n\n"
    "Félicitations ! Nous avons examiné votre justificatif : votre fiche professionnelle "
    "est maintenant vérifiée sur Vazimba Santé.\n\n"
    "Ce que cela change dès aujourd'hui :\n"
    "- votre fiche apparaît dans l'annuaire Santé, avec la mention « Vérifié » ;\n"
    "- les patients peuvent prendre rendez-vous avec vous en ligne.\n\n"
    "Pour bien démarrer :\n"
    "1. Réglez vos jours et heures de consultation : %(hours)s\n"
    "2. Complétez votre fiche (photo, présentation, adresse et repère sur la carte) : %(profile)s\n"
    "3. Suivez vos rendez-vous dans votre espace professionnel : %(dashboard)s\n\n"
    "Votre fiche publique : %(public)s\n\n"
    "Une question ? Écrivez-nous à contact@vazimba.io, nous vous répondrons avec plaisir.\n\n"
    "Merci de votre confiance et bienvenue parmi les professionnels de Vazimba Santé.\n\n"
    "Ny ekipa,\n\n"
    "Vazimba SARL\n"
    "www.vazimba.io"
)


def send_verified_email(pro, request=None):
    """E-mail de félicitations envoyé quand l'équipe vérifie une fiche professionnelle.
    Rend True s'il est parti. Un échec d'envoi ne bloque jamais la vérification."""
    from django.conf import settings
    from django.core.mail import send_mail
    from django.urls import reverse
    from account.security import has_real_email
    user = pro.user
    if user is None or not has_real_email(user):
        return False

    def link(name, *args):
        path = reverse(name, args=args)
        return request.build_absolute_uri(path) if request is not None else 'https://vazimba.io' + path

    try:
        send_mail(
            subject=str(VERIFIED_SUBJECT),
            message=str(VERIFIED_BODY) % {
                'name': pro.display_name or user.username,
                'hours': link('sante:horaires'), 'profile': link('sante:pro_register'),
                'dashboard': link('sante:dashboard'), 'public': link('sante:pro', pro.pk),
            },
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None),
            recipient_list=[user.email],
        )
        return True
    except Exception:
        logger.exception('santé : e-mail de vérification non envoyé (fiche %s)', pro.pk)
        return False
