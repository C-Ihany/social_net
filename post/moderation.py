"""
Modération des contenus publiés par les membres.

Trois protections, exigées par les boutiques d'applications pour tout service
où les membres publient librement :

  1. un filtre de termes interdits, appliqué à l'écriture (publication,
     commentaire) ;
  2. le retrait automatique d'un contenu signalé par plusieurs membres, en
     attendant la décision d'un modérateur ;
  3. une alerte par e-mail aux administrateurs à chaque signalement, pour que
     chacun soit traité dans les 24 heures.
"""
import logging
import re
import unicodedata

from django.conf import settings
from django.db.models import Count

logger = logging.getLogger(__name__)

# Nombre de membres distincts dont le signalement (encore en attente) suffit à
# retirer un contenu de l'affichage, avant même le passage d'un modérateur.
REPORT_HIDE_THRESHOLD = getattr(settings, 'REPORT_HIDE_THRESHOLD', 3)

# Termes refusés à l'écriture. La liste vise l'injure haineuse, le contenu
# sexuel explicite et l'atteinte aux mineurs ; elle reste courte exprès : un
# filtre trop large bloque des messages ordinaires. Le reste passe par le
# signalement. Comparaison sans accents ni casse, sur des mots entiers.
BLOCKED_TERMS = (
    # Français
    'negro', 'bougnoule', 'bicot', 'youpin', 'youtre', 'tarlouze', 'gouine',
    'sale arabe', 'sale noir', 'sale juif', 'sale pd', 'nique ta mere',
    'fils de pute', 'encule', 'salope', 'pute', 'pedoporno', 'porno',
    # Anglais
    'nigger', 'nigga', 'faggot', 'kike', 'chink', 'spic', 'wetback', 'tranny',
    'whore', 'slut', 'cunt', 'motherfucker', 'child porn', 'porn',
    'kill yourself', 'kys', 'rape you',
    # Malgache
    'sary vetaveta', 'makorelina',
)


def _normalize(text):
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    return text.lower()


_BLOCKED_RE = re.compile(
    r'(?<![a-z0-9])(?:' + '|'.join(
        re.escape(_normalize(t)).replace(r'\ ', r'\s+') for t in BLOCKED_TERMS
    ) + r')(?![a-z0-9])'
)


def find_blocked(*texts):
    """Renvoie le premier terme interdit trouvé dans `texts`, sinon None."""
    for text in texts:
        if not text:
            continue
        m = _BLOCKED_RE.search(_normalize(text))
        if m:
            return m.group(0)
    return None


def hidden_reported_ids(model):
    """Identifiants des objets `model` retirés pour cause de signalements.

    Un contenu signalé par REPORT_HIDE_THRESHOLD membres distincts disparaît
    pour tout le monde tant qu'un modérateur n'a pas statué : « Rejeté »
    le fait réapparaître, « Traité » le laisse retiré jusqu'à sa suppression.
    """
    from django.contrib.contenttypes.models import ContentType
    from .models import Report

    ct = ContentType.objects.get_for_model(model)
    return (
        Report.objects.filter(content_type=ct, status=Report.STATUS_PENDING)
        .values('object_id')
        .annotate(n=Count('reporter', distinct=True))
        .filter(n__gte=REPORT_HIDE_THRESHOLD)
        .values('object_id')
    )


def report_author(obj):
    """Compte à l'origine du contenu signalé (ou le compte lui-même)."""
    from account.models import Account

    if obj is None:
        return None
    if isinstance(obj, Account):
        return obj
    for attr in ('author', 'user', 'owner', 'seller', 'creator', 'host'):
        person = getattr(obj, attr, None)
        if isinstance(person, Account):
            return person
    return None


def notify_admins(report):
    """Prévient les administrateurs par e-mail qu'un signalement attend."""
    from django.core.mail import mail_admins

    try:
        obj = report.content_object
        author = report_author(obj)
        lines = [
            'Un contenu vient d’être signalé. À traiter sous 24 heures.',
            '',
            f'Type : {report.content_type} n° {report.object_id}',
            f'Raison : {report.get_reason_display()}',
            f'Précision : {report.comment or "—"}',
            f'Signalé par : {report.reporter}',
            f'Auteur du contenu : {author or "inconnu"}',
            '',
            f'Traiter : https://www.vazimba.io/admin/post/report/{report.pk}/change/',
        ]
        mail_admins(
            f'Signalement n° {report.pk} ({report.get_reason_display()})',
            '\n'.join(lines),
            fail_silently=True,
        )
    except Exception:
        logger.exception('Signalement %s : alerte e-mail impossible', report.pk)


def takedown(report, suspend_author=True):
    """Retire le contenu signalé et, si demandé, suspend son auteur.

    Renvoie (contenu_retiré, auteur_suspendu). Un compte signalé n'est pas
    supprimé : il est désactivé, ce qui le déconnecte et masque son profil.
    Les comptes de l'équipe ne sont jamais suspendus par cette action.
    """
    from account.models import Account

    obj = report.content_object
    author = report_author(obj)
    removed = False
    if obj is not None and not isinstance(obj, Account):
        obj.delete()
        removed = True
    suspended = False
    if suspend_author and author is not None and author.is_active \
            and not (author.is_staff or author.is_superuser):
        author.is_active = False
        author.save(update_fields=['is_active'])
        suspended = True
    return removed, suspended
