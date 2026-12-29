"""
Notifications d'une page à ses abonnés.

Une page parle en son nom : la notification porte le nom de la page (et, à
l'affichage, sa photo), jamais le nom personnel de son créateur.
"""
import logging

from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils.translation import gettext as _

logger = logging.getLogger(__name__)


def notify_page_post(group):
    """Prévient les abonnés qu'une page vient de publier (cloche + push).

    Une seule notification non lue par page et par abonné : une page qui publie dix
    fois dans la journée ne remplit pas la cloche. Le lien mène à la page, où la
    dernière publication est en tête. Ne casse jamais la vue qui publie.
    """
    try:
        from notification.models import Notification, PushSubscription
        from .models import Group, GroupMembership
        ct = ContentType.objects.get_for_model(Group)
        url = reverse('group:detail', kwargs={'slug': group.slug})
        waiting = set(Notification.objects.filter(
            content_type=ct, object_id=str(group.pk), read=False).values_list('target_id', flat=True))
        members = (GroupMembership.objects.filter(group=group, user__is_active=True)
                   .exclude(user_id=group.creator_id).select_related('user'))
        for membership in members:
            if membership.user_id in waiting:
                continue
            Notification.objects.create(
                target=membership.user, from_user=group.creator, redirect_url=url,
                verb=f"{group.name} published something new.",
                content_type=ct, object_id=str(group.pk))
            PushSubscription.send_notification(
                membership.user, 'Vazimba',
                _("%(name)s a une nouvelle publication") % {'name': group.name}, url)
    except Exception:
        logger.exception('page : notification aux abonnés')
